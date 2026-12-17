import json
import os
import secrets
import sqlite3
import urllib.error
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import connect, init_db, menu_item_dict, order_dict, restaurant_dict, row_dict, utc_now
from .security import create_token, current_claims, decode_token, hash_password, require_admin, verify_password


ROOT = Path(__file__).resolve().parents[3]
WEB_ROOT = ROOT / "apps" / "restaurant-web"
BACKEND2_URL = os.getenv("BACKEND2_URL", "http://127.0.0.1:8002").rstrip("/")
INTERNAL_SERVICE_TOKEN = os.getenv("INTERNAL_SERVICE_TOKEN", "local-internal-token")



@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Food App Restaurant Backend", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self):
        self.connections: dict[int, set[WebSocket]] = {}

    async def connect(self, restaurant_id: int, websocket: WebSocket):
        await websocket.accept()
        self.connections.setdefault(restaurant_id, set()).add(websocket)

    def disconnect(self, restaurant_id: int, websocket: WebSocket):
        sockets = self.connections.get(restaurant_id, set())
        sockets.discard(websocket)
        if not sockets:
            self.connections.pop(restaurant_id, None)

    async def broadcast(self, restaurant_id: int, event: str, resource_id: int | None, payload: Any):
        message = {
            "event": event,
            "restaurantId": restaurant_id,
            "resourceId": resource_id,
            "payload": payload,
            "occurredAt": utc_now(),
        }
        stale = []
        for websocket in list(self.connections.get(restaurant_id, set())):
            try:
                await websocket.send_json(message)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(restaurant_id, websocket)


manager = ConnectionManager()


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8)
    restaurant_name: str = Field(min_length=2, max_length=120)
    phone: str = Field(default="", max_length=30)


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=30)
    address: str | None = Field(default=None, max_length=300)
    cuisine: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=1000)


class DocumentCreate(BaseModel):
    document_type: str = Field(min_length=2, max_length=50)
    document_number: str = Field(default="", max_length=100)
    file_url: str = Field(min_length=3, max_length=500)


class ApprovalUpdate(BaseModel):
    status: str
    rejection_reason: str | None = None


class CategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    sort_order: int = 0


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    sort_order: int | None = None
    is_active: bool | None = None


class MenuItemCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    category_id: int | None = None
    price_cents: int = Field(ge=0)
    discount_percent: float = Field(default=0, ge=0, le=100)
    image_url: str = Field(default="", max_length=500)
    customisations: list[dict[str, Any]] = Field(default_factory=list)
    is_available: bool = True


class MenuItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    category_id: int | None = None
    price_cents: int | None = Field(default=None, ge=0)
    discount_percent: float | None = Field(default=None, ge=0, le=100)
    image_url: str | None = Field(default=None, max_length=500)
    customisations: list[dict[str, Any]] | None = None
    is_available: bool | None = None


class HoursInput(BaseModel):
    day_of_week: int = Field(ge=0, le=6)
    open_time: str = "09:00"
    close_time: str = "22:00"
    is_closed: bool = False


class HoursUpdate(BaseModel):
    hours: list[HoursInput]


class OnlineStatusUpdate(BaseModel):
    is_online: bool


class PrepTimeUpdate(BaseModel):
    prep_minutes: int = Field(ge=1, le=240)


class StatusUpdate(BaseModel):
    status: str
    reason: str | None = None


class RejectRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=300)


class CustomerOrderItem(BaseModel):
    menu_item_id: int
    quantity: int = Field(ge=1, le=50)
    customisations: list[dict[str, Any]] = Field(default_factory=list)


class CustomerOrderCreate(BaseModel):
    restaurant_id: int
    customer_name: str = Field(min_length=2, max_length=100)
    items: list[CustomerOrderItem] = Field(min_length=1)


class ServerConfigPayload(BaseModel):
    payload: str


ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "placed": {"accepted", "rejected", "cancelled"},
    "accepted": {"preparing", "ready", "cancelled"},
    "preparing": {"ready", "cancelled"},
    "ready": {"picked_up"},
    "picked_up": {"completed"},
    "rejected": set(),
    "cancelled": set(),
    "completed": set(),
}


