from flask import Blueprint, request, jsonify, g
from database import get_db
from auth import token_required
import logging

shops_bp = Blueprint("shops", __name__)
logger = logging.getLogger(__name__)

VALID_TYPES = ("chemist", "hardware", "minimart", "wineandspirits")


@shops_bp.route("/shops", methods=["GET"])
@token_required
def list_shops():
    db = get_db()
    try:
        rows = db.execute(
            "SELECT * FROM shops WHERE owner_id = ? AND is_active = 1 ORDER BY name",
            (g.user_id,),
        ).fetchall()
        return jsonify({"shops": [dict(r) for r in rows]}), 200
    finally:
        db.close()


@shops_bp.route("/shops", methods=["POST"])
@token_required
def create_shop():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    business_type = str(data.get("business_type", "")).strip().lower()
    location = str(data.get("location", "")).strip() or None
    phone = str(data.get("phone", "")).strip() or None

    if not name:
        return jsonify({"error": "name is required"}), 400
    if business_type not in VALID_TYPES:
        return jsonify({"error": f"business_type must be one of {VALID_TYPES}"}), 400

    db = get_db()
    try:
        cursor = db.execute(
            "INSERT INTO shops (owner_id, name, business_type, location, phone) VALUES (?,?,?,?,?)",
            (g.user_id, name, business_type, location, phone),
        )
        db.commit()
        shop = db.execute("SELECT * FROM shops WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return jsonify(dict(shop)), 201
    finally:
        db.close()


@shops_bp.route("/shops/<int:shop_id>", methods=["GET"])
@token_required
def get_shop(shop_id):
    db = get_db()
    try:
        shop = _owned_shop(db, shop_id)
        if not shop:
            return jsonify({"error": "Shop not found"}), 404
        return jsonify(dict(shop)), 200
    finally:
        db.close()


@shops_bp.route("/shops/<int:shop_id>", methods=["PUT"])
@token_required
def update_shop(shop_id):
    db = get_db()
    try:
        shop = _owned_shop(db, shop_id)
        if not shop:
            return jsonify({"error": "Shop not found"}), 404

        data = request.get_json(silent=True) or {}
        name = str(data.get("name", shop["name"])).strip()
        location = str(data.get("location", shop["location"] or "")).strip() or None
        phone = str(data.get("phone", shop["phone"] or "")).strip() or None

        db.execute(
            "UPDATE shops SET name=?, location=?, phone=? WHERE id=?",
            (name, location, phone, shop_id),
        )
        db.commit()
        updated = db.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)).fetchone()
        return jsonify(dict(updated)), 200
    finally:
        db.close()


@shops_bp.route("/shops/<int:shop_id>", methods=["DELETE"])
@token_required
def delete_shop(shop_id):
    db = get_db()
    try:
        shop = _owned_shop(db, shop_id)
        if not shop:
            return jsonify({"error": "Shop not found"}), 404
        db.execute("UPDATE shops SET is_active = 0 WHERE id = ?", (shop_id,))
        db.commit()
        return jsonify({"message": "Shop deactivated"}), 200
    finally:
        db.close()


def _owned_shop(db, shop_id: int):
    return db.execute(
        "SELECT * FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone()
