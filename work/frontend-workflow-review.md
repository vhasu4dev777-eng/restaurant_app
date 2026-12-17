# Restaurant Frontend / Workflow Review

## Purpose and review scope

This document defines the restaurant-facing frontend workflow for the food-app platform. It is intended to guide the first implementation and align the restaurant frontend with the shared authentication service, shared database, Backend 1 (restaurant/menu/order APIs), Backend 2 (delivery partner APIs), WebSockets, and the customer application.

The restaurant application should optimize for three things:

1. A restaurant can become operational only after its account and submitted documents are approved.
2. Staff can see the current order queue and move an order through valid states with minimal interruption.
3. Menu, availability, operating hours, and order changes are reflected consistently across restaurant, customer, and delivery applications.

The frontend should treat server state as authoritative. Optimistic UI may be used for low-risk presentation changes, but order transitions, approval status, pricing, settlement values, and availability must be confirmed by the API/WebSocket event before being shown as final.

## Primary users and permissions

The initial product can use one restaurant account with role-based permissions, while keeping the permission model extensible for future staff roles.

| Role | Main capabilities | Restricted capabilities |
| --- | --- | --- |
| Restaurant owner/admin | Register, submit documents, view approval status, edit restaurant profile, manage menu/categories/customisations, manage operating hours and online status, accept/reject orders, update preparation time and order status, view revenue/settlements, view reviews and notifications, invite/manage staff when available | Cannot approve its own restaurant or alter platform commission/settlement records |
| Restaurant manager | View/edit operational profile, menu, hours, availability, orders, preparation times, reviews, notifications | No ownership transfer, billing/settlement configuration, or staff administration unless explicitly granted |
| Restaurant order staff | View order board, accept/reject permitted orders, update preparation and ready statuses, coordinate pickup | No document, profile, price, settlement, or role-management access |
| Read-only/auditor (optional) | View orders, menu, profile, and settlement history | No mutations |
| Platform admin (outside this frontend) | Review documents, approve/reject/suspend restaurants, resolve operational disputes | Should not be represented as a restaurant navigation item |

Permission checks should exist in both route guards and API enforcement. Hiding a control is not a security boundary. When a user's role changes or a session expires, the frontend should refresh permissions and gracefully downgrade/redirect rather than leaving stale controls active.

## Application shell and navigation

### Authentication and onboarding shell

Unauthenticated routes:

- `/login`
- `/register`
- `/forgot-password`
- `/reset-password`
- `/verify-email` (if required by the shared authentication service)

Authenticated but not approved routes:

- `/onboarding/restaurant-details`
- `/onboarding/documents`
- `/onboarding/review`
- `/onboarding/status`

Authenticated operational routes:

- `/dashboard`
- `/orders`
- `/orders/:orderId`
- `/menu`
- `/menu/items/new`
- `/menu/items/:itemId/edit`
- `/menu/categories`
- `/menu/customisations`
- `/restaurant/profile`
- `/restaurant/hours`
- `/restaurant/status`
- `/finance/revenue`
- `/finance/settlements`
- `/reviews`
- `/notifications`
- `/settings`

Recommended desktop shell:

- Persistent left navigation with grouped sections: Overview, Operations, Menu, Restaurant, Finance, Customer feedback, Settings.
- Top bar with restaurant selector (if multi-restaurant access is later supported), online/offline toggle, unread notifications, connection indicator, and account menu.
- Main content area with a consistent page title, primary action, contextual filters, and a visible breadcrumb on detail flows.
- On narrow screens, collapse the left navigation into a drawer and keep order actions reachable from a sticky bottom/action area.

Navigation visibility should be permission-aware. An unavailable page should produce a clear `403` state, not a blank screen. A restaurant that is pending, rejected, or suspended should be routed to the relevant status view with only allowed onboarding/support actions visible.

## Screen and workflow map

### 1. Login, registration, and account recovery

#### Login

Fields:

- Email or phone, according to the shared auth contract.
- Password.
- Remember this device (only if supported by the auth policy).

States:

- Initial form.
- Submitting/disabled controls.
- Invalid credentials.
- Account unverified.
- Account disabled/suspended.
- Network/service unavailable.
- Successful authentication with routing based on restaurant approval status.

After login, route as follows:

```text
No restaurant profile -> restaurant-details
Documents incomplete -> documents/review
Pending approval -> status
Rejected -> status with correction path
Approved and online/offline -> dashboard
Suspended -> status with support path
```

#### Registration

Use a short account step followed by restaurant onboarding rather than one very long form.

