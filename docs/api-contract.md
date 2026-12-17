# API Contract

Base URL: `http://localhost:8001/api`

Authentication uses `Authorization: Bearer <token>` for restaurant routes. Successful mutations return the updated resource and emit a WebSocket event of the form:

```json
{
  "event": "menu.item.updated",
  "restaurantId": 1,
  "resourceId": 12,
  "payload": {}
}
```

## Auth and onboarding

- `POST /auth/register` → `{ email, password, restaurantName, phone }` → restaurant in `pending` approval state.
- `POST /auth/login` → `{ email, password }` → `{ token, restaurant }`.
- `GET /restaurant/me` → profile, approval status, online status.
- `PATCH /restaurant/me` → profile fields.
- `GET /restaurant/documents`; `POST /restaurant/documents` → document metadata and review status.
- `POST /admin/restaurants/{id}/approval` → `{ status: approved|rejected, rejectionReason? }` (admin only).

## Menu

- `GET|POST /restaurant/categories`
- `PATCH|DELETE /restaurant/categories/{id}`
- `GET|POST /restaurant/menu-items`
- `PATCH|DELETE /restaurant/menu-items/{id}`

Menu items accept `name`, `description`, `categoryId`, `priceCents`, `discountPercent`, `imageUrl`, `customisations`, and `isAvailable`.

## Orders

- `GET /restaurant/orders?status=`
- `POST /restaurant/orders/{id}/accept`
- `POST /restaurant/orders/{id}/reject` with `{ reason }`
- `POST /restaurant/orders/{id}/prep-time` with `{ prepMinutes }`
- `POST /restaurant/orders/{id}/status` with `{ status }`
- `POST /restaurant/orders/{id}/ready` (also notifies Backend 2)
- `GET /restaurant/orders/{id}/history`

Allowed flow: `placed → accepted → preparing → ready → picked_up`, with `placed → rejected` and `accepted|preparing → cancelled` as exception paths.

## Operations and finance

- `GET|PUT /restaurant/hours`
- `PATCH /restaurant/online-status` with `{ isOnline }`
- `GET /restaurant/dashboard`
- `GET /restaurant/reviews`
- `GET /restaurant/notifications`; `POST /restaurant/notifications/{id}/read`
- `GET /restaurant/settlements`

## Internal delivery handoff

Backend 1 calls Backend 2:

`POST http://localhost:8002/internal/orders/{orderId}/ready` with `X-Internal-Token` and `{ restaurantId, pickupCode, estimatedReadyAt }`.

Backend 2 stores an idempotent `order.ready_for_pickup` delivery notification in the shared database.


