import unittest

import test_transport_vehicle_assignments
from models.transport_vehicle_assignment import TransportVehicleAssignment
from routers.transport_vehicle_logs import router as logs_router


class TransportVehicleLogTests(unittest.TestCase):
    tearDown = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.tearDown
    assignments_url = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.assignments_url
    scope = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.scope
    logs_url = "/schools/transport-vehicle-logs"

    def setUp(self):
        test_transport_vehicle_assignments.TransportVehicleAssignmentTests.setUp(self)
        self.client.app.include_router(logs_router, prefix="/schools")
        self.db.add(TransportVehicleAssignment(**self.scope, **self.payload))
        self.db.commit()
        self.log_payload = {
            "vehicle_id": self.vehicle.id, "driver_id": self.driver.id,
            "date": "15/06/2025", "quantity_litres": "34.500", "amount": "3400.25",
            "meter_reading": "12000.00", "description": "Diesel refill",
        }

    def test_create_list_service_edit_and_delete(self):
        response = self.client.post(self.logs_url, params=self.scope, json=self.log_payload)
        self.assertEqual(response.status_code, 201, response.text)
        row = response.json()["data"]
        self.assertEqual((row["log_type"], row["date"], row["quantity_litres"]),
                         ("fuel_refill", "2025-06-15", "34.500"))
        detail_url = f"{self.logs_url}/{row['id']}"
        self.assertEqual(self.client.get(detail_url, params=self.scope).json()["data"], row)
        listing = self.client.get(self.logs_url, params=self.scope | {
            "log_type": "fuel_refill", "start_date": "01/06/2025", "end_date": "2025-06-30",
        })
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()["data"], [row])

        self.db.query(TransportVehicleAssignment).delete()
        self.db.commit()
        servicing = self.log_payload | {"log_type": "servicing", "quantity_litres": None, "description": "Oil change"}
        updated = self.client.put(detail_url, params=self.scope, json=servicing)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["data"]["log_type"], "servicing")
        self.assertEqual(self.client.delete(detail_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(detail_url, params=self.scope).status_code, 404)

    def test_fuel_quantity_and_matching_assignment_required(self):
        for invalid in ({"quantity_litres": None}, {"driver_id": self.conductor.id}, {"amount": "-1"}):
            response = self.client.post(self.logs_url, params=self.scope, json=self.log_payload | invalid)
            self.assertEqual(response.status_code, 422, response.text)
        servicing = self.log_payload | {"log_type": "servicing", "quantity_litres": None}
        self.assertEqual(self.client.post(self.logs_url, params=self.scope, json=servicing).status_code, 201)
        listing = self.client.get(self.logs_url, params=self.scope | {"session_id": 3})
        self.assertEqual(listing.json()["data"], [])
