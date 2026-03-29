import re
import hashlib
from datetime import datetime, timedelta
from urllib.parse import unquote_plus

from flask import Blueprint, request, jsonify
from database import get_db
from auth import hash_password, check_password, generate_token, token_required, hash_token
from config import Config
from services.referral_service import (
    build_referral_links,
    extract_referrer_from_whatsapp_message,
    issue_referral_code,
    resolve_referrer_id,
)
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


def _signup_ip() -> str:
    forwarded = str(request.headers.get("X-Forwarded-For", "")).strip()
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return str(request.remote_addr or "").strip()


def _device_fingerprint(data: dict) -> str:
    seed = "|".join(
        [
            str(data.get("device_id", "")).strip(),
            str(data.get("device_name", "")).strip(),
            str(request.headers.get("User-Agent", "")).strip(),
        ]
    )
    return hashlib.sha256(seed.encode("utf-8")).hexdigest() if seed else ""


def _refresh_trial_status(db, user_id: int):
    db.execute(
        """
        UPDATE users
        SET trial_status = 'expired',
            updated_at = datetime('now')
        WHERE id = ?
          AND trial_end_date IS NOT NULL
          AND datetime(trial_end_date) < datetime('now')
          AND LOWER(COALESCE(trial_status, 'active')) = 'active'
        """,
        (user_id,),
    )


def _referral_context_from_request(data: dict) -> tuple[str, str, str]:
    explicit = str(data.get("referred_by_code", "")).strip()
    if explicit:
        return explicit, "direct", explicit

    web_ref = str(request.args.get("ref", data.get("ref", ""))).strip()
    if web_ref:
        decoded = unquote_plus(web_ref)
        return decoded, "web", decoded

    tg_start = str(request.args.get("start", data.get("start", ""))).strip()
    if tg_start:
        decoded = unquote_plus(tg_start)
        return decoded, "telegram", decoded

    wa_message = str(
        data.get("whatsapp_first_message")
        or data.get("first_message")
        or data.get("message")
        or ""
    )
    wa_ref = extract_referrer_from_whatsapp_message(wa_message)
    if wa_ref:
        return wa_ref, "whatsapp", wa_ref

    return "", "direct", ""


