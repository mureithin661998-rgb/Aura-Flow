from datetime import date, datetime, timedelta
import logging
import re

from flask import Blueprint, request, jsonify, g

from auth import token_required
from database import get_db, has_premium_access

debts_bp = Blueprint("debts", __name__)
logger = logging.getLogger(__name__)


DEBT_CMD_RE = re.compile(
    r"^(?:add\s+debt\s+)?(?P<name>[a-zA-Z][\w\-\s']*?)\s+(?:deni\s+)?(?P<amount>[0-9]+(?:[.,][0-9]+)?)\s*(?P<items>.*)$",
    re.IGNORECASE,
)
PAY_CMD_RE = re.compile(
    r"^(?P<name>[a-zA-Z][\w\-\s']*?)\s+(?:amelipa|paid)\s+(?P<amount>[0-9]+(?:[.,][0-9]+)?)$",
    re.IGNORECASE,
)


def _owned_shop_id(db, shop_id: int) -> bool:
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


def _resolve_shop_id(db, requested_shop_id=None):
    if requested_shop_id is not None:
        try:
            requested_shop_id = int(requested_shop_id)
        except (TypeError, ValueError):
            return None
        if _owned_shop_id(db, requested_shop_id):
            return requested_shop_id
        return None

    row = db.execute(
        "SELECT id FROM shops WHERE owner_id = ? AND is_active = 1 ORDER BY id LIMIT 1",
        (g.user_id,),
    ).fetchone()
    return row["id"] if row else None


def _premium_locked_response(feature: str = "debt"):
    return jsonify({
        "error": f"{feature.title()} premium feature is locked",
        "feature": feature,
        "paid": False,
        "amount_required": 20,
        "message": "To access this feature, pay Ksh 20 via M-Pesa [Pay Now]",
        "pay_now_endpoint": "/api/premium/pay",
    }), 402


def _parse_amount(value):
    cleaned = str(value).strip().replace(",", "")
    return round(float(cleaned), 2)


def _parse_debt_command(text: str):
    m = DEBT_CMD_RE.match((text or "").strip())
    if not m:
        return None
    return {
        "customer_name": m.group("name").strip(),
        "amount": _parse_amount(m.group("amount")),
        "items": m.group("items").strip() or None,
    }


def _parse_payment_command(text: str):
    m = PAY_CMD_RE.match((text or "").strip())
    if not m:
        return None
    return {
        "customer_name": m.group("name").strip(),
        "amount": _parse_amount(m.group("amount")),
    }


def _compute_due_date(data: dict) -> str:
    provided = str(data.get("due_date", "")).strip()
    if provided:
        date.fromisoformat(provided)
        return provided
    due_days = int(data.get("due_days", 7) or 7)
    due_days = 7 if due_days < 1 else due_days
    return (date.today() + timedelta(days=due_days)).isoformat()


def _get_or_create_customer(db, shop_id: int, customer_name: str, phone: str | None = None) -> int:
    name = customer_name.strip()
    phone = (phone or "").strip() or None

    existing = db.execute(
        "SELECT id, phone FROM customers WHERE shop_id = ? AND name = ?",
        (shop_id, name),
    ).fetchone()
    if existing:
        if phone and not existing["phone"]:
            db.execute("UPDATE customers SET phone = ? WHERE id = ?", (phone, existing["id"]))
        return existing["id"]

    cur = db.execute(
        "INSERT INTO customers (shop_id, name, phone) VALUES (?,?,?)",
        (shop_id, name, phone),
    )
    return cur.lastrowid


def _sync_debt_status(db, debt_row):
    due_date = debt_row["due_date"]
    balance = round(float(debt_row["balance"]), 2)
    if balance <= 0:
        return 1, "paid"
    if due_date and date.fromisoformat(due_date) < date.today():
        return 0, "late"
    return 0, "pending"


def _refresh_debt_statuses(db, shop_id: int):
    db.execute(
        """
        UPDATE debts
        SET balance = MAX(amount - amount_paid, 0),
            is_paid = CASE WHEN (amount - amount_paid) <= 0 THEN 1 ELSE 0 END,
            status = CASE
                WHEN (amount - amount_paid) <= 0 THEN 'paid'
                WHEN due_date IS NOT NULL AND date(due_date) < date('now') THEN 'late'
                ELSE 'pending'
            END,
            updated_at = datetime('now')
        WHERE shop_id = ?
        """,
        (shop_id,),
    )


