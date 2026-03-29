from datetime import datetime
import logging

from flask import Blueprint, g, jsonify, request

from auth import check_password, generate_token, hash_password, token_required
from config import Config
from database import get_db
from mpesa import PaymentUnavailableError, initiate_stk_push, normalize_phone
from services import admin_service
from services.referral_service import (
    process_due_commissions,
    process_successful_payment,
    retry_distributor_earning_payout,
)
from services.admin_service import fetch_failed_earnings_for_retry

admin_bp = Blueprint("admin", __name__)
logger = logging.getLogger(__name__)


def _admin_guard():
    role = (getattr(g, "role", "") or "").strip().lower()
    if role != "admin":
        return jsonify({"error": "Admin access required"}), 403

    # Block privileged actions until a generated bootstrap password is rotated.
    db = get_db()
    try:
        row = db.execute(
            "SELECT admin_password_reset_required FROM users WHERE id = ? LIMIT 1",
            (g.user_id,),
        ).fetchone()
    finally:
        db.close()

    if row and int(row["admin_password_reset_required"] or 0) == 1:
        return jsonify({
            "error": "PASSWORD_RESET_REQUIRED",
            "message": "Admin password reset is required before using admin endpoints.",
            "reset_endpoint": "/admin/reset-password",
        }), 403

    return None


def _extract_callback_value(items, key: str):
    for item in items:
        if item.get("Name") == key:
            return item.get("Value")
    return None


def _as_int(value, default: int | None = 1) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _extract_b2c_identifiers(payload: dict) -> tuple[str, str]:
    result = payload.get("Result", {}) if isinstance(payload, dict) else {}
    originator_id = str(
        result.get("OriginatorConversationID")
        or payload.get("OriginatorConversationID")
        or ""
    ).strip()
    conversation_id = str(
        result.get("ConversationID")
        or payload.get("ConversationID")
        or ""
    ).strip()
    return originator_id, conversation_id


def _find_earning_by_b2c_ids(db, originator_id: str, conversation_id: str):
    if originator_id:
        row = db.execute(
            """
            SELECT id, user_id, payout_originator_conversation_id, payout_conversation_id
            FROM earnings
            WHERE payout_originator_conversation_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (originator_id,),
        ).fetchone()
        if row:
            return row

    if conversation_id:
        return db.execute(
            """
            SELECT id, user_id, payout_originator_conversation_id, payout_conversation_id
            FROM earnings
            WHERE payout_conversation_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (conversation_id,),
        ).fetchone()

    return None


def _update_latest_pending_cash_referral(db, referrer_id: int, reward_status: str):
    db.execute(
        """
        UPDATE referrals
        SET reward_status = ?
        WHERE id = (
            SELECT id
            FROM referrals
            WHERE referrer_id = ?
              AND reward_type = 'cash'
              AND reward_status = 'pending'
            ORDER BY id ASC
            LIMIT 1
        )
        """,
        (reward_status, referrer_id),
    )


@admin_bp.route("/admin/login", methods=["POST"])
def admin_login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", "")).strip()

    if not email or not password:
        return jsonify({"error": "email and password are required"}), 400

    db = get_db()
    try:
        admin = db.execute(
            "SELECT id, phone, email, name, role, password_hash, admin_password_reset_required FROM users WHERE email = ? LIMIT 1",
            (email,),
        ).fetchone()
        if not admin or (admin["role"] or "").strip().lower() != "admin":
            return jsonify({"error": "Invalid credentials"}), 401
        if not check_password(password, admin["password_hash"]):
            return jsonify({"error": "Invalid credentials"}), 401

        token = generate_token(admin["id"], admin["phone"], "admin")
        reset_required = int(admin["admin_password_reset_required"] or 0) == 1

        return jsonify(
            {
                "message": "Login successful",
                "token": token,
                "password_reset_required": reset_required,
                "next_action": "/admin/reset-password" if reset_required else None,
                "admin": {
                    "id": admin["id"],
                    "name": admin["name"],
                    "email": admin["email"],
                    "role": "admin",
                },
            }
        ), 200
    finally:
        db.close()


