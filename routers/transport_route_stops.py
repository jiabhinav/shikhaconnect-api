from itertools import count
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import PositiveInt
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from dependencies.transport import TransportDB
from models.transport_route import TransportRoute
from models.transport_route_stop import TransportRouteStop, TransportRouteStopMapping
from models.transport_stop import TransportStop
from models.transport_student_allocation import TransportStudentAllocation
from schemas.enums import TransportTripType
from routers.transport_routes import find_route
from schemas.transport_route_stop import (
    RouteMappingListResult, RouteMappingPostResult, RouteMappingResult, RouteStopResponse,
    RouteStopWrite, RouteStopsCreate, RouteStopsWrite,
)

router = APIRouter(prefix="/transport-route-stop-mappings", tags=["Transport"])


def route_links(db, mapping_id):
    return db.query(TransportRouteStop).filter_by(mapping_id=mapping_id)


def mapping_query(db, school_id, session_id):
    return db.query(TransportRouteStopMapping, TransportRoute).join(
        TransportRoute, TransportRoute.id == TransportRouteStopMapping.route_id,
    ).filter(
        TransportRouteStopMapping.school_id == school_id, TransportRouteStopMapping.session_id == session_id,
        TransportRoute.school_id == school_id, TransportRoute.session_id == session_id,
    )


def find_mapping(db, school_id, session_id, mapping_id, *, lock=False):
    query = mapping_query(db, school_id, session_id).filter(TransportRouteStopMapping.id == mapping_id)
    if lock:
        route_id = query.with_entities(TransportRoute.id).scalar()
        if route_id is None:
            raise HTTPException(404, "Route–stop mapping not found in this school session")
        find_route(db, school_id, session_id, route_id, lock=True)
    row = query.one_or_none()
    if row is None:
        raise HTTPException(404, "Route–stop mapping not found in this school session")
    return row


def mapping_stops(db, mapping_ids):
    stops = {mapping_id: [] for mapping_id in mapping_ids}
    if not stops:
        return stops
    links = db.query(TransportRouteStop).filter(TransportRouteStop.mapping_id.in_(stops)).options(
        joinedload(TransportRouteStop.stop),
    ).order_by(
        TransportRouteStop.pickup_order.asc().nulls_last(),
        TransportRouteStop.drop_off_order.asc().nulls_last(),
        TransportRouteStop.stop_id,
    )
    for link in links:
        stops[link.mapping_id].append(RouteStopResponse(
            id=link.id, mapping_id=link.mapping_id, stop_id=link.stop_id, stop_name=link.stop.name, pickup_order=link.pickup_order,
            drop_off_order=link.drop_off_order, pickup_time=link.pickup_time, drop_off_time=link.drop_off_time,
        ))
    return stops


def mapping_details(mapping, route, stops):
    return RouteMappingResult(
        id=mapping.id, route_id=route.id, route_name=route.name,
        school_id=mapping.school_id, session_id=mapping.session_id, stop_count=len(stops), stops=stops,
    )


def resolve_saved_stop_orders(existing, stops):
    submitted = list(stops)
    submitted_ids = {stop.stop_id for stop in submitted}
    displaced = {}
    for field in ("pickup_order", "drop_off_order"):
        omitted = {
            getattr(link, field): link for link in existing.values()
            if link.stop_id not in submitted_ids and getattr(link, field) is not None
        }
        occupied = set(omitted)
        requested = {getattr(stop, field) for stop in submitted if getattr(stop, field) is not None}

        def priority(index):
            stop = submitted[index]
            link = existing.get(stop.stop_id)
            if link is None:
                return 2
            return 0 if getattr(link, field) == getattr(stop, field) else 1

        for index in sorted(range(len(stops)), key=priority):
            stop = submitted[index]
            order = getattr(stop, field)
            if order is None:
                continue
            link = existing.get(stop.stop_id)
            previous = getattr(link, field) if link is not None else None
            if order in occupied:
                taken = occupied | requested
                free_order = previous if previous is not None and previous not in taken else next(
                    value for value in count(1) if value not in taken
                )
                blocking_stop = omitted.pop(order, None) if link is not None else None
                if blocking_stop is not None:
                    displaced.setdefault(blocking_stop.stop_id, {})[field] = free_order
                    occupied.add(free_order)
                else:
                    order = free_order
                    submitted[index] = stop.model_copy(update={field: order})
            occupied.add(order)

    for stop_id, orders in displaced.items():
        link = existing[stop_id]
        values = {
            field: getattr(link, field)
            for field in ("pickup_order", "drop_off_order", "pickup_time", "drop_off_time")
        }
        submitted.append(RouteStopWrite(stop_id=stop_id, **(values | orders)))
    return submitted


