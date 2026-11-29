from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from dependencies.transport import TransportDB
from models.transport_route import TransportRoute
from schemas.transport_route import TransportRouteListResult, TransportRouteResult, TransportRouteWrite

router = APIRouter(prefix="/transport-routes", tags=["Transport"])


def find_route(db, school_id, session_id, route_id, *, lock=False):
    query = db.query(TransportRoute).filter_by(id=route_id, school_id=school_id, session_id=session_id)
    if lock:
        query = query.with_for_update()
    route = query.one_or_none()
    if route is None:
        raise HTTPException(404, "Transport route not found in this school session")
    return route


def save_route(db, route, message):
    try:
        db.add(route)
        db.flush()
        result = TransportRouteResult(message=message, data=route)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Route name already exists in this school session or its session no longer exists") from exc
    return result


@router.post("", status_code=201, response_model=TransportRouteResult)
def create_route(school_id: PositiveInt, session_id: PositiveInt, payload: TransportRouteWrite, db: TransportDB):
    route = TransportRoute(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_route(db, route, "Transport route created")


@router.get("", response_model=TransportRouteListResult)
def list_routes(
    school_id: PositiveInt,
    session_id: PositiveInt,
    db: TransportDB,
    route_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = db.query(TransportRoute).filter_by(school_id=school_id, session_id=session_id)
    total_routes = query.count()
    if route_id is not None:
        query = query.filter_by(id=route_id)
    term = (search or "").strip()
    if term:
        query = query.filter(or_(
            TransportRoute.name.icontains(term, autoescape=True),
            TransportRoute.description.icontains(term, autoescape=True),
        ))
    total_records = query.count() if route_id is not None or term else total_routes
    routes = query.order_by(func.lower(TransportRoute.name), TransportRoute.id).offset(offset).limit(limit).all()
    return {"total": len(routes), "total_records": total_records, "total_routes": total_routes, "data": routes}


@router.get("/{route_id}", response_model=TransportRouteResult)
def get_route(school_id: PositiveInt, session_id: PositiveInt, route_id: PositiveInt, db: TransportDB):
    return {"message": "Transport route fetched", "data": find_route(db, school_id, session_id, route_id)}


@router.put("/{route_id}", response_model=TransportRouteResult)
def update_route(
    school_id: PositiveInt, session_id: PositiveInt, route_id: PositiveInt, payload: TransportRouteWrite,
    db: TransportDB,
):
    route = find_route(db, school_id, session_id, route_id, lock=True)
    route.name = payload.name
    route.description = payload.description
    return save_route(db, route, "Transport route updated")


@router.delete("/{route_id}", status_code=204)
def delete_route(school_id: PositiveInt, session_id: PositiveInt, route_id: PositiveInt, db: TransportDB):
    route = find_route(db, school_id, session_id, route_id, lock=True)
    try:
        db.delete(route)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Transport route is in use and cannot be deleted") from exc
