from flask import Blueprint, request, jsonify, g
from database import get_db, get_daily_profit, get_weekly_profit, get_monthly_profit, get_top_items_by_profit, get_low_margin_items, get_cumulative_profit_vs_target, has_premium_access, grant_premium_access
from auth import token_required
from mpesa import initiate_stk_push, normalize_phone, PaymentUnavailableError
from config import Config
import logging
import re

profit_bp = Blueprint("profit", __name__)
logger = logging.getLogger(__name__)


# ── Profit Command Regex Patterns ──────────────────────────────────────────
FAIDA_LEO_RE = re.compile(r"^(?:faida\s+leo|show\s+daily\s+profit|profit\s+today)$", re.IGNORECASE)
PROFIT_WIKI_RE = re.compile(r"^(?:profit\s+wiki|faida\s+wiki|show\s+weekly|weekly\s+profit)$", re.IGNORECASE)
PROFIT_MWEZI_RE = re.compile(r"^(?:profit\s+mwezi|faida\s+mwezi|show\s+monthly|monthly\s+profit)$", re.IGNORECASE)


def _owned_shop_id(db, shop_id):
    return db.execute(
        "SELECT id FROM shops WHERE id = ? AND owner_id = ? AND is_active = 1",
        (shop_id, g.user_id),
    ).fetchone() is not None


def _premium_locked_response(feature: str = "profit"):
    return jsonify({
        "error": f"{feature.title()} premium feature is locked",
        "feature": feature,
        "paid": False,
        "amount_required": 20,
        "message": "To access this feature, pay Ksh 20 via M-Pesa [Pay Now]",
        "pay_now_endpoint": "/api/premium/pay",
    }), 402


