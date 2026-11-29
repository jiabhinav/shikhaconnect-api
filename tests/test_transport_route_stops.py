import os
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, inspect

import catalog_setup
import test_sessions
from database.transport_route_stop_table import migrate_transport_route_stop_mappings
from models.transport_route import TransportRoute
from models.transport_stop import TransportStop
from models.transport_route_stop import TransportRouteStopMapping
from routers.transport_route_stops import router as mapping_router
from routers.transport_routes import router as route_router


class TransportRouteStopTests(unittest.TestCase):
    tearDown = test_sessions.SessionTests.tearDown
    mapping_url = "/schools/transport-route-stop-mappings"
    scope = {"school_id": 1, "session_id": 1}

    def setUp(self):
        catalog_setup.setUp(self)
        self.client.app.include_router(mapping_router, prefix="/schools")
        self.client.app.include_router(route_router, prefix="/schools")
        route = TransportRoute(**self.scope, id=31, name="North Route")
        first = TransportStop(**self.scope, name="Market")
        second = TransportStop(**self.scope, name="Station")
        other = TransportStop(school_id=1, session_id=3, name="Other Session")
        third = TransportStop(**self.scope, name="Park")
        self.db.add_all([route, first, second, third, other])
        self.db.commit()
        self.route_id, self.first_id, self.second_id, self.other_id = route.id, first.id, second.id, other.id
        self.third_id = third.id

    def test_create_list_merge_and_delete_mapping(self):
        stops = [
            {"stop_id": self.first_id, "pickup_order": 1, "pickup_time": "07:30", "drop_off_order": 2},
            {"stop_id": self.second_id, "pickup_order": 2, "drop_off_order": 1, "drop_off_time": "15:15"},
        ]
        payload = {"route_id": self.route_id, "stop_count": 2, "stops": stops}
        response = self.client.post(self.mapping_url, params=self.scope, json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        mapping_id = response.json()["id"]
        self.assertNotEqual(mapping_id, self.route_id)
        stored_mapping = self.db.get(TransportRouteStopMapping, mapping_id)
        self.assertEqual((stored_mapping.school_id, stored_mapping.session_id), (1, 1))
        detail_url = f"{self.mapping_url}/{mapping_id}"
        self.assertEqual(response.json()["stops"][0]["pickup_time"], "07:30:00")
        self.assertEqual(response.json()["stops"][0]["stop_name"], "Market")
        first_stop, second_stop = response.json()["stops"]
        self.assertEqual(first_stop["mapping_id"], mapping_id)
        self.assertIsInstance(first_stop["id"], int)
        self.assertIsInstance(second_stop["id"], int)
        self.assertNotEqual(first_stop["id"], second_stop["id"])
        self.assertEqual(self.client.post(self.mapping_url, params=self.scope, json=payload).status_code, 200)

        listing = self.client.get(self.mapping_url, params=self.scope | {"search": "north"}).json()
        self.assertEqual(response.json()["skipped_stop_ids"], [])
        self.assertEqual(listing["data"], [{
            key: value for key, value in response.json().items() if key not in {"message", "skipped_stop_ids"}
        }])
        self.assertNotIn("mapping_name", listing["data"][0])
        changed = self.client.put(detail_url, params=self.scope, json={"stops": [
            {"stop_id": self.second_id, "pickup_order": 3, "pickup_time": "08:00"},
            {"stop_id": self.third_id, "pickup_order": 2},
        ]})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["stop_count"], 3)
        merged = {stop["stop_id"]: stop for stop in changed.json()["stops"]}
        self.assertEqual(merged[self.first_id], first_stop)
        self.assertEqual(merged[self.second_id]["id"], second_stop["id"])
        self.assertEqual(merged[self.second_id]["pickup_time"], "08:00:00")
        self.assertNotIn(merged[self.third_id]["id"], (first_stop["id"], second_stop["id"]))

        swapped = self.client.put(detail_url, params=self.scope, json={"stops": [
            {"stop_id": self.second_id, "pickup_order": 2},
            {"stop_id": self.third_id, "pickup_order": 3},
        ]})
        self.assertEqual(swapped.status_code, 200, swapped.text)
        self.assertEqual([stop["stop_id"] for stop in swapped.json()["stops"]],
                         [self.first_id, self.second_id, self.third_id])
        conflict = self.client.put(detail_url, params=self.scope, json={"stops": [
            {"stop_id": self.second_id, "pickup_order": 1, "pickup_time": "08:10"},
        ]})
        self.assertEqual(conflict.status_code, 200, conflict.text)
        saved = {stop["stop_id"]: stop for stop in conflict.json()["stops"]}
        self.assertEqual(saved[self.first_id], first_stop | {"pickup_order": 2})
        self.assertEqual(saved[self.second_id]["pickup_order"], 1)
        self.assertEqual(saved[self.second_id]["pickup_time"], "08:10:00")
        self.assertEqual(self.client.get(detail_url, params=self.scope).json(), conflict.json())
        renamed = self.client.put(f"/schools/transport-routes/{self.route_id}", params=self.scope, json={
            "name": "North Express",
        })
        self.assertEqual(renamed.status_code, 200, renamed.text)
        listing = self.client.get(self.mapping_url, params=self.scope | {"search": "express"}).json()
        self.assertEqual(listing["data"][0]["id"], mapping_id)
        self.assertEqual(listing["data"][0]["route_name"], "North Express")
        self.assertEqual(self.client.get(detail_url, params=self.scope).json()["route_name"], "North Express")

        self.assertEqual(self.client.delete(detail_url, params=self.scope).status_code, 204)
        self.assertEqual(self.client.get(detail_url, params=self.scope).status_code, 404)
        self.assertIsNotNone(self.db.get(TransportRoute, self.route_id))
        self.assertIsNotNone(self.db.get(TransportStop, self.second_id))

    def test_adds_a_different_stop_when_default_orders_are_taken(self):
        first = {"stop_id": self.first_id, "pickup_order": 1, "drop_off_order": 1, "pickup_time": "07:30"}
        created = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": self.route_id, "stops": [first],
        })
        self.assertEqual(created.status_code, 201, created.text)
        mapping_id = created.json()["id"]
        saved = self.client.put(f"{self.mapping_url}/{mapping_id}", params=self.scope, json={
            "stop_count": 2,
            "stops": [
                {"stop_id": self.second_id, "pickup_order": 1, "drop_off_order": 1, "pickup_time": "07:45"},
                first,
            ],
        })
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["id"], mapping_id)
        previous, added = saved.json()["stops"]
        self.assertEqual(previous, created.json()["stops"][0])
        self.assertEqual((added["stop_id"], added["pickup_order"], added["drop_off_order"]),
                         (self.second_id, 2, 2))

    def test_post_skips_saved_stops_and_inserts_new_ones(self):
        first = {"stop_id": self.first_id, "pickup_order": 1, "pickup_time": "07:30"}
        created = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": self.route_id, "stops": [first],
        })
        self.assertEqual(created.status_code, 201, created.text)
        payload = {"route_id": self.route_id, "stop_count": 2, "stops": [
            first | {"pickup_time": "09:30"},
            {"stop_id": self.second_id, "pickup_order": 1},
        ]}
        added = self.client.post(self.mapping_url, params=self.scope, json=payload)
        self.assertEqual(added.status_code, 201, added.text)
        self.assertEqual(added.json()["id"], created.json()["id"])
        self.assertEqual(added.json()["skipped_stop_ids"], [self.first_id])
        self.assertIn("were skipped", added.json()["message"])
        old_stop, new_stop = added.json()["stops"]
        self.assertEqual(old_stop, created.json()["stops"][0])
        self.assertEqual((new_stop["stop_id"], new_stop["pickup_order"]), (self.second_id, 2))

        repeated = self.client.post(self.mapping_url, params=self.scope, json=payload)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["stops"], added.json()["stops"])
        self.assertEqual(repeated.json()["skipped_stop_ids"], [self.first_id, self.second_id])
        self.assertIn("No stops were added", repeated.json()["message"])

    def test_delete_only_the_selected_mapping_stop_row(self):
        saved = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": self.route_id,
            "stops": [{"stop_id": self.first_id, "pickup_order": 1},
                      {"stop_id": self.second_id, "pickup_order": 2}],
        }).json()
        first, second = saved["stops"]
        other_route = TransportRoute(**self.scope, name="West Route")
        self.db.add(other_route)
        self.db.commit()
        other_mapping = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": other_route.id, "stops": [{"stop_id": self.first_id, "pickup_order": 1}],
        }).json()
        wrong_mapping_url = f"{self.mapping_url}/{other_mapping['id']}/stops/{first['id']}"
        self.assertEqual(self.client.delete(wrong_mapping_url, params=self.scope).status_code, 404)

        detail_url = f"{self.mapping_url}/{saved['id']}"
        stop_url = f"{detail_url}/stops/{first['id']}"
        self.assertEqual(self.client.delete(stop_url, params=self.scope | {"session_id": 3}).status_code, 404)
        deleted = self.client.delete(stop_url, params=self.scope)
        self.assertEqual(deleted.status_code, 204, deleted.text)
        remaining = self.client.get(detail_url, params=self.scope).json()
        self.assertEqual(remaining["stops"], [second])
        self.assertEqual(remaining["stop_count"], 1)
        self.assertIsNotNone(self.db.get(TransportStop, self.first_id))

        by_id_url = f"{self.mapping_url}/stops/{second['id']}"
        self.assertEqual(self.client.delete(by_id_url, params=self.scope | {"session_id": 3}).status_code, 404)
        deleted = self.client.delete(by_id_url, params=self.scope)
        self.assertEqual(deleted.status_code, 204, deleted.text)
        self.assertEqual(self.client.get(detail_url, params=self.scope).json()["stops"], [])
        self.assertIsNotNone(self.db.get(TransportStop, self.second_id))

    def test_rejects_duplicate_stop_ids_and_out_of_session_stops(self):
        stops = [{"stop_id": self.first_id, "pickup_order": 1}, {"stop_id": self.first_id, "pickup_order": 2}]
        response = self.client.post(self.mapping_url, params=self.scope, json={"route_id": self.route_id, "stops": stops})
        self.assertEqual(response.status_code, 422, response.text)
        response = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": self.route_id, "stops": [{"stop_id": self.other_id, "drop_off_order": 1}],
        })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["stop_ids"], [self.other_id])
        wrong_count = self.client.post(self.mapping_url, params=self.scope, json={
            "route_id": self.route_id, "stop_count": 2, "stops": [{"stop_id": self.first_id, "pickup_order": 1}],
        })
        self.assertEqual(wrong_count.status_code, 422, wrong_count.text)


    def test_stores_offset_times_in_local_timezone(self):
        with patch.dict(os.environ, {"APP_TIMEZONE": "Asia/Kolkata"}):
            response = self.client.post(self.mapping_url, params=self.scope, json={
                "route_id": self.route_id,
                "stops": [{
                    "stop_id": self.first_id, "pickup_order": 1, "drop_off_order": 1,
                    "pickup_time": "02:00:00Z", "drop_off_time": "16:15:00+06:30",
                }],
            })
        self.assertEqual(response.status_code, 201, response.text)
        stop, = response.json()["stops"]
        self.assertEqual((stop["pickup_time"], stop["drop_off_time"]), ("07:30:00", "15:15:00"))
        detail_url = f"{self.mapping_url}/{response.json()['id']}"
        saved, = self.client.get(detail_url, params=self.scope).json()["stops"]
        self.assertEqual(saved, stop)