def _fetch_debts(db, shop_id: int, paid_filter: str = ""):
    _refresh_debt_statuses(db, shop_id)

    query = (
        "SELECT d.*, c.phone AS linked_phone "
        "FROM debts d "
        "LEFT JOIN customers c ON c.id = d.customer_id "
        "WHERE d.shop_id = ?"
    )
    params = [shop_id]
    if paid_filter == "true":
        query += " AND d.is_paid = 1"
    elif paid_filter == "false":
        query += " AND d.is_paid = 0"
    query += " ORDER BY d.created_at DESC"

    rows = [dict(r) for r in db.execute(query, params).fetchall()]
    for row in rows:
        row["balance"] = round(float(row.get("balance") or (row["amount"] - row["amount_paid"])), 2)
        if not row.get("customer_phone") and row.get("linked_phone"):
            row["customer_phone"] = row["linked_phone"]
        row.pop("linked_phone", None)
    return rows


def _dashboard_from_debts(debts):
    today = date.today()
    bucketed = {
        "0_7_days": {"count": 0, "amount": 0.0},
        "8_30_days": {"count": 0, "amount": 0.0},
        "30_plus_days": {"count": 0, "amount": 0.0},
    }
    reminders = []
    overdue_map = {}

    for debt in debts:
        balance = float(debt.get("balance", 0))
        if balance <= 0:
            continue

        created_on = datetime.fromisoformat(str(debt["created_at"]).replace("Z", "")).date()
        age_days = max((today - created_on).days, 0)

        if age_days <= 7:
            key = "0_7_days"
        elif age_days <= 30:
            key = "8_30_days"
        else:
            key = "30_plus_days"

        bucketed[key]["count"] += 1
        bucketed[key]["amount"] += balance

        due_date_raw = debt.get("due_date")
        if due_date_raw:
            due_on = date.fromisoformat(due_date_raw)
            days_to_due = (due_on - today).days
            if days_to_due == 2:
                reminders.append({
                    "type": "owner_notice",
                    "debt_id": debt["id"],
                    "customer": debt["customer_name"],
                    "message": f"Debt for {debt['customer_name']} is due in 2 days.",
                })
            elif days_to_due == 1:
                reminders.append({
                    "type": "sms_prompt",
                    "debt_id": debt["id"],
                    "customer": debt["customer_name"],
                    "message": f"Debt for {debt['customer_name']} is due tomorrow. Send SMS reminder?",
                })
            elif days_to_due < 0:
                overdue_map[debt["customer_name"]] = overdue_map.get(debt["customer_name"], 0.0) + balance

    overdue_customers = [
        {"customer_name": name, "balance": round(amount, 2)}
        for name, amount in sorted(overdue_map.items(), key=lambda x: x[1], reverse=True)
    ]

    return {
        "groups": {
            k: {"count": v["count"], "amount": round(v["amount"], 2)} for k, v in bucketed.items()
        },
        "overdue_customers": overdue_customers,
        "reminders": reminders,
    }


def _detect_risks(debts):
    today = date.today()
    open_by_customer = {}
    risky = []

    for debt in debts:
        balance = float(debt.get("balance", 0))
        if balance <= 0:
            continue
        customer = debt.get("customer_name")
        open_by_customer[customer] = open_by_customer.get(customer, 0) + 1

        due_date_raw = debt.get("due_date")
        if due_date_raw:
            overdue_days = (today - date.fromisoformat(due_date_raw)).days
            if overdue_days > 30:
                risky.append({
                    "type": "overdue_30_plus",
                    "debt_id": debt["id"],
                    "customer": customer,
                    "days_overdue": overdue_days,
                    "balance": round(balance, 2),
                    "warning": f"{customer} is overdue by more than 30 days.",
                })

    for customer, count in open_by_customer.items():
        if count > 1:
            risky.append({
                "type": "multiple_open_debts",
                "customer": customer,
                "open_debts": count,
                "warning": f"{customer} has multiple active debts.",
            })

    return risky


