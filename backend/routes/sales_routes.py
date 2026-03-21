from flask import Blueprint, request, jsonify, g
from database import get_db
from auth import token_required
import logging

sales_bp = Blueprint("sales", __name__)
logger = logging.getLogger(__name__)


def _owned_shop_id(db, shop_id: int) -> bool:
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


@sales_bp.route("/shops/<int:shop_id>/sales", methods=["POST"])
@token_required
def create_sale(shop_id):
    """
    Body:
    {
        "items": [
            {"product_id": 1, "quantity": 2},
            ...
        ],
        "payment_method": "cash",
        "notes": ""
    }
    """
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        data = request.get_json(silent=True) or {}
        items = data.get("items", [])
        if not items:
            return jsonify({"error": "items list is required"}), 400

        payment_method = str(data.get("payment_method", "cash"))
        notes = str(data.get("notes", "")).strip() or None

        total_amount = 0.0
        total_cost = 0.0
        line_items = []

        for item in items:
            product_id = int(item.get("product_id", 0))
            quantity = float(item.get("quantity", 1))
            if quantity <= 0:
                return jsonify({"error": f"quantity must be positive for product {product_id}"}), 400

            product = db.execute(
                "SELECT * FROM products WHERE id = ? AND shop_id = ? AND is_active = 1",
                (product_id, shop_id),
            ).fetchone()
            if not product:
                return jsonify({"error": f"Product {product_id} not found"}), 404
            if product["stock_quantity"] < quantity:
                return jsonify({
                    "error": f"Insufficient stock for '{product['name']}'. Available: {product['stock_quantity']}"
                }), 400

            subtotal = round(product["selling_price"] * quantity, 2)
            cost = round(product["buying_price"] * quantity, 2)
            profit = round(subtotal - cost, 2)

            total_amount += subtotal
            total_cost += cost

            line_items.append({
                "product_id": product_id,
                "quantity": quantity,
                "unit_price": product["selling_price"],
                "unit_cost": product["buying_price"],
                "subtotal": subtotal,
                "profit": profit,
                "product_name": product["name"],
            })

        total_profit = round(total_amount - total_cost, 2)

        sale_cursor = db.execute(
            """INSERT INTO sales (shop_id, user_id, total_amount, total_cost, total_profit, payment_method, notes)
               VALUES (?,?,?,?,?,?,?)""",
            (shop_id, g.user_id, total_amount, total_cost, total_profit, payment_method, notes),
        )
        sale_id = sale_cursor.lastrowid

        for li in line_items:
            db.execute(
                """INSERT INTO sale_items (sale_id, product_id, quantity, unit_price, unit_cost, subtotal, profit)
                   VALUES (?,?,?,?,?,?,?)""",
                (sale_id, li["product_id"], li["quantity"], li["unit_price"], li["unit_cost"], li["subtotal"], li["profit"]),
            )
            # Deduct stock
            db.execute(
                "UPDATE products SET stock_quantity = stock_quantity - ?, updated_at=datetime('now') WHERE id = ?",
                (li["quantity"], li["product_id"]),
            )

        db.commit()

        return jsonify({
            "sale_id": sale_id,
            "items": line_items,
            "total_amount": total_amount,
            "total_cost": total_cost,
            "total_profit": total_profit,
            "payment_method": payment_method,
        }), 201

    except Exception as e:
        db.rollback()
        logger.exception("Sale creation failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@sales_bp.route("/shops/<int:shop_id>/sales", methods=["GET"])
@token_required
def list_sales(shop_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        date_from = request.args.get("date_from", "")
        date_to = request.args.get("date_to", "")
        limit = min(int(request.args.get("limit", 50)), 200)

        query = "SELECT * FROM sales WHERE shop_id = ?"
        params = [shop_id]
        if date_from:
            query += " AND date(created_at) >= ?"
            params.append(date_from)
        if date_to:
            query += " AND date(created_at) <= ?"
            params.append(date_to)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        sales = [dict(r) for r in db.execute(query, params).fetchall()]
        for sale in sales:
            items = db.execute(
                """SELECT si.*, p.name AS product_name FROM sale_items si
                   JOIN products p ON si.product_id = p.id WHERE si.sale_id = ?""",
                (sale["id"],),
            ).fetchall()
            sale["items"] = [dict(i) for i in items]

        return jsonify({"sales": sales, "total": len(sales)}), 200
    finally:
        db.close()


@sales_bp.route("/shops/<int:shop_id>/sales/<int:sale_id>", methods=["GET"])
@token_required
def get_sale(shop_id, sale_id):
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404
        sale = db.execute(
            "SELECT * FROM sales WHERE id = ? AND shop_id = ?", (sale_id, shop_id)
        ).fetchone()
        if not sale:
            return jsonify({"error": "Sale not found"}), 404
        result = dict(sale)
        items = db.execute(
            """SELECT si.*, p.name AS product_name FROM sale_items si
               JOIN products p ON si.product_id = p.id WHERE si.sale_id = ?""",
            (sale_id,),
        ).fetchall()
        result["items"] = [dict(i) for i in items]
        return jsonify(result), 200
    finally:
        db.close()
