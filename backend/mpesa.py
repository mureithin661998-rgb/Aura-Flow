import base64
import hashlib
import hmac
import logging
import time
from datetime import datetime

import httpx

from config import Config

logger = logging.getLogger(__name__)

SANDBOX_BASE = "https://sandbox.safaricom.co.ke"
PROD_BASE = "https://api.safaricom.co.ke"

_token_cache: dict = {"token": None, "expires_at": 0}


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


def initiate_stk_push(phone: str, amount: int, account_ref: str, description: str) -> dict:
    """Send STK push. Raises on failure. Returns Safaricom response dict."""
    shortcode = Config.MPESA_SHORTCODE
    passkey = Config.MPESA_PASSKEY
    callback_url = Config.MPESA_CALLBACK_URL

    if not all([Config.MPESA_CONSUMER_KEY, Config.MPESA_CONSUMER_SECRET, passkey, callback_url]):
        # Development mock
        logger.warning("M-Pesa not fully configured — returning mock STK response")
        return {
            "MerchantRequestID": f"MOCK-{account_ref[:8]}",
            "CheckoutRequestID": f"ws_CO_MOCK_{account_ref[:10]}",
            "ResponseCode": "0",
            "ResponseDescription": "Success. Request accepted for processing",
            "CustomerMessage": "Success. Request accepted for processing",
            "_mock": True,
        }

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
