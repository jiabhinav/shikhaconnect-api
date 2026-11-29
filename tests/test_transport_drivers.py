import unittest

import catalog_setup
import test_sessions
from models.transport_route import TransportRoute
from routers.transport_drivers import router as driver_router


class TransportDriverTests(unittest.TestCase):
    tearDown = test_sessions.SessionTests.tearDown
    drivers_url = "/schools/transport-drivers"
    scope = {"school_id": 1, "session_id": 1}

    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(driver_router, prefix="/schools")
        self.route = TransportRoute(**self.scope, name="North")
        self.other_route = TransportRoute(school_id=1, session_id=3, name="North")
        self.db.add_all([self.route, self.other_route])
        self.db.commit()
        address = {"line_1": "42 Station Road", "country": "India", "state": "Delhi",
                   "city": "Delhi", "pin_code": "110001"}
        self.payload = {
            "first_name": "Test", "last_name": "Person", "father_name": "Parent One", "mother_name": "Parent Two",
            "contact_number": "9000000000", "date_of_birth": "15/09/1990", "role": "Driver",
            "email": "driver@example.com", "nationality": "Indian", "imei_number": "012345678901234",
            "device_id": "GPS-1", "salary": "20000", "joining_date": "",
            "permanent_address": address, "current_address": address | {"landmark": "Market"},
            "route_id": self.route.id,
        }

    def test_create_filter_edit_and_delete(self):
        response = self.client.post(self.drivers_url, params=self.scope, json=self.payload)
        self.assertEqual(response.status_code, 201, response.text)
        driver = response.json()["data"]
        self.assertEqual(driver["role"], "driver")
        self.assertEqual(driver["date_of_birth"], "1990-09-15")
        self.assertIsNone(driver["joining_date"])
        self.assertEqual(driver["current_address"]["landmark"], "Market")
        self.assertEqual(driver["route_id"], self.route.id)
        item_url = f"{self.drivers_url}/{driver['id']}"
        self.assertEqual(self.client.get(item_url, params=self.scope).json()["data"], driver)

        result = self.client.get(self.drivers_url, params=self.scope | {
            "search": "Test Person", "role": "driver", "route_id": self.route.id,
        })
        self.assertEqual(result.json()["data"], [driver])
        edited = self.client.put(item_url, params=self.scope, json=self.payload | {"role": "conductor", "route_id": None})
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["data"]["role"], "conductor")
        self.assertIsNone(edited.json()["data"]["route_id"])
        self.assertEqual(self.client.delete(item_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(item_url, params=self.scope).status_code, 404)

    def test_rejects_other_session_route_and_invalid_fields(self):
        for changes in (
            {"route_id": self.other_route.id}, {"role": "teacher"}, {"imei_number": "12345"},
            {"date_of_birth": ""}, {"current_address": {"line_1": "Incomplete"}},
        ):
            response = self.client.post(self.drivers_url, params=self.scope, json=self.payload | changes)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get(self.drivers_url, params=self.scope).json()["data"], [])
