import unittest

import catalog_setup
import test_sessions
from models.user import UserRole
from routers.transport_routes import router as transport_route_router


class TransportRouteTests(unittest.TestCase):
    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(transport_route_router, prefix="/schools")

    tearDown = test_sessions.SessionTests.tearDown

    routes_url = "/schools/transport-routes"
    scope = {"school_id": 1, "session_id": 1}

    def test_create_list_edit_and_delete(self):
        response = self.client.post(self.routes_url, params=self.scope, json={
            "name": "  North Route  ", "description": "Main Market",
        })
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()["data"]
        self.assertEqual(created["name"], "North Route")
        item_url = f"{self.routes_url}/{created['id']}"
        self.assertEqual(self.client.get(item_url, params=self.scope).json()["data"], created)
        response = self.client.put(item_url, params=self.scope, json={
            "name": "East Route", "description": "Station Road",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["name"], "East Route")

        self.client.post(self.routes_url, params=self.scope, json={"name": "West Route"})
        response = self.client.get(self.routes_url, params=self.scope | {"search": "station"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()["total_records"], response.json()["total_routes"]), (1, 2))
        self.assertEqual(response.json()["data"][0]["id"], created["id"])

        self.assertEqual(self.client.delete(item_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(item_url, params=self.scope).status_code, 404)

    def test_session_scope_and_validation(self):
        payload = {"name": "North"}
        response = self.client.post(self.routes_url, params=self.scope, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        duplicate = self.client.post(self.routes_url, params=self.scope, json={"name": " north "})
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        other_session = self.scope | {"session_id": 3}
        self.assertEqual(self.client.post(self.routes_url, params=other_session, json=payload).status_code, 201)

        route_id = response.json()["data"]["id"]
        self.assertEqual(self.client.get(f"{self.routes_url}/{route_id}", params=other_session).status_code, 404)
        self.assertEqual(self.client.get(self.routes_url, params=self.scope | {"session_id": 2}).status_code, 404)
        self.assertEqual(self.client.post(self.routes_url, params=self.scope, json={"name": "  "}).status_code, 422)

        self.user.role = UserRole.ADMIN
        self.user.login_user_id = 999
        self.assertEqual(self.client.get(self.routes_url, params=self.scope).status_code, 403)
