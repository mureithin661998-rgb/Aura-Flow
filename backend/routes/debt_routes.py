from flask import Blueprint, request, jsonify, g
from database import get_db
from auth import token_required
import logging

debts_bp = Blueprint("debts", __name__)
logger = logging.getLogger(__name__)


def _owned_shop_id(db, shop_id):
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


@debts_bp.route("/shops/<int:shop_id>/debts", methods=["GET"])
@token_required
def list_debts(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        paid = request.args.get("paid", "").lower()
        query = "SELECT * FROM debts WHERE shop_id = ?"
        params = [shop_id]
        if paid == "true":
            query += " AND is_paid = 1"
        elif paid == "false":
            query += " AND is_paid = 0"
        query += " ORDER BY created_at DESC"

        debts = [dict(r) for r in db.execute(query, params).fetchall()]
        total_outstanding = sum(d["amount"] - d["amount_paid"] for d in debts if not d["is_paid"])
        return jsonify({
            "debts": debts,
            "total_outstanding": round(total_outstanding, 2),
            "count": len(debts),
        }), 200
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts", methods=["POST"])
@token_required
def create_debt(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        data = request.get_json(silent=True) or {}
        customer_name = str(data.get("customer_name", "")).strip()
        amount = float(data.get("amount", 0))

        if not customer_name:
            return jsonify({"error": "customer_name is required"}), 400
        if amount <= 0:
            return jsonify({"error": "amount must be positive"}), 400

        cursor = db.execute(
            """INSERT INTO debts (shop_id, customer_name, customer_phone, amount, description, due_date)
               VALUES (?,?,?,?,?,?)""",
            (
                shop_id,
                customer_name,
                str(data.get("customer_phone", "")).strip() or None,
                amount,
                str(data.get("description", "")).strip() or None,
                str(data.get("due_date", "")).strip() or None,
            ),
        )
        db.commit()
        debt = db.execute("SELECT * FROM debts WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return jsonify(dict(debt)), 201
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts/<int:debt_id>/pay", methods=["POST"])
@token_required
def record_payment(shop_id, debt_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        debt = db.execute(
            "SELECT * FROM debts WHERE id = ? AND shop_id = ?", (debt_id, shop_id)
        ).fetchone()
        if not debt:
            return jsonify({"error": "Debt not found"}), 404

        data = request.get_json(silent=True) or {}
        payment = float(data.get("amount", debt["amount"] - debt["amount_paid"]))

        new_paid = debt["amount_paid"] + payment
        is_paid = 1 if new_paid >= debt["amount"] else 0

        db.execute(
            """UPDATE debts SET amount_paid=?, is_paid=?, updated_at=datetime('now')
               WHERE id=?""",
            (min(new_paid, debt["amount"]), is_paid, debt_id),
        )
        db.commit()
        updated = db.execute("SELECT * FROM debts WHERE id = ?", (debt_id,)).fetchone()
        return jsonify(dict(updated)), 200
    finally:
        db.close()


@debts_bp.route("/shops/<int:shop_id>/debts/<int:debt_id>", methods=["DELETE"])
@token_required
def delete_debt(shop_id, debt_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404
        db.execute("DELETE FROM debts WHERE id = ? AND shop_id = ?", (debt_id, shop_id))
        db.commit()
        return jsonify({"message": "Debt record deleted"}), 200
    finally:
        db.close()
