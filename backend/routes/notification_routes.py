from flask import Blueprint, request, jsonify, g
from database import get_db
from auth import token_required
import logging

notifications_bp = Blueprint("notifications", __name__)
logger = logging.getLogger(__name__)


def _owned_shop_id(db, shop_id):
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


@notifications_bp.route("/shops/<int:shop_id>/notifications", methods=["GET"])
@token_required
def get_notifications(shop_id):
    """Returns all active alerts: low stock, out-of-stock, expiry, debts."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        from datetime import date, timedelta
        today = date.today().isoformat()
        warn_date = (date.today() + timedelta(days=30)).isoformat()

        low_stock = db.execute(
            """SELECT id, name, stock_quantity, low_stock_threshold
               FROM products WHERE shop_id=? AND is_active=1
               AND stock_quantity > 0 AND stock_quantity <= low_stock_threshold""",
            (shop_id,),
        ).fetchall()

        out_of_stock = db.execute(
            "SELECT id, name FROM products WHERE shop_id=? AND is_active=1 AND stock_quantity <= 0",
            (shop_id,),
        ).fetchall()

        expired = db.execute(
            "SELECT id, name, expiry_date FROM products WHERE shop_id=? AND is_active=1 AND expiry_date < ?",
            (shop_id, today),
        ).fetchall()

        expiry_soon = db.execute(
            "SELECT id, name, expiry_date FROM products WHERE shop_id=? AND is_active=1 AND expiry_date BETWEEN ? AND ?",
            (shop_id, today, warn_date),
        ).fetchall()

        unpaid_debts = db.execute(
            """SELECT customer_name, amount - amount_paid AS balance
               FROM debts WHERE shop_id=? AND is_paid=0 ORDER BY created_at""",
            (shop_id,),
        ).fetchall()

        total_debt = db.execute(
            "SELECT COALESCE(SUM(amount - amount_paid),0) AS t FROM debts WHERE shop_id=? AND is_paid=0",
            (shop_id,),
        ).fetchone()["t"]

        return jsonify({
            "low_stock": [dict(r) for r in low_stock],
            "out_of_stock": [dict(r) for r in out_of_stock],
            "expired": [dict(r) for r in expired],
            "expiry_soon": [dict(r) for r in expiry_soon],
            "unpaid_debts": [dict(r) for r in unpaid_debts],
            "total_outstanding_debt": round(total_debt, 2),
            "summary": {
                "low_stock_count": len(low_stock),
                "out_of_stock_count": len(out_of_stock),
                "expired_count": len(expired),
                "expiry_soon_count": len(expiry_soon),
                "unpaid_debts_count": len(unpaid_debts),
            },
        }), 200
    finally:
        db.close()


@notifications_bp.route("/shops/<int:shop_id>/summary", methods=["GET"])
@token_required
def daily_summary(shop_id):
    """Quick daily summary: sales count, revenue, top product."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        from datetime import date
        today = date.today().isoformat()

        row = db.execute(
            """SELECT COUNT(*) AS count,
                      COALESCE(SUM(total_amount),0) AS revenue,
                      COALESCE(SUM(total_profit),0) AS profit
               FROM sales WHERE shop_id=? AND date(created_at)=?""",
            (shop_id, today),
        ).fetchone()

        top = db.execute(
            """SELECT p.name, SUM(si.quantity) AS qty
               FROM sale_items si
               JOIN sales s ON si.sale_id=s.id
               JOIN products p ON si.product_id=p.id
               WHERE s.shop_id=? AND date(s.created_at)=?
               GROUP BY p.id ORDER BY qty DESC LIMIT 1""",
            (shop_id, today),
        ).fetchone()

        return jsonify({
            "date": today,
            "sales_count": row["count"],
            "total_revenue": round(row["revenue"], 2),
            "estimated_profit": round(row["profit"], 2),
            "top_product": dict(top) if top else None,
        }), 200
    finally:
        db.close()
