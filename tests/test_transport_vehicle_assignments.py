import unittest
from datetime import date

import catalog_setup
import test_sessions
from models.transport_driver import TransportDriver
from models.transport_route import TransportRoute
from models.transport_vehicle import TransportVehicle
from routers.transport_vehicle_assignments import router as assignment_router


class TransportVehicleAssignmentTests(unittest.TestCase):
    tearDown = test_sessions.SessionTests.tearDown
    assignments_url = "/schools/transport-vehicle-assignments"
    scope = {"school_id": 1, "session_id": 1}

    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(assignment_router, prefix="/schools")
        self.route = TransportRoute(**self.scope, name="North")
        self.vehicle = TransportVehicle(**self.scope, name="Bus 1", registration_number="AS01AB1234", seat_count=32)
        person = {
            "last_name": "Person", "father_name": "Parent One", "mother_name": "Parent Two",
            "contact_number": "9000000000", "date_of_birth": date(1990, 9, 15),
            "email": "staff@example.com", "nationality": "Indian", "imei_number": "012345678901234",
            "device_id": "GPS-1", "permanent_address": {}, "current_address": {},
        }
        self.driver = TransportDriver(**self.scope, **person, first_name="Driver", role="driver")
        self.conductor = TransportDriver(**self.scope, **person, first_name="Conductor", role="conductor")
        self.db.add_all([self.route, self.vehicle, self.driver, self.conductor])
        self.db.commit()
        self.payload = {
            "route_id": self.route.id, "vehicle_id": self.vehicle.id,
            "driver_id": self.driver.id, "conductor_id": self.conductor.id, "slot_count": 2,
        }

    def test_create_list_edit_and_delete(self):
        created = self.client.post(self.assignments_url, params=self.scope, json=self.payload)
        self.assertEqual(created.status_code, 201, created.text)
        data = created.json()["data"]
        self.assertEqual((data["route_name"], data["driver_name"], data["conductor_name"]),
                         ("North", "Driver Person", "Conductor Person"))
        item_url = f"{self.assignments_url}/{data['id']}"
        self.assertEqual(self.client.get(item_url, params=self.scope).json()["data"], data)
        listing = self.client.get(self.assignments_url, params=self.scope | {"search": "AB1234"})
        self.assertEqual(listing.json()["data"], [data])
        self.assertEqual(self.client.post(self.assignments_url, params=self.scope, json=self.payload).status_code, 409)

        changed = self.client.put(item_url, params=self.scope, json=self.payload | {"slot_count": 3})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["data"]["slot_count"], 3)
        self.assertEqual(self.client.delete(item_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(item_url, params=self.scope).status_code, 404)

    def test_validates_reference_scope_staff_roles_and_status(self):
        other = TransportVehicle(school_id=1, session_id=3, name="Bus 2", registration_number="AS01AB5678", seat_count=32)
        self.db.add(other)
        self.db.commit()
        for changes in ({"vehicle_id": other.id}, {"driver_id": self.conductor.id}, {"slot_count": 0}):
            response = self.client.post(self.assignments_url, params=self.scope, json=self.payload | changes)
            self.assertEqual(response.status_code, 422, response.text)
        self.conductor.is_active = False
        self.db.commit()
        response = self.client.post(self.assignments_url, params=self.scope, json=self.payload)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("active conductor", response.json()["detail"])