class RouteStopMappingMigrationTests(unittest.TestCase):
    def test_backfills_one_mapping_per_route_without_changing_existing_stops(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE transport_route_stops (route_id INTEGER, stop_id INTEGER)")
            connection.exec_driver_sql(
                "CREATE TABLE transport_route_stop_mappings (id INTEGER PRIMARY KEY, route_id INTEGER UNIQUE, mapping_name TEXT NOT NULL)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE transport_routes (id INTEGER PRIMARY KEY, school_id INTEGER, session_id INTEGER)"
            )
            connection.exec_driver_sql("INSERT INTO transport_routes VALUES (31, 18, 29), (32, 19, 30)")
            connection.exec_driver_sql("INSERT INTO transport_route_stops VALUES (31, 4), (31, 5), (32, 4)")
            connection.exec_driver_sql("INSERT INTO transport_route_stop_mappings VALUES (90, 32, 'Old label')")
            migrate_transport_route_stop_mappings(connection)
            migrate_transport_route_stop_mappings(connection)
            mappings = connection.exec_driver_sql(
                "SELECT id, route_id, school_id, session_id FROM transport_route_stop_mappings ORDER BY route_id"
            ).all()
            self.assertEqual([row.route_id for row in mappings], [31, 32])
            self.assertEqual(mappings[1].id, 90)
            self.assertEqual(connection.exec_driver_sql(
                "SELECT mapping_id FROM transport_route_stops ORDER BY route_id, stop_id"
            ).scalars().all(), [mappings[0].id, mappings[0].id, 90])
            self.assertEqual([(row.school_id, row.session_id) for row in mappings], [(18, 29), (19, 30)])
            self.assertNotIn("mapping_name", {col["name"] for col in
                             inspect(connection).get_columns("transport_route_stop_mappings")})
            self.assertEqual(connection.exec_driver_sql("SELECT COUNT(*) FROM transport_route_stops").scalar_one(), 3)
