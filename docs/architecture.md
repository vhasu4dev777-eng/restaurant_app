# Architecture

## Decisions

| Area | Decision |
| --- | --- |
| Restaurant web app | Static HTML/CSS/ES modules served by Backend 1. This keeps the first slice runnable without a frontend build tool while preserving a clean API boundary for a later React migration. |
| Backend 1 | FastAPI on port 8001. Owns restaurant identity, approval workflow, menu, orders, profile, hours, revenue, reviews, notifications, and WebSockets. |
| Backend 2 | FastAPI on port 8002. Owns delivery-partner handoff notifications. It consumes an authenticated internal event when Backend 1 marks an order ready. |
| Database | One SQLite database in `services/shared/restaurant.db` for local development. Production migration target is PostgreSQL with the same relational contract. |
| Authentication | Restaurant users receive an HMAC-signed bearer token. The shared auth boundary is isolated in `security.py` so it can be replaced by the platform auth service without changing domain routes. |
| Real-time updates | Backend 1 broadcasts domain events over `/ws/restaurants/{restaurant_id}`. Events include an entity, action, and resource payload so customer, delivery, and admin clients can consume the same updates. |
| Server connectivity | `BACKEND2_URL`, `INTERNAL_SERVICE_TOKEN`, `SHARED_DB_PATH`, and `APP_SECRET` are environment-configurable. The UI accepts a QR payload containing `serverUrl` and token values. |

## Integration rules

1. Every mutation is persisted before its WebSocket event is broadcast.
2. Order transitions are checked against an allow-list and recorded in `order_status_history`.
3. A ready-for-pickup transition is idempotent. Backend 1 sends a single notification event key to Backend 2; a duplicate is stored once.
4. Money is stored as integer cents. Percent discounts are stored as numeric values and applied at read time.
5. The restaurant owner is the tenant boundary for all restaurant routes. Admin routes are role-gated.
6. The database schema is intentionally backend-neutral so Backend 2 can read the same order and delivery notification records.

## Risks and follow-ups

- SQLite is suitable for local development and a single-node demo; production needs PostgreSQL, migrations, connection pooling, and an outbox/queue for cross-service delivery.
- The current signed token is a local compatibility layer. It must be replaced with the platform's common authentication issuer before production.
- Image URLs are represented as metadata in this slice. Production needs object storage, virus scanning, and signed upload URLs.
- WebSocket membership is process-local. Production needs a shared pub/sub layer for multiple Backend 1 instances.


