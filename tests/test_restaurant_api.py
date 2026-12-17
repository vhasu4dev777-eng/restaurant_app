import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient


class RestaurantApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        os.environ["SHARED_DB_PATH"] = os.path.join(cls.temp_dir.name, "restaurant-test.db")
        os.environ["BACKEND2_URL"] = "http://127.0.0.1:8002"
        from services.backend1.app.main import app as backend1_app
        from services.backend2.app.main import app as backend2_app

        cls.backend1 = TestClient(backend1_app)
        cls.backend2 = TestClient(backend2_app)
        cls.backend1.__enter__()
        cls.backend2.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.backend2.__exit__(None, None, None)
        cls.backend1.__exit__(None, None, None)
        cls.temp_dir.cleanup()

    def test_registration_is_pending_then_approved_menu_and_order_flow(self):
        registration = self.backend1.post(
            "/api/auth/register",
            json={"email": "owner@green.table", "password": "password123", "restaurant_name": "Green Table", "phone": "555"},
        )
        self.assertEqual(registration.status_code, 200, registration.text)
        account = registration.json()
        token = account["token"]
        restaurant = account["restaurant"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(restaurant["approval_status"], "pending")
        self.assertEqual(self.backend1.post("/api/restaurant/categories", headers=headers, json={"name": "Mains"}).status_code, 403)

        from services.backend1.app.security import create_token

        admin_headers = {"Authorization": f"Bearer {create_token(999, 'admin')}"}
        approval = self.backend1.post(f"/api/admin/restaurants/{restaurant['id']}/approval", headers=admin_headers, json={"status": "approved"})
        self.assertEqual(approval.status_code, 200, approval.text)

        category = self.backend1.post("/api/restaurant/categories", headers=headers, json={"name": "Mains"})
        self.assertEqual(category.status_code, 200, category.text)
        item = self.backend1.post(
            "/api/restaurant/menu-items",
            headers=headers,
            json={"name": "Green bowl", "description": "Seasonal", "category_id": category.json()["id"], "price_cents": 4200, "discount_percent": 10, "customisations": [{"name": "Extra herbs", "priceDeltaCents": 50}]},
        )
        self.assertEqual(item.status_code, 200, item.text)
        self.assertEqual(item.json()["effective_price_cents"], 3780)

        with self.backend1.websocket_connect(f"/ws/restaurants/{restaurant['id']}?token={token}") as socket:
            order = self.backend1.post("/api/customer/orders", json={"restaurant_id": restaurant["id"], "customer_name": "Asha", "items": [{"menu_item_id": item.json()["id"], "quantity": 2}]})
            self.assertEqual(socket.receive_json()["event"], "order.created")
        self.assertEqual(order.status_code, 200, order.text)
        order_id = order.json()["id"]
        self.assertEqual(order.json()["status"], "placed")

        accepted = self.backend1.post(f"/api/restaurant/orders/{order_id}/accept", headers=headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        prep = self.backend1.post(f"/api/restaurant/orders/{order_id}/prep-time", headers=headers, json={"prep_minutes": 25})
        self.assertEqual(prep.status_code, 200, prep.text)
        self.assertEqual(prep.json()["status"], "preparing")
        with patch("services.backend1.app.main.notify_backend2", return_value=(True, None)):
            ready = self.backend1.post(f"/api/restaurant/orders/{order_id}/ready", headers=headers)
        self.assertEqual(ready.status_code, 200, ready.text)
        self.assertEqual(ready.json()["deliveryNotification"], "delivered")

        invalid = self.backend1.post(f"/api/restaurant/orders/{order_id}/accept", headers=headers)
        self.assertEqual(invalid.status_code, 409)

    def test_backend2_ready_notification_is_idempotent(self):
        registration = self.backend1.post(
            "/api/auth/register",
            json={"email": "owner2@green.table", "password": "password123", "restaurant_name": "Second Table"},
        ).json()
        from services.backend1.app.security import create_token

        admin_headers = {"Authorization": f"Bearer {create_token(999, 'admin')}"}
        self.backend1.post(f"/api/admin/restaurants/{registration['restaurant']['id']}/approval", headers=admin_headers, json={"status": "approved"})
        token_headers = {"X-Internal-Token": "local-internal-token"}
        # This order fixture is intentionally created through the shared customer API.
        category = self.backend1.post("/api/restaurant/categories", headers={"Authorization": f"Bearer {registration['token']}"}, json={"name": "Quick"}).json()
        item = self.backend1.post("/api/restaurant/menu-items", headers={"Authorization": f"Bearer {registration['token']}"}, json={"name": "Toast", "category_id": category["id"], "price_cents": 100}).json()
        order = self.backend1.post("/api/customer/orders", json={"restaurant_id": registration["restaurant"]["id"], "customer_name": "Test", "items": [{"menu_item_id": item["id"], "quantity": 1}]}).json()
        payload = {"restaurantId": registration["restaurant"]["id"], "pickupCode": order["pickup_code"], "estimatedReadyAt": None}
        first = self.backend2.post(f"/internal/orders/{order['id']}/ready", headers=token_headers, json=payload)
        second = self.backend2.post(f"/internal/orders/{order['id']}/ready", headers=token_headers, json=payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertFalse(first.json()["duplicate"])
        self.assertTrue(second.json()["duplicate"])


if __name__ == "__main__":
    unittest.main()