Account fields: owner name, email/phone, password, confirm password, terms consent.

Restaurant fields: legal/display name, cuisine/category, address, service area or coordinates, contact phone, tax/business identifiers where required, and default operating hours.

Document fields: document type, document number if applicable, file upload, expiry date if applicable, and optional notes.

Allow save-and-resume for onboarding if the backend supports a draft status. Show a progress indicator and preserve completed data after validation errors.

### 2. Approval and document workflow

The status page is the source of truth for what the restaurant can do.

Document list columns/cards:

- Document type.
- File name or preview.
- Submitted at.
- Expiry date.
- Review status: Not submitted, Submitted, Under review, Approved, Rejected, Expired.
- Rejection reason and correction action.

Approval states:

- `draft`: onboarding is incomplete; show a checklist and Continue action.
- `submitted`: documents are awaiting review; lock submitted values or clearly label changes as a resubmission.
- `under_review`: show timestamp and expected next action without inventing a deadline.
- `approved`: unlock operational dashboard and show a success confirmation.
- `rejected`: show field/document-specific reasons, required corrections, and Resubmit action.
- `suspended`: block operational mutations, retain read-only evidence, and provide support contact.

The frontend must not infer approval from an uploaded file. Approval is a server/admin state. Re-uploads should preserve the previous review history where the API supports it.

### 3. Restaurant dashboard

The dashboard is an operational summary, not a duplicate order board.

Recommended content:

- Current online/offline status with the reason or schedule context.
- New, active, ready-for-pickup, and completed order counts.
- Revenue summary for the selected period, clearly labelled gross/net/commission where applicable.
- Menu alerts: unavailable items, missing images, incomplete descriptions, expiring documents.
- Recent order activity.
- Recent notifications and unresolved review/support items.

Use explicit data freshness labels when data is not live. Display a connection banner if real-time updates are unavailable and offer Retry/Refresh.

### 4. Menu management

Menu navigation should support three levels without making the user lose context:

```text
Menu
├── Items
├── Categories
└── Customisations
```

#### Items list

Recommended columns:

- Item name and thumbnail.
- Category.
- Base price.
- Discount or effective price.
- Availability toggle/status.
- Customisations count.
- Last updated.
- Overflow actions: Edit, Duplicate, Delete.

Filters/search: free text, category, availability, active/inactive, discount present, and incomplete content.

Bulk actions should be deferred until individual item mutation and audit behavior are stable. If bulk availability is implemented, require a confirmation summary.

#### Item form

Fields:

- Name.
- Short description and optional detailed description.
- Category.
- One or more images with a declared primary image.
- Base price and currency.
- Optional discount type/value and validity window.
- Tax/service-fee configuration only if owned by the restaurant API contract; otherwise render the server-computed result read-only.
- Availability.
- Preparation-time estimate if item-level timing is supported.
- Customisation groups and required/optional rules.

The form should show an order-preview price summary: base price, discount, and final customer-facing price. Never calculate a different payable price than the backend without a clear contract and shared rounding rules.

Image UX: validate file type and size before upload, show upload progress, support retry/remove, identify the primary image, and avoid losing already uploaded images when another upload fails.

#### Categories and customisations

Categories need create, rename, reorder if supported, archive, and delete behaviors. Do not allow deletion without handling assigned items; offer reassign, archive, or block deletion with a clear explanation.

Customisation groups need name, selection rule (single/multiple), min/max selections, option name, price delta, availability, and display order. Validation must prevent impossible rules such as min greater than max or a required group with zero active options.

### 5. Restaurant profile, hours, and online status

Profile sections:

- Public identity: name, logo, cover image, cuisine, description, contact details.
- Address/service area: structured address and map/coordinates if supported.
- Compliance: read-only approval state and document links.
- Customer-facing settings: minimum order, delivery/pickup support, and lead time only if included in the contract.

Operating hours should support each weekday, closed days, multiple intervals for split shifts, timezone display, holiday overrides, and validation that intervals do not overlap. The frontend should show the effective next opening/closing time.

Online/offline behavior:

- Online means the restaurant is accepting new orders according to server policy.
- Offline can be manual, scheduled, or forced by the platform; show the source of the state.
- Going offline should require a reason or duration only if the backend contract requires it.
- A manual offline change must not cancel existing accepted orders; show active orders separately.
- If the API rejects an online transition (for example, missing hours or incomplete menu), explain the server reason and link to the correction.

### 6. Order board and order detail

The order board is the highest-frequency screen and should be usable with keyboard, mouse, touch, and a noisy/bright kitchen environment in mind.

