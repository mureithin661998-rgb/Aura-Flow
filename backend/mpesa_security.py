"""M-Pesa callback authentication.

This project requires callback requests to include a valid signature header.
We verify HMAC-SHA256 over the raw request body using MPESA_CALLBACK_SECRET.

Accepted signature headers:
1. X-Daraja-Signature
2. X-Mpesa-Signature

The callback URL token (?token=<secret>) is still validated as a secondary
check when present, but signature header validation is mandatory.
"""

import hashlib
import hmac
import logging

from flask import request

from config import Config

logger = logging.getLogger(__name__)


def validate_mpesa_callback() -> bool:
    """
    Authenticate an incoming M-Pesa callback request.

    A valid signature header is mandatory. Requests with no signature header
    or invalid signature are rejected.
    """
    expected = (Config.MPESA_CALLBACK_SECRET or "").strip()

    if not expected:
        logger.error("MPESA_CALLBACK_SECRET missing; callback validation cannot proceed")
        return False

    signature = (
        request.headers.get("X-Daraja-Signature", "").strip()
        or request.headers.get("X-Mpesa-Signature", "").strip()
    )
    if not signature:
        logger.warning("M-Pesa callback rejected: missing signature header")
        return False

    body = request.get_data()
    expected_sig = hmac.new(expected.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not _safe_compare(signature, expected_sig):
        logger.warning("M-Pesa callback rejected: invalid signature")
        return False

    # Secondary check: token from callback URL when provided.
    token = request.args.get("token", "").strip()
    if token and not _safe_compare(token, expected):
        logger.warning("M-Pesa callback rejected: callback token mismatch")
        return False

    return True


def _safe_compare(a: str, b: str) -> bool:
    """Constant-time string comparison to prevent timing-oracle attacks."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
