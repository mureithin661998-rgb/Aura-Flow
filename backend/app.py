import os
import sys
import logging
from flask import Flask, jsonify
from flask_cors import CORS
from flask_socketio import SocketIO, emit, join_room, leave_room

# ── bootstrap local package imports ──────────────────────────────────────────
sys.path.insert(0, os.path.dirname(__file__))

from config import Config
from database import init_db

from routes.auth_routes import auth_bp
from routes.shop_routes import shops_bp
from routes.stock_routes import stock_bp
from routes.sales_routes import sales_bp
from routes.debt_routes import debts_bp
from routes.profit_routes import profit_bp
from routes.payment_routes import payments_bp
from routes.notification_routes import notifications_bp
from routes.admin_routes import admin_bp

# ── logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(config: Config | None = None) -> tuple[Flask, SocketIO]:
    app = Flask(__name__, static_folder="../frontend", static_url_path="/")

    if config is None:
        config = Config()

    # Fail fast on insecure production configuration (secrets, CORS, callback URLs,
    # and mock-payment mode are validated in Config).
    config.validate_production_config()

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS(
        app,
        origins=config.ALLOWED_ORIGINS,
        supports_credentials=True,
    )

    # ── SocketIO for real-time multi-shop sync ────────────────────────────────
    socketio = SocketIO(
        app,
        cors_allowed_origins=config.ALLOWED_ORIGINS,
        async_mode="threading",
    )

    # ── store config on app ───────────────────────────────────────────────────
    app.config["APP_CONFIG"] = config
    app.config["SECRET_KEY"] = config.SECRET_KEY

    # ── init database ─────────────────────────────────────────────────────────
    with app.app_context():
        init_db()
        logger.info("Database initialised")

    # ── register blueprints ───────────────────────────────────────────────────
    prefix = "/api"
    app.register_blueprint(auth_bp, url_prefix=prefix)
    app.register_blueprint(shops_bp, url_prefix=prefix)
    app.register_blueprint(stock_bp, url_prefix=prefix)
    app.register_blueprint(sales_bp, url_prefix=prefix)
    app.register_blueprint(debts_bp, url_prefix=prefix)
    app.register_blueprint(profit_bp, url_prefix=prefix)
    app.register_blueprint(payments_bp, url_prefix=prefix)
    app.register_blueprint(notifications_bp, url_prefix=prefix)
    app.register_blueprint(admin_bp)

    # ── health check ──────────────────────────────────────────────────────────
    @app.route("/health")
    def health():
        return jsonify({"status": "ok", "service": "shopkeeper-bot"}), 200

    # ── serve frontend SPA ────────────────────────────────────────────────────
    @app.route("/", defaults={"path": ""})
    @app.route("/<path:path>")
    def serve_frontend(path):
        if path and os.path.exists(os.path.join(app.static_folder, path)):
            return app.send_static_file(path)
        return app.send_static_file("index.html")

    # ── global error handlers ─────────────────────────────────────────────────
    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(500)
    def server_error(e):
        logger.exception("Unhandled exception")
        return jsonify({"error": "Internal server error"}), 500

    @app.errorhandler(405)
    def method_not_allowed(e):
        return jsonify({"error": "Method not allowed"}), 405

    # ── WebSocket events ──────────────────────────────────────────────────────
    @socketio.on("connect")
    def on_connect():
        logger.info("WS client connected: %s", socketio.server.environ.get("REMOTE_ADDR", "?"))
        emit("connected", {"msg": "Connected to Shopkeeper Bot"})

    @socketio.on("join_shop")
    def on_join_shop(data):
        """Client sends {'shop_id': <id>} to subscribe to that shop's updates."""
        room = f"shop_{data.get('shop_id')}"
        join_room(room)
        emit("joined", {"room": room})

    @socketio.on("leave_shop")
    def on_leave_shop(data):
        room = f"shop_{data.get('shop_id')}"
        leave_room(room)

    @socketio.on("disconnect")
    def on_disconnect():
        logger.info("WS client disconnected")

    # ── attach socketio to app for route access ───────────────────────────────
    app.socketio = socketio

    logger.info("Shopkeeper Bot app ready")
    return app, socketio


# ── entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    cfg = Config()
    application, io = create_app(cfg)
    port = int(os.environ.get("PORT", 5000))
    debug = not cfg.is_production()
    logger.info("Starting on port %d (debug=%s)", port, debug)
    io.run(application, host="0.0.0.0", port=port, debug=debug)
