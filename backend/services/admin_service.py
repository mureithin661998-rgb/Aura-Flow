from typing import Any


FIRST_VALID_PAYMENT_AMOUNT = 20.0
MAX_REFERRAL_CHAIN_DEPTH = 8
MAX_REFERRAL_CHAIN_LOOKAHEAD = 32


def _pager(page: int, page_size: int) -> tuple[int, int]:
    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 200))
    return page, page_size


def _normalize_payment_status(value: str | None) -> str:
    raw = (value or "").strip().lower()
    if raw == "paid":
        return "success"
    return raw


def _like_term(value: str | None) -> str:
    return f"%{(value or '').strip()}%"


def dashboard_metrics(conn) -> dict[str, Any]:
    earnings = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN date(created_at) = date('now') THEN amount ELSE 0 END), 0) AS daily_earnings,
            COALESCE(SUM(CASE WHEN datetime(created_at) >= datetime('now', '-7 days') THEN amount ELSE 0 END), 0) AS weekly_earnings,
            COALESCE(SUM(CASE WHEN datetime(created_at) >= datetime('now', '-30 days') THEN amount ELSE 0 END), 0) AS monthly_earnings
        FROM referral_payments
        WHERE status = 'success'
        """
    ).fetchone()

    totals = conn.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM users) AS total_users,
            (SELECT COUNT(*) FROM referrals) AS total_referrals,
            (SELECT COALESCE(SUM(amount), 0) FROM earnings WHERE status = 'paid') AS total_commissions_paid
        """
    ).fetchone()

    return {
        "daily_earnings": round(float(earnings["daily_earnings"] or 0), 2),
        "weekly_earnings": round(float(earnings["weekly_earnings"] or 0), 2),
        "monthly_earnings": round(float(earnings["monthly_earnings"] or 0), 2),
        "total_users": int(totals["total_users"] or 0),
        "total_referrals": int(totals["total_referrals"] or 0),
        "total_commissions_paid": round(float(totals["total_commissions_paid"] or 0), 2),
    }


