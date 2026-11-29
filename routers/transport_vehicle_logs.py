from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from dependencies.transport import TransportDB
from models.transport_driver import TransportDriver
from models.transport_vehicle import TransportVehicle
from models.transport_vehicle_assignment import TransportVehicleAssignment
from models.transport_vehicle_log import TransportVehicleLog
from routers.transport_vehicle_assignments import staff_name
from schemas.enums import TransportVehicleLogType
from schemas.transport_date import OptionalTransportDate
from schemas.transport_vehicle_log import VehicleLogListResult, VehicleLogResponse, VehicleLogResult, VehicleLogWrite

router = APIRouter(prefix="/transport-vehicle-logs", tags=["Transport"])


def log_query(db, school_id, session_id):
    return db.query(TransportVehicleLog).filter_by(school_id=school_id, session_id=session_id)


def find_log(db, school_id, session_id, log_id, *, lock=False):
    query = log_query(db, school_id, session_id).filter_by(id=log_id)
    if lock:
        query = query.with_for_update()
    item = query.one_or_none()
    if item is None:
        raise HTTPException(404, "Vehicle log not found in this school session")
    return item


def require_vehicle_driver(db, school_id, session_id, vehicle_id, driver_id):
    # Lock referenced rows before the assignment so a concurrent delete cannot remove either.
    for model, identifier in ((TransportVehicle, vehicle_id), (TransportDriver, driver_id)):
        if db.query(model.id).filter_by(
            school_id=school_id, session_id=session_id, id=identifier,
        ).with_for_update(read=True, key_share=True).first() is None:
            raise HTTPException(422, "Vehicle and driver must belong to the selected school and session")

    assignment = db.query(TransportVehicleAssignment.id).filter_by(
        school_id=school_id, session_id=session_id, vehicle_id=vehicle_id, driver_id=driver_id,
    ).order_by(TransportVehicleAssignment.id).with_for_update(read=True).first()
    if assignment is None:
        raise HTTPException(422, "Select a driver assigned to this vehicle in the selected school and session")


def log_response(item):
    return VehicleLogResponse(
        id=item.id, school_id=item.school_id, session_id=item.session_id,
        vehicle_id=item.vehicle_id, driver_id=item.driver_id, log_type=item.log_type, date=item.date,
        quantity_litres=item.quantity_litres, amount=item.amount, meter_reading=item.meter_reading,
        description=item.description, vehicle_name=item.vehicle.name,
        registration_number=item.vehicle.registration_number, driver_name=staff_name(item.driver),
    )


def save_log(db, item, message):
    try:
        db.add(item)
        db.flush()
        db.refresh(item)
        result = VehicleLogResult(message=message, data=log_response(item))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Vehicle log could not be saved because a related transport record changed") from exc
    return result


@router.post("", status_code=201, response_model=VehicleLogResult)
def create_log(school_id: PositiveInt, session_id: PositiveInt, payload: VehicleLogWrite, db: TransportDB):
    require_vehicle_driver(db, school_id, session_id, payload.vehicle_id, payload.driver_id)
    item = TransportVehicleLog(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_log(db, item, "Vehicle log created")


@router.get("", response_model=VehicleLogListResult)
def list_logs(
    school_id: PositiveInt, session_id: PositiveInt, db: TransportDB,
    vehicle_id: PositiveInt | None = None,
    driver_id: PositiveInt | None = None,
    log_type: TransportVehicleLogType | None = None,
    start_date: OptionalTransportDate = None,
    end_date: OptionalTransportDate = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(422, "Start date must be on or before end date")
    query = log_query(db, school_id, session_id)
    for column, value in (
        (TransportVehicleLog.vehicle_id, vehicle_id),
        (TransportVehicleLog.driver_id, driver_id),
        (TransportVehicleLog.log_type, log_type),
    ):
        if value is not None:
            query = query.filter(column == value)
    if start_date is not None:
        query = query.filter(TransportVehicleLog.date >= start_date)
    if end_date is not None:
        query = query.filter(TransportVehicleLog.date <= end_date)
    total_records = query.count()
    items = query.options(
        joinedload(TransportVehicleLog.vehicle), joinedload(TransportVehicleLog.driver),
    ).order_by(TransportVehicleLog.date.desc(), TransportVehicleLog.id.desc()).offset(offset).limit(limit).all()
    return {"total": len(items), "total_records": total_records, "data": [log_response(item) for item in items]}


@router.get("/{log_id}", response_model=VehicleLogResult)
def get_log(school_id: PositiveInt, session_id: PositiveInt, log_id: PositiveInt, db: TransportDB):
    item = find_log(db, school_id, session_id, log_id)
    return VehicleLogResult(message="Vehicle log fetched", data=log_response(item))


@router.put("/{log_id}", response_model=VehicleLogResult)
def update_log(
    school_id: PositiveInt, session_id: PositiveInt, log_id: PositiveInt, payload: VehicleLogWrite, db: TransportDB,
):
    item = find_log(db, school_id, session_id, log_id, lock=True)
    if (item.vehicle_id, item.driver_id) != (payload.vehicle_id, payload.driver_id):
        require_vehicle_driver(db, school_id, session_id, payload.vehicle_id, payload.driver_id)
    for field, value in payload.model_dump().items():
        setattr(item, field, value)
    return save_log(db, item, "Vehicle log updated")


@router.delete("/{log_id}", status_code=204)
def delete_log(school_id: PositiveInt, session_id: PositiveInt, log_id: PositiveInt, db: TransportDB):
    item = find_log(db, school_id, session_id, log_id, lock=True)
    db.delete(item)
    db.commit()
