# ADR: Restaurant Application Platform Architecture

- **Status:** Proposed
- **Date:** 2026-12-17
- **Scope:** Restaurant application, Backend 1, Backend 2, shared platform integration

## Decision

Use a TypeScript web frontend, two FastAPI services, one PostgreSQL cluster with schema/role ownership, OIDC-based common authentication, and Redis-backed event delivery. Backend 1 is the system of record for restaurants, menus, customer orders, restaurant order state, reviews, and restaurant-facing settlement views. Backend 2 owns delivery partners, delivery assignment, and pickup execution.

The database is shared as infrastructure, not as an unrestricted shared model: each backend owns its schemas and migrations. Cross-domain changes use versioned REST APIs and integration events. No backend writes another backend's tables directly.

## Recommended stack

| Area | Recommendation | Boundary / rationale |
|---|---|---|
| Frontend | React + TypeScript + Vite; React Router; TanStack Query; component library with accessible forms/tables; WebSocket client for invalidation | Restaurant web dashboard is a separately deployable static app. REST remains the source for reads; WebSockets push small, versioned update notifications and trigger refetches. |
| Backend 1 | Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, Alembic; port **8001** | Modules: restaurant onboarding/documents, profile, menu/customisations, availability/hours, orders/status, reviews, notifications, revenue/settlements. Generate and publish OpenAPI. |
| Backend 2 | Python 3.12+, FastAPI using the same platform libraries; default port **8002** | Modules: delivery partner, availability, assignment, pickup, delivery status. Keep it independently deployable even if initially maintained in the same repository. |
| Shared database | PostgreSQL; UTC timestamps; `numeric` for money; transactional constraints; JSONB only for bounded, schema-versioned customisation data | One managed PostgreSQL cluster, separate schemas and least-privilege roles per backend. Use an immutable order/settlement history and soft-delete/audit fields where business history matters. |
| Cache/eventing | Redis for short-lived cache, WebSocket fan-out, and durable-enough Streams for integration events; PostgreSQL transactional outbox in Backend 1 | Write the business transaction and outbox record atomically. Consumers use consumer groups, event versions, retries, and idempotency keys. Redis is not the source of truth. |
| Authentication | Common OIDC provider; Authorization Code + PKCE for the frontend; JWT access tokens validated by issuer, audience, expiry, and JWKS | Shared identity; application roles/restaurant membership are enforced by Backend 1. Suggested roles: `restaurant_owner`, `restaurant_manager`, `restaurant_staff`, `admin`. Never trust a restaurant ID supplied by the client without checking membership. |
| Files and images | S3-compatible object storage; MinIO locally and managed object storage in production | Store only metadata and object keys in PostgreSQL. Use signed upload/download URLs, MIME/size validation, and malware scanning for submitted documents. |

## Integration contracts

- REST base paths are versioned (`/api/v1/...`); errors use one documented envelope and include a correlation ID.
- Backend 1 emits `order.ready_for_pickup.v1` after the restaurant marks an order ready. Backend 2 acknowledges/assigns a partner and emits `delivery.assignment.updated.v1` and subsequent pickup/delivery events.
- Event payloads contain an event ID, type, version, occurred-at timestamp, aggregate ID, actor/service, correlation ID, and minimal data. Consumers must tolerate duplicates and reordering.
- Order transitions are validated by a state machine in Backend 1. Each transition records actor, time, previous state, new state, and optional reason. Backend 2 cannot directly change restaurant-owned order history.
- A failed or delayed event does not lose the order: an outbox worker retries, and an operator/admin replay path is required.

## WebSockets and live updates

Backend 1 exposes an authenticated channel such as `wss://.../ws/restaurants/{restaurant_id}/orders`. The server authorizes the restaurant membership from the token, sends compact events (`order.created`, `order.updated`, `menu.updated`, `approval.updated`), and supports ping/pong, reconnect, and a last-seen event/version. The frontend refetches authoritative REST data after receiving a notification. Redis fan-out allows multiple Backend 1 instances; polling is the degraded fallback when a socket is unavailable.

## QR and configurable server connectivity