@profit_bp.route("/shops/<int:shop_id>/profit/unlock", methods=["POST"])
@token_required
def unlock_profit(shop_id):
    """
    Trigger STK push for KES 20 to unlock today's profit report.
    Body: {"phone": "0712345678"}
    """
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if has_premium_access(db, g.phone, "profit"):
            return jsonify({
                "message": "Profit premium already active",
                "feature": "profit",
                "paid": True,
            }), 200

        data = request.get_json(silent=True) or {}
        raw_phone = str(data.get("phone", "")).strip()
        if not raw_phone:
            return jsonify({"error": "phone is required"}), 400

        try:
            phone = normalize_phone(raw_phone)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

        today = _today()

        # Check if already paid today
        existing = db.execute(
            """SELECT * FROM mpesa_payments
               WHERE shop_id=? AND user_id=? AND date=? AND status='success' AND purpose='profit_unlock'""",
            (shop_id, g.user_id, today),
        ).fetchone()
        if existing:
            return jsonify({
                "message": "Profit already unlocked for today",
                "already_paid": True,
                "date": today,
            }), 200

        amount = Config.PROFIT_UNLOCK_AMOUNT
        account_ref = f"SHOP{shop_id}P{today.replace('-', '')}"

        try:
            stk_resp = initiate_stk_push(phone, amount, account_ref, "Profit report")
        except PaymentUnavailableError:
            return jsonify({
                "error": "PAYMENT_UNAVAILABLE",
                "message": "Payment service is currently unavailable",
                "retryable": True,
            }), 503
        except Exception as e:
            logger.error("STK push failed: %s", e)
            return jsonify({"error": f"Payment initiation failed: {str(e)}"}), 502

        checkout_id = stk_resp.get("CheckoutRequestID", "")
        merchant_id = stk_resp.get("MerchantRequestID", "")
        is_mock = stk_resp.get("_mock", False)

        cursor = db.execute(
            """INSERT INTO mpesa_payments
               (shop_id, user_id, phone, amount, purpose, checkout_request_id, merchant_request_id, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (shop_id, g.user_id, phone, amount, "profit_unlock",
             checkout_id, merchant_id, "success" if is_mock else "pending"),
        )
        db.commit()

        if is_mock:
            # Dev environment: auto-approve
            grant_premium_access(db, g.phone, "profit", amount=amount)
            db.commit()
            return jsonify({
                "message": "Payment simulated (dev mode). Profit unlocked.",
                "unlocked": True,
                "payment_id": cursor.lastrowid,
            }), 200

        return jsonify({
            "message": "STK push sent. Check your phone for a payment prompt.",
            "checkout_request_id": checkout_id,
            "payment_id": cursor.lastrowid,
            "unlocked": False,
        }), 202

    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/callback", methods=["POST"])
def mpesa_callback(shop_id):
    """
    Safaricom STK push callback for profit-unlock payments.

    Secured by signature-header validation in mpesa_security.validate_mpesa_callback().
    Requests without a valid signature are rejected with HTTP 403.
    """
    from mpesa_security import validate_mpesa_callback
    if not validate_mpesa_callback():
        return jsonify({"error": "Forbidden"}), 403

    payload = request.get_json(silent=True) or {}
    try:
        body = payload.get("Body", {}).get("stkCallback", {})
        checkout_id = body.get("CheckoutRequestID", "")
        result_code = body.get("ResultCode")

        db = get_db()
        try:
            if result_code == 0:
                metadata = body.get("CallbackMetadata", {}).get("Item", [])
                receipt = next((i["Value"] for i in metadata if i.get("Name") == "MpesaReceiptNumber"), None)
                db.execute(
                    """UPDATE mpesa_payments
                       SET status='success', mpesa_receipt=?
                       WHERE checkout_request_id=?""",
                    (receipt, checkout_id),
                )
                row = db.execute(
                    "SELECT phone, amount FROM mpesa_payments WHERE checkout_request_id = ? ORDER BY id DESC LIMIT 1",
                    (checkout_id,),
                ).fetchone()
                if row:
                    grant_premium_access(db, row["phone"], "profit", amount=float(row["amount"] or Config.PROFIT_UNLOCK_AMOUNT))
            else:
                db.execute(
                    "UPDATE mpesa_payments SET status='failed' WHERE checkout_request_id=?",
                    (checkout_id,),
                )
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.exception("Callback processing error")
    return jsonify({"ResultCode": 0, "ResultDesc": "Accepted"}), 200


@profit_bp.route("/shops/<int:shop_id>/profit", methods=["GET"])
@token_required
def get_profit(shop_id):
    """Returns today's profit if payment unlocked, else error."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        today = _today()
        date_from = request.args.get("date_from", today)
        date_to = request.args.get("date_to", today)

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        row = db.execute(
            """SELECT
                 COUNT(*) AS transaction_count,
                 COALESCE(SUM(total_amount), 0) AS total_sales,
                 COALESCE(SUM(total_cost), 0) AS total_cost,
                 COALESCE(SUM(total_profit), 0) AS net_profit
               FROM sales
               WHERE shop_id=? AND date(created_at) BETWEEN ? AND ?""",
            (shop_id, date_from, date_to),
        ).fetchone()

        top_products = db.execute(
            """SELECT p.name, SUM(si.quantity) AS qty_sold, SUM(si.subtotal) AS revenue
               FROM sale_items si
               JOIN sales s ON si.sale_id = s.id
               JOIN products p ON si.product_id = p.id
               WHERE s.shop_id=? AND date(s.created_at) BETWEEN ? AND ?
               GROUP BY p.id ORDER BY revenue DESC LIMIT 5""",
            (shop_id, date_from, date_to),
        ).fetchall()

        return jsonify({
            "date_from": date_from,
            "date_to": date_to,
            "transaction_count": row["transaction_count"],
            "total_sales": round(row["total_sales"], 2),
            "total_cost": round(row["total_cost"], 2),
            "net_profit": round(row["net_profit"], 2),
            "top_products": [dict(p) for p in top_products],
            "locked": False,
        }), 200
    finally:
        db.close()


# ── NEW PROFIT ANALYTICS ENDPOINTS ──────────────────────────────────────────

@profit_bp.route("/shops/<int:shop_id>/profit/daily", methods=["GET"])
@token_required
def get_daily_profit_report(shop_id):
    """Get daily profit with revenue, cost, profit, and margin breakdown."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        date_str = request.args.get("date", _today())
        daily = get_daily_profit(db, shop_id, date_str)
        
        # Get top items and low-margin items for the day
        top_items = get_top_items_by_profit(db, shop_id, days=1, limit=5)
        low_margin = get_low_margin_items(db, shop_id, days=1, threshold=15.0)
        
        return jsonify({
            "date": date_str,
            "summary": daily,
            "top_items": top_items,
            "low_margin_items": low_margin,
            "hint": "Faida leo" if not low_margin else f"⚠️ {len(low_margin)} items with low margin (<15%)",
        }), 200
    except Exception as e:
        logger.exception("Daily profit fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/weekly", methods=["GET"])
@token_required
def get_weekly_profit_report(shop_id):
    """Get weekly profit summary (last 7 days) with daily breakdown."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        weekly = get_weekly_profit(db, shop_id)
        
        # Get top items for the week
        top_items = get_top_items_by_profit(db, shop_id, days=7, limit=5)
        low_margin = get_low_margin_items(db, shop_id, days=7, threshold=15.0)
        
        return jsonify({
            "period": "last_7_days",
            "summary": weekly["summary"],
            "daily_breakdown": weekly["daily_breakdown"],
            "top_items": top_items,
            "low_margin_items": low_margin,
            "hint": "Profit wiki" if not low_margin else f"⚠️ {len(low_margin)} items with low margin (<15%)",
        }), 200
    except Exception as e:
        logger.exception("Weekly profit fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/monthly", methods=["GET"])
@token_required
def get_monthly_profit_report(shop_id):
    """Get monthly profit summary (last 30 days) with daily breakdown."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        monthly = get_monthly_profit(db, shop_id)
        
        # Get top items for the month
        top_items = get_top_items_by_profit(db, shop_id, days=30, limit=5)
        low_margin = get_low_margin_items(db, shop_id, days=30, threshold=15.0)
        
        return jsonify({
            "period": "last_30_days",
            "summary": monthly["summary"],
            "daily_breakdown": monthly["daily_breakdown"],
            "top_items": top_items,
            "low_margin_items": low_margin,
            "hint": "Profit mwezi" if not low_margin else f"⚠️ {len(low_margin)} items with low margin (<15%)",
        }), 200
    except Exception as e:
        logger.exception("Monthly profit fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/top-items", methods=["GET"])
@token_required
def get_top_items_report(shop_id):
    """Get top N items by profit for a specified period."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        days = int(request.args.get("days", 1))  # 1=today, 7=weekly, 30=monthly
        limit = min(int(request.args.get("limit", 5)), 20)
        
        top_items = get_top_items_by_profit(db, shop_id, days=days, limit=limit)
        
        period_names = {1: "today", 7: "last_7_days", 30: "last_30_days"}
        period = period_names.get(days, f"last_{days}_days")
        
        return jsonify({
            "period": period,
            "days": days,
            "items": top_items,
        }), 200
    except Exception as e:
        logger.exception("Top items fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/low-margin", methods=["GET"])
@token_required
def get_low_margin_report(shop_id):
    """Get items with margin% < threshold (default 15%) - these need price adjustment."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        days = int(request.args.get("days", 1))  # 1=today, 7=weekly, 30=monthly
        threshold = float(request.args.get("threshold", 15.0))
        
        low_margin = get_low_margin_items(db, shop_id, days=days, threshold=threshold)
        
        period_names = {1: "today", 7: "last_7_days", 30: "last_30_days"}
        period = period_names.get(days, f"last_{days}_days")
        
        return jsonify({
            "period": period,
            "days": days,
            "threshold": threshold,
            "items": low_margin,
            "count": len(low_margin),
        }), 200
    except Exception as e:
        logger.exception("Low margin items fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/target", methods=["GET"])
@token_required
def get_profit_target(shop_id):
    """Get cumulative profit vs target - track progress towards goal."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        target_data = get_cumulative_profit_vs_target(db, shop_id)
        return jsonify(target_data), 200
    except Exception as e:
        logger.exception("Profit target fetch failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@profit_bp.route("/shops/<int:shop_id>/profit/target", methods=["POST"])
@token_required
def set_profit_target(shop_id):
    """Set or update the profit target for a shop."""
    db = get_db()
    try:
        if not _owned_shop_id(db, shop_id):
            return jsonify({"error": "Shop not found"}), 404

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")

        data = request.get_json(silent=True) or {}
        target_profit = float(data.get("target_profit", 0.0))
        
        if target_profit < 0:
            return jsonify({"error": "target_profit must be >= 0"}), 400

        # Insert or update settings
        existing = db.execute(
            "SELECT id FROM shop_settings WHERE shop_id = ?",
            (shop_id,)
        ).fetchone()
        
        if existing:
            db.execute(
                "UPDATE shop_settings SET target_profit = ?, updated_at = datetime('now') WHERE shop_id = ?",
                (target_profit, shop_id)
            )
        else:
            db.execute(
                "INSERT INTO shop_settings (shop_id, target_profit) VALUES (?, ?)",
                (shop_id, target_profit)
            )
        
        db.commit()
        
        target_data = get_cumulative_profit_vs_target(db, shop_id)
        return jsonify({
            "message": f"Target profit set to {target_profit}",
            "target_info": target_data,
        }), 200
    except ValueError:
        return jsonify({"error": "target_profit must be a valid number"}), 400
    except Exception as e:
        logger.exception("Profit target update failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


# ── BOT COMMAND ENDPOINT FOR PROFIT QUERIES ──────────────────────────────────

@profit_bp.route("/profit/command", methods=["POST"])
@token_required
def handle_profit_command():
    """
    Handle text-based profit commands like:
    - "faida leo" → show daily profit
    - "profit wiki" → show weekly profit
    - "profit mwezi" → show monthly profit
    
    Body: {"command": "faida leo", "shop_id": 1}
    """
    db = get_db()
    try:
        data = request.get_json(silent=True) or {}
        command = str(data.get("command", "")).strip()
        shop_id = data.get("shop_id")
        
        if not command:
            return jsonify({"error": "command is required"}), 400
        
        # Resolve shop_id - if not provided, use first active shop
        if shop_id:
            shop_id = int(shop_id)
            if not _owned_shop_id(db, shop_id):
                return jsonify({"error": "Shop not found"}), 404
        else:
            row = db.execute(
                "SELECT id FROM shops WHERE owner_id = ? AND is_active = 1 ORDER BY id LIMIT 1",
                (g.user_id,),
            ).fetchone()
            if not row:
                return jsonify({"error": "No active shop found"}), 404
            shop_id = row["id"]

        if not has_premium_access(db, g.phone, "profit"):
            return _premium_locked_response("profit")
        
        # Parse command and route accordingly
        if FAIDA_LEO_RE.match(command):
            # Daily profit
            date_str = _today()
            daily = get_daily_profit(db, shop_id, date_str)
            top_items = get_top_items_by_profit(db, shop_id, days=1, limit=3)
            low_margin = get_low_margin_items(db, shop_id, days=1, threshold=15.0)
            target_info = get_cumulative_profit_vs_target(db, shop_id)
            
            message = f"""📊 FAIDA LEO ({date_str})
Revenue: KES {daily['total_revenue']:,.2f}
Cost: KES {daily['total_cost']:,.2f}
💰 Profit: KES {daily['total_profit']:,.2f}
Sales: {daily['sales_count']} transactions

🏆 Top Items:
{_format_items(top_items)}

{_format_low_margin(low_margin)}

Target Progress: {target_info['message']}"""
            
            return jsonify({
                "command": "faida leo",
                "period": "daily",
                "message": message,
                "data": {
                    "summary": daily,
                    "top_items": top_items,
                    "low_margin_items": low_margin,
                    "target_progress": target_info,
                }
            }), 200
        
        elif PROFIT_WIKI_RE.match(command):
            # Weekly profit
            weekly = get_weekly_profit(db, shop_id)
            top_items = get_top_items_by_profit(db, shop_id, days=7, limit=3)
            low_margin = get_low_margin_items(db, shop_id, days=7, threshold=15.0)
            target_info = get_cumulative_profit_vs_target(db, shop_id)
            
            message = f"""📊 PROFIT WIKI (Last 7 Days)
Revenue: KES {weekly['summary']['total_revenue']:,.2f}
Cost: KES {weekly['summary']['total_cost']:,.2f}
💰 Profit: KES {weekly['summary']['total_profit']:,.2f}
Avg Daily: KES {weekly['summary']['total_profit'] / 7:,.2f}
Sales: {weekly['summary']['sales_count']} transactions

🏆 Top Items:
{_format_items(top_items)}

{_format_low_margin(low_margin)}

Target Progress: {target_info['message']}"""
            
            return jsonify({
                "command": "profit wiki",
                "period": "weekly",
                "message": message,
                "data": {
                    "summary": weekly["summary"],
                    "daily_breakdown": weekly["daily_breakdown"],
                    "top_items": top_items,
                    "low_margin_items": low_margin,
                    "target_progress": target_info,
                }
            }), 200
        
        elif PROFIT_MWEZI_RE.match(command):
            # Monthly profit
            monthly = get_monthly_profit(db, shop_id)
            top_items = get_top_items_by_profit(db, shop_id, days=30, limit=3)
            low_margin = get_low_margin_items(db, shop_id, days=30, threshold=15.0)
            target_info = get_cumulative_profit_vs_target(db, shop_id)
            
            message = f"""📊 PROFIT MWEZI (Last 30 Days)
Revenue: KES {monthly['summary']['total_revenue']:,.2f}
Cost: KES {monthly['summary']['total_cost']:,.2f}
💰 Profit: KES {monthly['summary']['total_profit']:,.2f}
Avg Daily: KES {monthly['summary']['total_profit'] / 30:,.2f}
Sales: {monthly['summary']['sales_count']} transactions

🏆 Top Items:
{_format_items(top_items)}

{_format_low_margin(low_margin)}

Target Progress: {target_info['message']}"""
            
            return jsonify({
                "command": "profit mwezi",
                "period": "monthly",
                "message": message,
                "data": {
                    "summary": monthly["summary"],
                    "daily_breakdown": monthly["daily_breakdown"],
                    "top_items": top_items,
                    "low_margin_items": low_margin,
                    "target_progress": target_info,
                }
            }), 200
        
        else:
            return jsonify({
                "error": "Unknown profit command",
                "suggestion": "Try: 'faida leo', 'profit wiki', or 'profit mwezi'",
            }), 400
    
    except Exception as e:
        logger.exception("Profit command failed")
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


# ── HELPER FUNCTIONS ──────────────────────────────────────────────────────────

def _format_items(items):
    """Format items list for display message."""
    if not items:
        return "No sales yet."
    
    lines = []
    for i, item in enumerate(items[:3], 1):
        line = f"{i}. {item['product_name']}: KES {item['profit']:,.2f} ({item['margin_percent']}%)"
        lines.append(line)
    return "\n".join(lines)


def _format_low_margin(low_margin_items):
    """Format low margin items warning."""
    if not low_margin_items:
        return "✅ All items have good margins (≥15%)"
    
    lines = ["⚠️ LOW MARGIN ITEMS (< 15%):"]
    for item in low_margin_items[:3]:
        line = f"  • {item['product_name']}: {item['margin_percent']}% - {item['warning']}"
        lines.append(line)
    
    if len(low_margin_items) > 3:
        lines.append(f"  ... and {len(low_margin_items) - 3} more")
    
    return "\n".join(lines)


def _today():
    from datetime import date
    return date.today().isoformat()
