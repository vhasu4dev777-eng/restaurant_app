# Restaurant Application: API/Data Contract Review

Status: implementation baseline for Backend 1 (restaurant/menu/order domain) and Backend 2 (delivery)

## 1. Contract conventions

- **Database:** PostgreSQL; UUID primary keys; `timestamptz` in UTC; money as integer minor units (`*_minor`) plus `currency` (ISO-4217).
- **API:** REST under `/api/v1`; JSON request/response; ISO-8601 timestamps; pagination uses opaque `next_cursor`.
- **Identity:** the common authentication service owns users, credentials, refresh tokens and sessions. Backend 1 consumes the authenticated `user_id` and role claims; it must not create a second password store.
- **Restaurant tenancy:** every restaurant-domain row is scoped by `restaurant_id` where applicable. A user may have multiple restaurant memberships.
- **Response envelope:** success `{ "data": ..., "meta": { ... } }`; failure `{ "error": { "code": "...", "message": "...", "details": {} }, "request_id": "..." }`.
- **Headers:** `Authorization: Bearer <token>`, `X-Request-Id` (propagated or generated), and `Idempotency-Key` on retried mutations.
- **Visibility:** draft menu changes are private; only published/active records are customer-visible. Order snapshots are immutable and are the source of truth for historical price/name/customisation values.

## 2. Relational schema outline

All tables have `created_at`, `updated_at` unless stated otherwise. Foreign keys use `ON DELETE RESTRICT` for business records and soft deletion (`deleted_at`) for user-visible records.

### Identity, membership and restaurant onboarding

```text
restaurants
  id uuid pk
  legal_name text not null
  display_name text not null
  slug text not null unique
  tax_id text null
  phone text null
  email text null
  address jsonb not null                 -- line1, line2, city, region, postal_code, country
  geo_point geography(Point,4326) null
  timezone text not null
  currency char(3) not null
  status text not null                   -- draft|pending_review|approved|rejected|suspended|closed
  rejection_reason text null
  approved_at timestamptz null
  approved_by uuid null                  -- common user id
  deleted_at timestamptz null

restaurant_memberships
  id uuid pk
  restaurant_id uuid fk restaurants
  user_id uuid not null                  -- common auth user id
  role text not null                     -- owner|manager|staff
  status text not null                   -- invited|active|revoked
  unique (restaurant_id, user_id)

restaurant_registration_requests
  id uuid pk
  restaurant_id uuid fk restaurants unique
  submitted_by uuid not null
  submitted_at timestamptz null
  reviewed_at timestamptz null
  reviewed_by uuid null
  decision text null                     -- pending|approved|rejected
  decision_reason text null
  version int not null default 1

restaurant_documents
  id uuid pk
  restaurant_id uuid fk restaurants
  document_type text not null            -- licence|tax_certificate|identity|bank_proof|other
  storage_key text not null              -- object-storage key, never a public path
  file_name text not null
  content_type text not null
  checksum_sha256 char(64) not null
  status text not null                   -- submitted|verified|rejected|expired
  expires_at timestamptz null
  rejection_reason text null
  verified_at timestamptz null
  verified_by uuid null
  unique (restaurant_id, document_type, checksum_sha256)

restaurant_bank_accounts
  id uuid pk
  restaurant_id uuid fk restaurants
  provider_token text not null            -- tokenised account data; no raw account number
  account_holder_name text not null
  last4 char(4) null
  status text not null                    -- pending|verified|disabled
  is_default boolean not null default false
  verified_at timestamptz null
```

Indexes/constraints: unique active `slug`; one default bank account per restaurant (partial unique index); a restaurant may be `approved` only when required documents and a verified payout account exist. Registration submission is append-only in the audit trail.

### Profile, operating hours and availability

```text
restaurant_profiles
  restaurant_id uuid pk fk restaurants
  description text null
  logo_storage_key text null
  cover_storage_key text null
  contact_phone text null
  contact_email text null
  service_radius_meters int null
  preparation_buffer_minutes int not null default 0

restaurant_hours
  id uuid pk
  restaurant_id uuid fk restaurants
  day_of_week smallint not null          -- 0=Sunday..6=Saturday
  opens_at time not null
  closes_at time not null
  closes_next_day boolean not null default false
  is_closed boolean not null default false
  unique (restaurant_id, day_of_week, opens_at)

restaurant_special_hours
  id uuid pk
  restaurant_id uuid fk restaurants
  service_date date not null
  is_closed boolean not null default false
  opens_at time null
  closes_at time null
  reason text null
  unique (restaurant_id, service_date)

restaurant_presence
  restaurant_id uuid pk fk restaurants
  mode text not null                    -- online|offline|busy
  reason text null
  changed_by uuid not null
  changed_at timestamptz not null
  version bigint not null default 0
```

