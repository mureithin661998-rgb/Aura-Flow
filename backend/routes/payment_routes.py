from datetime import date
import logging
import re

from flask import Blueprint, request, jsonify, g

from auth import token_required
from config import Config
from database import (
    get_db,
    has_premium_access,
    grant_premium_access,
    create_pending_premium_access,
    get_daily_profit,
    get_top_items_by_profit,
    get_low_margin_items,
    get_cumulative_profit_vs_target,
    get_restock_suggestions,
)
from mpesa import (
    initiate_stk_push,
    normalize_phone,
    PaymentUnavailableError,
)

payments_bp = Blueprint("payments", __name__)
logger = logging.getLogger(__name__)

PREMIUM_FEATURES = {"profit", "debt", "restock"}
FEATURE_COMMANDS = {
    "profit": re.compile(r"^(?:faida\s+leo|profit\s+wiki|profit\s+mwezi|profit|faida)$", re.IGNORECASE),
    "debt": re.compile(r"^(?:madeni|debt|debts)$", re.IGNORECASE),
    "restock": re.compile(r"^(?:restock|ongeza\s+stock|stock\s+suggest)$", re.IGNORECASE),
}


def _today() -> str:
    return date.today().isoformat()


def _owned_shop_id(db, shop_id):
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


def _payment_prompt(feature: str):
    return {
        "error": f"{feature.title()} premium feature is locked",
        "feature": feature,
        "paid": False,
        "amount_required": 20,
        "message": "To access this feature, pay Ksh 20 via M-Pesa [Pay Now]",
        "pay_now_endpoint": "/api/premium/pay",
    }


def _match_feature_from_command(command: str):
    text = (command or "").strip()
    for feature, pattern in FEATURE_COMMANDS.items():
        if pattern.match(text):
            return feature
    return None


def _format_items(items):
    if not items:
        return "No sales yet."
    lines = []
    for i, item in enumerate(items[:5], 1):
        lines.append(f"{i}. {item['product_name']}: KES {item['profit']:,.2f} ({item['margin_percent']}%)")
    return "\n".join(lines)


def _debt_snapshot(db, shop_id: int):
    try:
        row = db.execute(
            """
            SELECT
                COUNT(*) AS debt_count,
                COALESCE(SUM(balance), 0) AS total_balance
            FROM debts
            WHERE shop_id = ? AND balance > 0
            """,
            (shop_id,),
        ).fetchone()

        reminders = db.execute(
            """
            SELECT id, customer_name, due_date, balance
            FROM debts
            WHERE shop_id = ? AND balance > 0 AND due_date IS NOT NULL
            ORDER BY due_date ASC
            """,
            (shop_id,),
        ).fetchall()

        today = date.today()
        soft = []
        due = []
        overdue = []
        for r in reminders:
            try:
                due_dt = date.fromisoformat(r["due_date"])
                delta = (due_dt - today).days
                entry = {
                    "debt_id": r["id"],
                    "customer": r["customer_name"],
                    "due_date": r["due_date"],
                    "balance": round(float(r["balance"] or 0), 2),
                }
                if delta in (1, 2):
                    soft.append(entry)
                elif delta == 0:
                    due.append(entry)
                elif delta < 0:
                    overdue.append(entry)
            except Exception as e:
                logger.warning("Skipped debt reminder row %s due to malformed date: %s", r["id"], e)

        return {
            "debt_count": int(row["debt_count"] if row else 0),
            "total_balance": round(float(row["total_balance"] if row else 0), 2),
            "reminders": {
                "soft": soft,
                "due": due,
                "overdue": overdue,
            },
        }
    except Exception as e:
        logger.warning("Debt snapshot fallback triggered: %s", e)
        return {
            "debt_count": 0,
            "total_balance": 0.0,
            "reminders": {"soft": [], "due": [], "overdue": []},
            "warning": "Some debt reminder data could not be processed",
        }