def _create_debt(db, shop_id: int, customer_name: str, amount: float, items=None, phone=None, due_date=None):
    customer_id = _get_or_create_customer(db, shop_id, customer_name, phone)
    desc = (items or "").strip() or None
    due = due_date or (date.today() + timedelta(days=7)).isoformat()

    cur = db.execute(
        """
        INSERT INTO debts (
            shop_id, customer_id, customer_name, customer_phone,
            amount, amount_paid, balance, description, items,
            is_paid, due_date, status
        )
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            shop_id,
            customer_id,
            customer_name.strip(),
            (phone or "").strip() or None,
            round(amount, 2),
            0,
            round(amount, 2),
            desc,
            desc,
            0,
            due,
            "pending",
        ),
    )
    return db.execute("SELECT * FROM debts WHERE id = ?", (cur.lastrowid,)).fetchone()


def _apply_payment_to_single_debt(db, debt_id: int, amount: float):
    debt = db.execute("SELECT * FROM debts WHERE id = ?", (debt_id,)).fetchone()
    if not debt:
        return None, 0.0

    current_balance = round(float(debt["balance"] or (debt["amount"] - debt["amount_paid"])), 2)
    to_apply = round(min(current_balance, amount), 2)
    if to_apply <= 0:
        return dict(debt), 0.0

    new_paid = round(min(float(debt["amount"]), float(debt["amount_paid"]) + to_apply), 2)
    new_balance = round(max(float(debt["amount"]) - new_paid, 0), 2)

    draft = dict(debt)
    draft["balance"] = new_balance
    is_paid, status = _sync_debt_status(db, draft)

    db.execute(
        """
        UPDATE debts
        SET amount_paid = ?,
            balance = ?,
            is_paid = ?,
            status = ?,
            updated_at = datetime('now')
        WHERE id = ?
        """,
        (new_paid, new_balance, is_paid, status, debt_id),
    )
    db.execute("INSERT INTO payments (debt_id, amount) VALUES (?, ?)", (debt_id, to_apply))
    updated = db.execute("SELECT * FROM debts WHERE id = ?", (debt_id,)).fetchone()
    return dict(updated), to_apply


def _apply_customer_payment(db, shop_id: int, customer_name: str, amount: float):
    open_debts = db.execute(
        """
        SELECT * FROM debts
        WHERE shop_id = ?
          AND customer_name = ?
          AND balance > 0
        ORDER BY created_at ASC
        """,
        (shop_id, customer_name),
    ).fetchall()

    remaining = round(amount, 2)
    allocations = []

    for debt in open_debts:
        if remaining <= 0:
            break
        updated, applied = _apply_payment_to_single_debt(db, debt["id"], remaining)
        if applied > 0:
            allocations.append({
                "debt_id": debt["id"],
                "applied": round(applied, 2),
                "balance": updated["balance"],
                "status": updated["status"],
            })
            remaining = round(remaining - applied, 2)

    return allocations, remaining


@debts_bp.route("/shops/<int:shop_id>/debts", methods=["GET"])
@token_required
def list_debts(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        paid = request.args.get("paid", "").lower()
        debts = _fetch_debts(db, shop_id, paid)
        dashboard = _dashboard_from_debts(debts)
        risks = _detect_risks(debts)
        total_outstanding = round(sum(d.get("balance", 0) for d in debts if not d.get("is_paid")), 2)

        return jsonify(
            {
                "debts": debts,
                "total_outstanding": total_outstanding,
                "count": len(debts),
                "dashboard": dashboard,
                "risk_flags": risks,
            }
        ), 200
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts", methods=["POST"])
@token_required
def create_debt(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        data = request.get_json(silent=True) or {}
        customer_name = str(data.get("customer_name", "")).strip()
        if not customer_name:
            return jsonify({"error": "customer_name is required"}), 400

        try:
            amount = _parse_amount(data.get("amount", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "amount must be a valid number"}), 400
        if amount <= 0:
            return jsonify({"error": "amount must be positive"}), 400

        due_date = _compute_due_date(data)
        debt = _create_debt(
            db,
            shop_id=shop_id,
            customer_name=customer_name,
            amount=amount,
            items=str(data.get("items", "")).strip() or str(data.get("description", "")).strip() or None,
            phone=str(data.get("customer_phone", "")).strip() or None,
            due_date=due_date,
        )
        db.commit()
        return jsonify(dict(debt)), 201
    except ValueError as e:
        db.rollback()
        return jsonify({"error": str(e)}), 400
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts/<int:debt_id>/pay", methods=["POST"])
@token_required
def record_payment(shop_id, debt_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        debt = db.execute("SELECT * FROM debts WHERE id = ? AND shop_id = ?", (debt_id, shop_id)).fetchone()
        if not debt:
            return jsonify({"error": "Debt not found"}), 404

        data = request.get_json(silent=True) or {}
        default_amount = float(debt["balance"] or (debt["amount"] - debt["amount_paid"]))
        try:
            payment = _parse_amount(data.get("amount", default_amount))
        except (TypeError, ValueError):
            return jsonify({"error": "amount must be a valid number"}), 400
        if payment <= 0:
            return jsonify({"error": "amount must be positive"}), 400

        updated, applied = _apply_payment_to_single_debt(db, debt_id, payment)
        db.commit()
        return jsonify({"debt": updated, "applied": applied}), 200
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts/<int:debt_id>", methods=["DELETE"])
@token_required
def delete_debt(shop_id, debt_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404
        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")
        db.execute("DELETE FROM debts WHERE id = ? AND shop_id = ?", (debt_id, shop_id))
        db.commit()
        return jsonify({"message": "Debt record deleted"}), 200
    finally:
        db.close()


@debts_bp.route("/debts/add", methods=["POST"])
@token_required
def madeni_add_debt():
    db = get_db()
    try:
        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        data = request.get_json(silent=True) or {}
        shop_id = _resolve_shop_id(db, data.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        parsed = None
        text = str(data.get("text", "")).strip() or str(data.get("command", "")).strip()
        if text:
            parsed = _parse_debt_command(text)
            if not parsed:
                return jsonify({"error": "Could not parse debt command"}), 400

        customer_name = (parsed or {}).get("customer_name") or str(data.get("customer_name", "")).strip()
        if not customer_name:
            return jsonify({"error": "customer name is required"}), 400

        try:
            amount = (parsed or {}).get("amount")
            if amount is None:
                amount = _parse_amount(data.get("amount", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "amount must be a valid number"}), 400
        if amount <= 0:
            return jsonify({"error": "amount must be positive"}), 400

        items = (parsed or {}).get("items") or str(data.get("items", "")).strip() or str(data.get("description", "")).strip() or None
        due_date = _compute_due_date(data)

        debt = _create_debt(
            db,
            shop_id=shop_id,
            customer_name=customer_name,
            amount=amount,
            items=items,
            phone=str(data.get("phone", "")).strip() or str(data.get("customer_phone", "")).strip() or None,
            due_date=due_date,
        )
        db.commit()

        return jsonify(
            {
                "message": "Debt added successfully",
                "shop_id": shop_id,
                "debt": dict(debt),
                "parsed": parsed,
            }
        ), 201
    except ValueError as e:
        db.rollback()
        return jsonify({"error": str(e)}), 400
    finally:
        db.close()


@debts_bp.route("/debts/pay", methods=["POST"])
@token_required
def madeni_pay_debt():
    db = get_db()
    try:
        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        data = request.get_json(silent=True) or {}
        shop_id = _resolve_shop_id(db, data.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        parsed = None
        text = str(data.get("text", "")).strip() or str(data.get("command", "")).strip()
        if text:
            parsed = _parse_payment_command(text)
            if not parsed:
                return jsonify({"error": "Could not parse payment command"}), 400

        try:
            amount = (parsed or {}).get("amount")
            if amount is None:
                amount = _parse_amount(data.get("amount", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "amount must be a valid number"}), 400
        if amount <= 0:
            return jsonify({"error": "amount must be positive"}), 400

        debt_id = data.get("debt_id")
        if debt_id:
            debt = db.execute(
                "SELECT * FROM debts WHERE id = ? AND shop_id = ?",
                (int(debt_id), shop_id),
            ).fetchone()
            if not debt:
                return jsonify({"error": "Debt not found"}), 404
            updated, applied = _apply_payment_to_single_debt(db, int(debt_id), amount)
            db.commit()
            return jsonify(
                {
                    "message": "Payment recorded",
                    "applied": applied,
                    "unallocated": round(amount - applied, 2),
                    "debt": updated,
                }
            ), 200

        customer_name = (parsed or {}).get("customer_name") or str(data.get("customer_name", "")).strip()
        if not customer_name:
            return jsonify({"error": "customer name or debt_id is required"}), 400

        allocations, remaining = _apply_customer_payment(db, shop_id, customer_name, amount)
        if not allocations:
            db.rollback()
            return jsonify({"error": "No active debts found for customer"}), 404

        db.commit()
        return jsonify(
            {
                "message": "Payment recorded",
                "customer_name": customer_name,
                "allocations": allocations,
                "applied_total": round(amount - remaining, 2),
                "unallocated": round(remaining, 2),
                "parsed": parsed,
            }
        ), 200
    finally:
        db.close()


@debts_bp.route("/debts", methods=["GET"])
@token_required
def madeni_list_debts():
    db = get_db()
    try:
        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        shop_id = _resolve_shop_id(db, request.args.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        debts = _fetch_debts(db, shop_id, request.args.get("paid", "").lower())
        dashboard = _dashboard_from_debts(debts)
        risk_flags = _detect_risks(debts)

        total_outstanding = round(sum(d["balance"] for d in debts if d["balance"] > 0), 2)
        overdue_total = round(sum(c["balance"] for c in dashboard["overdue_customers"]), 2)

        return jsonify(
            {
                "shop_id": shop_id,
                "debts": debts,
                "total_outstanding": total_outstanding,
                "count": len(debts),
                "dashboard": {
                    "groups": dashboard["groups"],
                    "overdue_customers": dashboard["overdue_customers"],
                    "overdue_total": overdue_total,
                    "reminders": dashboard["reminders"],
                },
                "risk_flags": risk_flags,
            }
        ), 200
    finally:
        db.close()


@debts_bp.route("/customers/<string:name>", methods=["GET"])
@token_required
def customer_history(name):
    db = get_db()
    try:
        if not has_premium_access(db, g.phone, "debt"):
            return _premium_locked_response("debt")

        shop_id = _resolve_shop_id(db, request.args.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        customer = db.execute(
            "SELECT * FROM customers WHERE shop_id = ? AND name = ?",
            (shop_id, name.strip()),
        ).fetchone()
        if not customer:
            return jsonify({"error": "Customer not found"}), 404

        debts = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM debts WHERE shop_id = ? AND customer_id = ? ORDER BY created_at DESC",
                (shop_id, customer["id"]),
            ).fetchall()
        ]

        debt_ids = [d["id"] for d in debts]
        payments_by_debt = {}
        if debt_ids:
            placeholders = ",".join("?" for _ in debt_ids)
            rows = db.execute(
                f"SELECT * FROM payments WHERE debt_id IN ({placeholders}) ORDER BY date DESC",
                debt_ids,
            ).fetchall()
            for row in rows:
                payments_by_debt.setdefault(row["debt_id"], []).append(dict(row))

        transactions = []
        for debt in debts:
            debt["balance"] = round(float(debt.get("balance") or (debt["amount"] - debt["amount_paid"])), 2)
            debt["payments"] = payments_by_debt.get(debt["id"], [])
            transactions.append(
                {
                    "type": "debt",
                    "debt_id": debt["id"],
                    "amount": debt["amount"],
                    "date": debt["created_at"],
                    "items": debt.get("items"),
                }
            )
            for payment in debt["payments"]:
                transactions.append(
                    {
                        "type": "payment",
                        "debt_id": debt["id"],
                        "payment_id": payment["id"],
                        "amount": payment["amount"],
                        "date": payment["date"],
                    }
                )

        transactions.sort(key=lambda x: x["date"], reverse=True)

        total_debt = round(sum(float(d["amount"]) for d in debts), 2)
        total_paid = round(sum(float(d["amount_paid"]) for d in debts), 2)
        balance = round(sum(float(d["balance"]) for d in debts), 2)

        risk_flags = []
        open_debts = [d for d in debts if float(d["balance"]) > 0]
        if len(open_debts) > 1:
            risk_flags.append(
                {
                    "type": "multiple_open_debts",
                    "warning": f"{customer['name']} has multiple active debts.",
                    "open_debts": len(open_debts),
                }
            )
        for debt in open_debts:
            if debt.get("due_date") and (date.today() - date.fromisoformat(debt["due_date"])).days > 30:
                risk_flags.append(
                    {
                        "type": "overdue_30_plus",
                        "debt_id": debt["id"],
                        "warning": f"Debt {debt['id']} is overdue for more than 30 days.",
                    }
                )

        return jsonify(
            {
                "shop_id": shop_id,
                "customer": dict(customer),
                "summary": {
                    "total_debt": total_debt,
                    "total_paid": total_paid,
                    "balance": balance,
                    "transactions_count": len(transactions),
                },
                "debts": debts,
                "transactions": transactions,
                "risk_flags": risk_flags,
            }
        ), 200
    finally:
        db.close()