@auth_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    phone = str(data.get("phone", "")).strip()
    password = str(data.get("password", ""))
    email = str(data.get("email", "")).strip() or None
    requested_role = str(data.get("role", "shopkeeper")).strip().lower() or "shopkeeper"
    if requested_role not in {"shopkeeper", "distributor", "owner"}:
        return jsonify({"error": "role must be shopkeeper or distributor"}), 400

    referred_by_code, referred_via, referral_context = _referral_context_from_request(data)

    if not name or not phone or not password:
        return jsonify({"error": "name, phone and password are required"}), 400
    if len(password) < 6:
        return jsonify({"error": "Password must be at least 6 characters"}), 400

    phone = _normalize(phone)
    trial_start = datetime.utcnow()
    trial_end = trial_start + timedelta(days=max(1, int(Config.TRIAL_DAYS or 7)))
    signup_ip = _signup_ip()
    signup_device_hash = _device_fingerprint(data)

    db = get_db()
    try:
        existing = db.execute("SELECT id FROM users WHERE phone = ?", (phone,)).fetchone()
        if existing:
            return jsonify({"error": "Phone number already registered"}), 409

        suspicious_reasons = []
        if signup_ip:
            ip_count = db.execute(
                """
                SELECT COUNT(*) AS count
                FROM users
                WHERE signup_ip = ?
                  AND datetime(created_at) >= datetime('now', '-24 hours')
                """,
                (signup_ip,),
            ).fetchone()["count"]
            if int(ip_count or 0) >= max(1, int(Config.SUSPICIOUS_SIGNUP_THRESHOLD or 3)):
                suspicious_reasons.append("high_ip_signup_volume")

        if signup_device_hash:
            fp_count = db.execute(
                """
                SELECT COUNT(*) AS count
                FROM users
                WHERE signup_device_hash = ?
                  AND datetime(created_at) >= datetime('now', '-24 hours')
                """,
                (signup_device_hash,),
            ).fetchone()["count"]
            if int(fp_count or 0) >= max(1, int(Config.SUSPICIOUS_SIGNUP_THRESHOLD or 3)):
                suspicious_reasons.append("high_device_signup_volume")

        suspicious_flag = 1 if suspicious_reasons else 0
        suspicious_reason = ",".join(suspicious_reasons) if suspicious_reasons else None

        referrer_id = resolve_referrer_id(db, referred_by_code) if referred_by_code else None
        if referred_by_code and not referrer_id:
            return jsonify({"error": "Invalid referral code"}), 400

        pw_hash = hash_password(password)
        cursor = db.execute(
            """
            INSERT INTO users (
                name,
                phone,
                email,
                password_hash,
                role,
                referred_by,
                referred_via,
                referral_context,
                trial_start_date,
                trial_end_date,
                trial_status,
                signup_ip,
                signup_device_hash,
                suspicious_flag,
                suspicious_reason
            )
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                name,
                phone,
                email,
                pw_hash,
                requested_role,
                referrer_id,
                referred_via,
                referral_context or None,
                trial_start.isoformat(timespec="seconds"),
                trial_end.isoformat(timespec="seconds"),
                "active",
                signup_ip or None,
                signup_device_hash or None,
                suspicious_flag,
                suspicious_reason,
            ),
        )
        user_id = cursor.lastrowid

        if referrer_id and int(referrer_id) == int(user_id):
            db.rollback()
            return jsonify({"error": "Self-referral is not allowed"}), 400

        db.execute(
            "UPDATE users SET referral_code = ? WHERE id = ?",
            (issue_referral_code(user_id), user_id),
        )

        if referrer_id:
            db.execute(
                """
                INSERT OR IGNORE INTO referral_signups
                (user_id, referrer_id, referral_code, signup_date, signup_ip, signup_device_hash, suspicious_flag, suspicious_reason)
                VALUES (?, ?, ?, datetime('now'), ?, ?, ?, ?)
                """,
                (
                    user_id,
                    referrer_id,
                    referred_by_code or None,
                    signup_ip or None,
                    signup_device_hash or None,
                    suspicious_flag,
                    suspicious_reason,
                ),
            )

        effective_role = "shopkeeper" if requested_role == "owner" else requested_role
        token = generate_token(user_id, phone, effective_role)
        _record_session(db, user_id, token, data.get("device_name", ""))
        db.commit()
        referral_code = db.execute(
            "SELECT referral_code FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()["referral_code"]
        links = build_referral_links(
            user_id=user_id,
            referral_code=referral_code,
            web_base_url=Config.WEB_REFERRAL_BASE_URL,
            telegram_bot_username=Config.TELEGRAM_BOT_USERNAME,
        )
        return jsonify({
            "message": "Registered successfully",
            "token": token,
            "user_id": user_id,
            "name": name,
            "role": effective_role,
            "referral_code": referral_code,
            "referred_by": referrer_id,
            "referred_via": referred_via,
            "trial": {
                "start_date": trial_start.isoformat(timespec="seconds"),
                "end_date": trial_end.isoformat(timespec="seconds"),
                "status": "active",
            },
            "referral_links": links,
        }), 201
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

        _refresh_trial_status(db, int(user["id"]))
        user = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()

        token = generate_token(user["id"], phone, user["role"])
        _record_session(db, user["id"], token, data.get("device_name", ""))
        db.commit()
        return jsonify({
            "message": "Login successful",
            "token": token,
            "user_id": user["id"],
            "name": user["name"],
            "role": user["role"],
            "trial": {
                "start_date": user["trial_start_date"],
                "end_date": user["trial_end_date"],
                "status": user["trial_status"] or "active",
            },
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
        _refresh_trial_status(db, g.user_id)
        user = db.execute(
            """
            SELECT
                id,
                name,
                phone,
                email,
                role,
                referral_code,
                trial_start_date,
                trial_end_date,
                trial_status,
                created_at
            FROM users
            WHERE id = ?
            """,
            (g.user_id,),
        ).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404
        user_data = dict(user)
        user_data["referral_links"] = build_referral_links(
            user_id=user_data["id"],
            referral_code=user_data.get("referral_code") or issue_referral_code(user_data["id"]),
            web_base_url=Config.WEB_REFERRAL_BASE_URL,
            telegram_bot_username=Config.TELEGRAM_BOT_USERNAME,
        )
        return jsonify(user_data), 200
    finally:
        db.close()


@auth_bp.route("/referral/links", methods=["GET"])
@token_required
def referral_links():
    db = get_db()
    try:
        user = db.execute(
            "SELECT id, referral_code FROM users WHERE id = ?",
            (g_user_id(),),
        ).fetchone()
        if not user:
            return jsonify({"error": "User not found"}), 404

        code = user["referral_code"] or issue_referral_code(user["id"])
        if not user["referral_code"]:
            db.execute("UPDATE users SET referral_code = ? WHERE id = ?", (code, user["id"]))
            db.commit()

        return jsonify(
            build_referral_links(
                user_id=user["id"],
                referral_code=code,
                web_base_url=Config.WEB_REFERRAL_BASE_URL,
                telegram_bot_username=Config.TELEGRAM_BOT_USERNAME,
            )
        ), 200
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
