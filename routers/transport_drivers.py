from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError

from dependencies.transport import TransportDB
from models.transport_driver import TransportDriver
from models.transport_route import TransportRoute
from schemas.enums import TransportStaffRole
from schemas.transport_driver import TransportDriverListResult, TransportDriverResult, TransportDriverWrite

router = APIRouter(prefix="/transport-drivers", tags=["Transport"])


def find_driver(db, school_id, session_id, driver_id, *, lock=False):
    query = db.query(TransportDriver).filter_by(id=driver_id, school_id=school_id, session_id=session_id)
    if lock:
        query = query.with_for_update()
    driver = query.one_or_none()
    if driver is None:
        raise HTTPException(404, "Driver or conductor not found in this school session")
    return driver


def validate_route(db, school_id, session_id, route_id):
    if route_id is not None and db.query(TransportRoute.id).filter_by(
        id=route_id, school_id=school_id, session_id=session_id,
    ).with_for_update(read=True, key_share=True).first() is None:
        raise HTTPException(422, "Route must belong to the selected school and session")


def save_driver(db, driver, message):
    try:
        db.add(driver)
        db.flush()
        db.refresh(driver)
        result = TransportDriverResult(message=message, data=driver)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Driver or conductor conflicts with existing transport records") from exc
    return result


@router.post("", status_code=201, response_model=TransportDriverResult)
def create_driver(school_id: PositiveInt, session_id: PositiveInt, payload: TransportDriverWrite, db: TransportDB):
    validate_route(db, school_id, session_id, payload.route_id)
    driver = TransportDriver(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_driver(db, driver, "Driver or conductor created")


@router.get("", response_model=TransportDriverListResult)
def list_drivers(
    school_id: PositiveInt, session_id: PositiveInt, db: TransportDB,
    role: TransportStaffRole | None = None,
    is_active: bool | None = None,
    route_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = db.query(TransportDriver).filter_by(school_id=school_id, session_id=session_id)
    total_drivers = query.count()
    if role is not None:
        query = query.filter_by(role=role.value)
    if is_active is not None:
        query = query.filter_by(is_active=is_active)
    if route_id is not None:
        query = query.filter_by(route_id=route_id)
    term = (search or "").strip()
    if term:
        name_match = and_(*(or_(
            TransportDriver.first_name.icontains(part, autoescape=True),
            TransportDriver.middle_name.icontains(part, autoescape=True),
            TransportDriver.last_name.icontains(part, autoescape=True),
        ) for part in term.split()))
        query = query.filter(or_(
            name_match,
            TransportDriver.contact_number.icontains(term, autoescape=True),
            TransportDriver.email.icontains(term, autoescape=True),
            TransportDriver.licence_number.icontains(term, autoescape=True),
        ))
    total_records = query.count() if role is not None or is_active is not None or route_id is not None or term else total_drivers
    drivers = query.order_by(
        func.lower(TransportDriver.first_name), func.lower(TransportDriver.last_name), TransportDriver.id,
    ).offset(offset).limit(limit).all()
    return {"total": len(drivers), "total_records": total_records, "total_drivers": total_drivers, "data": drivers}


@router.get("/{driver_id}", response_model=TransportDriverResult)
def get_driver(school_id: PositiveInt, session_id: PositiveInt, driver_id: PositiveInt, db: TransportDB):
    return {"message": "Driver or conductor fetched", "data": find_driver(db, school_id, session_id, driver_id)}


@router.put("/{driver_id}", response_model=TransportDriverResult)
def update_driver(
    school_id: PositiveInt, session_id: PositiveInt, driver_id: PositiveInt, payload: TransportDriverWrite,
    db: TransportDB,
):
    validate_route(db, school_id, session_id, payload.route_id)
    driver = find_driver(db, school_id, session_id, driver_id, lock=True)
    fields = payload.model_dump()
    for optional_field in ("is_active", "email", "imei_number", "device_id"):
        if optional_field not in payload.model_fields_set:
            fields.pop(optional_field)
    for field, value in fields.items():
        setattr(driver, field, value)
    return save_driver(db, driver, "Driver or conductor updated")


@router.delete("/{driver_id}", status_code=204)
def delete_driver(school_id: PositiveInt, session_id: PositiveInt, driver_id: PositiveInt, db: TransportDB):
    driver = find_driver(db, school_id, session_id, driver_id, lock=True)
    try:
        db.delete(driver)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Driver or conductor is in use and cannot be deleted") from exc