def list_users(conn, page: int = 1, page_size: int = 50, search: str = "", role: str = "") -> dict[str, Any]:
    page, page_size = _pager(page, page_size)
    offset = (page - 1) * page_size

    filters = []
    params: list[Any] = []
    if (search or "").strip():
        filters.append(
            """
            (
                u.name LIKE ? OR
                COALESCE(u.email, '') LIKE ? OR
                u.phone LIKE ? OR
                COALESCE(u.referral_code, '') LIKE ? OR
                COALESCE(ru.name, '') LIKE ?
            )
            """
        )
        term = _like_term(search)
        params.extend([term, term, term, term, term])
    if (role or "").strip():
        filters.append("LOWER(u.role) = ?")
        params.append((role or "").strip().lower())

    where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows = conn.execute(
        f"""
        SELECT
            u.id,
            u.name,
            u.phone,
            u.email,
            u.role,
            u.referral_code,
            COALESCE(u.referred_via, 'direct') AS referred_via,
            u.referred_by,
            ru.name AS referred_by_name,
            u.created_at,
            (
                SELECT COUNT(*)
                FROM users referred
                WHERE referred.referred_by = u.id
            ) AS referral_count,
            (
                SELECT COUNT(*)
                FROM users referred
                WHERE referred.referred_by = u.id
                  AND EXISTS (
                      SELECT 1
                      FROM referral_payments p
                      WHERE p.user_id = referred.id
                        AND p.status = 'success'
                        AND ABS(p.amount - ?) < 0.01
                  )
            ) AS paid_referrals,
            (
                SELECT COUNT(*)
                FROM users referred
                WHERE referred.referred_by = u.id
                  AND NOT EXISTS (
                      SELECT 1
                      FROM referral_payments p
                      WHERE p.user_id = referred.id
                        AND p.status = 'success'
                        AND ABS(p.amount - ?) < 0.01
                  )
            ) AS unpaid_referrals,
            (
                SELECT COUNT(*)
                FROM users referred
                WHERE referred.referred_by = u.id
                  AND EXISTS (
                      SELECT 1
                      FROM referrals r
                      WHERE r.referred_id = referred.id
                        AND COALESCE(r.reward_type, 'none') <> 'none'
                  )
            ) AS rewards_issued
        FROM users u
        LEFT JOIN users ru ON ru.id = u.referred_by
        {where_sql}
        ORDER BY u.id DESC
        LIMIT ? OFFSET ?
        """,
        [FIRST_VALID_PAYMENT_AMOUNT, FIRST_VALID_PAYMENT_AMOUNT, *params, page_size, offset],
    ).fetchall()

    total = conn.execute(
        f"""
        SELECT COUNT(*) AS count
        FROM users u
        LEFT JOIN users ru ON ru.id = u.referred_by
        {where_sql}
        """,
        params,
    ).fetchone()["count"]
    return {
        "items": [dict(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total),
    }


def list_payments(conn, page: int = 1, page_size: int = 50, search: str = "", payment_status: str = "") -> dict[str, Any]:
    page, page_size = _pager(page, page_size)
    offset = (page - 1) * page_size

    filters = []
    params: list[Any] = []
    if (search or "").strip():
        filters.append(
            """
            (
                u.name LIKE ? OR
                u.phone LIKE ? OR
                COALESCE(p.transaction_id, '') LIKE ? OR
                COALESCE(p.checkout_request_id, '') LIKE ?
            )
            """
        )
        term = _like_term(search)
        params.extend([term, term, term, term])

    normalized_status = _normalize_payment_status(payment_status)
    if normalized_status:
        filters.append("LOWER(p.status) = ?")
        params.append(normalized_status)

    where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows = conn.execute(
        f"""
        SELECT
            p.id,
            p.user_id,
            u.name AS user_name,
            u.phone AS user_phone,
            p.amount,
            p.status,
            p.transaction_id,
            p.checkout_request_id,
            p.created_at,
            CASE
                WHEN p.status = 'success'
                 AND ABS(p.amount - ?) < 0.01
                 AND p.id = (
                    SELECT fp.id
                    FROM referral_payments fp
                    WHERE fp.user_id = p.user_id
                      AND fp.status = 'success'
                      AND ABS(fp.amount - ?) < 0.01
                    ORDER BY fp.id ASC
                    LIMIT 1
                 )
                THEN 1 ELSE 0
            END AS is_first_valid_payment
        FROM referral_payments p
        JOIN users u ON u.id = p.user_id
        {where_sql}
        ORDER BY p.id DESC
        LIMIT ? OFFSET ?
        """,
        [FIRST_VALID_PAYMENT_AMOUNT, FIRST_VALID_PAYMENT_AMOUNT, *params, page_size, offset],
    ).fetchall()

    total = conn.execute(
        f"""
        SELECT COUNT(*) AS count
        FROM referral_payments p
        JOIN users u ON u.id = p.user_id
        {where_sql}
        """,
        params,
    ).fetchone()["count"]
    return {
        "items": [dict(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total),
    }


def list_referrals(
    conn,
    page: int = 1,
    page_size: int = 50,
    search: str = "",
    payment_status: str = "",
    reward_status: str = "",
    referrer_id: str | int | None = None,
) -> dict[str, Any]:
    page, page_size = _pager(page, page_size)
    offset = (page - 1) * page_size

    filters = ["referred.referred_by IS NOT NULL"]
    params: list[Any] = []

    if (search or "").strip():
        filters.append(
            """
            (
                ref.name LIKE ? OR
                ref.phone LIKE ? OR
                referred.name LIKE ? OR
                referred.phone LIKE ? OR
                COALESCE(referred.referred_via, '') LIKE ? OR
                COALESCE(ref.referral_code, '') LIKE ? OR
                COALESCE(referred.referral_code, '') LIKE ?
            )
            """
        )
        term = _like_term(search)
        params.extend([term, term, term, term, term, term, term])

    if referrer_id not in {None, ""}:
        filters.append("referred.referred_by = ?")
        params.append(int(referrer_id))

    normalized_status = _normalize_payment_status(payment_status)
    if normalized_status:
        if normalized_status == "not_paid":
            filters.append("COALESCE(lp.status, 'not_paid') = 'not_paid'")
        else:
            filters.append("LOWER(COALESCE(lp.status, 'not_paid')) = ?")
            params.append(normalized_status)

    reward_filter = (reward_status or "").strip().lower()
    if reward_filter:
        if reward_filter == "issued":
            filters.append("COALESCE(rr.reward_type, 'none') <> 'none'")
        elif reward_filter == "not_issued":
            filters.append("COALESCE(rr.reward_type, 'none') = 'none'")
        else:
            filters.append("LOWER(COALESCE(rr.reward_status, 'not_issued')) = ?")
            params.append(reward_filter)

    where_sql = f"WHERE {' AND '.join(filters)}"

    rows = conn.execute(
        f"""
        WITH first_valid_payment AS (
            SELECT p.user_id, MIN(p.id) AS payment_id
            FROM referral_payments p
            WHERE p.status = 'success'
              AND ABS(p.amount - ?) < 0.01
            GROUP BY p.user_id
        ),
        latest_payment AS (
            SELECT p1.user_id, p1.id, p1.amount, p1.status, p1.created_at
            FROM referral_payments p1
            WHERE p1.id = (
                SELECT p2.id
                FROM referral_payments p2
                WHERE p2.user_id = p1.user_id
                ORDER BY p2.id DESC
                LIMIT 1
            )
        ),
        latest_reward AS (
            SELECT r1.*
            FROM referrals r1
            WHERE r1.id = (
                SELECT r2.id
                FROM referrals r2
                WHERE r2.referred_id = r1.referred_id
                ORDER BY r2.id DESC
                LIMIT 1
            )
        )
        SELECT
            referred.id AS id,
            ref.id AS referrer_id,
            ref.name AS referrer_name,
            ref.phone AS referrer_phone,
            referred.id AS referred_id,
            referred.name AS referred_name,
            referred.phone AS referred_phone,
            COALESCE(referred.referred_via, 'direct') AS referred_via,
            COALESCE(rr.referrer_role, ref.role) AS referrer_role,
            'joined' AS joined_status,
            referred.created_at AS joined_at,
            CASE WHEN fvp.payment_id IS NOT NULL THEN 'paid' ELSE 'not_paid' END AS lifecycle_status,
            COALESCE(lp.status, 'not_paid') AS payment_status,
            fvp.payment_id AS first_valid_payment_id,
            CASE WHEN fvp.payment_id IS NOT NULL THEN 1 ELSE 0 END AS first_valid_payment,
            fvp_payment.amount AS first_valid_payment_amount,
            fvp_payment.created_at AS first_valid_payment_at,
            COALESCE(rr.reward_type, 'none') AS reward_type,
            CASE
                WHEN COALESCE(rr.reward_type, 'none') = 'none' THEN 'not_issued'
                ELSE COALESCE(rr.reward_status, 'pending')
            END AS reward_status,
            rr.created_at AS reward_created_at
        FROM users referred
        JOIN users ref ON ref.id = referred.referred_by
        LEFT JOIN first_valid_payment fvp ON fvp.user_id = referred.id
        LEFT JOIN referral_payments fvp_payment ON fvp_payment.id = fvp.payment_id
        LEFT JOIN latest_payment lp ON lp.user_id = referred.id
        LEFT JOIN latest_reward rr ON rr.referred_id = referred.id
        {where_sql}
        ORDER BY referred.id DESC
        LIMIT ? OFFSET ?
        """,
        [FIRST_VALID_PAYMENT_AMOUNT, *params, page_size, offset],
    ).fetchall()

    total = conn.execute(
        f"""
        WITH latest_payment AS (
            SELECT p1.user_id, p1.id, p1.amount, p1.status, p1.created_at
            FROM referral_payments p1
            WHERE p1.id = (
                SELECT p2.id
                FROM referral_payments p2
                WHERE p2.user_id = p1.user_id
                ORDER BY p2.id DESC
                LIMIT 1
            )
        ),
        latest_reward AS (
            SELECT r1.*
            FROM referrals r1
            WHERE r1.id = (
                SELECT r2.id
                FROM referrals r2
                WHERE r2.referred_id = r1.referred_id
                ORDER BY r2.id DESC
                LIMIT 1
            )
        )
        SELECT COUNT(*) AS count
        FROM users referred
        JOIN users ref ON ref.id = referred.referred_by
        LEFT JOIN latest_payment lp ON lp.user_id = referred.id
        LEFT JOIN latest_reward rr ON rr.referred_id = referred.id
        {where_sql}
        """,
        params,
    ).fetchone()["count"]
    return {
        "items": [dict(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total),
    }


def referral_chain(conn, root_user_id: int, max_depth: int = 5) -> dict[str, Any]:
    requested_depth = int(max_depth or 5)
    depth = max(1, min(requested_depth, MAX_REFERRAL_CHAIN_DEPTH))
    root = conn.execute(
        "SELECT id, name, phone, role, referral_code FROM users WHERE id = ?",
        (int(root_user_id),),
    ).fetchone()
    if not root:
        return {
            "root": None,
            "items": [],
            "requested_depth": requested_depth,
            "max_depth": depth,
            "is_depth_capped": requested_depth > MAX_REFERRAL_CHAIN_DEPTH,
            "has_more": False,
        }

    rows = conn.execute(
        """
        WITH RECURSIVE chain AS (
            SELECT
                u.id,
                u.name,
                u.phone,
                u.role,
                u.referred_by,
                COALESCE(u.referred_via, 'direct') AS referred_via,
                u.created_at,
                0 AS depth,
                CAST(u.id AS TEXT) AS path
            FROM users u
            WHERE u.id = ?

            UNION ALL

            SELECT
                c.id,
                c.name,
                c.phone,
                c.role,
                c.referred_by,
                COALESCE(c.referred_via, 'direct') AS referred_via,
                c.created_at,
                chain.depth + 1 AS depth,
                chain.path || '>' || CAST(c.id AS TEXT) AS path
            FROM users c
            JOIN chain ON c.referred_by = chain.id
            WHERE chain.depth < ?
        ),
        first_valid_payment AS (
            SELECT p.user_id, MIN(p.id) AS payment_id
            FROM referral_payments p
            WHERE p.status = 'success'
              AND ABS(p.amount - ?) < 0.01
            GROUP BY p.user_id
        ),
        latest_reward AS (
            SELECT r1.referred_id, r1.reward_type, r1.reward_status, r1.created_at
            FROM referrals r1
            WHERE r1.id = (
                SELECT r2.id
                FROM referrals r2
                WHERE r2.referred_id = r1.referred_id
                ORDER BY r2.id DESC
                LIMIT 1
            )
        )
        SELECT
            chain.id,
            chain.name,
            chain.phone,
            chain.role,
            chain.referred_by,
            chain.referred_via,
            chain.created_at,
            chain.depth,
            chain.path,
            CASE WHEN fvp.payment_id IS NOT NULL THEN 'paid' ELSE 'not_paid' END AS lifecycle_status,
            COALESCE(lr.reward_type, 'none') AS reward_type,
            CASE
                WHEN COALESCE(lr.reward_type, 'none') = 'none' THEN 'not_issued'
                ELSE COALESCE(lr.reward_status, 'pending')
            END AS reward_status,
            lr.created_at AS reward_created_at
        FROM chain
        LEFT JOIN first_valid_payment fvp ON fvp.user_id = chain.id
        LEFT JOIN latest_reward lr ON lr.referred_id = chain.id
        ORDER BY chain.depth ASC, chain.id ASC
        """,
        (int(root_user_id), depth, FIRST_VALID_PAYMENT_AMOUNT),
    ).fetchall()

    lookahead = conn.execute(
        """
        WITH RECURSIVE walk AS (
            SELECT id, 0 AS depth
            FROM users
            WHERE id = ?

            UNION ALL

            SELECT u.id, walk.depth + 1 AS depth
            FROM users u
            JOIN walk ON u.referred_by = walk.id
            WHERE walk.depth < ?
        )
        SELECT
            COALESCE(MAX(depth), 0) AS max_found_depth,
            COUNT(*) AS total_nodes_seen
        FROM walk
        """,
        (int(root_user_id), MAX_REFERRAL_CHAIN_LOOKAHEAD),
    ).fetchone()

    max_found_depth = int(lookahead["max_found_depth"] or 0)
    has_more = max_found_depth > depth

    return {
        "root": dict(root),
        "requested_depth": requested_depth,
        "max_depth": depth,
        "is_depth_capped": requested_depth > MAX_REFERRAL_CHAIN_DEPTH,
        "has_more": has_more,
        "deepest_found_depth": max_found_depth,
        "nodes_returned": len(rows),
        "nodes_seen_with_lookahead": int(lookahead["total_nodes_seen"] or 0),
        "items": [dict(r) for r in rows],
    }


def list_earnings(
    conn,
    page: int = 1,
    page_size: int = 50,
    search: str = "",
    reward_status: str = "",
) -> dict[str, Any]:
    page, page_size = _pager(page, page_size)
    offset = (page - 1) * page_size

    filters = []
    params: list[Any] = []
    if (search or "").strip():
        filters.append(
            """
            (
                u.name LIKE ? OR
                u.phone LIKE ? OR
                COALESCE(e.source, '') LIKE ?
            )
            """
        )
        term = _like_term(search)
        params.extend([term, term, term])

    reward_filter = (reward_status or "").strip().lower()
    if reward_filter and reward_filter not in {"issued", "not_issued"}:
        filters.append("LOWER(e.status) = ?")
        params.append(reward_filter)

    where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""

    rows = conn.execute(
        f"""
        SELECT
            e.id,
            e.user_id,
            u.name AS user_name,
            u.phone AS user_phone,
            e.amount,
            e.source,
            e.status,
            e.commission_status,
            e.payable_at,
            e.approved_at,
            e.payout_attempts,
            e.failure_reason,
            e.created_at
        FROM earnings e
        JOIN users u ON u.id = e.user_id
        {where_sql}
        ORDER BY e.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, page_size, offset],
    ).fetchall()

    total = conn.execute(
        f"""
        SELECT COUNT(*) AS count
        FROM earnings e
        JOIN users u ON u.id = e.user_id
        {where_sql}
        """,
        params,
    ).fetchone()["count"]
    return {
        "items": [dict(r) for r in rows],
        "page": page,
        "page_size": page_size,
        "total": int(total),
    }


_BULK_RETRY_MAX = 100


def fetch_failed_earnings_for_retry(
    conn,
    user_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = _BULK_RETRY_MAX,
) -> list[dict]:
    """Return up to `limit` failed referral earnings matching the given filters."""
    filters = ["e.source = 'referral'", "e.status = 'failed'"]
    params: list[Any] = []

    if user_id is not None:
        filters.append("e.user_id = ?")
        params.append(int(user_id))

    if (date_from or "").strip():
        filters.append("e.created_at >= ?")
        params.append(date_from.strip())

    if (date_to or "").strip():
        dt = date_to.strip()
        if len(dt) == 10:  # YYYY-MM-DD — include full day
            dt += " 23:59:59"
        filters.append("e.created_at <= ?")
        params.append(dt)

    where_sql = "WHERE " + " AND ".join(filters)
    cap = max(1, min(int(limit), _BULK_RETRY_MAX))
    params.append(cap)

    rows = conn.execute(
        f"""
        SELECT e.id, e.user_id, e.amount
        FROM earnings e
        {where_sql}
        ORDER BY e.id ASC
        LIMIT ?
        """,
        params,
    ).fetchall()

    return [dict(r) for r in rows]