The app reads its API base URL from environment/configuration and can also accept a QR pairing payload. The QR must contain only a short-lived, signed configuration or one-time pairing token, for example `server_id`, HTTPS `api_base_url`, expiry, nonce, and key ID. The client validates signature, expiry, allowed host/scheme, and the server health/version endpoint before saving configuration. Do not put passwords, access tokens, database URLs, or permanent secrets in the QR. Pairing must be revocable and auditable; provide manual URL entry as an accessibility and recovery path.

## Local development orchestration

Use Docker Compose for `frontend`, `backend1`, `backend2`, `postgres`, `redis`, `oidc`, and `minio`, with health checks, named volumes, service-name DNS, and a single documented bootstrap command. Backend containers run migrations explicitly before the API is considered ready. Seed only synthetic development data. Use separate environment files for local/test and never commit credentials. Expose frontend, 8001, and 8002 to the host; keep PostgreSQL, Redis, OIDC, and object storage on the Compose network unless debugging requires temporary access.

## Deployment boundaries

- Put TLS termination, HTTP routing, rate limits, and WebSocket upgrade handling at an ingress/API gateway.
- Deploy the frontend as static assets behind a CDN. Deploy Backend 1 and Backend 2 as separate containers with independent scaling, health checks, logs, and service accounts.
- Keep Backend 2 private to the platform network except for explicitly required partner callbacks. Backend 1 is the public API for restaurant clients; neither backend exposes the database publicly.
- Run PostgreSQL, Redis, and object storage as managed services in production where possible. Backups, point-in-time recovery, retention, and restore drills are platform responsibilities.
- CI must run unit, API-contract, migration, integration, and WebSocket tests. Use expand/contract migrations and deploy schema changes before code that consumes them. Promote immutable images through environments.

## Assumptions

1. The platform provides, or will provide, an OIDC-compatible common authentication service and an admin identity for approval workflows.
2. Backend 1 uses port 8001 and Backend 2 uses port 8002 locally; production routing is host/path based rather than port-dependent.
3. “One shared database” means one PostgreSQL cluster, not unrestricted cross-service table access.
4. Customer ordering, payment capture, and delivery tracking may be implemented by other applications; Backend 1 receives their authenticated order events or API calls.
5. Restaurant documents, menu images, and other binaries do not need transactional storage inside PostgreSQL.
6. Delivery assignment and notifications can be eventually consistent for seconds, while order transitions and financial records require transactional correctness.

## Principal risks and mitigations

| Risk | Mitigation |
|---|---|
| Shared database creates hidden coupling | Schema ownership, separate roles, migration review, API/event integration, and no cross-service writes. |
| Duplicate, delayed, or lost integration events | Transactional outbox, Redis Streams consumer groups, retries/dead-letter handling, idempotency keys, replay tooling, and reconciliation jobs. |
| WebSocket disconnects or multi-instance fan-out errors | Redis fan-out, reconnect with backoff, last-seen version, REST resync, and metrics for connection age/lag. |
| Tenant or role escalation | OIDC validation at every backend, server-side membership checks, database constraints, audit logs, and negative authorization tests. |
| Incorrect money/settlement history | Decimal arithmetic, immutable ledger entries, explicit commission rules, idempotent payment references, reconciliation, and no floating-point amounts. |
| QR pairing exposes an internal or malicious server | Signed short-lived payloads, HTTPS/host allowlist, health/version verification, revocation, user confirmation, and no secrets in QR data. |
| Documents/images introduce security or cost exposure | Signed object URLs, size/type limits, malware scanning, lifecycle policies, and access audit logs. |
| Backend 1 becomes a monolith that blocks Backend 2 | Keep domain modules, events, and ownership boundaries explicit; test contracts independently; allow separate release cadence. |

## Acceptance criteria for the first implementation

- Restaurant registration creates an OIDC identity and a Backend 1 restaurant record in `pending_review` state; admin approval is auditable.
- A menu/order change is committed once, produces an outbox event, and is visible through REST plus WebSocket notification without direct frontend database access.
- `ready_for_pickup` reliably reaches Backend 2 and a partner assignment update returns to Backend 1 with duplicate-safe processing.
- Local Compose startup provides all dependencies with documented health checks and repeatable migrations.
- Contract, authorization, reconnect/resync, migration, and settlement tests run in CI.

## References

- [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html)
- [FastAPI WebSockets](https://fastapi.tiangolo.com/advanced/websockets/)
- [Docker Compose networking](https://docs.docker.com/compose/how-tos/networking/)

