import base64
import logging
import time
from datetime import datetime

import httpx

from config import Config

logger = logging.getLogger(__name__)

SANDBOX_BASE = "https://sandbox.safaricom.co.ke"
PROD_BASE = "https://api.safaricom.co.ke"

_token_cache: dict = {"token": None, "expires_at": 0}

_PLACEHOLDER_VALUES = {
    "",
    "your_consumer_key_here",
    "your_consumer_secret_here",
    "your_passkey_here",
    "changeme",
    "change-me",
}


class PaymentUnavailableError(Exception):
    """Raised when Daraja credentials are missing and mock mode is disabled."""


def _base_url() -> str:
    return PROD_BASE if Config.is_production() else SANDBOX_BASE


def _get_access_token() -> str:
    now = time.time()
    if _token_cache["token"] and _token_cache["expires_at"] > now + 30:
        return _token_cache["token"]

    credentials = base64.b64encode(
        f"{Config.MPESA_CONSUMER_KEY}:{Config.MPESA_CONSUMER_SECRET}".encode()
    ).decode()

    resp = httpx.get(
        f"{_base_url()}/oauth/v1/generate?grant_type=client_credentials",
        headers={"Authorization": f"Basic {credentials}"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    token = data["access_token"]
    expires_in = int(data.get("expires_in", 3600))
    _token_cache["token"] = token
    _token_cache["expires_at"] = now + expires_in
    return token


def _generate_password(shortcode: str, passkey: str, timestamp: str) -> str:
    raw = f"{shortcode}{passkey}{timestamp}"
    return base64.b64encode(raw.encode()).decode()


def is_mock_mode_enabled() -> bool:
    return bool(Config.MPESA_MOCK_MODE)


def _is_real_secret(value: str | None) -> bool:
    normalized = (value or "").strip().lower()
    return normalized not in _PLACEHOLDER_VALUES


def is_mpesa_configured() -> bool:
    # Treat default placeholder values as not configured so local mock mode is usable.
    return all([
        _is_real_secret(Config.MPESA_CONSUMER_KEY),
        _is_real_secret(Config.MPESA_CONSUMER_SECRET),
        _is_real_secret(Config.MPESA_PASSKEY),
        bool((Config.MPESA_CALLBACK_URL or "").strip()),
    ])


def is_mpesa_b2c_configured() -> bool:
    return all([
        _is_real_secret(Config.MPESA_CONSUMER_KEY),
        _is_real_secret(Config.MPESA_CONSUMER_SECRET),
        bool((Config.MPESA_B2C_SHORTCODE or "").strip()),
        bool((Config.MPESA_B2C_INITIATOR_NAME or "").strip()),
        _is_real_secret(Config.MPESA_B2C_SECURITY_CREDENTIAL),
        bool((Config.MPESA_B2C_RESULT_URL or "").strip()),
        bool((Config.MPESA_B2C_TIMEOUT_URL or "").strip()),
    ])


def initiate_stk_push(
    phone: str,
    amount: int,
    account_ref: str,
    description: str,
    callback_url_override: str | None = None,
) -> dict:
    """Send STK push. Raises on failure. Returns Safaricom response dict."""
    shortcode = Config.MPESA_SHORTCODE
    passkey = Config.MPESA_PASSKEY
    # secured_callback_url() appends ?token=<MPESA_CALLBACK_SECRET> so
    # Safaricom echoes the secret back on every notification, enabling
    # mpesa_security.validate_mpesa_callback() to reject forgeries.
    callback_url = Config.secured_callback_url(callback_url_override)

    if not is_mpesa_configured():
        if is_mock_mode_enabled():
            logger.warning("M-Pesa not fully configured — returning mock STK response")
            return {
                "MerchantRequestID": f"MOCK-{account_ref[:8]}",
                "CheckoutRequestID": f"ws_CO_MOCK_{account_ref[:10]}",
                "ResponseCode": "0",
                "ResponseDescription": "Success. Request accepted for processing",
                "CustomerMessage": "Success. Request accepted for processing",
                "_mock": True,
            }
        raise PaymentUnavailableError("Daraja credentials are missing")

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    password = _generate_password(shortcode, passkey, timestamp)
    token = _get_access_token()

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": timestamp,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": amount,
        "PartyA": phone,
        "PartyB": shortcode,
        "PhoneNumber": phone,
        "CallBackURL": callback_url,
        "AccountReference": account_ref[:12],
        "TransactionDesc": description[:13],
    }

    resp = httpx.post(
        f"{_base_url()}/mpesa/stkpush/v1/processrequest",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def normalize_phone(phone: str) -> str:
    """Normalize Kenyan phone to 2547XXXXXXXX format."""
    phone = str(phone).strip().replace(" ", "").replace("-", "")
    if phone.startswith("+"):
        phone = phone[1:]
    if phone.startswith("07") or phone.startswith("01"):
        phone = "254" + phone[1:]
    if not phone.startswith("254") or len(phone) != 12:
        raise ValueError(f"Invalid Kenyan phone number: {phone}")
    return phone


def initiate_b2c_payout(
    phone: str,
    amount: int,
    account_ref: str,
    remarks: str = "Referral Reward",
) -> dict:
    """Send B2C payout request to M-Pesa Daraja."""
    normalized_phone = normalize_phone(phone)

    if not is_mpesa_b2c_configured():
        if is_mock_mode_enabled():
            logger.warning("M-Pesa B2C not fully configured - returning mock payout response")
            return {
                "ConversationID": f"MOCK-C2B-{account_ref[:10]}",
                "OriginatorConversationID": f"MOCK-ORG-{account_ref[:10]}",
                "ResponseCode": "0",
                "ResponseDescription": "Accept the service request successfully.",
                "_mock": True,
            }
        raise PaymentUnavailableError("Daraja B2C credentials are missing")

    token = _get_access_token()
    payload = {
        "InitiatorName": Config.MPESA_B2C_INITIATOR_NAME,
        "SecurityCredential": Config.MPESA_B2C_SECURITY_CREDENTIAL,
        "CommandID": Config.MPESA_B2C_COMMAND_ID,
        "Amount": int(amount),
        "PartyA": Config.MPESA_B2C_SHORTCODE,
        "PartyB": normalized_phone,
        "Remarks": remarks[:100],
        "QueueTimeOutURL": Config.secured_b2c_timeout_url(),
        "ResultURL": Config.secured_b2c_result_url(),
        "Occasion": account_ref[:100],
    }

    resp = httpx.post(
        f"{_base_url()}/mpesa/b2c/v1/paymentrequest",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()
