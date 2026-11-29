from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from dependencies.transport import TransportDB
from models.transport_vehicle import TransportVehicle
from schemas.transport_vehicle import (
    TransportVehicleListResult, TransportVehicleResult, TransportVehicleWrite,
)

router = APIRouter(prefix="/transport-vehicles", tags=["Transport"])


def find_vehicle(db, school_id, session_id, vehicle_id, *, lock=False):
    query = db.query(TransportVehicle).filter_by(id=vehicle_id, school_id=school_id, session_id=session_id)
    if lock:
        query = query.with_for_update()
    vehicle = query.one_or_none()
    if vehicle is None:
        raise HTTPException(404, "Transport vehicle not found in this school session")
    return vehicle


def save_vehicle(db, vehicle, message):
    try:
        db.add(vehicle)
        db.flush()
        db.refresh(vehicle)
        result = TransportVehicleResult(message=message, data=vehicle)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Vehicle registration number already exists in this school session or its session no longer exists") from exc
    return result


@router.post("", status_code=201, response_model=TransportVehicleResult)
def create_vehicle(school_id: PositiveInt, session_id: PositiveInt, payload: TransportVehicleWrite, db: TransportDB):
    vehicle = TransportVehicle(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_vehicle(db, vehicle, "Transport vehicle created")


@router.get("", response_model=TransportVehicleListResult)
def list_vehicles(
    school_id: PositiveInt,
    session_id: PositiveInt,
    db: TransportDB,
    vehicle_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = db.query(TransportVehicle).filter_by(school_id=school_id, session_id=session_id)
    total_vehicles = query.count()
    if vehicle_id is not None:
        query = query.filter_by(id=vehicle_id)
    term = (search or "").strip()
    if term:
        query = query.filter(or_(
            TransportVehicle.name.icontains(term, autoescape=True),
            TransportVehicle.description.icontains(term, autoescape=True),
            TransportVehicle.registration_number.icontains(term, autoescape=True),
        ))
    total_records = query.count() if vehicle_id is not None or term else total_vehicles
    vehicles = query.order_by(func.lower(TransportVehicle.name), TransportVehicle.id).offset(offset).limit(limit).all()
    return {"total": len(vehicles), "total_records": total_records, "total_vehicles": total_vehicles, "data": vehicles}


@router.get("/{vehicle_id}", response_model=TransportVehicleResult)
def get_vehicle(school_id: PositiveInt, session_id: PositiveInt, vehicle_id: PositiveInt, db: TransportDB):
    return {"message": "Transport vehicle fetched", "data": find_vehicle(db, school_id, session_id, vehicle_id)}


@router.put("/{vehicle_id}", response_model=TransportVehicleResult)
def update_vehicle(
    school_id: PositiveInt, session_id: PositiveInt, vehicle_id: PositiveInt, payload: TransportVehicleWrite,
    db: TransportDB,
):
    vehicle = find_vehicle(db, school_id, session_id, vehicle_id, lock=True)
    for field, value in payload.model_dump().items():
        setattr(vehicle, field, value)
    return save_vehicle(db, vehicle, "Transport vehicle updated")


@router.delete("/{vehicle_id}", status_code=204)
def delete_vehicle(school_id: PositiveInt, session_id: PositiveInt, vehicle_id: PositiveInt, db: TransportDB):
    vehicle = find_vehicle(db, school_id, session_id, vehicle_id, lock=True)
    try:
        db.delete(vehicle)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Transport vehicle is in use and cannot be deleted") from exc
