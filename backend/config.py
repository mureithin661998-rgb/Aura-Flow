"""Application configuration and security validation.

Design goals:
1. Local development should run without crashing.
2. Production must fail fast on insecure or incomplete settings.
"""

import os
import secrets
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _is_production() -> bool:
    return os.getenv("ENVIRONMENT", "development").strip().lower() == "production"


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(
            f"[SECURITY] Required environment variable {name} is missing. "
            "See .env.example for setup instructions."
        )
    return value


def _required_env_in_production(name: str, default_dev: str = "") -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    if _is_production():
        raise RuntimeError(
            f"[SECURITY] Required environment variable {name} is missing in production."
        )
    return default_dev


def _is_localhost_url(value: str) -> bool:
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    return host in {"localhost", "127.0.0.1"}


class Config:
    ENVIRONMENT = _env("ENVIRONMENT", "development")

    # Required app secrets in production; safe dev fallback values are allowed.
    SECRET_KEY = _required_env_in_production("SECRET_KEY", "dev-secret-change-me")
    JWT_SECRET_KEY = _required_env_in_production("JWT_SECRET_KEY", "dev-jwt-secret-change-me")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRY_HOURS = int(_env("JWT_EXPIRY_HOURS", "4" if _is_production() else "72"))

    # Database
    DATABASE_URL = _env("DATABASE_URL", "sqlite:///shopkeeper.db")

    # M-Pesa (Daraja)
    MPESA_ENVIRONMENT = _env("MPESA_ENVIRONMENT", "sandbox")
    MPESA_CONSUMER_KEY = _env("MPESA_CONSUMER_KEY", "")
    MPESA_CONSUMER_SECRET = _env("MPESA_CONSUMER_SECRET", "")
    MPESA_SHORTCODE = _env("MPESA_SHORTCODE", "174379")
    MPESA_PASSKEY = _required_env_in_production("MPESA_PASSKEY", "")
    MPESA_BASE_URL = _env("MPESA_BASE_URL", "https://sandbox.safaricom.co.ke")

    # Callback URLs: localhost is allowed for development only.
    MPESA_CALLBACK_URL = _env("MPESA_CALLBACK_URL", "http://127.0.0.1:5000/api/payments/callback")
    MPESA_REFERRAL_CALLBACK_URL = _env("MPESA_REFERRAL_CALLBACK_URL", "http://127.0.0.1:5000/payments/callback")
    MPESA_B2C_RESULT_URL = _env("MPESA_B2C_RESULT_URL", "http://127.0.0.1:5000/payments/distributor-payout/result")
    MPESA_B2C_TIMEOUT_URL = _env("MPESA_B2C_TIMEOUT_URL", "http://127.0.0.1:5000/payments/distributor-payout/timeout")

    MPESA_B2C_SHORTCODE = _env("MPESA_B2C_SHORTCODE", MPESA_SHORTCODE)
    MPESA_B2C_INITIATOR_NAME = _env("MPESA_B2C_INITIATOR_NAME", "")
    MPESA_B2C_SECURITY_CREDENTIAL = _env("MPESA_B2C_SECURITY_CREDENTIAL", "")
    MPESA_B2C_COMMAND_ID = _env("MPESA_B2C_COMMAND_ID", "BusinessPayment")
    AUTO_DISTRIBUTOR_PAYOUT = _env("AUTO_DISTRIBUTOR_PAYOUT", "true").lower() in ("1", "true", "yes", "on")

    # Callback secret is mandatory in production.
    MPESA_CALLBACK_SECRET = _required_env_in_production("MPESA_CALLBACK_SECRET", "dev-callback-secret")
    MPESA_MOCK_MODE = _env("MPESA_MOCK_MODE", "false").lower() in ("1", "true", "yes", "on")
    PROFIT_UNLOCK_AMOUNT = 20
    REFERRAL_SUBSCRIPTION_AMOUNT = int(_env("REFERRAL_SUBSCRIPTION_AMOUNT", "20"))
    TRIAL_DAYS = int(_env("TRIAL_DAYS", "7"))

    # Commission controls: delay payout and optionally require activity.
    COMMISSION_DELAY_HOURS = int(_env("COMMISSION_DELAY_HOURS", "24"))
    COMMISSION_MIN_ACTIVITY_COUNT = int(_env("COMMISSION_MIN_ACTIVITY_COUNT", "0"))

    # Basic anti-fraud signal for referral signups.
    SUSPICIOUS_SIGNUP_THRESHOLD = int(_env("SUSPICIOUS_SIGNUP_THRESHOLD", "3"))

    # Cross-platform referral link settings.
    WEB_REFERRAL_BASE_URL = _env("WEB_REFERRAL_BASE_URL", "http://127.0.0.1:5000")
    TELEGRAM_BOT_USERNAME = _env("TELEGRAM_BOT_USERNAME", "")

    # Admin bootstrap account.
    # If ADMIN_PASSWORD is missing, bootstrap with a random password and force reset.
    ADMIN_EMAIL = _env("ADMIN_EMAIL", "admin@shopkeeper.local")
    ADMIN_PHONE = _env("ADMIN_PHONE", "254700000001")
    ADMIN_PASSWORD = _env("ADMIN_PASSWORD", "")
    ADMIN_PASSWORD_RESET_REQUIRED = not bool(ADMIN_PASSWORD)
    ADMIN_BOOTSTRAP_PASSWORD = ADMIN_PASSWORD or secrets.token_urlsafe(24)

    # CORS: strict in production, localhost defaults in development.
    _origins_raw = _env("ALLOWED_ORIGINS", "")
    if _origins_raw:
        if _origins_raw == "*" and _is_production():
            raise RuntimeError(
                "[SECURITY] ALLOWED_ORIGINS cannot be '*' in production. Set explicit domains."
            )
        ALLOWED_ORIGINS = [o.strip() for o in _origins_raw.split(",") if o.strip()]
    else:
        if _is_production():
            raise RuntimeError("[SECURITY] ALLOWED_ORIGINS is required in production.")
        ALLOWED_ORIGINS = [
            "http://localhost:3000",
            "http://localhost:5000",
            "http://127.0.0.1:5000",
        ]

    WS_PING_INTERVAL = 25
    WS_PING_TIMEOUT = 10

    @staticmethod
    def is_production() -> bool:
        return _is_production()

    @classmethod
    def secured_callback_url(cls, base_url: str | None = None) -> str:
        """Append callback token to callback URL for request authentication."""
        url = (base_url or cls.MPESA_CALLBACK_URL or "").strip().rstrip("/")
        if not url:
            return ""
        if "token=" not in url:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}token={cls.MPESA_CALLBACK_SECRET}"
        return url

    @classmethod
    def secured_b2c_result_url(cls) -> str:
        return cls.secured_callback_url(cls.MPESA_B2C_RESULT_URL)

    @classmethod
    def secured_b2c_timeout_url(cls) -> str:
        return cls.secured_callback_url(cls.MPESA_B2C_TIMEOUT_URL)

    @classmethod
    def validate_production_config(cls) -> None:
        """Extra runtime checks to prevent insecure production startup."""
        if not cls.is_production():
            return
        if cls.MPESA_MOCK_MODE:
            raise RuntimeError("[SECURITY] MPESA_MOCK_MODE must be false in production.")
        if _is_localhost_url(cls.MPESA_CALLBACK_URL):
            raise RuntimeError(
                "[SECURITY] MPESA_CALLBACK_URL cannot use localhost in production. Use public HTTPS URL."
            )
        if _is_localhost_url(cls.MPESA_REFERRAL_CALLBACK_URL):
            raise RuntimeError(
                "[SECURITY] MPESA_REFERRAL_CALLBACK_URL cannot use localhost in production. Use public HTTPS URL."
            )
        if cls.AUTO_DISTRIBUTOR_PAYOUT:
            _required_env("MPESA_B2C_RESULT_URL")
            _required_env("MPESA_B2C_TIMEOUT_URL")
            _required_env("MPESA_B2C_SHORTCODE")
            _required_env("MPESA_B2C_INITIATOR_NAME")
            _required_env("MPESA_B2C_SECURITY_CREDENTIAL")
        _required_env("SECRET_KEY")
        _required_env("JWT_SECRET_KEY")
        _required_env("MPESA_PASSKEY")
        _required_env("MPESA_CALLBACK_SECRET")

