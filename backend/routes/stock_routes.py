from flask import Blueprint, request, jsonify, g
from database import get_db, has_premium_access, get_restock_suggestions
from auth import token_required
import logging

stock_bp = Blueprint("stock", __name__)
logger = logging.getLogger(__name__)


def _owned_shop_id(db, shop_id: int) -> bool:
    row = db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone()
    return row is not None


def _premium_locked_response(feature: str = "restock"):
    return jsonify({
        "error": f"{feature.title()} premium feature is locked",
        "feature": feature,
        "paid": False,
        "amount_required": 20,
        "message": "To access this feature, pay Ksh 20 via M-Pesa [Pay Now]",
        "pay_now_endpoint": "/api/premium/pay",
    }), 402


@stock_bp.route("/shops/<int:shop_id>/stock", methods=["GET"])
@token_required
def list_stock(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        category = request.args.get("category", "").strip()
        low_only = request.args.get("low_only", "").lower() == "true"
        search = request.args.get("search", "").strip()

        query = "SELECT * FROM products WHERE shop_id = ? AND is_active = 1"
        params = [shop_id]

        if category:
            query += " AND category = ?"
            params.append(category)
        if low_only:
            query += " AND stock_quantity <= low_stock_threshold"
        if search:
            query += " AND name LIKE ?"
            params.append(f"%{search}%")

        query += " ORDER BY name"
        rows = db.execute(query, params).fetchall()
        products = [dict(r) for r in rows]

        # Flag low-stock and expiry alerts
        from datetime import date, timedelta
        today = date.today().isoformat()
        warn_date = (date.today() + timedelta(days=30)).isoformat()
        for p in products:
            p["is_low_stock"] = p["stock_quantity"] <= p["low_stock_threshold"]
            p["is_out_of_stock"] = p["stock_quantity"] <= 0
            if p.get("expiry_date"):
                p["is_expired"] = p["expiry_date"] < today
                p["expiry_warning"] = today <= p["expiry_date"] <= warn_date
            else:
                p["is_expired"] = False
                p["expiry_warning"] = False

        alerts = {
            "low_stock": [p for p in products if p["is_low_stock"] and not p["is_out_of_stock"]],
            "out_of_stock": [p for p in products if p["is_out_of_stock"]],
            "expired": [p for p in products if p["is_expired"]],
            "expiry_warning": [p for p in products if p["expiry_warning"]],
        }

        return jsonify({"products": products, "alerts": alerts, "total": len(products)}), 200
    finally:
        db.close()


@stock_bp.route("/shops/<int:shop_id>/stock", methods=["POST"])
@token_required
def add_product(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        if not name:
            return jsonify({"error": "name is required"}), 400

        buying_price = float(data.get("buying_price", 0))
        selling_price = float(data.get("selling_price", 0))
        if selling_price < 0 or buying_price < 0:
            return jsonify({"error": "Prices cannot be negative"}), 400

        cursor = db.execute(
            """INSERT INTO products
               (shop_id, name, category, unit, size, buying_price, selling_price,
                stock_quantity, low_stock_threshold, expiry_date)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                shop_id,
                name,
                str(data.get("category", "")).strip() or None,
                str(data.get("unit", "piece")).strip(),
                str(data.get("size", "")).strip() or None,
                buying_price,
                selling_price,
                float(data.get("stock_quantity", 0)),
                float(data.get("low_stock_threshold", 5)),
                str(data.get("expiry_date", "")).strip() or None,
            ),
        )
        db.commit()
        product = db.execute("SELECT * FROM products WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return jsonify(dict(product)), 201
    finally:
        db.close()


@stock_bp.route("/shops/<int:shop_id>/stock/<int:product_id>", methods=["PUT"])
@token_required
def update_product(shop_id, product_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        product = db.execute(
            "SELECT * FROM products WHERE id = ? AND shop_id = ? AND is_active = 1",
            (product_id, shop_id),
        ).fetchone()
        if not product:
            return jsonify({"error": "Product not found"}), 404

        data = request.get_json(silent=True) or {}
        db.execute(
            """UPDATE products SET
               name=?, category=?, unit=?, size=?,
               buying_price=?, selling_price=?,
               stock_quantity=?, low_stock_threshold=?,
               expiry_date=?, updated_at=datetime('now')
               WHERE id=?""",
            (
                str(data.get("name", product["name"])).strip(),
                str(data.get("category", product["category"] or "")).strip() or None,
                str(data.get("unit", product["unit"])).strip(),
                str(data.get("size", product["size"] or "")).strip() or None,
                float(data.get("buying_price", product["buying_price"])),
                float(data.get("selling_price", product["selling_price"])),
                float(data.get("stock_quantity", product["stock_quantity"])),
                float(data.get("low_stock_threshold", product["low_stock_threshold"])),
                str(data.get("expiry_date", product["expiry_date"] or "")).strip() or None,
                product_id,
            ),
        )
        db.commit()
        updated = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return jsonify(dict(updated)), 200
    finally:
        db.close()


@stock_bp.route("/shops/<int:shop_id>/stock/<int:product_id>", methods=["DELETE"])
@token_required
def delete_product(shop_id, product_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404
        db.execute(
            "UPDATE products SET is_active = 0 WHERE id = ? AND shop_id = ?",
            (product_id, shop_id),
        )
        db.commit()
        return jsonify({"message": "Product removed"}), 200
    finally:
        db.close()


@stock_bp.route("/shops/<int:shop_id>/stock/<int:product_id>/restock", methods=["POST"])
@token_required
def restock(shop_id, product_id):
    """Add stock quantity to existing product."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404
        data = request.get_json(silent=True) or {}
        qty = float(data.get("quantity", 0))
        if qty <= 0:
            return jsonify({"error": "quantity must be positive"}), 400
        db.execute(
            "UPDATE products SET stock_quantity = stock_quantity + ?, updated_at=datetime('now') WHERE id = ? AND shop_id = ?",
            (qty, product_id, shop_id),
        )
        db.commit()
        product = db.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        return jsonify(dict(product)), 200
    finally:
        db.close()


@stock_bp.route("/shops/<int:shop_id>/stock/restock-suggestions", methods=["GET"])
@token_required
def restock_suggestions(shop_id):
    """Premium feature: suggest items to restock from stock levels and sales trends."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "restock"):
            return _premium_locked_response("restock")

        try:
            days = int(request.args.get("days", 30))
        except (TypeError, ValueError):
            return jsonify({"error": "days must be a valid integer"}), 400
        try:
            limit = int(request.args.get("limit", 20))
        except (TypeError, ValueError):
            return jsonify({"error": "limit must be a valid integer"}), 400

        days = 30 if days < 1 else min(days, 120)
        limit = 20 if limit < 1 else min(limit, 100)

        suggestions = get_restock_suggestions(db, shop_id=shop_id, days=days, limit=limit)
        return jsonify({
            "shop_id": shop_id,
            "period_days": days,
            "count": len(suggestions),
            "suggestions": suggestions,
        }), 200
    except Exception as e:
        logger.exception("Failed to build restock suggestions")
        return jsonify({
            "error": "Failed to generate restock suggestions",
            "details": str(e),
        }), 500
    finally:
        db.close()