def require_restaurant(claims: dict = Depends(current_claims)) -> dict:
    with connect() as connection:
        restaurant = connection.execute(
            "SELECT * FROM restaurants WHERE owner_user_id = ?", (int(claims["sub"]),)
        ).fetchone()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant profile not found")
    return {"claims": claims, "restaurant": restaurant_dict(restaurant)}


def approved_context(context: dict = Depends(require_restaurant)) -> dict:
    if context["restaurant"]["approval_status"] != "approved":
        raise HTTPException(status_code=403, detail="Restaurant approval is required for this operation")
    return context


def load_order(connection: sqlite3.Connection, order_id: int):
    order = connection.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order:
        return None
    result = order_dict(order)
    result["items"] = [
        dict(item)
        for item in connection.execute(
            "SELECT id, menu_item_id, name, quantity, unit_price_cents, customisations_json FROM order_items WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
    ]
    for item in result["items"]:
        try:
            item["customisations"] = json.loads(item.pop("customisations_json"))
        except json.JSONDecodeError:
            item["customisations"] = []
    return result


async def emit(restaurant_id: int, event: str, resource_id: int | None, payload: Any):
    await manager.broadcast(restaurant_id, event, resource_id, payload)


def update_order_status(connection: sqlite3.Connection, order_id: int, status_value: str, actor_type: str, reason: str | None = None):
    order = connection.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    current = order["status"]
    if status_value not in ALLOWED_TRANSITIONS.get(current, set()):
        raise HTTPException(status_code=409, detail=f"Cannot move order from {current} to {status_value}")
    now = utc_now()
    connection.execute(
        "UPDATE orders SET status = ?, rejection_reason = ?, pickup_status = ?, updated_at = ? WHERE id = ?",
        (
            status_value,
            reason if status_value == "rejected" else order["rejection_reason"],
            "ready_for_pickup" if status_value == "ready" else order["pickup_status"],
            now,
            order_id,
        ),
    )
    connection.execute(
        "INSERT INTO order_status_history(order_id, from_status, to_status, actor_type, reason, occurred_at) VALUES (?, ?, ?, ?, ?, ?)",
        (order_id, current, status_value, actor_type, reason, now),
    )


def notify_backend2(order: dict) -> tuple[bool, str | None]:
    payload = {
        "restaurantId": order["restaurant_id"],
        "pickupCode": order["pickup_code"],
        "estimatedReadyAt": order["estimated_ready_at"],
    }
    request = urllib.request.Request(
        f"{BACKEND2_URL}/internal/orders/{order['id']}/ready",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "X-Internal-Token": INTERNAL_SERVICE_TOKEN},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return 200 <= response.status < 300, None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return False, str(error)


@app.get("/api/health")
def health():
    return {"service": "backend1", "status": "ok", "port": 8001, "time": utc_now()}


@app.get("/api/server-config")
def server_config():
    return {
        "apiBaseUrl": os.getenv("PUBLIC_API_BASE_URL", "http://127.0.0.1:8001"),
        "backend2Url": BACKEND2_URL,
        "qrPayload": json.dumps({"serverUrl": os.getenv("PUBLIC_API_BASE_URL", "http://127.0.0.1:8001")}),
    }


@app.post("/api/server-config/parse")
def parse_server_config(payload: ServerConfigPayload):
    raw = payload.payload.strip()
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="QR payload must be JSON in this local build")
    server_url = decoded.get("serverUrl") or decoded.get("apiBaseUrl")
    if not isinstance(server_url, str) or not server_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="QR payload is missing a valid serverUrl")
    return {"serverUrl": server_url, "configured": True}


