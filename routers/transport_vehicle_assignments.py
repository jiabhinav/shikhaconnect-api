from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from dependencies.transport import TransportDB
from models.transport_driver import TransportDriver
from models.transport_route import TransportRoute
from models.transport_route_stop import TransportRouteStop
from models.transport_student_allocation import TransportStudentAllocation
from models.transport_vehicle import TransportVehicle
from models.transport_vehicle_assignment import TransportVehicleAssignment
from schemas.enums import TransportStaffRole
from schemas.transport_vehicle_assignment import (
    VehicleAssignmentListResult, VehicleAssignmentResponse, VehicleAssignmentResult, VehicleAssignmentWrite,
)

router = APIRouter(prefix="/transport-vehicle-assignments", tags=["Transport"])


def assignment_query(db, school_id, session_id):
    return db.query(TransportVehicleAssignment).filter_by(school_id=school_id, session_id=session_id)


def find_assignment(db, school_id, session_id, assignment_id, *, lock=False):
    query = assignment_query(db, school_id, session_id).filter_by(id=assignment_id)
    if lock:
        query = query.with_for_update()
    item = query.one_or_none()
    if item is None:
        raise HTTPException(404, "Vehicle assignment not found in this school session")
    return item


def validate_assignment(db, school_id, session_id, payload):
    scope = {"school_id": school_id, "session_id": session_id}
    for model, identifier, label in (
        (TransportRoute, payload.route_id, "Route"),
        (TransportVehicle, payload.vehicle_id, "Vehicle"),
    ):
        if db.query(model.id).filter_by(**scope, id=identifier).with_for_update(read=True, key_share=True).first() is None:
            raise HTTPException(422, f"{label} must belong to the selected school and session")

    staff = {
        row.id: row for row in db.query(TransportDriver.id, TransportDriver.role, TransportDriver.is_active)
        .filter_by(**scope).filter(TransportDriver.id.in_((payload.driver_id, payload.conductor_id)))
        .order_by(TransportDriver.id).with_for_update(read=True)
    }
    for identifier, role in (
        (payload.driver_id, TransportStaffRole.DRIVER),
        (payload.conductor_id, TransportStaffRole.CONDUCTOR),
    ):
        member = staff.get(identifier)
        if member is None or member.role != role.value or not member.is_active:
            raise HTTPException(422, f"Select an active {role.value} from the same school and session")


def staff_name(member):
    return " ".join(filter(None, (member.first_name, member.middle_name, member.last_name)))


def assignment_response(item):
    return VehicleAssignmentResponse(
        id=item.id, school_id=item.school_id, session_id=item.session_id,
        route_id=item.route_id, vehicle_id=item.vehicle_id, driver_id=item.driver_id,
        conductor_id=item.conductor_id, slot_count=item.slot_count,
        route_name=item.route.name, vehicle_name=item.vehicle.name,
        registration_number=item.vehicle.registration_number,
        driver_name=staff_name(item.driver), conductor_name=staff_name(item.conductor),
    )


def save_assignment(db, item, message):
    try:
        db.add(item)
        db.flush()
        db.refresh(item)
        result = VehicleAssignmentResult(message=message, data=assignment_response(item))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "This vehicle is already assigned to this route or a transport record changed") from exc
    return result


@router.post("", status_code=201, response_model=VehicleAssignmentResult)
def create_assignment(school_id: PositiveInt, session_id: PositiveInt, payload: VehicleAssignmentWrite, db: TransportDB):
    validate_assignment(db, school_id, session_id, payload)
    item = TransportVehicleAssignment(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_assignment(db, item, "Vehicle assigned")


@router.get("", response_model=VehicleAssignmentListResult)
def list_assignments(
    school_id: PositiveInt, session_id: PositiveInt, db: TransportDB,
    route_id: PositiveInt | None = None,
    vehicle_id: PositiveInt | None = None,
    stop_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = assignment_query(db, school_id, session_id)
    if route_id is not None:
        query = query.filter_by(route_id=route_id)
    if vehicle_id is not None:
        query = query.filter_by(vehicle_id=vehicle_id)
    if stop_id is not None:
        query = query.filter(db.query(TransportRouteStop.route_id).filter(
            TransportRouteStop.route_id == TransportVehicleAssignment.route_id, TransportRouteStop.stop_id == stop_id,
        ).exists())
    term = (search or "").strip()
    if term:
        query = query.join(TransportVehicleAssignment.route).join(TransportVehicleAssignment.vehicle).filter(or_(
            TransportRoute.name.icontains(term, autoescape=True),
            TransportVehicle.name.icontains(term, autoescape=True),
            TransportVehicle.registration_number.icontains(term, autoescape=True),
        ))
    total_records = query.count()
    items = query.options(
        joinedload(TransportVehicleAssignment.route), joinedload(TransportVehicleAssignment.vehicle),
        joinedload(TransportVehicleAssignment.driver), joinedload(TransportVehicleAssignment.conductor),
    ).order_by(TransportVehicleAssignment.id).offset(offset).limit(limit).all()
    return {"total": len(items), "total_records": total_records, "data": [assignment_response(item) for item in items]}


@router.get("/{assignment_id}", response_model=VehicleAssignmentResult)
def get_assignment(school_id: PositiveInt, session_id: PositiveInt, assignment_id: PositiveInt, db: TransportDB):
    item = find_assignment(db, school_id, session_id, assignment_id)
    return VehicleAssignmentResult(message="Vehicle assignment fetched", data=assignment_response(item))


@router.put("/{assignment_id}", response_model=VehicleAssignmentResult)
def update_assignment(
    school_id: PositiveInt, session_id: PositiveInt, assignment_id: PositiveInt,
    payload: VehicleAssignmentWrite, db: TransportDB,
):
    validate_assignment(db, school_id, session_id, payload)
    item = find_assignment(db, school_id, session_id, assignment_id, lock=True)
    allocations = db.query(TransportStudentAllocation.id).filter_by(assignment_id=item.id)
    if item.route_id != payload.route_id and allocations.first() is not None:
        raise HTTPException(409, "Remove or move the student allocations before changing this route")
    if allocations.filter(TransportStudentAllocation.slot > payload.slot_count).first() is not None:
        raise HTTPException(409, "The new slot count is lower than a slot already allocated to a student")
    for field, value in payload.model_dump().items():
        setattr(item, field, value)
    return save_assignment(db, item, "Vehicle assignment updated")


@router.delete("/{assignment_id}", status_code=204)
def delete_assignment(school_id: PositiveInt, session_id: PositiveInt, assignment_id: PositiveInt, db: TransportDB):
    item = find_assignment(db, school_id, session_id, assignment_id, lock=True)
    try:
        db.delete(item)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Remove the student allocations before deleting this vehicle assignment") from exc
