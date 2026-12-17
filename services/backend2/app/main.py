import json
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from services.backend1.app.db import connect, init_db, utc_now


INTERNAL_SERVICE_TOKEN = os.getenv("INTERNAL_SERVICE_TOKEN", "local-internal-token")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Food App Delivery Backend", version="0.1.0", lifespan=lifespan)


class ReadyNotification(BaseModel):
    restaurantId: int
    pickupCode: str
    estimatedReadyAt: str | None = None


@app.get("/api/health")
def health():
    return {"service": "backend2", "status": "ok", "port": 8002, "time": utc_now()}


@app.post("/internal/orders/{order_id}/ready")
def order_ready(order_id: int, payload: ReadyNotification, x_internal_token: str | None = Header(default=None)):
    if x_internal_token != INTERNAL_SERVICE_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid internal service token")
    with connect() as connection:
        order = connection.execute("SELECT id, restaurant_id, status FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            raise HTTPException(status_code=404, detail="Order not found")
        if order["restaurant_id"] != payload.restaurantId:
            raise HTTPException(status_code=409, detail="Restaurant does not own order")
        existing = connection.execute("SELECT * FROM delivery_notifications WHERE order_id = ?", (order_id,)).fetchone()
        if existing:
            return {"accepted": True, "duplicate": True, "notification": dict(existing)}
        event_payload = {
            "orderId": order_id,
            "restaurantId": payload.restaurantId,
            "pickupCode": payload.pickupCode,
            "estimatedReadyAt": payload.estimatedReadyAt,
            "eventVersion": 1,
        }
        cursor = connection.execute(
            "INSERT INTO delivery_notifications(order_id, event, payload_json, delivered_at) VALUES (?, 'order.ready_for_pickup', ?, ?)",
            (order_id, json.dumps(event_payload), utc_now()),
        )
        notification = connection.execute("SELECT * FROM delivery_notifications WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return {"accepted": True, "duplicate": False, "notification": dict(notification)}


@app.get("/internal/delivery-notifications")
def delivery_notifications(x_internal_token: str | None = Header(default=None)):
    if x_internal_token != INTERNAL_SERVICE_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid internal service token")
    with connect() as connection:
        rows = connection.execute("SELECT * FROM delivery_notifications ORDER BY delivered_at DESC").fetchall()
    return [dict(row) for row in rows]