@admin_bp.route("/admin/reset-password", methods=["POST"])
@token_required
def admin_reset_password():
    """Rotate admin password and clear the forced-reset flag."""
    denied = _admin_guard()
    # _admin_guard blocks only for non-admin users.  For pending reset, we
    # still allow this endpoint, so re-check role directly here.
    role = (getattr(g, "role", "") or "").strip().lower()
    if role != "admin":
        return denied

    data = request.get_json(silent=True) or {}
    old_password = str(data.get("old_password", "")).strip()
    new_password = str(data.get("new_password", "")).strip()

    if not old_password or not new_password:
        return jsonify({"error": "old_password and new_password are required"}), 400
    if len(new_password) < 10:
        return jsonify({"error": "new_password must be at least 10 characters"}), 400

    db = get_db()
    try:
        admin = db.execute(
            "SELECT id, password_hash FROM users WHERE id = ? AND role = 'admin' LIMIT 1",
            (g.user_id,),
        ).fetchone()
        if not admin:
            return jsonify({"error": "Admin account not found"}), 404

        if not check_password(old_password, admin["password_hash"]):
            return jsonify({"error": "Invalid old_password"}), 401

        db.execute(
            """
            UPDATE users
            SET password_hash = ?,
                admin_password_reset_required = 0,
                updated_at = datetime('now')
            WHERE id = ?
            """,
            (hash_password(new_password), g.user_id),
        )
        db.commit()
        return jsonify({"message": "Admin password updated"}), 200
    finally:
        db.close()


@admin_bp.route("/admin/dashboard", methods=["GET"])
@token_required
def admin_dashboard():
    denied = _admin_guard()
    if denied:
        return denied

    db = get_db()
    try:
        return jsonify(admin_service.dashboard_metrics(db)), 200
    finally:
        db.close()


@admin_bp.route("/admin/users", methods=["GET"])
@token_required
def admin_users():
    denied = _admin_guard()
    if denied:
        return denied

    page = request.args.get("page", 1)
    page_size = request.args.get("page_size", 50)
    search = request.args.get("search", "")
    role = request.args.get("role", "")

    db = get_db()
    try:
        return jsonify(admin_service.list_users(db, page=page, page_size=page_size, search=search, role=role)), 200
    finally:
        db.close()


@admin_bp.route("/admin/payments", methods=["GET"])
@token_required
def admin_payments():
    denied = _admin_guard()
    if denied:
        return denied

    page = request.args.get("page", 1)
    page_size = request.args.get("page_size", 50)
    search = request.args.get("search", "")
    payment_status = request.args.get("payment_status", "")

    db = get_db()
    try:
        return jsonify(
            admin_service.list_payments(
                db,
                page=page,
                page_size=page_size,
                search=search,
                payment_status=payment_status,
            )
        ), 200
    finally:
        db.close()


@admin_bp.route("/admin/referrals", methods=["GET"])
@token_required
def admin_referrals():
    denied = _admin_guard()
    if denied:
        return denied

    page = request.args.get("page", 1)
    page_size = request.args.get("page_size", 50)
    search = request.args.get("search", "")
    payment_status = request.args.get("payment_status", "")
    reward_status = request.args.get("reward_status", "")
    referrer_id = request.args.get("referrer_id", "")

    db = get_db()
    try:
        return jsonify(
            admin_service.list_referrals(
                db,
                page=page,
                page_size=page_size,
                search=search,
                payment_status=payment_status,
                reward_status=reward_status,
                referrer_id=referrer_id,
            )
        ), 200
    finally:
        db.close()


@admin_bp.route("/admin/referrals/chain", methods=["GET"])
@token_required
def admin_referral_chain():
    denied = _admin_guard()
    if denied:
        return denied

    root_user_id = request.args.get("root_user_id", "")
    depth_raw = request.args.get("depth", 5)
    if not str(root_user_id).strip().isdigit():
        return jsonify({"error": "root_user_id is required and must be numeric"}), 400
    try:
        depth = int(depth_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "depth must be numeric"}), 400

    db = get_db()
    try:
        data = admin_service.referral_chain(db, root_user_id=int(root_user_id), max_depth=depth)
        if not data.get("root"):
            return jsonify({"error": "Root user not found"}), 404
        return jsonify(data), 200
    finally:
        db.close()


