import unittest

import test_transport_vehicle_assignments
from models.class_section import SchoolClass, Section
from models.student import Student
from models.transport_route_stop import TransportRouteStop, TransportRouteStopMapping
from models.transport_stop import TransportStop
from models.transport_vehicle_assignment import TransportVehicleAssignment
from routers.transport_route_stops import router as mapping_router
from routers.transport_student_allocations import router as allocation_router


class StudentTransportAllocationTests(unittest.TestCase):
    tearDown = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.tearDown
    assignments_url = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.assignments_url
    scope = test_transport_vehicle_assignments.TransportVehicleAssignmentTests.scope
    allocations_url = "/schools/transport-student-stop-allocations"

    def setUp(self):
        test_transport_vehicle_assignments.TransportVehicleAssignmentTests.setUp(self)
        self.client.app.include_router(allocation_router, prefix="/schools")
        self.client.app.include_router(mapping_router, prefix="/schools")
        assignment = TransportVehicleAssignment(**self.scope, **self.payload)
        school_class = SchoolClass(**self.scope, name="III", class_order=3)
        section = Section(**self.scope, name="A")
        stop = TransportStop(**self.scope, name="Market")
        other_stop = TransportStop(**self.scope, name="Station")
        self.db.add_all([assignment, school_class, section, stop, other_stop])
        self.db.flush()
        self.mapping = TransportRouteStopMapping(**self.scope, route_id=self.route.id)
        self.db.add(self.mapping)
        self.db.flush()
        self.db.add(TransportRouteStop(mapping_id=self.mapping.id, route_id=self.route.id, stop_id=stop.id, pickup_order=1, drop_off_order=1))
        student_fields = self.scope | {
            "class_id": school_class.id, "section_id": section.id, "mobile_number": "123",
            "gender": "Male", "nationality": "Indian", "father_name": "Father", "mother_name": "Mother",
            "line_1": "Street", "city": "City", "country": "India", "state": "State",
        }
        student = Student(**student_fields, first_name="Aman")
        self.db.add_all([student, Student(**(student_fields | {"section_id": None}), first_name="Other")])
        self.db.commit()
        self.section_id, self.class_id, self.other_stop_id = section.id, school_class.id, other_stop.id
        self.allocation = {
            "student_id": student.id, "assignment_id": assignment.id, "stop_id": stop.id,
            "enable_date": "01/07/2025", "trip_type": "round_trip", "slot": 2,
        }
        self.student_url = f"{self.allocations_url}/{student.id}"

    def test_lists_unallocated_students_and_saves_each_row(self):
        params = self.scope | {"class_id": self.class_id, "section_id": self.section_id}
        rows = self.client.get(self.allocations_url, params=params).json()["data"]
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["allocation"])
        created = self.client.post(self.allocations_url, params=self.scope, json=self.allocation)
        self.assertEqual(created.status_code, 201, created.text)
        row = created.json()
        self.assertEqual(row["allocation"]["registration_number"], "AS01AB1234")
        self.assertEqual(row["allocation"]["enable_date"], "2025-07-01")
        self.assertEqual(self.client.get(self.allocations_url, params=params).json()["data"], [row])
        self.assertEqual(self.client.post(self.allocations_url, params=self.scope, json=self.allocation).status_code, 409)

        edited = {key: value for key, value in self.allocation.items() if key != "student_id"}
        response = self.client.put(self.student_url, params=self.scope, json=edited | {"trip_type": "pickup", "slot": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["allocation"]["slot"], 1)
        self.assertEqual(self.client.delete(self.student_url, params=self.scope).status_code, 204)
        self.assertIsNone(self.client.get(self.student_url, params=self.scope).json()["allocation"])

    def test_validates_selection_and_protects_existing_allocation(self):
        for invalid in ({"stop_id": self.other_stop_id}, {"slot": 3}):
            response = self.client.post(self.allocations_url, params=self.scope, json=self.allocation | invalid)
            self.assertEqual(response.status_code, 422, response.text)
        created = self.client.post(self.allocations_url, params=self.scope, json=self.allocation)
        self.assertEqual(created.status_code, 201, created.text)

        assignment_url = f"{self.assignments_url}/{self.allocation['assignment_id']}"
        response = self.client.put(assignment_url, params=self.scope, json=self.payload | {"slot_count": 1})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.client.delete(assignment_url, params=self.scope).status_code, 409)
        mapping_url = f"/schools/transport-route-stop-mappings/{self.mapping.id}"
        response = self.client.put(mapping_url, params=self.scope, json={
            "stops": [{"stop_id": self.allocation["stop_id"], "pickup_order": 2, "drop_off_order": 2}],
        })
        self.assertEqual(response.status_code, 200, response.text)
        stop_row_id = response.json()["stops"][0]["id"]
        removed = self.client.delete(f"{mapping_url}/stops/{stop_row_id}", params=self.scope)
        self.assertEqual(removed.status_code, 409, removed.text)
        removed = self.client.delete(
            f"/schools/transport-route-stop-mappings/stops/{stop_row_id}", params=self.scope,
        )
        self.assertEqual(removed.status_code, 409, removed.text)
        self.assertEqual(self.client.delete(mapping_url, params=self.scope).status_code, 409)
        available = self.client.get(self.assignments_url, params=self.scope | {"stop_id": self.allocation["stop_id"]})
        self.assertEqual(available.json()["data"][0]["id"], self.allocation["assignment_id"])
