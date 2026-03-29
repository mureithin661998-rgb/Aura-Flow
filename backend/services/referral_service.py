from datetime import datetime, timedelta
import logging
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse

from models.admin_models import REWARD_CASH, REWARD_FREE_DAY, REWARD_NONE, ROLE_ALIAS
from config import Config


logger = logging.getLogger(__name__)


REFERRAL_PAYMENT_REQUIRED_AMOUNT = 20.0


def normalize_role(role: str | None) -> str:
    role_value = (role or "").strip().lower()
    return ROLE_ALIAS.get(role_value, role_value)


def issue_referral_code(user_id: int) -> str:
    return f"REF{int(user_id):06d}"


def _as_user_id(candidate: str | int | None) -> int | None:
    if candidate is None:
        return None
    text = str(candidate).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    return None


def _as_referral_code(candidate: str | int | None) -> str:
    text = str(candidate or "").strip().upper()
    return text


def _normalize_ref_candidate(candidate: str | int | None) -> str | None:
    if candidate is None:
        return None
    text = str(candidate).strip().strip("&?/,. ")
    if not text:
        return None

    upper = text.upper()
    if upper.startswith("REF") and upper[3:].isdigit() and len(upper) >= 6:
        return upper
    if text.isdigit():
        return text
    return None


def resolve_referrer_id(conn, referral_code_or_id: str | int | None) -> int | None:
    if referral_code_or_id is None:
        return None

    as_id = _as_user_id(referral_code_or_id)
    if as_id:
        row = conn.execute(
            "SELECT id FROM users WHERE id = ?",
            (as_id,),
        ).fetchone()
        if row:
            return row["id"]

    code = _as_referral_code(referral_code_or_id)
    if not code:
        return None

    row = conn.execute(
        "SELECT id FROM users WHERE UPPER(referral_code) = ?",
        (code,),
    ).fetchone()
    return row["id"] if row else None


def extract_referrer_from_whatsapp_message(message: str | None) -> str | None:
    """Extract referral identifier from WhatsApp text.

    Strategy:
    - Prefer explicit ref/start query parameters.
    - Fall back to standalone REF codes.
    - Accept bare numeric IDs only when exactly one distinct candidate exists.
    - Return None when conflicting candidates are found.
    """
    text = (message or "").strip()
    if not text:
        return None

    tokens = text.replace("\n", " ").split()
    explicit_candidates: set[str] = set()
    fallback_candidates: set[str] = set()

    for raw_token in tokens:
        token = raw_token.strip()
        if not token:
            continue

        parsed = urlparse(token)
        if parsed.query:
            qs = parse_qs(parsed.query)
            for key in ("ref", "start"):
                for value in qs.get(key, []):
                    normalized = _normalize_ref_candidate(value)
                    if normalized:
                        explicit_candidates.add(normalized)

        lowered = token.lower()
        if "ref=" in lowered:
            value = token.split("ref=", 1)[1].split("&", 1)[0]
            normalized = _normalize_ref_candidate(value)
            if normalized:
                explicit_candidates.add(normalized)
        if "start=" in lowered:
            value = token.split("start=", 1)[1].split("&", 1)[0]
            normalized = _normalize_ref_candidate(value)
            if normalized:
                explicit_candidates.add(normalized)

        fallback = _normalize_ref_candidate(token)
        if fallback:
            fallback_candidates.add(fallback)

    if len(explicit_candidates) == 1:
        return next(iter(explicit_candidates))
    if len(explicit_candidates) > 1:
        return None

    # Avoid guessing when message contains multiple IDs/codes.
    if len(fallback_candidates) == 1:
        return next(iter(fallback_candidates))

    return None


