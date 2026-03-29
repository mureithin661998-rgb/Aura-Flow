# M-Pesa Daraja STK Push Setup

## Overview

This guide documents the Daraja STK Push configuration used by Shopkeeper Bot.

## Environment Variables

Store credentials in `.env` only. Do not commit secrets.

```env
MPESA_CONSUMER_KEY=your_consumer_key
MPESA_CONSUMER_SECRET=your_consumer_secret
MPESA_ENVIRONMENT=sandbox
MPESA_SHORTCODE=174379
MPESA_PASSKEY=your_passkey
MPESA_CALLBACK_SECRET=your_callback_secret
MPESA_CALLBACK_URL=https://your-domain.com/api/premium/callback
MPESA_REFERRAL_CALLBACK_URL=https://your-domain.com/payments/callback
MPESA_MOCK_MODE=false
```

## Get Daraja Credentials

1. Go to [https://developer.safaricom.co.ke](https://developer.safaricom.co.ke).
2. Create or sign in to your account.
3. Create a Daraja app.
4. Copy Consumer Key, Consumer Secret, Shortcode, and Passkey.

## Backend Integration Points

- `backend/config.py` reads and validates payment settings.
- `backend/mpesa.py` handles token generation and STK push requests.
- `backend/mpesa_security.py` validates callback signatures.

Key functions in `backend/mpesa.py`:

- `is_mpesa_configured()` validates required credentials.
- `is_mock_mode_enabled()` reports whether mock mode is active.
- `initiate_stk_push()` sends the STK request.
- `normalize_phone()` converts phone format to `2547XXXXXXXX`.

## STK Push Example

```python
from mpesa import initiate_stk_push, normalize_phone

phone = normalize_phone("+254 712 345 678")

response = initiate_stk_push(
    phone=phone,
    amount=20,
    account_ref="USER_123",
    description="Premium unlock",
)
```

## Callback Payload Shape

```json
{
  "Body": {
    "stkCallback": {
      "CheckoutRequestID": "...",
      "ResultCode": 0,
      "ResultDesc": "The service request has been processed successfully.",
      "CallbackMetadata": {
        "Item": [
          { "Name": "Amount", "Value": 20.0 },
          { "Name": "MpesaReceiptNumber", "Value": "LIZ7410ABC12" },
          { "Name": "PhoneNumber", "Value": 254712345678 }
        ]
      }
    }
  }
}
```

## Testing Modes

### Development Mock Mode

Set `MPESA_MOCK_MODE=true` to simulate payment without real API calls.

### Sandbox

1. Set `MPESA_MOCK_MODE=false`.
2. Use sandbox credentials.
3. Use callback URLs reachable from Safaricom (for local testing, use ngrok).

### Production

1. Set `MPESA_ENVIRONMENT=production`.
2. Set `MPESA_MOCK_MODE=false`.
3. Use live credentials.
4. Use public HTTPS callback URLs.

## Error Handling

If credentials are missing with mock mode disabled, `initiate_stk_push()` raises `PaymentUnavailableError`.

Network failures from Daraja should be handled as retryable errors.

## Security Checklist

Do:

- Keep secrets in environment variables.
- Use HTTPS callback URLs.
- Validate callback signatures.
- Rotate credentials regularly.

Do not:

- Hardcode credentials.
- Commit `.env`.
- Log secrets.

## Troubleshooting

| Problem | Solution |
| --- | --- |
| Invalid credentials | Verify consumer key and secret values in `.env`. |
| Shortcode error | Ensure shortcode matches your Safaricom account. |
| Timestamp error | Verify server clock is correct. |
| No callback received | Verify callback URL is public and HTTPS. |
| Phone format error | Normalize with `normalize_phone()` before request. |

## Support

- [Safaricom Developer Portal](https://developer.safaricom.co.ke)
- [Daraja Documentation](https://developer.safaricom.co.ke/documentation)
- [Safaricom Status](https://status.safaricom.co.ke)