Hours are interpreted in `restaurants.timezone`; special hours override recurring hours. `online` is an explicit operational state, not inferred from login. Backend 1 must reject new orders when not approved, offline, outside service hours, or suspended.

### Menu, categories and customisations

```text
menus
  id uuid pk
  restaurant_id uuid fk restaurants
  name text not null
  description text null
  status text not null                   -- draft|published|archived
  version int not null default 1
  published_at timestamptz null
  unique (restaurant_id, name)

menu_categories
  id uuid pk
  menu_id uuid fk menus
  name text not null
  description text null
  sort_order int not null default 0
  is_active boolean not null default true
  unique (menu_id, name)

menu_items
  id uuid pk
  restaurant_id uuid fk restaurants
  category_id uuid fk menu_categories
  name text not null
  description text null
  item_type text not null                -- food|beverage|addon
  price_minor bigint not null check (price_minor >= 0)
  currency char(3) not null
  discount_type text null                -- percent|fixed
  discount_value numeric(10,2) null
  tax_rate numeric(5,2) null
  is_available boolean not null default true
  stock_count int null
  preparation_time_minutes int not null default 0
  sort_order int not null default 0
  status text not null                   -- draft|active|archived
  version bigint not null default 1
  deleted_at timestamptz null

menu_item_images
  id uuid pk
  item_id uuid fk menu_items
  storage_key text not null
  alt_text text null
  sort_order int not null default 0
  is_primary boolean not null default false

customisation_groups
  id uuid pk
  restaurant_id uuid fk restaurants
  name text not null
  min_selections int not null default 0
  max_selections int not null
  is_required boolean not null default false
  status text not null                   -- active|archived

customisation_options
  id uuid pk
  group_id uuid fk customisation_groups
  name text not null
  price_delta_minor bigint not null default 0
  is_available boolean not null default true
  sort_order int not null default 0

menu_item_customisation_groups
  item_id uuid fk menu_items
  group_id uuid fk customisation_groups
  sort_order int not null default 0
  primary key (item_id, group_id)
```

The item response includes `effective_price_minor` calculated from the stored base price and discount. The order service validates item availability and customisation bounds in one transaction; it never trusts client totals.

### Orders, state transitions and pickup

```text
orders
  id uuid pk
  order_number text not null unique
  restaurant_id uuid fk restaurants
  customer_id uuid not null                  -- common user id
  status text not null                       -- placed|accepted|preparing|ready_for_pickup|picked_up|completed|rejected|cancelled
  rejection_reason text null
  cancellation_reason text null
  currency char(3) not null
  subtotal_minor bigint not null
  discount_minor bigint not null default 0
  tax_minor bigint not null default 0
  delivery_fee_minor bigint not null default 0
  total_minor bigint not null
  estimated_ready_at timestamptz null
  accepted_at timestamptz null
  ready_at timestamptz null
  completed_at timestamptz null
  version bigint not null default 1

order_items
  id uuid pk
  order_id uuid fk orders
  menu_item_id uuid null fk menu_items
  item_name_snapshot text not null
  unit_price_minor bigint not null
  quantity int not null check (quantity > 0)
  discount_minor bigint not null default 0
  line_total_minor bigint not null
  customisations jsonb not null default '[]'    -- option ids and name/price snapshots

order_status_history
  id uuid pk
  order_id uuid fk orders
  from_status text null
  to_status text not null
  actor_type text not null                    -- restaurant|customer|delivery|system|admin
  actor_id uuid null
  reason text null
  metadata jsonb not null default '{}'
  occurred_at timestamptz not null
  unique (order_id, to_status, occurred_at)

pickup_tasks
  id uuid pk
  order_id uuid fk orders unique
  delivery_order_id uuid null                 -- Backend 2 identifier
  partner_id uuid null                        -- Backend 2 identifier
  status text not null                        -- awaiting_assignment|assigned|arrived|handed_over|failed|cancelled
  pickup_code_hash text null
  ready_notified_at timestamptz null
  picked_up_at timestamptz null
  version bigint not null default 1

order_events
  id uuid pk
  aggregate_type text not null                -- order|menu_item|restaurant
  aggregate_id uuid not null
  event_type text not null
  event_version bigint not null
  occurred_at timestamptz not null
  payload jsonb not null
  published_at timestamptz null
  unique (aggregate_type, aggregate_id, event_version)
```