def update_route_links(db, mapping, existing, submitted):
    # Move changed orders out of the way before assigning the final orders.
    # This lets two submitted stops swap positions under the unique constraints.
    for field in ("pickup_order", "drop_off_order"):
        reserved = {getattr(link, field) for link in existing.values()}
        reserved.update(getattr(stop, field) for stop in submitted)
        available = (order for order in count(1) if order not in reserved)
        for stop in submitted:
            link = existing.get(stop.stop_id)
            if link is not None and getattr(link, field) not in (None, getattr(stop, field)):
                setattr(link, field, next(available))
    db.flush()

    for stop in submitted:
        link = existing.get(stop.stop_id)
        if link is None:
            db.add(TransportRouteStop(mapping_id=mapping.id, route_id=mapping.route_id, **stop.model_dump()))
        else:
            for field, value in stop.model_dump(exclude={"stop_id"}).items():
                setattr(link, field, value)


def save_mapping(db, route, stops, *, mapping=None):
    try:

        stop_ids = {stop.stop_id for stop in stops}
        matched_ids = {row.id for row in db.query(TransportStop.id).filter(
            TransportStop.school_id == route.school_id,
            TransportStop.session_id == route.session_id,
            TransportStop.id.in_(stop_ids),
        ).order_by(TransportStop.id).with_for_update(read=True, key_share=True)}
        if missing_ids := stop_ids - matched_ids:
            raise HTTPException(422, {
                "message": "All stops must belong to the selected school and session",
                "stop_ids": sorted(missing_ids),
            })

        existing = {}
        if mapping is not None:
            revised = {stop.stop_id: stop for stop in stops}
            for stop_id, trip_type in db.query(
                TransportStudentAllocation.stop_id, TransportStudentAllocation.trip_type,
            ).filter_by(route_id=route.id).filter(TransportStudentAllocation.stop_id.in_(stop_ids)).distinct():
                stop = revised.get(stop_id)
                if (
                    (trip_type != TransportTripType.DROP_OFF and stop.pickup_order is None)
                    or (trip_type != TransportTripType.PICKUP and stop.drop_off_order is None)
                ):
                    raise HTTPException(409, "Remove or move the student allocations before changing their route stops")
            existing = {link.stop_id: link for link in route_links(db, mapping.id).all()}
        else:
            mapping = TransportRouteStopMapping(route_id=route.id, school_id=route.school_id, session_id=route.session_id)
            db.add(mapping)
            db.flush()
        update_route_links(db, mapping, existing, resolve_saved_stop_orders(existing, stops))
        db.flush()
        result = mapping_details(mapping, route, mapping_stops(db, [mapping.id])[mapping.id])
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Route–stop mapping conflicts with existing transport records") from exc
    except Exception:
        db.rollback()
        raise


@router.post("", status_code=201, response_model=RouteMappingPostResult, responses={
    200: {"model": RouteMappingPostResult, "description": "All submitted stops were already mapped"},
})
def create_mapping(
    school_id: PositiveInt, session_id: PositiveInt, payload: RouteStopsCreate, response: Response, db: TransportDB,
):
    """Add stops to a route, skipping any that are already mapped."""
    route = find_route(db, school_id, session_id, payload.route_id, lock=True)
    mapping = db.query(TransportRouteStopMapping).filter_by(route_id=route.id).one_or_none()
    saved = mapping_stops(db, [mapping.id])[mapping.id] if mapping is not None else []
    saved_ids = {stop.stop_id for stop in saved}
    skipped = [stop.stop_id for stop in payload.stops if stop.stop_id in saved_ids]
    new_stops = [stop for stop in payload.stops if stop.stop_id not in saved_ids]

    if new_stops:
        result = save_mapping(db, route, new_stops, mapping=mapping)
        message = "New stops added. Stops already mapped to this route were skipped." if skipped else "Stops added."
    else:
        response.status_code = 200
        result = mapping_details(mapping, route, saved)
        message = "All submitted stops were already mapped to this route. No stops were added."

    return RouteMappingPostResult(**result.model_dump(), message=message, skipped_stop_ids=skipped)


