import re
from flask import Blueprint, request, jsonify
from database import get_db
from auth import hash_password, check_password, generate_token, token_required, hash_token
import logging

auth_bp = Blueprint("auth", __name__)
logger = logging.getLogger(__name__)

PHONE_RE = re.compile(r"^(07|01|2547|2541)\d{8}$")


def _normalize(phone: str) -> str:
    phone = phone.strip().replace(" ", "")
    if phone.startswith("+"):
        phone = phone[1:]
    if phone.startswith("07") or phone.startswith("01"):
        phone = "254" + phone[1:]
    return phone


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    password = str(data.get("password", ""))
    email = str(data.get("email", "")).strip() or None

    if not name or not phone or not password:
        return jsonify({"error": "name, phone and password are required"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    phone = _normalize(phone)

    db = get_db()
    try:
        existing = db.execute("SELECT id FROM users WHERE phone = ?", (phone,)).fetchone()
        if existing:
            return jsonify({"error": "Phone number already registered"}), 409

        pw_hash = hash_password(password)
        cursor = db.execute(
            "INSERT INTO users (name, phone, email, password_hash) VALUES (?,?,?,?)",
            (name, phone, email, pw_hash),
        )
        db.commit()
        user_id = cursor.lastrowid
        token = generate_token(user_id, phone, "owner")
        _record_session(db, user_id, token, data.get("device_name", ""))
        db.commit()
        return jsonify({"message": "Registered successfully", "token": token, "user_id": user_id, "name": name}), 201
    finally:
        db.close()


@auth_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    phone = str(data.get("phone", "")).strip()
    password = str(data.get("password", ""))

    if not phone or not password:
        return jsonify({"error": "phone and password are required"}), 400

    phone = _normalize(phone)
    db = get_db()
    try:
        user = db.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        if not user or not check_password(password, user["password_hash"]):
            return jsonify({"error": "Invalid credentials"}), 401

        token = generate_token(user["id"], phone, user["role"])
        _record_session(db, user["id"], token, data.get("device_name", ""))
        db.commit()
        return jsonify({
            "message": "Login successful",
            "token": token,
            "user_id": user["id"],
            "name": user["name"],
            "role": user["role"],
        }), 200
    finally:
        db.close()


@auth_bp.route("/logout", methods=["POST"])
@token_required
def logout():
    auth_header = request.headers.get("Authorization", "")
    token = auth_header.split(" ", 1)[1] if " " in auth_header else ""
    db = get_db()
    try:
        db.execute(
            "UPDATE device_sessions SET is_active = 0 WHERE user_id = ? AND token_hash = ?",
            (g_user_id(), hash_token(token)),
        )
        db.commit()
        return jsonify({"message": "Logged out"}), 200
    finally:
        db.close()


@auth_bp.route("/me", methods=["GET"])
@token_required
def me():
    from flask import g
    db = get_db()
    try:
        user = db.execute("SELECT id, name, phone, email, role, created_at FROM users WHERE id = ?", (g.user_id,)).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        return jsonify(dict(user)), 200
    finally:
        db.close()


def g_user_id():
    from flask import g
    return g.user_id


def _record_session(db, user_id: int, token: str, device_name: str):
    db.execute(
        "INSERT INTO device_sessions (user_id, device_name, token_hash) VALUES (?,?,?)",
        (user_id, device_name or "unknown", hash_token(token)),
    )