@app.post("/api/auth/register")
def register(payload: RegisterRequest):
    email = payload.email.strip().lower()
    if "@" not in email:
        raise HTTPException(status_code=422, detail="A valid email is required")
    now = utc_now()
    try:
        with connect() as connection:
            cursor = connection.execute(
                "INSERT INTO users(email, password_hash, role, created_at) VALUES (?, ?, 'restaurant_owner', ?)",
                (email, hash_password(payload.password), now),
            )
            user_id = cursor.lastrowid
            cursor = connection.execute(
                "INSERT INTO restaurants(owner_user_id, name, phone, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, payload.restaurant_name.strip(), payload.phone.strip(), now, now),
            )
            restaurant_id = cursor.lastrowid
            for day in range(7):
                connection.execute(
                    "INSERT INTO restaurant_hours(restaurant_id, day_of_week, open_time, close_time, is_closed) VALUES (?, ?, '09:00', '22:00', ?)",
                    (restaurant_id, day, 1 if day == 0 else 0),
                )
            connection.execute(
                "INSERT INTO notifications(restaurant_id, type, title, message, created_at) VALUES (?, 'approval', 'Application received', 'Submit your documents while the application is reviewed.', ?)",
                (restaurant_id, now),
            )
            restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="An account with that email already exists")
    return {"token": create_token(int(user_id), "restaurant_owner"), "restaurant": restaurant_dict(restaurant)}


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    with connect() as connection:
        user = connection.execute("SELECT * FROM users WHERE email = ?", (payload.email.strip().lower(),)).fetchone()
        if not user or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="Email or password is incorrect")
        restaurant = connection.execute("SELECT * FROM restaurants WHERE owner_user_id = ?", (user["id"],)).fetchone()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant profile not found")
    return {"token": create_token(user["id"], user["role"]), "restaurant": restaurant_dict(restaurant)}


@app.get("/api/restaurant/me")
def get_profile(context: dict = Depends(require_restaurant)):
    return context["restaurant"]


@app.patch("/api/restaurant/me")
async def update_profile(payload: ProfileUpdate, context: dict = Depends(require_restaurant)):
    values = payload.model_dump(exclude_none=True)
    if not values:
        return context["restaurant"]
    fields = ", ".join(f"{field} = ?" for field in values)
    params = list(values.values()) + [utc_now(), context["restaurant"]["id"]]
    with connect() as connection:
        connection.execute(f"UPDATE restaurants SET {fields}, updated_at = ? WHERE id = ?", params)
        restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (context["restaurant"]["id"],)).fetchone()
    result = restaurant_dict(restaurant)
    await emit(result["id"], "restaurant.profile.updated", result["id"], result)
    return result


@app.get("/api/restaurant/documents")
def list_documents(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM restaurant_documents WHERE restaurant_id = ? ORDER BY submitted_at DESC", (context["restaurant"]["id"],)).fetchall()]


@app.post("/api/restaurant/documents")
async def submit_document(payload: DocumentCreate, context: dict = Depends(require_restaurant)):
    now = utc_now()
    try:
        with connect() as connection:
            cursor = connection.execute(
                "INSERT INTO restaurant_documents(restaurant_id, document_type, document_number, file_url, submitted_at) VALUES (?, ?, ?, ?, ?)",
                (context["restaurant"]["id"], payload.document_type, payload.document_number, payload.file_url, now),
            )
            document = connection.execute("SELECT * FROM restaurant_documents WHERE id = ?", (cursor.lastrowid,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="That document has already been submitted")
    result = row_dict(document)
    await emit(context["restaurant"]["id"], "restaurant.document.submitted", result["id"], result)
    return result


@app.post("/api/admin/restaurants/{restaurant_id}/approval")
async def review_restaurant(restaurant_id: int, payload: ApprovalUpdate, _: dict = Depends(require_admin)):
    if payload.status not in {"approved", "rejected", "pending"}:
        raise HTTPException(status_code=422, detail="Status must be approved, rejected, or pending")
    with connect() as connection:
        restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if not restaurant:
            raise HTTPException(status_code=404, detail="Restaurant not found")
        connection.execute(
            "UPDATE restaurants SET approval_status = ?, rejection_reason = ?, updated_at = ? WHERE id = ?",
            (payload.status, payload.rejection_reason, utc_now(), restaurant_id),
        )
        connection.execute(
            "INSERT INTO notifications(restaurant_id, type, title, message, created_at) VALUES (?, 'approval', 'Application status updated', ?, ?)",
            (restaurant_id, "Your restaurant application is now " + payload.status + ".", utc_now()),
        )
        updated = connection.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
    result = restaurant_dict(updated)
    await emit(restaurant_id, "restaurant.approval.updated", restaurant_id, result)
    return result


@app.get("/api/restaurant/categories")
def list_categories(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row, is_active=bool(row["is_active"])) for row in connection.execute("SELECT * FROM categories WHERE restaurant_id = ? ORDER BY sort_order, name", (context["restaurant"]["id"],)).fetchall()]


@app.post("/api/restaurant/categories")
async def create_category(payload: CategoryCreate, context: dict = Depends(approved_context)):
    try:
        with connect() as connection:
            cursor = connection.execute("INSERT INTO categories(restaurant_id, name, sort_order) VALUES (?, ?, ?)", (context["restaurant"]["id"], payload.name.strip(), payload.sort_order))
            category = connection.execute("SELECT * FROM categories WHERE id = ?", (cursor.lastrowid,)).fetchone()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="A category with that name already exists")
    result = dict(category)
    result["is_active"] = bool(result["is_active"])
    await emit(context["restaurant"]["id"], "menu.category.created", result["id"], result)
    return result


