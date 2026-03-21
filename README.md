# Shopkeeper Bot 🏪

A production-ready multi-business POS and management system for Kenyan small businesses.
Supports **Chemist**, **Hardware**, **Mini-mart**, and **Wine & Spirits** shops.

## Features

| Module | Description |
|--------|-------------|
| 🔐 Auth | JWT + bcrypt, multi-device sessions |
| 🏪 Multi-shop | Unlimited shops per account, fully isolated data |
| 💰 POS / Sales | Product search, cart, cash / M-Pesa / credit |
| 📦 Stock | Inventory with expiry tracking, low-stock alerts, restock history |
| 📋 Debts | Customer credit tracking with partial payments |
| 📊 Profit Reports | Daily breakdown, top products, STK-push locked (KES 20/day) |
| 🔔 Notifications | Real-time alerts: out-of-stock, expiry, outstanding debts |
| 📱 Mobile-first | Responsive UI that works on any phone browser |

## Quick Start

### 1. Clone & enter directory
```bash
cd shopkeeper-bot
```

### 2. Create a Python virtual environment
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Configure environment
```bash
copy .env.example .env   # Windows
# cp .env.example .env   # macOS/Linux
```
Edit `.env` and set your M-Pesa credentials (optional — app runs in mock mode without them).

### 5. Run the server
```bash
cd backend
python app.py
```

Open **http://localhost:5000** in your browser.

---

## Project Structure

```
shopkeeper-bot/
├── backend/
│   ├── app.py              ← Flask app entry point
│   ├── config.py           ← Environment configuration
│   ├── database.py         ← SQLite schema & helpers
│   ├── auth.py             ← JWT + bcrypt helpers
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
│   ├── index.html          ← Login / Register
│   ├── dashboard.html      ← Shop selector
│   ├── pos.html            ← Point of Sale
│   ├── stock.html          ← Inventory management
│   ├── debts.html          ← Debt tracker
│   ├── reports.html        ← Profit reports (STK-locked)
│   ├── css/style.css
│   └── js/
│       ├── app.js          ← Shared API client & utilities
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
|--------|------|-------------|
| POST | `/api/register` | Create account |
| POST | `/api/login` | Login, returns JWT |
| POST | `/api/logout` | Invalidate session |
| GET  | `/api/me` | Current user info |

### Shops
| Method | Path | Description |
|--------|------|-------------|
| GET/POST | `/api/shops` | List / create shops |
| GET/PUT/DELETE | `/api/shops/<id>` | Shop detail |

### Stock
| Method | Path | Description |
|--------|------|-------------|
| GET/POST | `/api/shops/<id>/stock` | List / add products |
| PUT/DELETE | `/api/shops/<id>/stock/<pid>` | Update / delete product |
| POST | `/api/shops/<id>/stock/<pid>/restock` | Add stock |

### Sales
| Method | Path | Description |
|--------|------|-------------|
| POST/GET | `/api/shops/<id>/sales` | Record / list sales |
| GET | `/api/shops/<id>/sales/<sale_id>` | Sale detail |

### Debts
| Method | Path | Description |
|--------|------|-------------|
| GET/POST | `/api/shops/<id>/debts` | List / record debt |
| POST | `/api/shops/<id>/debts/<did>/pay` | Record payment |
| DELETE | `/api/shops/<id>/debts/<did>` | Remove debt |

### Profit Reports (STK-locked)
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/shops/<id>/profit` | Daily summary (402 if today is locked) |
| POST | `/api/shops/<id>/profit/unlock` | Initiate KES 20 STK push |
| POST | `/api/shops/<id>/profit/callback` | Daraja callback |

### Notifications
| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/shops/<id>/notifications` | All active alerts |
| GET | `/api/shops/<id>/summary` | Daily sales summary |

## M-Pesa Setup

1. Register at https://developer.safaricom.co.ke
2. Create a Daraja app and get Consumer Key + Secret
3. Set a public HTTPS callback URL (use [ngrok](https://ngrok.com) for local dev)
4. Add credentials to `.env`

Without credentials, the app uses **mock mode** — STK pushes are auto-approved instantly.

## Production Deployment

```bash
gunicorn -w 1 -k geventwebsocket.gunicorn.workers.GeventWebSocketWorker \
  -b 0.0.0.0:8000 "app:create_app()[0]"
```

> Use `-w 1` with SocketIO to avoid session isolation issues. Scale using Redis adapter for multi-worker setups.

## License

MIT © 2024 Morris
