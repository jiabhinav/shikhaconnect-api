import unittest

import catalog_setup
import test_sessions
from routers.transport_stops import router as transport_stop_router


class TransportStopTests(unittest.TestCase):
    tearDown = test_sessions.SessionTests.tearDown
    stops_url = "/schools/transport-stops"
    scope = {"school_id": 1, "session_id": 1}

    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(transport_stop_router, prefix="/schools")

    def test_create_search_edit_and_delete(self):
        payload = {
            "name": "Main Market",
            "student_one_way_fare": "350.50",
            "student_round_trip_fare": "600.00",
            "description": "Near the east gate",
            "latitude": 28.613923,
            "longitude": 77.209021,
            "address": "42 Station Road",
        }
        response = self.client.post(self.stops_url, params=self.scope, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        stop = response.json()["data"]
        self.assertEqual({field: stop[field] for field in payload}, payload)

        detail_url = f"{self.stops_url}/{stop['id']}"
        self.assertEqual(self.client.get(detail_url, params=self.scope).json()["data"], stop)
        listing = self.client.get(self.stops_url, params=self.scope | {"search": "station"})
        self.assertEqual(listing.json()["data"], [stop])
        self.assertEqual(self.client.get(detail_url, params=self.scope | {"session_id": 3}).status_code, 404)

        update = self.client.put(detail_url, params=self.scope, json=payload | {"student_one_way_fare": "400"})
        self.assertEqual(update.status_code, 200, update.text)
        self.assertEqual(update.json()["data"]["student_one_way_fare"], "400.00")
        self.assertEqual(self.client.delete(detail_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(detail_url, params=self.scope).status_code, 404)

    def test_validation_and_uniqueness_per_session(self):
        payload = {"name": "Main Market"}
        for invalid in ({"name": " "}, {"latitude": 91}, {"longitude": -181}, {"student_round_trip_fare": "-0.01"}):
            response = self.client.post(self.stops_url, params=self.scope, json=payload | invalid)
            self.assertEqual(response.status_code, 422, response.text)

        self.assertEqual(self.client.post(self.stops_url, params=self.scope, json=payload).status_code, 201)
        duplicate = self.client.post(self.stops_url, params=self.scope, json={"name": " main market "})
        self.assertEqual(duplicate.status_code, 409, duplicate.text)
        other_session = self.scope | {"session_id": 3}
        self.assertEqual(self.client.post(self.stops_url, params=other_session, json=payload).status_code, 201)
