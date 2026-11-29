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
            "device_id": "GPS-1", "licence_number": "DL-123", "salary": "20000", "joining_date": "",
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

    def test_email_can_be_omitted_or_cleared(self):
        payload = {key: value for key, value in self.payload.items() if key != "email"}
        created = self.client.post(self.drivers_url, params=self.scope, json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertIsNone(created.json()["data"]["email"])
        item_url = f"{self.drivers_url}/{created.json()['data']['id']}"

        for changes, expected in (
            ({"email": "driver@example.com"}, "driver@example.com"),
            ({}, "driver@example.com"),
            ({"email": "  "}, None),
        ):
            updated = self.client.put(item_url, params=self.scope, json=payload | changes)
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["data"]["email"], expected)
        invalid = self.client.put(item_url, params=self.scope, json=payload | {"email": "invalid"})
        self.assertEqual(invalid.status_code, 422, invalid.text)

    def test_imei_can_be_omitted_or_cleared(self):
        payload = {key: value for key, value in self.payload.items() if key != "imei_number"}
        created = self.client.post(self.drivers_url, params=self.scope, json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertIsNone(created.json()["data"]["imei_number"])
        item_url = f"{self.drivers_url}/{created.json()['data']['id']}"

        for changes, expected in (
            ({"imei_number": "012345678901234"}, "012345678901234"),
            ({}, "012345678901234"),
            ({"imei_number": ""}, None),
        ):
            updated = self.client.put(item_url, params=self.scope, json=payload | changes)
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["data"]["imei_number"], expected)

    def test_device_id_can_be_omitted_or_blank(self):
        payload = {key: value for key, value in self.payload.items() if key != "device_id"}
        created = self.client.post(self.drivers_url, params=self.scope, json=payload | {"device_id": ""})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertIsNone(created.json()["data"]["device_id"])
        item_url = f"{self.drivers_url}/{created.json()['data']['id']}"
        for changes, expected in (({"device_id": "GPS-1"}, "GPS-1"), ({}, "GPS-1"), ({"device_id": ""}, None)):
            response = self.client.put(item_url, params=self.scope, json=payload | changes)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["data"]["device_id"], expected)

    def test_licence_required_only_for_driver(self):
        payload = {key: value for key, value in self.payload.items() if key != "licence_number"}
        invalid = self.client.post(self.drivers_url, params=self.scope, json=payload)
        self.assertEqual(invalid.status_code, 422, invalid.text)
        self.assertIn("Licence number is required", invalid.json()["detail"][0]["msg"])

        created = self.client.post(self.drivers_url, params=self.scope, json=payload | {"role": "conductor"})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertIsNone(created.json()["data"]["licence_number"])
        item_url = f"{self.drivers_url}/{created.json()['data']['id']}"
        self.assertEqual(self.client.put(item_url, params=self.scope, json=payload | {
            "licence_number": " ",
        }).status_code, 422)
        self.assertEqual(self.client.put(item_url, params=self.scope, json=self.payload).status_code, 200)

    def test_rejects_other_session_route_and_invalid_fields(self):
        for changes in (
            {"route_id": self.other_route.id}, {"role": "teacher"}, {"imei_number": "12345"},
            {"date_of_birth": ""}, {"current_address": {"line_1": "Incomplete"}},
        ):
            response = self.client.post(self.drivers_url, params=self.scope, json=self.payload | changes)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get(self.drivers_url, params=self.scope).json()["data"], [])
