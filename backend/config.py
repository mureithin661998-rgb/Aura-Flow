import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    # App
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-in-production")
    ENVIRONMENT = os.getenv("ENVIRONMENT", "development")

    # JWT
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", "dev-jwt-secret-change-in-production")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", "72"))

    # Database
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///shopkeeper.db")

    # M-Pesa (Daraja API)
    MPESA_ENVIRONMENT = os.getenv("MPESA_ENVIRONMENT", "sandbox")
    MPESA_CONSUMER_KEY = os.getenv("MPESA_CONSUMER_KEY", "")
    MPESA_CONSUMER_SECRET = os.getenv("MPESA_CONSUMER_SECRET", "")
    MPESA_SHORTCODE = os.getenv("MPESA_SHORTCODE", "174379")
    MPESA_PASSKEY = os.getenv("MPESA_PASSKEY", "")
    MPESA_CALLBACK_URL = os.getenv("MPESA_CALLBACK_URL", "")
    PROFIT_UNLOCK_AMOUNT = 20  # KES

    # CORS – parsed as a list so Flask-CORS / SocketIO get proper per-origin matching
    _origins_raw = os.getenv("ALLOWED_ORIGINS", "*")
    ALLOWED_ORIGINS = (
        "*"
        if _origins_raw.strip() == "*"
        else [o.strip() for o in _origins_raw.split(",") if o.strip()]
    )

    # WebSocket
    WS_PING_INTERVAL = 25
    WS_PING_TIMEOUT = 10

    @staticmethod
    def is_production():
        return os.getenv("ENVIRONMENT", "development").lower() == "production"