Allowed restaurant transitions:

```text
placed -> accepted | rejected
accepted -> preparing | rejected
preparing -> ready_for_pickup
ready_for_pickup -> picked_up
picked_up -> completed
```

`cancelled` is allowed from `placed` or `accepted` only when policy permits and must include a reason. Backend 1 cannot transition an order backward or directly to `completed`. Backend 2 owns delivery assignment and may report `picked_up`; Backend 1 remains authoritative for restaurant preparation states.

### Money, settlements, reviews and notifications

```text
restaurant_ledger_entries
  id uuid pk
  restaurant_id uuid fk restaurants
  order_id uuid null fk orders
  entry_type text not null                 -- sale|commission|tax|refund|adjustment|payout
  direction text not null                  -- credit|debit
  amount_minor bigint not null check (amount_minor >= 0)
  currency char(3) not null
  reference text not null unique
  occurred_at timestamptz not null

settlements
  id uuid pk
  restaurant_id uuid fk restaurants
  period_start date not null
  period_end date not null
  gross_minor bigint not null
  commission_minor bigint not null
  adjustments_minor bigint not null default 0
  net_minor bigint not null
  currency char(3) not null
  status text not null                      -- pending|processing|paid|failed|held
  provider_reference text null
  paid_at timestamptz null
  unique (restaurant_id, period_start, period_end)

reviews
  id uuid pk
  order_id uuid fk orders unique
  restaurant_id uuid fk restaurants
  customer_id uuid not null
  rating smallint not null check (rating between 1 and 5)
  comment text null
  response text null
  responded_by uuid null
  responded_at timestamptz null
  status text not null                       -- visible|hidden|flagged

notifications
  id uuid pk
  recipient_user_id uuid not null
  restaurant_id uuid null fk restaurants
  type text not null                         -- order|approval|settlement|review|system
  title text not null
  body text not null
  data jsonb not null default '{}'
  read_at timestamptz null
  created_at timestamptz not null

audit_log
  id uuid pk
  actor_user_id uuid null
  restaurant_id uuid null
  action text not null
  entity_type text not null
  entity_id uuid null
  before jsonb null
  after jsonb null
  request_id text not null
  occurred_at timestamptz not null
```

Ledger entries are immutable and double-entry-compatible by reference. Settlement totals are derived from captured ledger entries, never from a mutable order total. Reviews are accepted only for a completed order belonging to the customer.

## 3. REST contract

Authentication endpoints are owned by the common auth service. Backend 1 exposes restaurant-domain endpoints after token validation.

### Auth, registration and approval

```text
POST /api/v1/restaurants
  body: { legal_name, display_name, phone, email, address, timezone, currency }
  -> 201 { data: { restaurant, membership, next_action } }

GET  /api/v1/restaurants/{restaurant_id}
PATCH /api/v1/restaurants/{restaurant_id}
  body: mutable profile fields; requires If-Match: "<version>"

POST /api/v1/restaurants/{restaurant_id}/registration/submit
  body: { document_ids: [], bank_account_id }
  -> 202 { data: { status: "pending_review" } }

GET  /api/v1/restaurants/{restaurant_id}/registration
GET  /api/v1/restaurants/{restaurant_id}/documents
POST /api/v1/restaurants/{restaurant_id}/documents
  multipart metadata + object-storage upload reference
DELETE /api/v1/restaurants/{restaurant_id}/documents/{document_id}

GET  /api/v1/admin/restaurants?status=pending_review
POST /api/v1/admin/restaurants/{restaurant_id}/approval
  body: { decision: "approved"|"rejected", reason? }
```

Only admin claims may approve/reject. The restaurant receives an approval notification and an `restaurant.approval_changed` event.

### Menu management

