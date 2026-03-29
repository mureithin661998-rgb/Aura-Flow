import sqlite3
import os
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

DB_PATH = os.path.join(os.path.dirname(__file__), "shopkeeper.db")


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    cols = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return any(c[1] == column_name for c in cols)


def _ensure_column(conn, table_name: str, column_name: str, column_def: str):
    if _column_exists(conn, table_name, column_name):
        return
    conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_def}")


def _ensure_profit_schema(conn):
    """Ensure profit tracking tables and columns exist."""
    # Settings table for shop-specific configuration (target_profit, etc)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shop_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL UNIQUE,
            target_profit REAL NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'KES',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (shop_id) REFERENCES shops(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_shop_settings_shop ON shop_settings(shop_id)")


def _ensure_premium_schema(conn):
    """Ensure premium access table exists for feature-level payment gating."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS premium_access (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_phone TEXT NOT NULL,
            feature TEXT NOT NULL CHECK(feature IN ('profit', 'debt', 'restock')),
            paid INTEGER NOT NULL DEFAULT 0,
            amount REAL NOT NULL DEFAULT 20,
            date_paid TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_premium_phone_feature ON premium_access(user_phone, feature)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_premium_paid ON premium_access(paid, date_paid)")


def _seed_referral_codes(conn):
    rows = conn.execute(
        "SELECT id FROM users WHERE referral_code IS NULL OR TRIM(referral_code) = ''"
    ).fetchall()
    for row in rows:
        code = f"REF{int(row['id']):06d}"
        conn.execute("UPDATE users SET referral_code = ? WHERE id = ?", (code, row["id"]))


def _backfill_referral_source(conn):
        """Mark legacy referred users so analytics don't mislabel source as direct."""
        conn.execute(
                """
                UPDATE users
                SET referred_via = 'legacy'
                WHERE referred_by IS NOT NULL
                    AND (referred_via IS NULL OR LOWER(TRIM(referred_via)) IN ('', 'direct'))
                    AND (referral_context IS NULL OR TRIM(referral_context) = '')
                """
        )


def _ensure_referral_schema(conn):
    """Ensure referral payments, referrals, and distributor earnings schema exists."""
    _ensure_column(conn, "users", "referral_code", "TEXT")
    _ensure_column(conn, "users", "referred_by", "INTEGER")
    _ensure_column(conn, "users", "access_expires_at", "TEXT")
    _ensure_column(conn, "users", "trial_start_date", "TEXT")
    _ensure_column(conn, "users", "trial_end_date", "TEXT")
    _ensure_column(conn, "users", "trial_status", "TEXT NOT NULL DEFAULT 'active'")
    _ensure_column(conn, "users", "referred_via", "TEXT NOT NULL DEFAULT 'direct'")
    _ensure_column(conn, "users", "referral_context", "TEXT")
    _ensure_column(conn, "users", "signup_ip", "TEXT")
    _ensure_column(conn, "users", "signup_device_hash", "TEXT")
    _ensure_column(conn, "users", "suspicious_flag", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "users", "suspicious_reason", "TEXT")
    _backfill_referral_source(conn)

    _seed_referral_codes(conn)
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_referral_code ON users(referral_code)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_phone_unique ON users(phone)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_role ON users(role)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_referred_by ON users(referred_by)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_referred_via ON users(referred_via)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS referral_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL DEFAULT 20,
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'success', 'failed')),
            transaction_id TEXT,
            checkout_request_id TEXT,
            merchant_request_id TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payment_id INTEGER,
            referrer_id INTEGER,
            referred_id INTEGER NOT NULL,
            referrer_role TEXT,
            reward_type TEXT NOT NULL DEFAULT 'none' CHECK(reward_type IN ('cash', 'free_day', 'none')),
            reward_status TEXT NOT NULL DEFAULT 'pending' CHECK(reward_status IN ('pending', 'paid', 'failed')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (payment_id) REFERENCES referral_payments(id) ON DELETE SET NULL,
            FOREIGN KEY (referrer_id) REFERENCES users(id) ON DELETE SET NULL,
            FOREIGN KEY (referred_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS referral_signups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            referrer_id INTEGER NOT NULL,
            referral_code TEXT,
            signup_date TEXT NOT NULL DEFAULT (datetime('now')),
            signup_ip TEXT,
            signup_device_hash TEXT,
            suspicious_flag INTEGER NOT NULL DEFAULT 0,
            suspicious_reason TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (referrer_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS earnings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL DEFAULT 5,
            source TEXT NOT NULL DEFAULT 'referral',
            status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'paid', 'failed')),
            payout_conversation_id TEXT,
            payout_originator_conversation_id TEXT,
            payment_id INTEGER,
            referred_user_id INTEGER,
            commission_status TEXT NOT NULL DEFAULT 'pending',
            payable_at TEXT,
            approved_at TEXT,
            approval_note TEXT,
            risk_flags TEXT,
            payout_attempts INTEGER NOT NULL DEFAULT 0,
            paid_at TEXT,
            failure_reason TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (payment_id) REFERENCES referral_payments(id) ON DELETE SET NULL,
            FOREIGN KEY (referred_user_id) REFERENCES users(id) ON DELETE SET NULL
        )
        """
    )

    _ensure_column(conn, "earnings", "payout_conversation_id", "TEXT")
    _ensure_column(conn, "earnings", "payout_originator_conversation_id", "TEXT")
    _ensure_column(conn, "earnings", "payment_id", "INTEGER")
    _ensure_column(conn, "earnings", "referred_user_id", "INTEGER")
    _ensure_column(conn, "earnings", "commission_status", "TEXT NOT NULL DEFAULT 'pending'")
    _ensure_column(conn, "earnings", "payable_at", "TEXT")
    _ensure_column(conn, "earnings", "approved_at", "TEXT")
    _ensure_column(conn, "earnings", "approval_note", "TEXT")
    _ensure_column(conn, "earnings", "risk_flags", "TEXT")
    _ensure_column(conn, "earnings", "payout_attempts", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "earnings", "paid_at", "TEXT")
    _ensure_column(conn, "earnings", "failure_reason", "TEXT")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_payments_user ON referral_payments(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_payments_status ON referral_payments(status, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_payments_user_status_id ON referral_payments(user_id, status, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_payments_checkout ON referral_payments(checkout_request_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_payments_tx ON referral_payments(transaction_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_referrals_payment_unique ON referrals(payment_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_referral_signups_user_unique ON referral_signups(user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_signups_referrer ON referral_signups(referrer_id, signup_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referral_signups_ip ON referral_signups(signup_ip, signup_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referred ON referrals(referred_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_referrals_referred_reward_type ON referrals(referred_id, reward_type)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_earnings_user_status ON earnings(user_id, status, created_at)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_earnings_payment_unique ON earnings(payment_id)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_earnings_referred_user_unique ON earnings(referred_user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_earnings_commission_status ON earnings(commission_status, payable_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_earnings_originator ON earnings(payout_originator_conversation_id)")


def _ensure_admin_user(conn):
    """Seed admin account and enforce password reset when bootstrapped."""
    from auth import hash_password
    from config import Config

    _ensure_column(conn, "users", "admin_password_reset_required", "INTEGER NOT NULL DEFAULT 0")

    admin_email = (Config.ADMIN_EMAIL or "").strip().lower()
    admin_password = Config.ADMIN_BOOTSTRAP_PASSWORD or ""
    admin_phone = (Config.ADMIN_PHONE or "254700000001").strip()
    if not admin_email or not admin_password:
        return

    reset_required = 1 if getattr(Config, "ADMIN_PASSWORD_RESET_REQUIRED", False) else 0

    admin_user = conn.execute(
        """
        SELECT id
        FROM users
        WHERE email = ? OR phone = ? OR LOWER(role) = 'admin'
        ORDER BY CASE WHEN email = ? THEN 0 WHEN phone = ? THEN 1 ELSE 2 END, id ASC
        LIMIT 1
        """,
        (admin_email, admin_phone, admin_email, admin_phone),
    ).fetchone()
    if admin_user:
        conn.execute(
            "UPDATE users SET role = 'admin', admin_password_reset_required = ? WHERE id = ?",
            (reset_required, admin_user["id"]),
        )
        return

    cursor = conn.execute(
        """
        INSERT INTO users (name, phone, email, password_hash, role, admin_password_reset_required)
        VALUES (?, ?, ?, ?, 'admin', ?)
        """,
        (
            "System Admin",
            admin_phone,
            admin_email,
            hash_password(admin_password),
            reset_required,
        ),
    )
    conn.execute(
        "UPDATE users SET referral_code = ? WHERE id = ?",
        (f"REF{int(cursor.lastrowid):06d}", cursor.lastrowid),
    )

    if reset_required:
        logger.warning(
            "ADMIN_PASSWORD is not set. Generated bootstrap admin password: %s. "
            "Login once, then reset password immediately.",
            admin_password,
        )


def _ensure_debt_schema(conn):
    # Customers table for normalized customer history and lookups.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            name TEXT NOT NULL COLLATE NOCASE,
            phone TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (shop_id, name),
            FOREIGN KEY (shop_id) REFERENCES shops(id) ON DELETE CASCADE
        )
        """
    )

    # Payment history table to support partial settlement tracking.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            debt_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            date TEXT NOT NULL DEFAULT (datetime('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (debt_id) REFERENCES debts(id) ON DELETE CASCADE
        )
        """
    )

    _ensure_column(conn, "debts", "customer_id", "INTEGER")
    _ensure_column(conn, "debts", "balance", "REAL NOT NULL DEFAULT 0")
    _ensure_column(conn, "debts", "items", "TEXT")
    _ensure_column(conn, "debts", "status", "TEXT NOT NULL DEFAULT 'pending'")

    conn.execute(
        """
        INSERT INTO customers (shop_id, name, phone)
        SELECT DISTINCT
            d.shop_id,
            TRIM(d.customer_name),
            NULLIF(TRIM(COALESCE(d.customer_phone, '')), '')
        FROM debts d
        WHERE TRIM(COALESCE(d.customer_name, '')) <> ''
        ON CONFLICT(shop_id, name)
        DO UPDATE SET phone = COALESCE(customers.phone, excluded.phone)
        """
    )

    conn.execute(
        """
        UPDATE debts
        SET customer_id = (
            SELECT c.id
            FROM customers c
            WHERE c.shop_id = debts.shop_id
              AND c.name = debts.customer_name
            LIMIT 1
        )
        WHERE customer_id IS NULL
          AND TRIM(COALESCE(customer_name, '')) <> ''
        """
    )

    conn.execute("UPDATE debts SET items = COALESCE(items, description)")
    conn.execute("UPDATE debts SET balance = MAX(amount - amount_paid, 0)")
    conn.execute(
        """
        UPDATE debts
        SET is_paid = CASE WHEN balance <= 0 THEN 1 ELSE 0 END,
            status = CASE
                WHEN balance <= 0 THEN 'paid'
                WHEN due_date IS NOT NULL AND date(due_date) < date('now') THEN 'late'
                ELSE 'pending'
            END,
            updated_at = datetime('now')
        """
    )

    conn.execute("CREATE INDEX IF NOT EXISTS idx_customers_shop_name ON customers(shop_id, name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payments_debt_date ON payments(debt_id, date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_debts_customer ON debts(customer_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_debts_status_due ON debts(status, due_date)")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.executescript("""
        -- Users (shop owners/admins)
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            phone TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'owner',
            admin_password_reset_required INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        -- Shops (one owner can have many shops)
        CREATE TABLE IF NOT EXISTS shops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            business_type TEXT NOT NULL CHECK(business_type IN ('chemist','hardware','minimart','wineandspirits')),
            location TEXT,
            phone TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
        );

        -- Products / Inventory
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            category TEXT,
            unit TEXT DEFAULT 'piece',
            size TEXT,
            buying_price REAL NOT NULL DEFAULT 0,
            selling_price REAL NOT NULL DEFAULT 0,
            stock_quantity REAL NOT NULL DEFAULT 0,
            low_stock_threshold REAL NOT NULL DEFAULT 5,
            expiry_date TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (shop_id) REFERENCES shops(id) ON DELETE CASCADE
        );

        -- Sales / Transactions
        CREATE TABLE IF NOT EXISTS sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            total_amount REAL NOT NULL DEFAULT 0,
            total_cost REAL NOT NULL DEFAULT 0,
            total_profit REAL NOT NULL DEFAULT 0,
            payment_method TEXT DEFAULT 'cash',
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (shop_id) REFERENCES shops(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        -- Sale Items (line items per sale)
        CREATE TABLE IF NOT EXISTS sale_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sale_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity REAL NOT NULL,
            unit_price REAL NOT NULL,
            unit_cost REAL NOT NULL,
            subtotal REAL NOT NULL,
            profit REAL NOT NULL,
            FOREIGN KEY (sale_id) REFERENCES sales(id) ON DELETE CASCADE,
            FOREIGN KEY (product_id) REFERENCES products(id)
        );

        -- Debts
        CREATE TABLE IF NOT EXISTS debts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            customer_name TEXT NOT NULL,
            customer_phone TEXT,
            amount REAL NOT NULL DEFAULT 0,
            amount_paid REAL NOT NULL DEFAULT 0,
            description TEXT,
            is_paid INTEGER NOT NULL DEFAULT 0,
            due_date TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (shop_id) REFERENCES shops(id)
        );

        -- M-Pesa payments (for profit unlock)
        CREATE TABLE IF NOT EXISTS mpesa_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shop_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            phone TEXT NOT NULL,
            amount REAL NOT NULL,
            purpose TEXT NOT NULL DEFAULT 'profit_unlock',
            checkout_request_id TEXT,
            merchant_request_id TEXT,
            mpesa_receipt TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            date TEXT NOT NULL DEFAULT (date('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (shop_id) REFERENCES shops(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        -- Device sessions (multi-device support)
        CREATE TABLE IF NOT EXISTS device_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            device_name TEXT,
            token_hash TEXT NOT NULL,
            last_seen TEXT NOT NULL DEFAULT (datetime('now')),
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );

        -- Indexes
        CREATE INDEX IF NOT EXISTS idx_products_shop ON products(shop_id);
        CREATE INDEX IF NOT EXISTS idx_sales_shop ON sales(shop_id);
        CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(created_at);
        CREATE INDEX IF NOT EXISTS idx_debts_shop ON debts(shop_id);
        CREATE INDEX IF NOT EXISTS idx_debts_paid ON debts(is_paid);
        CREATE INDEX IF NOT EXISTS idx_mpesa_checkout ON mpesa_payments(checkout_request_id);
    """)

    _ensure_debt_schema(conn)
    _ensure_profit_schema(conn)
    _ensure_premium_schema(conn)
    _ensure_referral_schema(conn)
    _ensure_admin_user(conn)
    conn.commit()
    conn.close()
    logger.info("Database initialized successfully")


# ── Profit Calculation Helper Functions ──────────────────────────────────────

def calculate_profit_with_margin(quantity, selling_price, buying_price):
    """
    Calculate profit and margin% for a sale item.
    Returns dict with revenue, cost, profit, margin_percent, is_low_margin (< 15%)
    """
    if quantity <= 0 or selling_price < 0 or buying_price < 0:
        return None
    
    revenue = round(quantity * selling_price, 2)
    cost = round(quantity * buying_price, 2)
    profit = round(revenue - cost, 2)
    margin_percent = round((profit / revenue * 100), 2) if revenue > 0 else 0.0
    is_low_margin = margin_percent < 15.0
    
    return {
        "revenue": revenue,
        "cost": cost,
        "profit": profit,
        "margin_percent": margin_percent,
        "is_low_margin": is_low_margin,
    }


def get_daily_profit(conn, shop_id, date_str):
    """
    Get total profit for a specific date (YYYY-MM-DD).
    Returns dict with sales_count, total_revenue, total_cost, total_profit
    """
    row = conn.execute(
        """SELECT 
             COUNT(*) AS sales_count,
             COALESCE(SUM(total_amount), 0) AS total_revenue,
             COALESCE(SUM(total_cost), 0) AS total_cost,
             COALESCE(SUM(total_profit), 0) AS total_profit
           FROM sales
           WHERE shop_id = ? AND date(created_at) = ?""",
        (shop_id, date_str)
    ).fetchone()
    
    if row:
        return {
            "date": date_str,
            "sales_count": row["sales_count"],
            "total_revenue": round(row["total_revenue"], 2),
            "total_cost": round(row["total_cost"], 2),
            "total_profit": round(row["total_profit"], 2),
        }
    return {
        "date": date_str,
        "sales_count": 0,
        "total_revenue": 0.0,
        "total_cost": 0.0,
        "total_profit": 0.0,
    }


def get_weekly_profit(conn, shop_id):
    """
    Get total profit for the last 7 days.
    Returns profit summary and daily breakdown.
    """
    row = conn.execute(
        """SELECT 
             COUNT(*) AS sales_count,
             COALESCE(SUM(total_amount), 0) AS total_revenue,
             COALESCE(SUM(total_cost), 0) AS total_cost,
             COALESCE(SUM(total_profit), 0) AS total_profit
           FROM sales
           WHERE shop_id = ? AND datetime(created_at) >= datetime('now', '-7 days')""",
        (shop_id,)
    ).fetchone()
    
    daily_breakdown = conn.execute(
        """SELECT 
             date(created_at) AS date,
             COUNT(*) AS sales_count,
             COALESCE(SUM(total_amount), 0) AS total_revenue,
             COALESCE(SUM(total_cost), 0) AS total_cost,
             COALESCE(SUM(total_profit), 0) AS total_profit
           FROM sales
           WHERE shop_id = ? AND datetime(created_at) >= datetime('now', '-7 days')
           GROUP BY date(created_at)
           ORDER BY date DESC""",
        (shop_id,)
    ).fetchall()
    
    return {
        "period": "last_7_days",
        "summary": {
            "sales_count": row["sales_count"],
            "total_revenue": round(row["total_revenue"], 2),
            "total_cost": round(row["total_cost"], 2),
            "total_profit": round(row["total_profit"], 2),
        },
        "daily_breakdown": [
            {
                "date": d["date"],
                "sales_count": d["sales_count"],
                "revenue": round(d["total_revenue"], 2),
                "cost": round(d["total_cost"], 2),
                "profit": round(d["total_profit"], 2),
            }
            for d in daily_breakdown
        ]
    }


def get_monthly_profit(conn, shop_id):
    """
    Get total profit for the last 30 days.
    Returns profit summary and daily breakdown.
    """
    row = conn.execute(
        """SELECT 
             COUNT(*) AS sales_count,
             COALESCE(SUM(total_amount), 0) AS total_revenue,
             COALESCE(SUM(total_cost), 0) AS total_cost,
             COALESCE(SUM(total_profit), 0) AS total_profit
           FROM sales
           WHERE shop_id = ? AND datetime(created_at) >= datetime('now', '-30 days')""",
        (shop_id,)
    ).fetchone()
    
    daily_breakdown = conn.execute(
        """SELECT 
             date(created_at) AS date,
             COUNT(*) AS sales_count,
             COALESCE(SUM(total_amount), 0) AS total_revenue,
             COALESCE(SUM(total_cost), 0) AS total_cost,
             COALESCE(SUM(total_profit), 0) AS total_profit
           FROM sales
           WHERE shop_id = ? AND datetime(created_at) >= datetime('now', '-30 days')
           GROUP BY date(created_at)
           ORDER BY date DESC""",
        (shop_id,)
    ).fetchall()
    
    return {
        "period": "last_30_days",
        "summary": {
            "sales_count": row["sales_count"],
            "total_revenue": round(row["total_revenue"], 2),
            "total_cost": round(row["total_cost"], 2),
            "total_profit": round(row["total_profit"], 2),
        },
        "daily_breakdown": [
            {
                "date": d["date"],
                "sales_count": d["sales_count"],
                "revenue": round(d["total_revenue"], 2),
                "cost": round(d["total_cost"], 2),
                "profit": round(d["total_profit"], 2),
            }
            for d in daily_breakdown
        ]
    }


def get_top_items_by_profit(conn, shop_id, days=1, limit=5):
    """
    Get top N items by profit for the specified period.
    days=1 for today, days=7 for weekly, days=30 for monthly
    """
    rows = conn.execute(
        """SELECT 
             p.id,
             p.name,
             SUM(si.quantity) AS qty_sold,
             SUM(si.subtotal) AS revenue,
             SUM(si.profit) AS total_profit,
             p.buying_price,
             p.selling_price,
             ROUND((SUM(si.profit) / SUM(si.subtotal) * 100), 2) AS margin_percent
           FROM sale_items si
           JOIN sales s ON si.sale_id = s.id
           JOIN products p ON si.product_id = p.id
           WHERE s.shop_id = ? AND datetime(s.created_at) >= datetime('now', '-' || ? || ' days')
           GROUP BY p.id
           ORDER BY total_profit DESC
           LIMIT ?""",
        (shop_id, days, limit)
    ).fetchall()
    
    return [
        {
            "product_id": r["id"],
            "product_name": r["name"],
            "qty_sold": r["qty_sold"],
            "revenue": round(r["revenue"], 2),
            "cost": round(r["revenue"] - r["total_profit"], 2),
            "profit": round(r["total_profit"], 2),
            "margin_percent": r["margin_percent"],
        }
        for r in rows
    ]


def get_low_margin_items(conn, shop_id, days=1, threshold=15.0):
    """
    Get items with margin% < threshold (default 15%) for the specified period.
    These items are not very profitable.
    """
    rows = conn.execute(
        """SELECT 
             p.id,
             p.name,
             SUM(si.quantity) AS qty_sold,
             SUM(si.subtotal) AS revenue,
             SUM(si.profit) AS total_profit,
             p.buying_price,
             p.selling_price,
             ROUND((SUM(si.profit) / SUM(si.subtotal) * 100), 2) AS margin_percent
           FROM sale_items si
           JOIN sales s ON si.sale_id = s.id
           JOIN products p ON si.product_id = p.id
           WHERE s.shop_id = ? AND datetime(s.created_at) >= datetime('now', '-' || ? || ' days')
           GROUP BY p.id
           HAVING margin_percent < ?
           ORDER BY margin_percent ASC""",
        (shop_id, days, threshold)
    ).fetchall()
    
    return [
        {
            "product_id": r["id"],
            "product_name": r["name"],
            "qty_sold": r["qty_sold"],
            "revenue": round(r["revenue"], 2),
            "cost": round(r["revenue"] - r["total_profit"], 2),
            "profit": round(r["total_profit"], 2),
            "margin_percent": r["margin_percent"],
            "warning": f"Low margin ({r['margin_percent']}%) - consider raising price or reducing cost",
        }
        for r in rows
    ]


def get_cumulative_profit_vs_target(conn, shop_id):
    """
    Get cumulative profit for the shop vs target.
    Returns target, cumulative_profit, progress_percent, status
    """
    settings = conn.execute(
        "SELECT target_profit FROM shop_settings WHERE shop_id = ?",
        (shop_id,)
    ).fetchone()
    
    target_profit = settings["target_profit"] if settings else 0.0
    
    cumulative = conn.execute(
        "SELECT COALESCE(SUM(total_profit), 0) AS total FROM sales WHERE shop_id = ?",
        (shop_id,)
    ).fetchone()
    
    cumulative_profit = round(cumulative["total"], 2) if cumulative else 0.0
    
    if target_profit <= 0:
        progress_percent = 0.0
        status = "⚠️ No target set"
    else:
        progress_percent = min(round((cumulative_profit / target_profit * 100), 1), 500.0)
        if progress_percent >= 100:
            status = "✅ Target achieved! 🎯"
        elif progress_percent >= 75:
            status = "📈 Uko karibu! Almost there!"
        elif progress_percent >= 50:
            status = "💪 Halfway there!"
        else:
            status = "🚀 Getting started..."
    
    return {
        "target_profit": target_profit,
        "cumulative_profit": cumulative_profit,
        "progress_percent": progress_percent,
        "status": status,
        "message": f"Uko {progress_percent}% kuelekea target yako 🎯" if target_profit > 0 else "Please set a profit target",
    }


def has_premium_access(conn, user_phone: str, feature: str) -> bool:
    """Return True if user has a paid premium record for feature."""
    if not user_phone or feature not in {"profit", "debt", "restock"}:
        return False
    row = conn.execute(
        """
        SELECT id
        FROM premium_access
        WHERE user_phone = ? AND feature = ? AND paid = 1
        ORDER BY datetime(COALESCE(date_paid, created_at)) DESC, id DESC
        LIMIT 1
        """,
        (user_phone, feature),
    ).fetchone()
    return row is not None


def grant_premium_access(conn, user_phone: str, feature: str, amount: float = 20.0, date_paid: str | None = None):
    """Persist successful premium payment for a feature."""
    if not user_phone or feature not in {"profit", "debt", "restock"}:
        raise ValueError("Invalid user_phone or feature")
    paid_at = date_paid or datetime.utcnow().isoformat(timespec="seconds")
    cur = conn.execute(
        """
        INSERT INTO premium_access (user_phone, feature, paid, amount, date_paid)
        VALUES (?, ?, 1, ?, ?)
        """,
        (user_phone, feature, float(amount), paid_at),
    )
    return cur.lastrowid


def create_pending_premium_access(conn, user_phone: str, feature: str, amount: float = 20.0):
    """Persist pending premium intent for traceability before callback settles payment."""
    if not user_phone or feature not in {"profit", "debt", "restock"}:
        raise ValueError("Invalid user_phone or feature")
    cur = conn.execute(
        """
        INSERT INTO premium_access (user_phone, feature, paid, amount, date_paid)
        VALUES (?, ?, 0, ?, NULL)
        """,
        (user_phone, feature, float(amount)),
    )
    return cur.lastrowid


def get_restock_suggestions(conn, shop_id: int, days: int = 30, limit: int = 20):
    """
    Suggest products to restock using current stock and trailing sales velocity.
    Safely skips malformed rows and logs them for review.
    """
    rows = conn.execute(
        """
        SELECT
            p.id AS product_id,
            p.name AS product_name,
            p.stock_quantity,
            p.low_stock_threshold,
            p.buying_price,
            p.selling_price,
            COALESCE(SUM(CASE
                WHEN datetime(s.created_at) >= datetime('now', '-' || ? || ' days') THEN si.quantity
                ELSE 0
            END), 0) AS qty_sold_window,
            MAX(s.created_at) AS last_sale_at
        FROM products p
        LEFT JOIN sale_items si ON si.product_id = p.id
        LEFT JOIN sales s ON s.id = si.sale_id AND s.shop_id = p.shop_id
        WHERE p.shop_id = ? AND p.is_active = 1
        GROUP BY p.id
        ORDER BY p.name ASC
        """,
        (int(days), shop_id),
    ).fetchall()

    suggestions = []
    for r in rows:
        try:
            stock = float(r["stock_quantity"] if r["stock_quantity"] is not None else 0)
            threshold = float(r["low_stock_threshold"] if r["low_stock_threshold"] is not None else 0)
            qty_sold = float(r["qty_sold_window"] if r["qty_sold_window"] is not None else 0)
            avg_daily = round(qty_sold / max(int(days), 1), 2)

            if stock is None:
                logger.warning("Skipped product %s due to missing stock quantity", r["product_id"])
                continue

            reason_parts = []
            if stock <= 0:
                reason_parts.append("out of stock")
            elif stock <= threshold:
                reason_parts.append("below low-stock threshold")

            days_cover = None
            if avg_daily > 0:
                days_cover = round(stock / avg_daily, 1)
                if days_cover < 7:
                    reason_parts.append(f"low days of cover ({days_cover} days)")

            if not reason_parts:
                continue

            target_qty = max(threshold * 2, avg_daily * 14)
            suggested_restock_qty = max(round(target_qty - stock, 2), 1.0)

            suggestions.append(
                {
                    "product_id": r["product_id"],
                    "product_name": r["product_name"],
                    "current_stock": round(stock, 2),
                    "low_stock_threshold": round(threshold, 2),
                    "qty_sold_last_days": round(qty_sold, 2),
                    "avg_daily_sales": avg_daily,
                    "days_of_cover": days_cover,
                    "suggested_restock_qty": suggested_restock_qty,
                    "estimated_restock_cost": round(suggested_restock_qty * float(r["buying_price"] or 0), 2),
                    "reason": "; ".join(reason_parts),
                    "last_sale_at": r["last_sale_at"],
                }
            )
        except Exception as e:
            logger.warning("Skipped product %s while computing restock suggestion: %s", r["product_id"], e)

    suggestions.sort(key=lambda x: (x["current_stock"], -(x["avg_daily_sales"] or 0)))
    return suggestions[: max(1, int(limit))]