Recommended board columns:

1. New / Awaiting action
2. Accepted / Preparing
3. Ready for pickup
4. Handover / Picked up
5. Completed
6. Rejected / Cancelled (collapsed or separate history view)

The exact columns should follow the shared order state machine, not a frontend-only vocabulary. A typical state contract is:

```text
PENDING -> ACCEPTED -> PREPARING -> READY_FOR_PICKUP -> HANDED_TO_DELIVERY -> COMPLETED
    \-> REJECTED
PENDING/ACCEPTED/PREPARING -> CANCELLED (according to server policy)
```

Every transition needs:

- Actor and timestamp.
- Current state and allowed next states.
- Optional reason or preparation-time data where required.
- Server confirmation.
- An audit/event entry visible in order detail.

Order card content:

- Human-readable order number and relative time plus exact timestamp on hover/focus.
- Customer display name or privacy-safe identifier.
- Items, quantities, customisations, notes, allergies/prominent dietary notes where the API permits.
- Total and payment state.
- Delivery/pickup mode.
- Current preparation estimate.
- Delivery partner assignment/readiness when available.
- Primary next action and overflow actions.

Order detail should provide a stable timeline, itemized totals, customer/delivery information permitted by privacy policy, transition controls, reject/cancel reason selection, preparation time editor, and pickup coordination status.

Avoid drag-and-drop as the only way to change a state. A drag action may be a convenience, but each card must expose a labeled action menu/button that works on keyboard and touch.

### 7. Real-time order UX

Use WebSockets for order-created, order-updated, order-cancelled, delivery-partner-assigned, pickup-requested, and connection-status events. REST/API fetch remains the initial load and recovery mechanism.

Client behavior:

- Subscribe only after authentication and restaurant context are known.
- Scope subscriptions to the authorized restaurant, never to a client-supplied arbitrary ID.
- Deduplicate events by event ID/version and ignore stale versions.
- Apply events idempotently; a reconnect must not duplicate cards or notifications.
- Reconcile with a REST refetch after reconnect, after an out-of-order event, and after a mutation conflict.
- Show a visible `Live`, `Reconnecting`, or `Offline` indicator with last successful sync time.
- Do not silently claim that an order is accepted until the mutation response/event confirms it.
- Keep a non-blocking toast for background updates and an in-context highlight/badge on the changed card.
- Play a short, accessible notification sound only for new actionable orders when the user has enabled it and browser audio policy permits it; always provide a visual and screen-reader announcement.
- Allow marking an order notification as acknowledged without changing the order state.

Conflict handling:

- If another staff member changes an order first, reject the stale action, refresh the card, and explain the new state.
- If a customer/platform cancellation arrives while the restaurant is acting, show the authoritative final state and preserve the attempted-action message in the activity log.
- If WebSockets fail, keep polling or manual refresh as a documented fallback with a warning that live updates may be delayed.

### 8. Finance, reviews, and notifications

Finance pages should distinguish:

- Gross order value.
- Discounts funded by restaurant versus platform where applicable.
- Taxes/fees.
- Platform commission.
- Adjustments/refunds.
- Net earnings.
- Settlement status, payout date, and reference.

Use server-provided currency and rounding. Settlement history should be filterable by date, status, and reference, with an empty state that explains when the first settlement will appear.

Reviews should list rating, comment, order/date context allowed by policy, response status, and a response form if replies are supported. Prevent accidental submission of a blank response and show character limits.

Notifications should include category, read/unread, timestamp, deep link, and retention/pagination behavior. Marking as read is separate from resolving an operational item.

## Common table, list, and form states

Every data screen should define these states before implementation:

| State | Required UX |
| --- | --- |
| Loading | Skeleton matching the eventual layout; avoid flashing an empty state |
| Loaded with data | Stable columns/actions, current filter/sort shown, pagination or infinite-scroll status |
| Loaded empty | Explain why it is empty and provide a relevant action; distinguish “no records” from “no results for filters” |
| Error | Human-readable error, retry, and support/correlation reference if available |
| Offline/stale | Preserve last safe data, show stale timestamp and available retry/refresh action |
| Unauthorized | Route or component-level permission message; do not expose mutation controls |
| Partially loaded | Render independent sections with local loading/error states where safe |
| Mutating | Disable only the affected control, show progress, prevent duplicate submission |
| Conflict | Explain that the record changed elsewhere and offer refresh/review |
| Deleted/archived | Remove or mark the row after confirmed server response; provide undo only when the API supports safe restoration |