def _premium_command_response(db, shop_id: int, feature: str):
    if feature == "profit":
        today = _today()
        summary = get_daily_profit(db, shop_id, today)
        top_items = get_top_items_by_profit(db, shop_id, days=1, limit=5)
        low_margin = get_low_margin_items(db, shop_id, days=1, threshold=15.0)
        target = get_cumulative_profit_vs_target(db, shop_id)
        msg = (
            f"FAIDA LEO ({today})\n"
            f"Revenue: KES {summary['total_revenue']:,.2f}\n"
            f"Cost: KES {summary['total_cost']:,.2f}\n"
            f"Profit: KES {summary['total_profit']:,.2f}\n"
            f"Top Items:\n{_format_items(top_items)}"
        )
        return {
            "feature": "profit",
            "message": msg,
            "data": {
                "summary": summary,
                "top_items": top_items,
                "low_margin_items": low_margin,
                "target_progress": target,
            },
        }

    if feature == "debt":
        snapshot = _debt_snapshot(db, shop_id)
        return {
            "feature": "debt",
            "message": (
                f"MADENI\nOutstanding Debts: {snapshot['debt_count']}\n"
                f"Total Balance: KES {snapshot['total_balance']:,.2f}\n"
                f"Due Today: {len(snapshot['reminders']['due'])}\n"
                f"Overdue: {len(snapshot['reminders']['overdue'])}"
            ),
            "data": snapshot,
        }

    suggestions = get_restock_suggestions(db, shop_id, days=30, limit=10)
    return {
        "feature": "restock",
        "message": f"RESTOCK SUGGESTIONS\nItems to restock: {len(suggestions)}",
        "data": {
            "period_days": 30,
            "suggestions": suggestions,
        },
    }


@payments_bp.route("/payments/stk-push", methods=["POST"])
@token_required
def stk_push():
    data = request.get_json(silent=True) or {}

    raw_phone = str(data.get("phone", "")).strip()
    if not raw_phone:
        return jsonify({"error": "phone is required"}), 400

    try:
        phone = normalize_phone(raw_phone)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    try:
        amount = int(float(data.get("amount", 0)))
    except (TypeError, ValueError):
        return jsonify({"error": "amount must be a valid number"}), 400

    if amount <= 0:
        return jsonify({"error": "amount must be greater than 0"}), 400

    account_ref = str(data.get("account_ref", "POSPAY")).strip() or "POSPAY"
    description = str(data.get("description", "POS payment")).strip() or "POS payment"

    try:
        stk_resp = initiate_stk_push(phone, amount, account_ref, description)
    except PaymentUnavailableError:
        return jsonify({
            "error": "PAYMENT_UNAVAILABLE",
            "message": "Payment service is currently unavailable",
            "retryable": True,
        }), 503
    except Exception:
        return jsonify({
            "error": "PAYMENT_UNAVAILABLE",
            "message": "Payment service is currently unavailable",
            "retryable": True,
        }), 503

    is_mock = stk_resp.get("_mock", False)
    return jsonify({
        "message": "Payment simulated successfully" if is_mock else "STK push sent",
        "checkout_request_id": stk_resp.get("CheckoutRequestID", ""),
        "merchant_request_id": stk_resp.get("MerchantRequestID", ""),
        "mock": is_mock,
    }), 200 if is_mock else 202


@payments_bp.route("/premium/status", methods=["GET"])
@token_required
def premium_status():
    db = get_db()
    try:
        feature = str(request.args.get("feature", "")).strip().lower()
        if feature not in PREMIUM_FEATURES:
            return jsonify({"error": "feature must be one of profit/debt/restock"}), 400

        paid = has_premium_access(db, g.phone, feature)
        return jsonify({
            "user_phone": g.phone,
            "feature": feature,
            "paid": bool(paid),
            "amount_required": 20,
        }), 200
    finally:
        db.close()