@app.patch("/api/restaurant/categories/{category_id}")
async def update_category(category_id: int, payload: CategoryUpdate, context: dict = Depends(approved_context)):
    values = payload.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(status_code=422, detail="No changes supplied")
    if "is_active" in values:
        values["is_active"] = int(values["is_active"])
    fields = ", ".join(f"{field} = ?" for field in values)
    with connect() as connection:
        owned = connection.execute("SELECT id FROM categories WHERE id = ? AND restaurant_id = ?", (category_id, context["restaurant"]["id"])).fetchone()
        if not owned:
            raise HTTPException(status_code=404, detail="Category not found")
        try:
            connection.execute(f"UPDATE categories SET {fields} WHERE id = ?", list(values.values()) + [category_id])
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="A category with that name already exists")
        category = connection.execute("SELECT * FROM categories WHERE id = ?", (category_id,)).fetchone()
    result = dict(category)
    result["is_active"] = bool(result["is_active"])
    await emit(context["restaurant"]["id"], "menu.category.updated", category_id, result)
    return result


@app.delete("/api/restaurant/categories/{category_id}")
async def delete_category(category_id: int, context: dict = Depends(approved_context)):
    with connect() as connection:
        cursor = connection.execute("DELETE FROM categories WHERE id = ? AND restaurant_id = ?", (category_id, context["restaurant"]["id"]))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Category not found")
    await emit(context["restaurant"]["id"], "menu.category.deleted", category_id, {"id": category_id})
    return {"deleted": True, "id": category_id}


def validate_category(connection: sqlite3.Connection, category_id: int | None, restaurant_id: int):
    if category_id is not None and not connection.execute("SELECT id FROM categories WHERE id = ? AND restaurant_id = ?", (category_id, restaurant_id)).fetchone():
        raise HTTPException(status_code=422, detail="Category does not belong to this restaurant")


@app.get("/api/restaurant/menu-items")
def list_menu_items(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        rows = connection.execute(
            "SELECT menu_items.*, categories.name AS category_name FROM menu_items LEFT JOIN categories ON categories.id = menu_items.category_id WHERE menu_items.restaurant_id = ? ORDER BY categories.sort_order, menu_items.name",
            (context["restaurant"]["id"],),
        ).fetchall()
    return [menu_item_dict(row) for row in rows]


@app.post("/api/restaurant/menu-items")
async def create_menu_item(payload: MenuItemCreate, context: dict = Depends(approved_context)):
    now = utc_now()
    with connect() as connection:
        validate_category(connection, payload.category_id, context["restaurant"]["id"])
        cursor = connection.execute(
            "INSERT INTO menu_items(restaurant_id, category_id, name, description, price_cents, discount_percent, image_url, customisations_json, is_available, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (context["restaurant"]["id"], payload.category_id, payload.name.strip(), payload.description.strip(), payload.price_cents, payload.discount_percent, payload.image_url, json.dumps(payload.customisations), int(payload.is_available), now, now),
        )
        item = connection.execute("SELECT * FROM menu_items WHERE id = ?", (cursor.lastrowid,)).fetchone()
    result = menu_item_dict(item)
    await emit(context["restaurant"]["id"], "menu.item.created", result["id"], result)
    return result


@app.patch("/api/restaurant/menu-items/{item_id}")
async def update_menu_item(item_id: int, payload: MenuItemUpdate, context: dict = Depends(approved_context)):
    values = payload.model_dump(exclude_none=True)
    if not values:
        raise HTTPException(status_code=422, detail="No changes supplied")
    if "customisations" in values:
        values["customisations_json"] = json.dumps(values.pop("customisations"))
    if "is_available" in values:
        values["is_available"] = int(values["is_available"])
    with connect() as connection:
        owned = connection.execute("SELECT * FROM menu_items WHERE id = ? AND restaurant_id = ?", (item_id, context["restaurant"]["id"])).fetchone()
        if not owned:
            raise HTTPException(status_code=404, detail="Menu item not found")
        validate_category(connection, values.get("category_id", owned["category_id"]), context["restaurant"]["id"])
        values["updated_at"] = utc_now()
        fields = ", ".join(f"{field} = ?" for field in values)
        connection.execute(f"UPDATE menu_items SET {fields} WHERE id = ?", list(values.values()) + [item_id])
        item = connection.execute("SELECT * FROM menu_items WHERE id = ?", (item_id,)).fetchone()
    result = menu_item_dict(item)
    await emit(context["restaurant"]["id"], "menu.item.updated", item_id, result)
    return result


@app.delete("/api/restaurant/menu-items/{item_id}")
async def delete_menu_item(item_id: int, context: dict = Depends(approved_context)):
    with connect() as connection:
        cursor = connection.execute("DELETE FROM menu_items WHERE id = ? AND restaurant_id = ?", (item_id, context["restaurant"]["id"]))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Menu item not found")
    await emit(context["restaurant"]["id"], "menu.item.deleted", item_id, {"id": item_id})
    return {"deleted": True, "id": item_id}


@app.get("/api/restaurant/hours")
def list_hours(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row, is_closed=bool(row["is_closed"])) for row in connection.execute("SELECT * FROM restaurant_hours WHERE restaurant_id = ? ORDER BY day_of_week", (context["restaurant"]["id"],)).fetchall()]