@admin_bp.route("/admin/earnings", methods=["GET"])
@token_required
def admin_earnings():
    denied = _admin_guard()
    if denied:
        return denied

    page = request.args.get("page", 1)
    page_size = request.args.get("page_size", 50)
    search = request.args.get("search", "")
    reward_status = request.args.get("reward_status", "")

    db = get_db()
    try:
        return jsonify(
            admin_service.list_earnings(
                db,
                page=page,
                page_size=page_size,
                search=search,
                reward_status=reward_status,
            )
        ), 200
    finally:
        db.close()


@admin_bp.route("/admin/earnings/<int:earning_id>/retry", methods=["POST"])
@token_required
def admin_retry_earning_payout(earning_id: int):
    denied = _admin_guard()
    if denied:
        return denied

    db = get_db()
    try:
        result = retry_distributor_earning_payout(db, earning_id=earning_id)
        if not result.get("processed"):
            reason = str(result.get("reason") or "unknown")
            if reason == "earning_not_found":
                return jsonify({"error": reason}), 404
            if reason in {"already_paid", "not_retryable_status", "unsupported_source"}:
                return jsonify({"error": reason, **result}), 409
            return jsonify({"error": reason, **result}), 400

        db.commit()
        return jsonify(result), 200
    finally:
        db.close()


@admin_bp.route("/admin/earnings/retry-bulk", methods=["POST"])
@token_required
def admin_bulk_retry_earnings():
    """Retry all failed referral earnings matching optional filters.

    JSON body (all optional):
        user_id   – restrict to a single distributor
        date_from – ISO date/datetime lower bound (inclusive, e.g. "2026-01-01")
        date_to   – ISO date/datetime upper bound (inclusive, e.g. "2026-03-31")
        dry_run   – if true, list matching earnings without retrying (default: false)
        limit     – max earnings to process per call (default / max: 100)
    """
    denied = _admin_guard()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    raw_user_id = data.get("user_id")
    date_from = str(data.get("date_from") or "").strip() or None
    date_to = str(data.get("date_to") or "").strip() or None
    dry_run = bool(data.get("dry_run", False))
    limit = _as_int(data.get("limit"), default=100)

    user_id: int | None = None
    if raw_user_id is not None:
        user_id = _as_int(raw_user_id, default=None)  # type: ignore[arg-type]
        if user_id is None:
            return jsonify({"error": "user_id must be an integer"}), 400

    db = get_db()
    try:
        candidates = fetch_failed_earnings_for_retry(
            db,
            user_id=user_id,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
        )

        if dry_run:
            return jsonify({
                "dry_run": True,
                "total_found": len(candidates),
                "earnings": [{"earning_id": r["id"], "user_id": r["user_id"], "amount": r["amount"]} for r in candidates],
            }), 200

        results = []
        total_submitted = 0
        total_skipped = 0

        for row in candidates:
            outcome = retry_distributor_earning_payout(db, earning_id=int(row["id"]))
            if outcome.get("processed"):
                total_submitted += 1
            else:
                total_skipped += 1
            results.append({"earning_id": int(row["id"]), **outcome})

        db.commit()
        return jsonify({
            "dry_run": False,
            "total_found": len(candidates),
            "total_submitted": total_submitted,
            "total_skipped": total_skipped,
            "results": results,
        }), 200
    finally:
        db.close()


@admin_bp.route("/admin/commissions/process", methods=["POST"])
@token_required
def admin_process_due_commissions():
    """Run delayed commission processing (approve matured -> attempt payout)."""
    denied = _admin_guard()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    limit = _as_int(data.get("limit"), default=100)
    dry_run = bool(data.get("dry_run", False))

    db = get_db()
    try:
        if dry_run:
            pending = db.execute(
                """
                SELECT COUNT(*) AS count
                FROM earnings
                WHERE source = 'referral'
                  AND commission_status = 'pending'
                  AND payable_at IS NOT NULL
                  AND datetime(payable_at) <= datetime('now')
                """
            ).fetchone()["count"]
            approved = db.execute(
                """
                SELECT COUNT(*) AS count
                FROM earnings
                WHERE source = 'referral'
                  AND commission_status = 'approved'
                  AND status IN ('pending', 'failed')
                """
            ).fetchone()["count"]
            return jsonify({
                "dry_run": True,
                "ready_for_approval": int(pending or 0),
                "ready_for_payout": int(approved or 0),
            }), 200

        summary = process_due_commissions(db, limit=int(limit or 100))
        db.commit()
        return jsonify(summary), 200
    finally:
        db.close()


