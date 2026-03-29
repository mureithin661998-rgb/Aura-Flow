# Shopkeeper Bot

A production-ready multi-business POS and management system for Kenyan small businesses.
Supports **Chemist**, **Hardware**, **Mini-mart**, and **Wine & Spirits** shops.

## Features

| Module | Description |
| ------ | ----------- |
| 🔐 Auth | JWT + bcrypt, multi-device sessions |
| 🏪 Multi-shop | Unlimited shops per account, fully isolated data |
| 💰 POS / Sales | Product search, cart, cash / M-Pesa / credit |
| 📦 Stock | Inventory with expiry tracking, low-stock alerts, restock history |
| 📋 Debts | Customer credit tracking with partial payments |
| 📊 Profit Reports | Daily breakdown, top products, STK-push locked (KES 20/day) |
| 🧭 Admin Dashboard | Admin login, KPI cards, users/payments/referrals/earnings tables |
| 🤝 Referral Tracking | Distributor cash commissions + shopkeeper free-day rewards |
| 🔔 Notifications | Real-time alerts: out-of-stock, expiry, outstanding debts |
| 📱 Mobile-first | Responsive UI that works on any phone browser |

## Quick Start

### 1. Clone And Enter Directory

```bash
cd shopkeeper-bot
```

### 2. Create A Python Virtual Environment

```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure Environment

```bash
copy .env.example .env   # Windows
# cp .env.example .env   # macOS/Linux
```

Edit `.env` and set your M-Pesa credentials if needed. The app can run in mock mode without them.

For production deployment, use `.env.production.example` as your source template and keep local `.env` for development only.

### 5. Run The Server

```bash
cd backend
python app.py
```

Open [http://localhost:5000](http://localhost:5000) in your browser.

---

## Project Structure

```text
shopkeeper-bot/
├── backend/
│   ├── app.py              ← Flask app entry point
│   ├── config.py           ← Environment configuration
│   ├── database.py         ← SQLite schema and helpers
│   ├── auth.py             ← JWT and bcrypt helpers
│   ├── mpesa.py            ← Safaricom Daraja STK Push
│   └── routes/
│       ├── auth_routes.py
│       ├── shop_routes.py
│       ├── stock_routes.py
│       ├── sales_routes.py
│       ├── debt_routes.py
│       ├── profit_routes.py
│       └── notification_routes.py
├── frontend/
│   ├── index.html          ← Login and Register
│   ├── dashboard.html      ← Shop selector
│   ├── admin-login.html    ← Admin login page
│   ├── admin-dashboard.html← Admin dashboard page
│   ├── pos.html            ← Point of Sale
│   ├── stock.html          ← Inventory management
│   ├── debts.html          ← Debt tracker
│   ├── reports.html        ← Profit reports (STK-locked)
│   ├── css/style.css
│   ├── css/admin.css
│   └── js/
│       ├── app.js          ← Shared API client and utilities
│       ├── admin.js
│       ├── pos.js
│       ├── stock.js
│       ├── debts.js
│       └── reports.js
├── requirements.txt
├── .env.example
└── README.md
```

## API Endpoints

### Auth

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/api/register` | Create account |
| POST | `/api/login` | Login, returns JWT |
| POST | `/api/logout` | Invalidate session |
| GET | `/api/me` | Current user info |

### Admin

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/admin/login` | Admin login with email/password |
| GET | `/admin/dashboard` | KPI cards: daily/weekly/monthly earnings, users, referrals, commissions |
| GET | `/admin/users` | Paginated users list |
| GET | `/admin/payments` | Paginated referral payments list |
| GET | `/admin/referrals` | Paginated referral rewards log |
| GET | `/admin/earnings` | Paginated distributor commission list |

### Shops

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET/POST | `/api/shops` | List or create shops |
| GET/PUT/DELETE | `/api/shops/<id>` | Shop detail |

### Stock

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET/POST | `/api/shops/<id>/stock` | List or add products |
| PUT/DELETE | `/api/shops/<id>/stock/<pid>` | Update or delete product |
| POST | `/api/shops/<id>/stock/<pid>/restock` | Add stock |

### Sales

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST/GET | `/api/shops/<id>/sales` | Record or list sales |
| GET | `/api/shops/<id>/sales/<sale_id>` | Sale detail |

### Debts

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET/POST | `/api/shops/<id>/debts` | List or record debt |
| POST | `/api/shops/<id>/debts/<did>/pay` | Record payment |
| DELETE | `/api/shops/<id>/debts/<did>` | Remove debt |
| POST | `/api/debts/add` | Add debt, supports natural language command |
| POST | `/api/debts/pay` | Pay debt, supports partial payment and natural language command |
| GET | `/api/debts` | Madeni dashboard, reminders, and grouped aging buckets |
| GET | `/api/customers/<name>` | Customer debt and payment history with risk flags |

### Profit Reports (STK-Locked)

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET | `/api/shops/<id>/profit` | Daily summary, returns 402 if today is locked |
| POST | `/api/shops/<id>/profit/unlock` | Initiate KES 20 STK push |
| POST | `/api/shops/<id>/profit/callback` | Daraja callback |

### Referral Payments (M-Pesa)

| Method | Path | Description |
| ------ | ---- | ----------- |
| POST | `/payments/initiate` | Initiate KES 20 STK push for referred user subscription |
| POST | `/payments/callback` | Daraja callback for referral payment settlement |

### Notifications

| Method | Path | Description |
| ------ | ---- | ----------- |
| GET | `/api/shops/<id>/notifications` | All active alerts |
| GET | `/api/shops/<id>/summary` | Daily sales summary |

## M-Pesa Setup

1. Register at [https://developer.safaricom.co.ke](https://developer.safaricom.co.ke).
2. Create a Daraja app and get Consumer Key and Secret.
3. Set a public HTTPS callback URL. Use [ngrok](https://ngrok.com) for local development if needed.
4. Add credentials to `.env`.

Without credentials, the app uses **mock mode** and STK pushes are auto-approved instantly.

## Production Deployment

```bash
gunicorn -w 1 -k geventwebsocket.gunicorn.workers.GeventWebSocketWorker \
  -b 0.0.0.0:8000 "app:create_app()[0]"
```

> Use `-w 1` with SocketIO to avoid session isolation issues. Scale using a Redis adapter for multi-worker setups.

## Madeni QA Smoke Test

With the backend running, execute:

```bash
python qa-archive/qa_madeni_api_test.py
```

This validates:

- natural-language debt add (`Add debt John 4500 ...`, `John deni 5000`)
- partial payment (`John amelipa 2000`)
- dashboard response (`GET /api/debts`)
- customer history (`GET /api/customers/John`)

## Combined Regression Runner

To run both the Daraja payment regression check and the Madeni debt regression check in one command:

```powershell
.\qa-archive\qa_regression.ps1
```

Optional parameters:

```powershell
.\qa-archive\qa_regression.ps1 -BaseUrl "http://127.0.0.1:5000" -PythonCommand "python"
```

## License

MIT © 2024 Morris
