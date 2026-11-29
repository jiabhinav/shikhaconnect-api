import unittest

import catalog_setup
import test_sessions
from routers.transport_vehicles import router as transport_vehicle_router


class TransportVehicleTests(unittest.TestCase):
    tearDown = test_sessions.SessionTests.tearDown
    vehicles_url = "/schools/transport-vehicles"
    scope = {"school_id": 1, "session_id": 1}
    basic = {"name": "Bus 1", "registration_number": "as01ab1234", "seat_count": 32}

    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(transport_vehicle_router, prefix="/schools")

    def test_create_list_edit_and_delete(self):
        payload = self.basic | {
            "purchase_date": "10/06/2025", "renewal_date": "2026-06-10",
            "insurance_expiry_date": "2026-06-15", "last_service_date": "2025-11-10",
            "puc_expiry_date": "2026-05-10", "meter_reading": "22500.50",
            "last_service_reading": "22000", "description": "North service",
        }
        response = self.client.post(self.vehicles_url, params=self.scope, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        created = response.json()["data"]
        self.assertEqual(created["registration_number"], "AS01AB1234")
        self.assertEqual(created["purchase_date"], "2025-06-10")
        self.assertEqual(created["last_service_reading"], "22000.00")
        detail_url = f"{self.vehicles_url}/{created['id']}"
        self.assertEqual(self.client.get(detail_url, params=self.scope).json()["data"], created)
        search = self.client.get(self.vehicles_url, params=self.scope | {"search": "ab1234"})
        self.assertEqual(search.json()["data"], [created])
        edited = self.client.put(detail_url, params=self.scope, json=payload | {"seat_count": 36})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["data"]["seat_count"], 36)
        self.assertEqual(self.client.delete(detail_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(detail_url, params=self.scope).status_code, 404)

    def test_session_scope_and_validation(self):
        saved = self.client.post(self.vehicles_url, params=self.scope, json=self.basic)
        self.assertEqual(saved.status_code, 201, saved.text)
        duplicate = self.client.post(self.vehicles_url, params=self.scope, json=self.basic | {
            "registration_number": " AS01AB1234 ",
        })
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        next_session = self.scope | {"session_id": 3}
        url = f"{self.vehicles_url}/{saved.json()['data']['id']}"
        self.assertEqual(self.client.get(url, params=next_session).status_code, 404)
        self.assertEqual(self.client.post(self.vehicles_url, params=next_session, json=self.basic).status_code, 201)
        for invalid in ({"seat_count": 0}, {"meter_reading": -1}, {"puc_expiry_date": "31/02/2026"}):
            response = self.client.post(self.vehicles_url, params=self.scope, json=self.basic | invalid)
            self.assertEqual(response.status_code, 422, response.text)
