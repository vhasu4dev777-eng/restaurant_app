# Food App Restaurant Platform

Restaurant-facing application for the Food App. The repository contains the restaurant web application, Backend 1 (restaurant/menu/order APIs on port 8001), Backend 2 (delivery-partner handoff on port 8002), and the shared SQLite schema used for local development.

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r services\backend1\requirements.txt

# terminal 1
$env:BACKEND2_URL = "http://127.0.0.1:8002"
uvicorn services.backend2.app.main:app --port 8002 --reload

# terminal 2
$env:BACKEND2_URL = "http://127.0.0.1:8002"
uvicorn services.backend1.app.main:app --port 8001 --reload
```

Open <http://127.0.0.1:8001>. The browser application is served by Backend 1, so the API and WebSocket origin stay aligned during local development.

## Current vertical slice

- Restaurant registration and login with signed bearer tokens.
- Restaurant profile, operating hours, online/offline state, document submission, and admin approval endpoint.
- Categories and menu items with prices, discounts, descriptions, image URLs, customisations, and availability.
- Order board with accept/reject, preparation-time updates, ready-for-pickup handoff, and status history.
- WebSocket event stream for menu, restaurant, and order changes.
- Revenue summary, settlement history, reviews, and notifications endpoints.
- Backend 1 → Backend 2 internal notification for ready-for-pickup orders.
- Configurable server endpoint and QR payload parsing in the frontend.

See [docs/architecture.md](docs/architecture.md), [docs/api-contract.md](docs/api-contract.md), and [docs/daily-progress.md](docs/daily-progress.md) for the coordination decisions and current delivery status.

## Validation

```powershell
python -m unittest discover -s tests -p "test_*.py"
```