@app.put("/api/restaurant/hours")
async def update_hours(payload: HoursUpdate, context: dict = Depends(require_restaurant)):
    if len({item.day_of_week for item in payload.hours}) != len(payload.hours):
        raise HTTPException(status_code=422, detail="Each day can appear only once")
    for item in payload.hours:
        for value in (item.open_time, item.close_time):
            try:
                datetime.strptime(value, "%H:%M")
            except ValueError:
                raise HTTPException(status_code=422, detail="Hours must use HH:MM format")
    with connect() as connection:
        for item in payload.hours:
            connection.execute(
                "INSERT INTO restaurant_hours(restaurant_id, day_of_week, open_time, close_time, is_closed) VALUES (?, ?, ?, ?, ?) ON CONFLICT(restaurant_id, day_of_week) DO UPDATE SET open_time=excluded.open_time, close_time=excluded.close_time, is_closed=excluded.is_closed",
                (context["restaurant"]["id"], item.day_of_week, item.open_time, item.close_time, int(item.is_closed)),
            )
        result = [dict(row, is_closed=bool(row["is_closed"])) for row in connection.execute("SELECT * FROM restaurant_hours WHERE restaurant_id = ? ORDER BY day_of_week", (context["restaurant"]["id"],)).fetchall()]
    await emit(context["restaurant"]["id"], "restaurant.hours.updated", context["restaurant"]["id"], result)
    return result


@app.patch("/api/restaurant/online-status")
async def update_online_status(payload: OnlineStatusUpdate, context: dict = Depends(approved_context)):
    with connect() as connection:
        connection.execute("UPDATE restaurants SET is_online = ?, updated_at = ? WHERE id = ?", (int(payload.is_online), utc_now(), context["restaurant"]["id"]))
        restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (context["restaurant"]["id"],)).fetchone()
    result = restaurant_dict(restaurant)
    await emit(result["id"], "restaurant.presence.updated", result["id"], {"isOnline": result["is_online"]})
    return result