```text
GET  /api/v1/restaurants/{restaurant_id}/menus?status=...
POST /api/v1/restaurants/{restaurant_id}/menus
PATCH /api/v1/restaurants/{restaurant_id}/menus/{menu_id}
POST /api/v1/restaurants/{restaurant_id}/menus/{menu_id}/publish

POST /api/v1/menus/{menu_id}/categories
PATCH /api/v1/categories/{category_id}
DELETE /api/v1/categories/{category_id}

POST /api/v1/categories/{category_id}/items
GET  /api/v1/categories/{category_id}/items
PATCH /api/v1/items/{item_id}
DELETE /api/v1/items/{item_id}
POST /api/v1/items/{item_id}/availability
  body: { is_available, stock_count? }
POST /api/v1/items/{item_id}/images
DELETE /api/v1/items/{item_id}/images/{image_id}

POST /api/v1/restaurants/{restaurant_id}/customisation-groups
PATCH /api/v1/customisation-groups/{group_id}
POST /api/v1/customisation-groups/{group_id}/options
PATCH /api/v1/customisation-options/{option_id}
```

Menu mutation responses include `version`, `updated_at`, and the changed resource. Publishing emits `menu.published` with a complete menu version so customer-facing consumers can invalidate/rebuild their cache.

### Orders and pickup

```text
GET  /api/v1/restaurants/{restaurant_id}/orders?status=&from=&to=&cursor=
GET  /api/v1/restaurants/{restaurant_id}/orders/{order_id}
POST /api/v1/restaurants/{restaurant_id}/orders/{order_id}/accept
  body: { estimated_preparation_minutes }
POST /api/v1/restaurants/{restaurant_id}/orders/{order_id}/reject
  body: { reason }
POST /api/v1/restaurants/{restaurant_id}/orders/{order_id}/status
  body: { to_status, reason?, expected_version }
POST /api/v1/restaurants/{restaurant_id}/orders/{order_id}/ready
  body: { pickup_notes? }
PATCH /api/v1/restaurants/{restaurant_id}/orders/{order_id}/preparation-time
  body: { estimated_preparation_minutes, expected_version }

GET  /api/v1/restaurants/{restaurant_id}/pickup-tasks?status=
POST /api/v1/orders/{order_id}/pickup/confirm-handover
  body: { pickup_code, expected_version }
```

Accept creates/updates `estimated_ready_at` and publishes a Backend 2 readiness notification only after the order reaches `ready_for_pickup`. Rejecting or cancelling an order emits a cancellation event so delivery can close any pending task.

### Operations, finance, reviews and notifications

```text
GET   /api/v1/restaurants/{restaurant_id}/hours
PUT   /api/v1/restaurants/{restaurant_id}/hours
PUT   /api/v1/restaurants/{restaurant_id}/special-hours/{date}
GET   /api/v1/restaurants/{restaurant_id}/presence
PUT   /api/v1/restaurants/{restaurant_id}/presence
  body: { mode: "online"|"offline"|"busy", reason? }

GET /api/v1/restaurants/{restaurant_id}/revenue?from=&to=
GET /api/v1/restaurants/{restaurant_id}/ledger?cursor=
GET /api/v1/restaurants/{restaurant_id}/settlements?status=&cursor=

GET  /api/v1/restaurants/{restaurant_id}/reviews?rating=&cursor=
POST /api/v1/reviews/{review_id}/response
  body: { response }

GET  /api/v1/notifications?unread_only=&cursor=
POST /api/v1/notifications/{notification_id}/read
POST /api/v1/notifications/read-all
```

`PUT` for hours/presence is a full replacement or explicitly versioned state update; the response returns the authoritative server state. Finance endpoints are read-only for restaurant users.

## 4. WebSocket and event contract

Endpoint: `GET /api/v1/ws` with the auth bearer token during handshake. The server authorizes subscriptions from membership claims.

Client messages:

```json
{ "type": "subscribe", "channels": ["restaurant:{restaurant_id}:orders", "restaurant:{restaurant_id}:menu"] }
{ "type": "ack", "event_id": "uuid" }
{ "type": "resume", "last_event_id": "opaque-cursor" }
```

Server event envelope:

```json
{
  "event_id": "uuid",
  "event_type": "order.status_changed",
  "aggregate_type": "order",
  "aggregate_id": "uuid",
  "aggregate_version": 7,
  "occurred_at": "2026-12-17T09:00:00Z",
  "restaurant_id": "uuid",
  "data": { "order_id": "uuid", "from_status": "preparing", "to_status": "ready_for_pickup" }
}
```

Minimum events:

```text
restaurant.approval_changed
restaurant.profile_changed
restaurant.presence_changed
menu.published
menu.item_changed
order.created
order.accepted
order.rejected
order.status_changed
order.preparation_time_changed
order.cancelled
pickup.assigned
pickup.partner_arrived
pickup.handed_over
settlement.status_changed
review.created
notification.created
```