@payments_bp.route("/premium/pay", methods=["POST"])
@token_required
def premium_pay():
    db = get_db()
    try:
        data = request.get_json(silent=True) or {}
        feature = str(data.get("feature", "")).strip().lower()
        if feature not in PREMIUM_FEATURES:
            return jsonify({"error": "feature must be one of profit/debt/restock"}), 400

        if has_premium_access(db, g.phone, feature):
            return jsonify({
                "message": f"{feature.title()} premium already active",
                "feature": feature,
                "paid": True,
            }), 200

        shop_id = _resolve_shop_id(db, data.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        raw_phone = str(data.get("phone", "")).strip() or str(g.phone)
        try:
            phone = normalize_phone(raw_phone)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

        amount = float(data.get("amount", 20))
        if amount <= 0:
            return jsonify({"error": "amount must be greater than 0"}), 400

        account_ref = f"PREM-{feature[:3].upper()}-{g.user_id}"
        description = f"Premium {feature}"

        try:
            stk_resp = initiate_stk_push(phone, int(amount), account_ref, description)
        except PaymentUnavailableError:
            return jsonify({
                "error": "PAYMENT_UNAVAILABLE",
                "message": "Payment service is currently unavailable",
                "mock_mode": Config.MPESA_MOCK_MODE,
            }), 503
        except Exception:
            return jsonify({
                "error": "PAYMENT_UNAVAILABLE",
                "message": "Payment service is currently unavailable",
                "mock_mode": Config.MPESA_MOCK_MODE,
            }), 503

        checkout_id = stk_resp.get("CheckoutRequestID", "")
        merchant_id = stk_resp.get("MerchantRequestID", "")
        is_mock = bool(stk_resp.get("_mock", False))
        purpose = f"premium_{feature}"

        db.execute(
            """
            INSERT INTO mpesa_payments
            (shop_id, user_id, phone, amount, purpose, checkout_request_id, merchant_request_id, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                shop_id,
                g.user_id,
                phone,
                amount,
                purpose,
                checkout_id,
                merchant_id,
                "success" if is_mock else "pending",
            ),
        )

        if is_mock:
            grant_premium_access(db, g.phone, feature, amount=amount)
            db.commit()
            return jsonify({
                "message": f"Payment simulated. {feature.title()} premium unlocked.",
                "feature": feature,
                "paid": True,
                "mock": True,
            }), 200

        create_pending_premium_access(db, g.phone, feature, amount=amount)
        db.commit()
        return jsonify({
            "message": "STK push sent. Complete payment on your phone.",
            "feature": feature,
            "paid": False,
            "checkout_request_id": checkout_id,
            "merchant_request_id": merchant_id,
            "mock": False,
        }), 202
    finally:
        db.close()


@payments_bp.route("/premium/callback", methods=["POST"])
def premium_callback():
    """
    M-Pesa STK push callback for premium feature unlock.

    Secured by signature-header validation in mpesa_security.validate_mpesa_callback().
    Requests without a valid signature are
    rejected with HTTP 403.
    """
    from mpesa_security import validate_mpesa_callback
    if not validate_mpesa_callback():
        return jsonify({"error": "Forbidden"}), 403

    payload = request.get_json(silent=True) or {}
    db = get_db()
    try:
        body = payload.get("Body", {}).get("stkCallback", {})
        checkout_id = body.get("CheckoutRequestID", "")
        result_code = body.get("ResultCode")

        row = db.execute(
            "SELECT * FROM mpesa_payments WHERE checkout_request_id = ? ORDER BY id DESC LIMIT 1",
            (checkout_id,),
        ).fetchone()

        if not row:
            logger.warning("Premium callback checkout id not found: %s", checkout_id)
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200

        if int(result_code or 1) == 0:
            db.execute(
                "UPDATE mpesa_payments SET status = 'success' WHERE id = ?",
                (row["id"],),
            )
            purpose = str(row["purpose"] or "")
            if purpose.startswith("premium_"):
                feature = purpose.replace("premium_", "", 1)
                if feature in PREMIUM_FEATURES:
                    grant_premium_access(db, row["phone"], feature, amount=float(row["amount"] or 20))
            elif purpose == "profit_unlock":
                grant_premium_access(db, row["phone"], "profit", amount=float(row["amount"] or 20))
        else:
            db.execute(
                "UPDATE mpesa_payments SET status = 'failed' WHERE id = ?",
                (row["id"],),
            )

        db.commit()
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    except Exception:
        logger.exception("Premium callback processing error")
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    finally:
        db.close()


@payments_bp.route("/premium/command", methods=["POST"])
@token_required
def premium_command():
    db = get_db()
    try:
        data = request.get_json(silent=True) or {}
        command = str(data.get("command", "")).strip()
        if not command:
            return jsonify({"error": "command is required"}), 400

        feature = _match_feature_from_command(command)
        if not feature:
            return jsonify({
                "error": "Unknown command",
                "supported": ["faida leo", "madeni", "restock"],
            }), 400

        if not has_premium_access(db, g.phone, feature):
            return jsonify(_payment_prompt(feature)), 402

        shop_id = _resolve_shop_id(db, data.get("shop_id"))
        if not shop_id:
            return jsonify({"error": "Active shop not found"}), 404

        response = _premium_command_response(db, shop_id, feature)
        response["command"] = command
        response["shop_id"] = shop_id
        return jsonify(response), 200
    finally:
        db.close()
