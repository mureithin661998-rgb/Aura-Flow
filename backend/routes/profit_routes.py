from flask import Blueprint, request, jsonify, g
from database import get_db
from auth import token_required
from mpesa import initiate_stk_push, normalize_phone
from config import Config
import logging

profit_bp = Blueprint("profit", __name__)
logger = logging.getLogger(__name__)


def _owned_shop_id(db, shop_id):
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


@profit_bp.route("/shops/<int:shop_id>/profit/unlock", methods=["POST"])
@token_required
def unlock_profit(shop_id):
    """
    Trigger STK push for KES 20 to unlock today's profit report.
    Body: {"phone": "0712345678"}
    """
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        data = request.get_json(silent=True) or {}
        raw_phone = str(data.get("phone", "")).strip()
        if not raw_phone:
            return jsonify({"error": "phone is required"}), 400

        try:
            phone = normalize_phone(raw_phone)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

        today = _today()

        # Check if already paid today
        existing = db.execute(
            """SELECT * FROM mpesa_payments
               WHERE shop_id=? AND user_id=? AND date=? AND status='success' AND purpose='profit_unlock'""",
            (shop_id, g.user_id, today),
        ).fetchone()
        if existing:
            return jsonify({
                "message": "Profit already unlocked for today",
                "already_paid": True,
                "date": today,
            }), 200

        amount = Config.PROFIT_UNLOCK_AMOUNT
        account_ref = f"SHOP{shop_id}P{today.replace('-', '')}"

        try:
            stk_resp = initiate_stk_push(phone, amount, account_ref, "Profit report")
        except Exception as e:
            logger.error("STK push failed: %s", e)
            return jsonify({"error": f"Payment initiation failed: {str(e)}"}), 502

        checkout_id = stk_resp.get("CheckoutRequestID", "")
        merchant_id = stk_resp.get("MerchantRequestID", "")
        is_mock = stk_resp.get("_mock", False)

        cursor = db.execute(
            """INSERT INTO mpesa_payments
               (shop_id, user_id, phone, amount, purpose, checkout_request_id, merchant_request_id, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (shop_id, g.user_id, phone, amount, "profit_unlock",
             checkout_id, merchant_id, "success" if is_mock else "pending"),
        )
        db.commit()

        if is_mock:
            # Dev environment: auto-approve
            return jsonify({
                "message": "Payment simulated (dev mode). Profit unlocked.",
                "unlocked": True,
                "payment_id": cursor.lastrowid,
            }), 200

        return jsonify({
            "message": "STK push sent. Check your phone for a payment prompt.",
            "checkout_request_id": checkout_id,
            "payment_id": cursor.lastrowid,
            "unlocked": False,
        }), 202

    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/callback", methods=["POST"])
def mpesa_callback(shop_id):
    """Safaricom STK push callback endpoint."""
    payload = request.get_json(silent=True) or {}
    try:
        body = payload.get("Body", {}).get("stkCallback", {})
        checkout_id = body.get("CheckoutRequestID", "")
        result_code = body.get("ResultCode")

        db = get_db()
        try:
            if result_code == 0:
                metadata = body.get("CallbackMetadata", {}).get("Item", [])
                receipt = next((i["Value"] for i in metadata if i.get("Name") == "MpesaReceiptNumber"), None)
                db.execute(
                    """UPDATE mpesa_payments
                       SET status='success', mpesa_receipt=?
                       WHERE checkout_request_id=?""",
                    (receipt, checkout_id),
                )
            else:
                db.execute(
                    "UPDATE mpesa_payments SET status='failed' WHERE checkout_request_id=?",
                    (checkout_id,),
                )
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.exception("Callback processing error")
    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200


@profit_bp.route("/shops/<int:shop_id>/profit", methods=["GET"])
@token_required
def get_profit(shop_id):
    """Returns today's profit if payment unlocked, else error."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        today = _today()
        date_from = request.args.get("date_from", today)
        date_to = request.args.get("date_to", today)

        paid = db.execute(
            """SELECT * FROM mpesa_payments
               WHERE shop_id=? AND user_id=? AND date=? AND status='success' AND purpose='profit_unlock'""",
            (shop_id, g.user_id, today),
        ).fetchone()

        if not paid:
            return jsonify({
                "error": "Profit report locked. Pay KES 20 via STK push to unlock.",
                "locked": True,
                "amount_required": Config.PROFIT_UNLOCK_AMOUNT,
            }), 402

        row = db.execute(
            """SELECT
                 COUNT(*) AS transaction_count,
                 COALESCE(SUM(total_amount), 0) AS total_sales,
                 COALESCE(SUM(total_cost), 0) AS total_cost,
                 COALESCE(SUM(total_profit), 0) AS net_profit
               FROM sales
               WHERE shop_id=? AND date(created_at) BETWEEN ? AND ?""",
            (shop_id, date_from, date_to),
        ).fetchone()

        top_products = db.execute(
            """SELECT p.name, SUM(si.quantity) AS qty_sold, SUM(si.subtotal) AS revenue
               FROM sale_items si
               JOIN sales s ON si.sale_id = s.id
               JOIN products p ON si.product_id = p.id
               WHERE s.shop_id=? AND date(s.created_at) BETWEEN ? AND ?
               GROUP BY p.id ORDER BY revenue DESC LIMIT 5""",
            (shop_id, date_from, date_to),
        ).fetchall()

        return jsonify({
            "date_from": date_from,
            "date_to": date_to,
            "transaction_count": row["transaction_count"],
            "total_sales": round(row["total_sales"], 2),
            "total_cost": round(row["total_cost"], 2),
            "net_profit": round(row["net_profit"], 2),
            "top_products": [dict(p) for p in top_products],
            "locked": False,
        }), 200
    finally:
        db.close()


def _today():
    from datetime import date
    return date.today().isoformat()