WebSockets are a low-latency projection, not the source of truth. Clients must reconnect with `resume`, tolerate duplicate/out-of-order events, and refetch the REST resource when a gap or version conflict is detected. Event payloads contain no secrets or raw payment/bank data.

## 5. Backend 2 readiness contract

Backend 1 is the producer for restaurant readiness. The preferred transport is an internal authenticated event bus/outbox; the fallback is an idempotent internal REST endpoint:

```text
POST http://backend-2/internal/v1/delivery-orders/{order_id}/restaurant-ready
Headers: X-Internal-Service: backend-1, X-Event-Id: <event_id>, X-Signature: <HMAC>
Body:
{
  "event_id": "uuid",
  "order_id": "uuid",
  "order_number": "string",
  "restaurant_id": "uuid",
  "restaurant": { "name": "string", "address": {}, "geo_point": {} },
  "pickup_code": "string",
  "ready_at": "timestamp",
  "notes": "string|null"
}
```

Backend 2 must return `202` when accepted, `200` for a duplicate event already applied, `409` for an order-state conflict, and retryable `5xx` for transient failure. It must never receive customer PII beyond what delivery policy requires. Backend 1 retries with exponential backoff and a dead-letter state, while keeping the order `ready_for_pickup`; an operator can replay the outbox event.

Backend 2 may call:

```text
POST /api/v1/internal/orders/{order_id}/pickup-events
  body: { event_id, status: "assigned"|"arrived"|"picked_up"|"failed", partner_id, occurred_at, metadata }
```

Internal calls require service-to-service authentication, timestamped signatures, replay protection and allow-listed network/service identities.

## 6. Idempotency, concurrency and eventing rules

1. **Idempotency:** every client mutation that can be retried accepts `Idempotency-Key`. Store `(actor_user_id, route, key, request_hash, response, expires_at)` with a unique constraint. Same key plus a different request body returns `409`; same key/body returns the original response.
2. **Order commands:** lock the order row (`SELECT ... FOR UPDATE`) and check `expected_version` plus the transition matrix in one transaction. Increment `orders.version` exactly once per accepted transition. A stale version returns `409 ORDER_VERSION_CONFLICT` with the current order.
3. **Menu/profile updates:** support `If-Match: "<version>"` or `expected_version`; never silently last-write-wins for prices, availability, hours, or presence.
4. **Outbox:** write the domain mutation, audit record, and `order_events`/outbox record in the same database transaction. A publisher marks records delivered only after the broker/WebSocket fan-out or Backend 2 acknowledgement. At-least-once delivery is expected; consumers deduplicate by `event_id` and order by `(aggregate_id, aggregate_version)`.
5. **Exactly-once effects:** ledger entries use a unique business `reference`; readiness uses the order's `ready` transition/event id; notification creation uses `(recipient_user_id, event_id, type)` uniqueness. Retries must not create duplicate payouts, pickup tasks or notifications.
6. **Ordering:** one aggregate has one monotonic version stream. Consumers may receive events out of order; they must buffer/refetch when `aggregate_version` is greater than the next expected version.
7. **No cross-service database writes:** Backend 2 does not update Backend 1 tables directly. Shared database access, if unavoidable during migration, is read-only outside the owning service and must be removed after the internal contract is live.
8. **Cache invalidation:** publish menu/profile/availability changes after commit. Customer and restaurant clients treat event data as a hint and refetch the resource; order totals always come from the order snapshot.
9. **Audit/security:** log actor, role, request id, source service, before/after values and reason for approvals, price changes, availability changes, order rejection/cancellation and settlement adjustments. Redact tokens, document contents and payment credentials.
10. **Retries and dead letters:** retry only network errors, timeouts and `5xx` with bounded exponential backoff and jitter. Do not retry validation/auth/terminal `4xx`. Expose failed outbox deliveries and replay controls to admins.

## 7. Minimum integration test matrix

- registration with missing/expired/rejected documents; approval and rejection notification;
- membership authorization across two restaurants and admin-only approval;
- publish menu, then price/availability/customisation change propagation;
- concurrent accept/reject and concurrent status updates with stale versions;
- duplicate order commands, duplicate Backend 2 readiness event, and out-of-order delivery events;
- offline/outside-hours order rejection and presence recovery;
- settlement reconciliation from ledger, refund/commission adjustment, and duplicate payout prevention;
- WebSocket reconnect/resume, event gap refetch, duplicate event handling and permission revocation.