def build_referral_links(
    *,
    user_id: int,
    referral_code: str,
    web_base_url: str,
    telegram_bot_username: str,
) -> dict[str, str]:
    ref_id = str(int(user_id))
    safe_base = (web_base_url or "").strip().rstrip("/")
    if not safe_base:
        safe_base = "http://127.0.0.1:5000"

    web_link = f"{safe_base}/?ref={quote_plus(ref_id)}"

    bot_name = (telegram_bot_username or "").strip().lstrip("@")
    if bot_name:
        telegram_link = f"https://t.me/{bot_name}?start={quote_plus(ref_id)}"
    else:
        share_text = quote_plus(f"Join Shopkeeper Bot with my referral {ref_id}")
        telegram_link = f"https://t.me/share/url?url={quote_plus(web_link)}&text={share_text}"

    # Share text is intentionally short and carries both user-id and referral code.
    wa_text = quote_plus(
        f"Join Shopkeeper Bot: {web_link} (ref={ref_id}, code={referral_code})"
    )
    whatsapp_link = f"https://wa.me/?text={wa_text}"

    return {
        "referrer_id": ref_id,
        "referral_code": referral_code,
        "web": web_link,
        "telegram": telegram_link,
        "whatsapp": whatsapp_link,
    }


def _extend_access_one_day(conn, user_id: int):
    row = conn.execute(
        "SELECT access_expires_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()

    now = datetime.utcnow()
    base = now
    if row and row["access_expires_at"]:
        try:
            existing = datetime.fromisoformat(str(row["access_expires_at"]))
            if existing > now:
                base = existing
        except ValueError:
            base = now

    new_expiry = (base + timedelta(days=1)).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE users SET access_expires_at = ?, updated_at = datetime('now') WHERE id = ?",
        (new_expiry, user_id),
    )


def _commission_delay_hours() -> int:
    # Keep delays in a safe 24-72h envelope for anti-fraud cooling-off.
    configured = int(getattr(Config, "COMMISSION_DELAY_HOURS", 24) or 24)
    return max(24, min(configured, 72))


def _minimum_activity_required() -> int:
    return max(0, int(getattr(Config, "COMMISSION_MIN_ACTIVITY_COUNT", 0) or 0))


def _user_activity_count(conn, user_id: int) -> int:
    # We use sale count as a practical proxy for real product usage.
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM sales WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    return int(row["count"] or 0)