Tables should support responsive conversion to cards, horizontal scrolling only when necessary, sticky headers for long lists, accessible sort labels, pagination state in the URL where practical, and a clear reset-filters action. Destructive actions require confirmation with the object name and consequence; deleting a menu item should warn about dependent orders/customisations according to server rules.

## Validation and error handling

Validation should be shared with backend contracts but remain friendly at the point of entry.

General rules:

- Validate required fields, length, character constraints, numeric ranges, currency precision, date/timezone correctness, and cross-field relationships.
- Validate on blur for obvious field errors and on submit for the full form; do not show errors before a user has interacted unless the form was submitted.
- Keep server validation errors mapped to the relevant field when possible; show a summary at the top for screen-reader and keyboard users.
- Preserve entered values after a failed request.
- Distinguish validation errors (fix input), authorization errors (not permitted), conflicts (record changed), rate limits, and service/network failures.
- Use `aria-describedby` for field guidance and errors, and focus the first invalid field or error summary after submit.

Important rules:

- Price and discount must be non-negative; percentage discounts must be within the contract range; fixed discounts cannot exceed the base price unless explicitly supported.
- Discount start/end must use the restaurant/platform timezone and end cannot precede start.
- Preparation time must be a positive value within the server-supported range.
- Hours cannot overlap; overnight hours must follow one explicit representation agreed in the API contract.
- Required customisation groups must have enough active options for their min/max rules.
- Document expiry dates cannot be silently accepted when the document type requires one.
- File uploads must validate MIME/type, size, count, image dimensions if required, and upload completion before form submission.
- Order rejection requires a reason when policy requires it; customer-facing text should be safe and non-sensitive.

## Accessibility and inclusive operations

Target WCAG 2.2 AA for core workflows, with special attention to the order board.

- Full keyboard operation for navigation, forms, tables, dialogs, menus, toggles, and order transitions.
- Visible focus indicator and logical focus order; return focus to the trigger after closing dialogs.
- Semantic headings, landmarks, labels, table headers, and button names.
- Do not communicate status by color alone. Pair availability and order states with text/icon/shape.
- Minimum contrast and a layout that remains usable at 200% zoom and on narrow viewports.
- Live-region announcements for new orders, status changes, errors, and connection changes without repeatedly announcing unchanged content.
- Respect reduced-motion preferences; do not rely on flashing or animation for urgency.
- Provide accessible alternatives to drag-and-drop, hover-only details, and sound alerts.
- Use plain language, localized date/time/currency formatting, and explicit timezone labels where cross-region staff may operate.
- Ensure large touch targets for kitchen/tablet use and avoid placing destructive actions beside frequent status actions without separation.
- Test with keyboard-only navigation and at least one screen reader in addition to automated checks.

## Cross-application integration contract to confirm before implementation

Coordinate with the other developers on these items before building screens that depend on them:

- Shared auth token/session format, refresh behavior, restaurant identity claims, roles, and logout propagation.
- Restaurant approval/status enum and the exact permissions implied by each state.
- Canonical restaurant, menu item, category, customisation, order, review, notification, revenue, and settlement schemas.
- Order state machine, allowed transitions, required transition payloads, rejection/cancellation reasons, and idempotency keys.
- Currency, tax, discount, commission, and rounding ownership.
- Image upload method, storage URLs, processing status, and deletion semantics.
- REST endpoint pagination/filter/sort conventions and error envelope/correlation IDs.
- WebSocket authentication, subscription scope, event names, event versioning, ordering, replay/reconnect behavior, and heartbeat policy.
- Delivery-partner handoff events: “ready for pickup,” assignment, arrival, pickup confirmation, and exception handling.
- Server time and restaurant timezone rules.
- QR/server connectivity behavior, supported payload, permissions, expiration, and the failure state when scanning cannot configure a connection.

The frontend should receive an API contract or generated client before broad UI implementation. Mock handlers should use the same types and state transitions as the integration contract so the UI does not encode a second, incompatible workflow.

## Recommended minimal vertical slice

Implement one end-to-end slice that proves authentication, approval gating, menu visibility, order creation, real-time delivery, and a restaurant action that reaches the customer/delivery applications.

### Slice scope