@app.post("/api/customer/orders")
async def create_customer_order(payload: CustomerOrderCreate):
    now = utc_now()
    with connect() as connection:
        restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (payload.restaurant_id,)).fetchone()
        if not restaurant:
            raise HTTPException(status_code=404, detail="Restaurant not found")
        if restaurant["approval_status"] != "approved":
            raise HTTPException(status_code=409, detail="Restaurant is not approved")
        total = 0
        item_rows = []
        for requested in payload.items:
            item = connection.execute("SELECT * FROM menu_items WHERE id = ? AND restaurant_id = ?", (requested.menu_item_id, payload.restaurant_id)).fetchone()
            if not item or not item["is_available"]:
                raise HTTPException(status_code=409, detail="One or more menu items are unavailable")
            unit_price = round(item["price_cents"] * (1 - item["discount_percent"] / 100))
            total += unit_price * requested.quantity
            item_rows.append((item, requested, unit_price))
        pickup_code = str(secrets.randbelow(9000) + 1000)
        cursor = connection.execute(
            "INSERT INTO orders(restaurant_id, customer_name, status, total_cents, pickup_code, created_at, updated_at) VALUES (?, ?, 'placed', ?, ?, ?, ?)",
            (payload.restaurant_id, payload.customer_name, total, pickup_code, now, now),
        )
        order_id = cursor.lastrowid
        for item, requested, unit_price in item_rows:
            connection.execute(
                "INSERT INTO order_items(order_id, menu_item_id, name, quantity, unit_price_cents, customisations_json) VALUES (?, ?, ?, ?, ?, ?)",
                (order_id, item["id"], item["name"], requested.quantity, unit_price, json.dumps(requested.customisations)),
            )
        connection.execute("INSERT INTO order_status_history(order_id, from_status, to_status, actor_type, occurred_at) VALUES (?, NULL, 'placed', 'customer', ?)", (order_id, now))
        connection.execute(
            "INSERT INTO notifications(restaurant_id, type, title, message, created_at) VALUES (?, 'order', 'New order received', ?, ?)",
            (payload.restaurant_id, f"Order #{order_id} from {payload.customer_name} is waiting for review.", now),
        )
        order = load_order(connection, order_id)
    await emit(payload.restaurant_id, "order.created", order_id, order)
    return order


@app.get("/api/restaurant/orders")
def list_orders(status_filter: str | None = Query(default=None, alias="status"), context: dict = Depends(require_restaurant)):
    query = "SELECT * FROM orders WHERE restaurant_id = ?"
    params: list[Any] = [context["restaurant"]["id"]]
    if status_filter:
        query += " AND status = ?"
        params.append(status_filter)
    query += " ORDER BY created_at DESC"
    with connect() as connection:
        rows = connection.execute(query, params).fetchall()
        return [load_order(connection, row["id"]) for row in rows]


def get_owned_order(connection: sqlite3.Connection, order_id: int, restaurant_id: int):
    order = connection.execute("SELECT * FROM orders WHERE id = ? AND restaurant_id = ?", (order_id, restaurant_id)).fetchone()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


async def transition_order(order_id: int, target_status: str, context: dict, reason: str | None = None):
    with connect() as connection:
        get_owned_order(connection, order_id, context["restaurant"]["id"])
        update_order_status(connection, order_id, target_status, "restaurant", reason)
        order = load_order(connection, order_id)
    await emit(context["restaurant"]["id"], "order.updated", order_id, order)
    return order


@app.post("/api/restaurant/orders/{order_id}/accept")
async def accept_order(order_id: int, context: dict = Depends(approved_context)):
    return await transition_order(order_id, "accepted", context)


@app.post("/api/restaurant/orders/{order_id}/reject")
async def reject_order(order_id: int, payload: RejectRequest, context: dict = Depends(approved_context)):
    return await transition_order(order_id, "rejected", context, payload.reason)


@app.post("/api/restaurant/orders/{order_id}/prep-time")
async def update_prep_time(order_id: int, payload: PrepTimeUpdate, context: dict = Depends(approved_context)):
    with connect() as connection:
        order = get_owned_order(connection, order_id, context["restaurant"]["id"])
        if order["status"] not in {"accepted", "preparing"}:
            raise HTTPException(status_code=409, detail="Preparation time can be set after acceptance")
        if order["status"] == "accepted":
            update_order_status(connection, order_id, "preparing", "restaurant")
        ready_at = (datetime.now(timezone.utc) + timedelta(minutes=payload.prep_minutes)).isoformat()
        connection.execute("UPDATE orders SET prep_minutes = ?, estimated_ready_at = ?, updated_at = ? WHERE id = ?", (payload.prep_minutes, ready_at, utc_now(), order_id))
        updated = load_order(connection, order_id)
    await emit(context["restaurant"]["id"], "order.updated", order_id, updated)
    return updated


@app.post("/api/restaurant/orders/{order_id}/status")
async def set_order_status(order_id: int, payload: StatusUpdate, context: dict = Depends(approved_context)):
    if payload.status not in ALLOWED_TRANSITIONS:
        raise HTTPException(status_code=422, detail="Unknown order status")
    return await transition_order(order_id, payload.status, context, payload.reason)