@admin_bp.route("/payments/initiate", methods=["POST"])
@token_required
def initiate_referral_payment():
    role = (g.role or "").strip().lower()
    if role not in {"shopkeeper", "owner", "distributor"}:
        return jsonify({"error": "Only distributor/shopkeeper users can initiate this payment"}), 403

    data = request.get_json(silent=True) or {}
    raw_phone = str(data.get("phone", "")).strip() or str(g.phone)

    try:
        phone = normalize_phone(raw_phone)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    amount = Config.REFERRAL_SUBSCRIPTION_AMOUNT
    account_ref = f"SHOP-{g.user_id}"
    description = "Shopkeeper Access"

    try:
        stk_resp = initiate_stk_push(
            phone,
            amount,
            account_ref,
            description,
            callback_url_override=Config.MPESA_REFERRAL_CALLBACK_URL or Config.MPESA_CALLBACK_URL,
        )
    except PaymentUnavailableError:
        return jsonify({"error": "PAYMENT_UNAVAILABLE", "message": "Payment service unavailable"}), 503
    except Exception:
        logger.exception("Referral payment STK push failed")
        return jsonify({"error": "PAYMENT_UNAVAILABLE", "message": "Payment service unavailable"}), 503

    is_mock = bool(stk_resp.get("_mock", False))
    status = "success" if is_mock else "pending"

    db = get_db()
    try:
        cur = db.execute(
            """
            INSERT INTO referral_payments
            (user_id, amount, status, transaction_id, checkout_request_id, merchant_request_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                g.user_id,
                amount,
                status,
                stk_resp.get("MpesaReceiptNumber") if is_mock else None,
                stk_resp.get("CheckoutRequestID", ""),
                stk_resp.get("MerchantRequestID", ""),
            ),
        )

        reward = None
        if is_mock:
            reward = process_successful_payment(db, cur.lastrowid)

        db.commit()
        return jsonify(
            {
                "message": "Payment simulated successfully" if is_mock else "STK push sent",
                "amount": amount,
                "checkout_request_id": stk_resp.get("CheckoutRequestID", ""),
                "merchant_request_id": stk_resp.get("MerchantRequestID", ""),
                "status": status,
                "mock": is_mock,
                "reward": reward,
            }
        ), 200 if is_mock else 202
    finally:
        db.close()


@admin_bp.route("/payments/callback", methods=["POST"])
def referral_payment_callback():
    """
    M-Pesa STK push callback for referral subscription payments.

    Secured by signature-header validation in mpesa_security.validate_mpesa_callback().
    Requests without a valid signature are
    rejected with HTTP 403.
    """
    from mpesa_security import validate_mpesa_callback
    if not validate_mpesa_callback():
        return jsonify({"error": "Forbidden"}), 403

    payload = request.get_json(silent=True) or {}
    callback = payload.get("Body", {}).get("stkCallback", {})
    checkout_id = callback.get("CheckoutRequestID", "")
    result_code = int(callback.get("ResultCode", 1) or 1)

    metadata = callback.get("CallbackMetadata", {}).get("Item", []) or []
    receipt_number = _extract_callback_value(metadata, "MpesaReceiptNumber")

    db = get_db()
    try:
        payment = db.execute(
            "SELECT id, status, transaction_id FROM referral_payments WHERE checkout_request_id = ? ORDER BY id DESC LIMIT 1",
            (checkout_id,),
        ).fetchone()

        if not payment:
            logger.warning("Referral callback with unknown checkout id: %s", checkout_id)
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200

        if result_code == 0:
            tx_id = payment["transaction_id"] or receipt_number or f"TX-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"
            if (payment["status"] or "").lower() != "success":
                db.execute(
                    """
                    UPDATE referral_payments
                    SET status = 'success', transaction_id = ?
                    WHERE id = ?
                    """,
                    (tx_id, payment["id"]),
                )
            process_successful_payment(db, payment["id"])
        else:
            if (payment["status"] or "").lower() != "success":
                db.execute(
                    "UPDATE referral_payments SET status = 'failed' WHERE id = ?",
                    (payment["id"],),
                )

        db.commit()
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    except Exception:
        logger.exception("Referral payment callback processing failed")
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    finally:
        db.close()


@admin_bp.route("/payments/distributor-payout/result", methods=["POST"])
def distributor_payout_result_callback():
    """B2C result callback for distributor commission payouts."""
    from mpesa_security import validate_mpesa_callback
    if not validate_mpesa_callback():
        return jsonify({"error": "Forbidden"}), 403

    payload = request.get_json(silent=True) or {}
    result = payload.get("Result", {}) if isinstance(payload, dict) else {}
    originator_id, conversation_id = _extract_b2c_identifiers(payload)
    result_code = _as_int(result.get("ResultCode", 1), 1)
    result_desc = str(result.get("ResultDesc") or "b2c_result_unavailable").strip()

    db = get_db()
    try:
        earning = _find_earning_by_b2c_ids(db, originator_id, conversation_id)
        if not earning:
            logger.warning(
                "Distributor payout result callback not matched: originator=%s conversation=%s",
                originator_id,
                conversation_id,
            )
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200

        if result_code == 0:
            db.execute(
                """
                UPDATE earnings
                SET status = 'paid',
                    commission_status = 'paid',
                    paid_at = datetime('now'),
                    failure_reason = NULL,
                    payout_originator_conversation_id = COALESCE(NULLIF(?, ''), payout_originator_conversation_id),
                    payout_conversation_id = COALESCE(NULLIF(?, ''), payout_conversation_id)
                WHERE id = ?
                """,
                (originator_id, conversation_id, earning["id"]),
            )
            _update_latest_pending_cash_referral(db, int(earning["user_id"]), "paid")
        else:
            db.execute(
                """
                UPDATE earnings
                SET status = 'failed',
                    commission_status = 'failed',
                    paid_at = NULL,
                    failure_reason = ?,
                    payout_originator_conversation_id = COALESCE(NULLIF(?, ''), payout_originator_conversation_id),
                    payout_conversation_id = COALESCE(NULLIF(?, ''), payout_conversation_id)
                WHERE id = ?
                """,
                (result_desc[:255], originator_id, conversation_id, earning["id"]),
            )
            _update_latest_pending_cash_referral(db, int(earning["user_id"]), "failed")

        db.commit()
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    except Exception:
        logger.exception("Distributor payout result callback processing failed")
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    finally:
        db.close()


@admin_bp.route("/payments/distributor-payout/timeout", methods=["POST"])
def distributor_payout_timeout_callback():
    """B2C timeout callback for distributor commission payouts."""
    from mpesa_security import validate_mpesa_callback
    if not validate_mpesa_callback():
        return jsonify({"error": "Forbidden"}), 403

    payload = request.get_json(silent=True) or {}
    originator_id, conversation_id = _extract_b2c_identifiers(payload)

    db = get_db()
    try:
        earning = _find_earning_by_b2c_ids(db, originator_id, conversation_id)
        if not earning:
            logger.warning(
                "Distributor payout timeout callback not matched: originator=%s conversation=%s",
                originator_id,
                conversation_id,
            )
            return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200

        db.execute(
            """
            UPDATE earnings
            SET status = 'failed',
                commission_status = 'failed',
                paid_at = NULL,
                failure_reason = ?,
                payout_originator_conversation_id = COALESCE(NULLIF(?, ''), payout_originator_conversation_id),
                payout_conversation_id = COALESCE(NULLIF(?, ''), payout_conversation_id)
            WHERE id = ?
            """,
            ("b2c_timeout", originator_id, conversation_id, earning["id"]),
        )
        _update_latest_pending_cash_referral(db, int(earning["user_id"]), "failed")
        db.commit()
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    except Exception:
        logger.exception("Distributor payout timeout callback processing failed")
        return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200
    finally:
        db.close()