1. Restaurant registration and login through the shared auth system.
2. Restaurant onboarding with profile basics and one required document upload.
3. Approval-status page with pending/approved/rejected states; use a test/admin fixture to move the restaurant to approved.
4. Approved restaurant dashboard with online/offline status and connection indicator.
5. Category and menu-item list plus create/edit form containing name, description, image, price, category, and availability.
6. Customer/test fixture creates an order through the shared backend.
7. Restaurant order board receives the new order through WebSocket, with REST initial load and reconnect/refetch fallback.
8. Restaurant accepts the order and enters preparation time; the server-confirmed state is reflected on the board.
9. Restaurant marks the order ready for pickup; Backend 1 emits the delivery-partner notification/event.
10. A small order timeline shows the event history and connection/mutation errors.

### Explicitly defer from the first slice

- Bulk menu editing.
- Complex menu scheduling, holiday overrides, and multiple service areas.
- Full finance analytics and settlement export.
- Staff invitations and granular custom role builders.
- Review replies and advanced notification preferences.
- Drag-and-drop order board interactions.
- Advanced discounts, tax configuration, and item-level preparation rules unless already required by the shared order contract.
- QR-based server configuration beyond a validated placeholder or spike.

### Slice acceptance criteria

- An unapproved account cannot reach operational routes or mutate operational data.
- An approved restaurant can add a menu item and a customer-facing read API returns the same item, price, image, and availability.
- A newly created order appears once on the restaurant board without manual refresh.
- Accept, preparation-time update, and ready-for-pickup actions are disabled while submitting, idempotent, and reflect the server-confirmed state.
- A second browser/session sees the same order transition through WebSocket or recovery refetch.
- Backend 2 receives the ready-for-pickup event with order ID, restaurant ID, timestamp, and contract version.
- A dropped WebSocket connection is visible to staff and recovers without duplicate orders.
- Keyboard and screen-reader users can complete login, add a menu item, accept an order, and mark it ready.
- API, component, and end-to-end tests cover the acceptance criteria.

## Test strategy

### Unit tests

Cover pure logic and data mapping:

- Approval-state route guards and permissions.
- Order-state transition matrix and action availability.
- Price/discount/rounding display rules.
- Hours overlap and timezone handling.
- Customisation min/max validation.
- WebSocket event deduplication, stale-version rejection, and reconnect reconciliation.
- API error-envelope mapping to field and global errors.

### Component and interaction tests

Use mocked API/WebSocket handlers matching the shared contract to test:

- Form rendering, validation, upload progress/failure, and preserved values.
- Loading, empty, filtered-empty, error, unauthorized, stale, and conflict states.
- Menu create/edit/delete confirmation and availability changes.
- Order card actions, mutation pending states, stale-action conflicts, and toast/live-region output.
- Keyboard navigation, dialog focus management, and responsive order-card layout.

### Contract and integration tests

Run against Backend 1 and the shared auth/database test environment:

- Auth token refresh and restaurant/role claims.
- Restaurant approval status and permission enforcement.
- Menu data round trip and customer-app visibility.
- Order lifecycle transition payloads and idempotency.
- WebSocket authentication, restaurant scoping, event ordering, reconnect, and replay/refetch behavior.
- Ready-for-pickup notification delivered to Backend 2.
- Server-side validation and error correlation IDs.

### End-to-end tests

The first release should automate at least:

1. Register -> submit document -> pending status.
2. Approved fixture login -> add menu item -> verify item in customer-facing data.
3. Create order fixture -> receive it live -> accept -> set preparation time -> mark ready.
4. Disconnect/reconnect while an order is active -> no duplicates and correct final state.
5. Unauthorized staff attempt to open or mutate restricted finance/profile data.

### Accessibility, visual, and operational checks

- Automated axe-style checks on all core routes, supplemented by manual keyboard and screen-reader passes.
- Responsive checks at mobile/tablet/desktop widths, with a tablet-sized order-board scenario.
- Visual regression for order cards, status badges, dialogs, forms, and error states.
- Performance checks for initial dashboard/order-board load and large order lists.
- Observability checks: failed mutations, WebSocket reconnects, and unhandled event versions should be measurable without logging sensitive customer data.

## Delivery checkpoints and documentation

Keep a short, versioned frontend workflow changelog alongside implementation work once the project repository structure is established. For each daily update, report:

- Completed workflow or screen.
- API/WebSocket contract dependency resolved or still blocked.
- Tests added and their result.
- Integration risks or decisions needed from the other developers.
- Next smallest deliverable.

GitHub commits should be small and traceable to a workflow slice, for example: `feat(restaurant): add approval-gated onboarding`, `feat(restaurant): add live order board`, or `test(restaurant): cover reconnect reconciliation`. Avoid mixing unrelated visual polish with state-machine or contract changes so integration and review remain predictable.