def _is_referred_user_suspicious(conn, user_id: int) -> tuple[bool, str | None]:
    row = conn.execute(
        "SELECT suspicious_flag, suspicious_reason FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    if not row:
        return False, None
    flagged = int(row["suspicious_flag"] or 0) == 1
    return flagged, (row["suspicious_reason"] if flagged else None)


def _create_earning(
    conn,
    distributor_id: int,
    *,
    amount: float = 5.0,
    payment_id: int | None = None,
    referred_user_id: int | None = None,
    risk_flags: str | None = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO earnings (
            user_id,
            amount,
            source,
            status,
            payment_id,
            referred_user_id,
            commission_status,
            payable_at,
            risk_flags,
            payout_attempts
        )
        VALUES (?, ?, 'referral', 'pending', ?, ?, 'pending', datetime('now', ?), ?, 0)
        """,
        (
            distributor_id,
            float(amount),
            payment_id,
            referred_user_id,
            f"+{_commission_delay_hours()} hours",
            risk_flags,
        ),
    )
    return int(cur.lastrowid)


def _auto_payout_earning(conn, earning_id: int, distributor_id: int, amount: float) -> dict[str, Any]:
    if not Config.AUTO_DISTRIBUTOR_PAYOUT:
        return {"attempted": False, "paid": False, "reason": "auto_payout_disabled"}

    distributor = conn.execute(
        "SELECT id, phone FROM users WHERE id = ?",
        (distributor_id,),
    ).fetchone()
    if not distributor:
        return {"attempted": False, "paid": False, "reason": "distributor_not_found"}

    try:
        from mpesa import PaymentUnavailableError, initiate_b2c_payout

        payout = initiate_b2c_payout(
            phone=distributor["phone"],
            amount=int(round(float(amount))),
            account_ref=f"REF-EARNING-{earning_id}",
            remarks="Referral commission payout",
        )
        response_code = str(payout.get("ResponseCode", ""))
        is_accepted = response_code == "0"

        if is_accepted:
            conn.execute(
                """
                UPDATE earnings
                SET status = 'pending',
                    payout_conversation_id = ?,
                    payout_originator_conversation_id = ?,
                    paid_at = NULL,
                    failure_reason = ?
                WHERE id = ?
                """,
                (
                    payout.get("ConversationID"),
                    payout.get("OriginatorConversationID"),
                    "awaiting_b2c_result",
                    earning_id,
                ),
            )
            return {
                "attempted": True,
                "paid": False,
                "accepted": True,
                "response_code": response_code,
                "conversation_id": payout.get("ConversationID"),
                "originator_conversation_id": payout.get("OriginatorConversationID"),
                "reason": "awaiting_b2c_result",
            }

        reason = payout.get("errorMessage") or payout.get("ResponseDescription") or "b2c_not_accepted"
        conn.execute(
            """
            UPDATE earnings
            SET status = 'failed',
                paid_at = NULL,
                failure_reason = ?
            WHERE id = ?
            """,
            (str(reason)[:255], earning_id),
        )
        return {
            "attempted": True,
            "paid": False,
            "accepted": False,
            "response_code": response_code,
            "reason": str(reason),
        }
    except PaymentUnavailableError:
        conn.execute(
            """
            UPDATE earnings
            SET status = 'failed',
                paid_at = NULL,
                failure_reason = ?
            WHERE id = ?
            """,
            ("mpesa_b2c_unavailable", earning_id),
        )
        return {"attempted": True, "paid": False, "accepted": False, "reason": "mpesa_b2c_unavailable"}
    except Exception as exc:
        logger.exception("Distributor auto-payout failed for earning_id=%s", earning_id)
        conn.execute(
            """
            UPDATE earnings
            SET status = 'failed',
                paid_at = NULL,
                failure_reason = ?
            WHERE id = ?
            """,
            (f"unexpected_error:{str(exc)[:220]}", earning_id),
        )
        return {"attempted": True, "paid": False, "accepted": False, "reason": "unexpected_error"}


def retry_distributor_earning_payout(conn, earning_id: int) -> dict[str, Any]:
    earning = conn.execute(
        """
        SELECT id, user_id, amount, source, status, commission_status, failure_reason
        FROM earnings
        WHERE id = ?
        """,
        (earning_id,),
    ).fetchone()
    if not earning:
        return {"processed": False, "reason": "earning_not_found"}

    if str(earning["source"] or "").strip().lower() != "referral":
        return {"processed": False, "reason": "unsupported_source"}

    status = str(earning["status"] or "").strip().lower()
    if status == "paid":
        return {"processed": False, "reason": "already_paid"}
    commission_status = str(earning["commission_status"] or "pending").strip().lower()
    if status != "failed" and commission_status not in {"approved", "failed"}:
        return {"processed": False, "reason": "not_retryable_status", "status": status}

    conn.execute(
        """
        UPDATE earnings
        SET status = 'failed',
            commission_status = CASE
                WHEN commission_status = 'paid' THEN 'paid'
                ELSE 'approved'
            END,
            payout_conversation_id = NULL,
            payout_originator_conversation_id = NULL,
            paid_at = NULL,
            payout_attempts = COALESCE(payout_attempts, 0) + 1,
            failure_reason = 'retry_requested'
        WHERE id = ?
        """,
        (earning_id,),
    )

    payout_result = _auto_payout_earning(
        conn,
        earning_id=int(earning["id"]),
        distributor_id=int(earning["user_id"]),
        amount=float(earning["amount"]),
    )

    updated = conn.execute(
        "SELECT id, status, failure_reason, paid_at FROM earnings WHERE id = ?",
        (earning_id,),
    ).fetchone()

    return {
        "processed": True,
        "earning_id": int(updated["id"]),
        "status": str(updated["status"]),
        "failure_reason": updated["failure_reason"],
        "paid_at": updated["paid_at"],
        "payout": payout_result,
    }


def _is_required_referral_amount(amount: float | int | None) -> bool:
    if amount is None:
        return False
    try:
        return abs(float(amount) - REFERRAL_PAYMENT_REQUIRED_AMOUNT) < 0.01
    except (TypeError, ValueError):
        return False


def _has_existing_reward_for_referred(conn, referred_user_id: int) -> bool:
    row = conn.execute(
        """
        SELECT id
        FROM referrals
        WHERE referred_id = ? AND reward_type IN (?, ?)
        ORDER BY id DESC
        LIMIT 1
        """,
        (referred_user_id, REWARD_CASH, REWARD_FREE_DAY),
    ).fetchone()
    return row is not None


def _is_first_successful_payment(conn, user_id: int, payment_id: int) -> bool:
    row = conn.execute(
        """
        SELECT id
        FROM referral_payments
        WHERE user_id = ? AND status = 'success'
        ORDER BY id ASC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()
    return bool(row and int(row["id"]) == int(payment_id))


def process_successful_payment(conn, payment_id: int) -> dict[str, Any]:
    """Apply strict referral reward rules after successful payment."""
    payment = conn.execute(
        "SELECT id, user_id, amount, status FROM referral_payments WHERE id = ?",
        (payment_id,),
    ).fetchone()
    if not payment:
        return {"processed": False, "reason": "payment_not_found"}
    if payment["status"] != "success":
        return {"processed": False, "reason": "payment_not_success"}

    existing_referral = conn.execute(
        "SELECT id FROM referrals WHERE payment_id = ?",
        (payment_id,),
    ).fetchone()
    if existing_referral:
        return {"processed": False, "reason": "already_processed"}

    referred_user = conn.execute(
        "SELECT id, referred_by, role FROM users WHERE id = ?",
        (payment["user_id"],),
    ).fetchone()
    if not referred_user:
        return {"processed": False, "reason": "user_not_found"}

    if not _is_required_referral_amount(payment["amount"]):
        return {"processed": False, "reason": "invalid_payment_amount"}

    referred_role = normalize_role(referred_user["role"])
    if referred_role != "shopkeeper":
        return {"processed": False, "reason": "referred_user_not_shopkeeper"}

    if _has_existing_reward_for_referred(conn, referred_user["id"]):
        return {"processed": False, "reason": "reward_already_issued_for_user"}

    if not _is_first_successful_payment(conn, referred_user["id"], payment_id):
        return {"processed": False, "reason": "not_first_successful_payment"}

    reward_type = REWARD_NONE
    reward_status = "pending"
    payout_result = None
    referrer_id = referred_user["referred_by"]
    referrer_role = None

    if referrer_id:
        if int(referrer_id) == int(referred_user["id"]):
            return {"processed": False, "reason": "self_referral_blocked"}

        referrer = conn.execute(
            "SELECT id, role FROM users WHERE id = ?",
            (referrer_id,),
        ).fetchone()

        if referrer:
            referrer_role = normalize_role(referrer["role"])
            if referrer_role == "distributor":
                suspicious, suspicious_reason = _is_referred_user_suspicious(conn, referred_user["id"])
                risk_flags = suspicious_reason if suspicious else None
                earning_id = _create_earning(
                    conn,
                    referrer["id"],
                    amount=5.0,
                    payment_id=int(payment_id),
                    referred_user_id=int(referred_user["id"]),
                    risk_flags=risk_flags,
                )
                reward_type = REWARD_CASH
                reward_status = "pending"
                payout_result = {
                    "attempted": False,
                    "paid": False,
                    "reason": "commission_queued_for_delayed_payout",
                    "earning_id": earning_id,
                    "payable_after_hours": _commission_delay_hours(),
                }
            elif referrer_role == "shopkeeper":
                _extend_access_one_day(conn, referrer["id"])
                reward_type = REWARD_FREE_DAY
                reward_status = "paid"

    conn.execute(
        """
        INSERT INTO referrals
        (payment_id, referrer_id, referred_id, referrer_role, reward_type, reward_status)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            payment_id,
            referrer_id,
            referred_user["id"],
            referrer_role,
            reward_type,
            reward_status,
        ),
    )

    return {
        "processed": True,
        "reward_type": reward_type,
        "reward_status": reward_status,
        "referrer_id": referrer_id,
        "payout": payout_result,
    }


def approve_due_commissions(conn, limit: int = 100) -> dict[str, Any]:
    """Approve matured pending commissions after delay and risk/activity checks."""
    cap = max(1, min(int(limit), 500))
    rows = conn.execute(
        """
        SELECT id, referred_user_id, risk_flags
        FROM earnings
        WHERE source = 'referral'
          AND commission_status = 'pending'
          AND payable_at IS NOT NULL
          AND datetime(payable_at) <= datetime('now')
        ORDER BY id ASC
        LIMIT ?
        """,
        (cap,),
    ).fetchall()

    approved = 0
    skipped = 0
    min_activity = _minimum_activity_required()
    details = []

    for row in rows:
        earning_id = int(row["id"])
        referred_user_id = row["referred_user_id"]

        if referred_user_id is not None and min_activity > 0:
            activity_count = _user_activity_count(conn, int(referred_user_id))
            if activity_count < min_activity:
                skipped += 1
                details.append(
                    {
                        "earning_id": earning_id,
                        "approved": False,
                        "reason": "min_activity_not_met",
                        "activity_count": activity_count,
                        "required": min_activity,
                    }
                )
                continue

        if str(row["risk_flags"] or "").strip():
            skipped += 1
            details.append(
                {
                    "earning_id": earning_id,
                    "approved": False,
                    "reason": "risk_flagged",
                }
            )
            continue

        conn.execute(
            """
            UPDATE earnings
            SET commission_status = 'approved',
                approved_at = datetime('now'),
                approval_note = 'auto_approved_after_delay'
            WHERE id = ?
            """,
            (earning_id,),
        )
        approved += 1
        details.append({"earning_id": earning_id, "approved": True})

    return {
        "processed": len(rows),
        "approved": approved,
        "skipped": skipped,
        "details": details,
    }


def process_approved_commission_payouts(conn, limit: int = 100) -> dict[str, Any]:
    """Attempt B2C payout for approved commissions."""
    cap = max(1, min(int(limit), 500))
    rows = conn.execute(
        """
        SELECT id, user_id, amount
        FROM earnings
        WHERE source = 'referral'
          AND commission_status = 'approved'
          AND status IN ('pending', 'failed')
        ORDER BY id ASC
        LIMIT ?
        """,
        (cap,),
    ).fetchall()

    attempted = 0
    accepted = 0
    failed = 0
    results = []

    for row in rows:
        earning_id = int(row["id"])
        conn.execute(
            "UPDATE earnings SET payout_attempts = COALESCE(payout_attempts, 0) + 1 WHERE id = ?",
            (earning_id,),
        )
        payout = _auto_payout_earning(
            conn,
            earning_id=earning_id,
            distributor_id=int(row["user_id"]),
            amount=float(row["amount"]),
        )
        attempted += 1
        if payout.get("accepted"):
            accepted += 1
        elif payout.get("attempted"):
            failed += 1
            conn.execute(
                "UPDATE earnings SET commission_status = 'failed' WHERE id = ?",
                (earning_id,),
            )
        results.append({"earning_id": earning_id, "payout": payout})

    return {
        "queued": len(rows),
        "attempted": attempted,
        "accepted": accepted,
        "failed": failed,
        "results": results,
    }


def process_due_commissions(conn, limit: int = 100) -> dict[str, Any]:
    """Worker entry point: approve matured commissions then attempt payout."""
    approved_summary = approve_due_commissions(conn, limit=limit)
    payout_summary = process_approved_commission_payouts(conn, limit=limit)
    return {
        "approval": approved_summary,
        "payout": payout_summary,
    }