@router.get("", response_model=RouteMappingListResult)
def list_mappings(
    school_id: PositiveInt, session_id: PositiveInt, db: TransportDB,
    route_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    routes = mapping_query(db, school_id, session_id)
    total_routes = routes.count()
    if route_id is not None:
        routes = routes.filter(TransportRoute.id == route_id)
    term = (search or "").strip()
    if term:
        routes = routes.filter(TransportRoute.name.icontains(term, autoescape=True))
    total_records = routes.count() if route_id is not None or term else total_routes
    rows = routes.order_by(func.lower(TransportRoute.name), TransportRoute.id).offset(offset).limit(limit).all()
    stops = mapping_stops(db, [mapping.id for mapping, _ in rows])
    return {
        "total": len(rows), "total_records": total_records, "total_routes": total_routes,
        "data": [mapping_details(mapping, route, stops[mapping.id]) for mapping, route in rows],
    }


@router.get("/{mapping_id}", response_model=RouteMappingResult)
def get_mapping(school_id: PositiveInt, session_id: PositiveInt, mapping_id: PositiveInt, db: TransportDB):
    mapping, route = find_mapping(db, school_id, session_id, mapping_id)
    return mapping_details(mapping, route, mapping_stops(db, [mapping.id])[mapping.id])


@router.put("/{mapping_id}", response_model=RouteMappingResult, summary="Update or add stops to a route mapping")
def update_mapping(
    school_id: PositiveInt, session_id: PositiveInt, mapping_id: PositiveInt, payload: RouteStopsWrite,
    db: TransportDB,
):
    mapping, route = find_mapping(db, school_id, session_id, mapping_id, lock=True)
    return save_mapping(db, route, payload.stops, mapping=mapping)


@router.delete("/{mapping_id}", status_code=204)
def delete_mapping(school_id: PositiveInt, session_id: PositiveInt, mapping_id: PositiveInt, db: TransportDB):
    mapping, _ = find_mapping(db, school_id, session_id, mapping_id, lock=True)
    try:
        route_links(db, mapping.id).delete()
        db.delete(mapping)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Remove the student allocations before clearing this route's stops") from exc


@router.delete("/{mapping_id}/stops/{route_stop_id}", status_code=204, summary="Remove one stop from a route mapping")
def delete_mapping_stop(
    school_id: PositiveInt, session_id: PositiveInt, mapping_id: PositiveInt, route_stop_id: PositiveInt,
    db: TransportDB,
):
    mapping, _ = find_mapping(db, school_id, session_id, mapping_id, lock=True)
    link = route_links(db, mapping.id).filter_by(id=route_stop_id).one_or_none()
    if link is None:
        raise HTTPException(404, "Stop row not found in this route mapping")

    try:
        db.delete(link)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Remove or move the student allocations before removing this stop") from exc


@router.delete("/stops/{route_stop_id}", status_code=204, summary="Remove a mapped stop by its row ID")
def delete_mapping_stop_by_id(
    school_id: PositiveInt, session_id: PositiveInt, route_stop_id: PositiveInt, db: TransportDB,
):
    mapping_id = mapping_query(db, school_id, session_id).join(
        TransportRouteStop, TransportRouteStop.mapping_id == TransportRouteStopMapping.id,
    ).filter(TransportRouteStop.id == route_stop_id).with_entities(TransportRouteStopMapping.id).scalar()
    if mapping_id is None:
        raise HTTPException(404, "Stop row not found in this school session")

    delete_mapping_stop(school_id, session_id, mapping_id, route_stop_id, db)