@app.post("/api/restaurant/orders/{order_id}/ready")
async def mark_order_ready(order_id: int, context: dict = Depends(approved_context)):
    order = await transition_order(order_id, "ready", context)
    delivered, error = notify_backend2(order)
    if not delivered:
        with connect() as connection:
            connection.execute(
                "INSERT INTO notifications(restaurant_id, type, title, message, created_at) VALUES (?, 'delivery', 'Pickup handoff pending', ?, ?)",
                (context["restaurant"]["id"], "Delivery partner notification is pending: " + (error or "Backend 2 unavailable"), utc_now()),
            )
    return {"order": order, "deliveryNotification": "delivered" if delivered else "pending"}


@app.get("/api/restaurant/orders/{order_id}/history")
def order_history(order_id: int, context: dict = Depends(require_restaurant)):
    with connect() as connection:
        get_owned_order(connection, order_id, context["restaurant"]["id"])
        return [dict(row) for row in connection.execute("SELECT * FROM order_status_history WHERE order_id = ? ORDER BY occurred_at", (order_id,)).fetchall()]


@app.get("/api/restaurant/dashboard")
def dashboard(context: dict = Depends(require_restaurant)):
    restaurant_id = context["restaurant"]["id"]
    with connect() as connection:
        active = connection.execute("SELECT COUNT(*) AS count FROM orders WHERE restaurant_id = ? AND status IN ('placed', 'accepted', 'preparing', 'ready')", (restaurant_id,)).fetchone()["count"]
        completed = connection.execute("SELECT COALESCE(SUM(total_cents), 0) AS total FROM orders WHERE restaurant_id = ? AND status IN ('picked_up', 'completed')", (restaurant_id,)).fetchone()["total"]
        items = connection.execute("SELECT COUNT(*) AS count FROM menu_items WHERE restaurant_id = ?", (restaurant_id,)).fetchone()["count"]
        reviews = connection.execute("SELECT COUNT(*) AS count, COALESCE(AVG(rating), 0) AS average FROM reviews WHERE restaurant_id = ?", (restaurant_id,)).fetchone()
        recent = [load_order(connection, row["id"]) for row in connection.execute("SELECT id FROM orders WHERE restaurant_id = ? ORDER BY created_at DESC LIMIT 5", (restaurant_id,)).fetchall()]
    return {"activeOrders": active, "revenueCents": completed, "menuItems": items, "reviewCount": reviews["count"], "averageRating": round(reviews["average"], 1), "recentOrders": recent, "restaurant": context["restaurant"]}


@app.get("/api/restaurant/reviews")
def list_reviews(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM reviews WHERE restaurant_id = ? ORDER BY created_at DESC", (context["restaurant"]["id"],)).fetchall()]


@app.get("/api/restaurant/notifications")
def list_notifications(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM notifications WHERE restaurant_id = ? ORDER BY created_at DESC LIMIT 50", (context["restaurant"]["id"],)).fetchall()]


@app.post("/api/restaurant/notifications/{notification_id}/read")
def mark_notification_read(notification_id: int, context: dict = Depends(require_restaurant)):
    with connect() as connection:
        cursor = connection.execute("UPDATE notifications SET read_at = ? WHERE id = ? AND restaurant_id = ?", (utc_now(), notification_id, context["restaurant"]["id"]))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Notification not found")
    return {"read": True, "id": notification_id}


@app.get("/api/restaurant/settlements")
def list_settlements(context: dict = Depends(require_restaurant)):
    with connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM settlements WHERE restaurant_id = ? ORDER BY period_end DESC", (context["restaurant"]["id"],)).fetchall()]


@app.websocket("/ws/restaurants/{restaurant_id}")
async def restaurant_socket(websocket: WebSocket, restaurant_id: int, token: str | None = None):
    try:
        claims = decode_token(token or "")
        with connect() as connection:
            owner = connection.execute("SELECT owner_user_id FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if not owner or int(owner["owner_user_id"]) != int(claims["sub"]):
            await websocket.close(code=1008)
            return
    except HTTPException:
        await websocket.close(code=1008)
        return
    await manager.connect(restaurant_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(restaurant_id, websocket)


if WEB_ROOT.exists():
    app.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="restaurant-web")


