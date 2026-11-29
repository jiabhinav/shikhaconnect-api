from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from dependencies.transport import TransportDB
from models.student import Student
from models.transport_route import TransportRoute
from models.transport_route_stop import TransportRouteStop
from models.transport_student_allocation import TransportStudentAllocation
from models.transport_vehicle_assignment import TransportVehicleAssignment
from schemas.enums import TransportTripType
from schemas.transport_student_allocation import (
    StudentAllocationCreate, StudentAllocationListResult, StudentAllocationResponse,
    StudentAllocationRow, StudentAllocationWrite,
)

router = APIRouter(prefix="/transport-student-stop-allocations", tags=["Transport"])


def allocation_row(student, item):
    allocation = None
    if item is not None:
        assignment = item.assignment
        allocation = StudentAllocationResponse(
            id=item.id, assignment_id=assignment.id, route_id=item.route_id, route_name=assignment.route.name,
            stop_id=item.stop_id, stop_name=item.route_stop.stop.name, vehicle_id=assignment.vehicle_id,
            registration_number=assignment.vehicle.registration_number,
            enable_date=item.enable_date, trip_type=item.trip_type, slot=item.slot,
        )
    return StudentAllocationRow(
        student_id=student.id,
        student_name=" ".join(filter(None, (student.first_name, student.middle_name, student.last_name))),
        admission_number=student.admission_number, class_id=student.class_id, section_id=student.section_id,
        status=student.status, allocation=allocation,
    )


def student_rows(db, school_id, session_id):
    return db.query(Student, TransportStudentAllocation).outerjoin(
        TransportStudentAllocation, and_(
            TransportStudentAllocation.student_id == Student.id,
            TransportStudentAllocation.school_id == Student.school_id,
            TransportStudentAllocation.session_id == Student.session_id,
        ),
    ).filter(Student.school_id == school_id, Student.session_id == session_id)


def find_student_row(db, school_id, session_id, student_id, *, lock=False):
    if lock and db.query(Student.id).filter_by(
        id=student_id, school_id=school_id, session_id=session_id,
    ).with_for_update().first() is None:
        raise HTTPException(404, "Student not found in this school session")
    row = student_rows(db, school_id, session_id).filter(Student.id == student_id).one_or_none()
    if row is None:
        raise HTTPException(404, "Student not found in this school session")
    return row


def validate_selection(db, school_id, session_id, payload):
    query = db.query(TransportVehicleAssignment).filter_by(
        id=payload.assignment_id, school_id=school_id, session_id=session_id,
    )
    route_id = query.with_entities(TransportVehicleAssignment.route_id).scalar()
    if route_id is None:
        raise HTTPException(422, "Select a vehicle assignment from the same school and session")
    db.query(TransportRoute.id).filter_by(id=route_id).with_for_update(read=True).first()
    assignment = query.with_for_update(read=True).one_or_none()
    if assignment is None or assignment.route_id != route_id:
        raise HTTPException(409, "The vehicle assignment changed. Refresh the selection and try again")
    if payload.slot > assignment.slot_count:
        raise HTTPException(422, f"Slot must be between 1 and {assignment.slot_count}")

    link = db.query(TransportRouteStop).filter_by(route_id=route_id, stop_id=payload.stop_id).one_or_none()
    if link is None:
        raise HTTPException(422, "The selected stop is not mapped to the assigned route")
    if payload.trip_type != TransportTripType.DROP_OFF and link.pickup_order is None:
        raise HTTPException(422, "The selected stop does not offer pickup on this route")
    if payload.trip_type != TransportTripType.PICKUP and link.drop_off_order is None:
        raise HTTPException(422, "The selected stop does not offer drop-off on this route")
    return route_id


def save_allocation(db, school_id, session_id, student_id, payload, *, create):
    try:
        student, item = find_student_row(db, school_id, session_id, student_id, lock=True)
        if create and item is not None:
            raise HTTPException(409, "This student already has an allocation. Use PUT to edit it")
        if not create and item is None:
            raise HTTPException(404, "Student stop allocation not found")
        route_id = validate_selection(db, school_id, session_id, payload)
        if item is None:
            item = TransportStudentAllocation(school_id=school_id, session_id=session_id, student_id=student_id)
        item.route_id = route_id
        for key, value in payload.model_dump(exclude={"student_id"}).items():
            setattr(item, key, value)
        db.add(item)
        db.flush()
        db.refresh(item)
        result = allocation_row(student, item)
        db.commit()
        return result
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Student allocation conflicts with existing transport records") from exc
    except Exception:
        db.rollback()
        raise


@router.post("", status_code=201, response_model=StudentAllocationRow)
def create_allocation(school_id: PositiveInt, session_id: PositiveInt, payload: StudentAllocationCreate, db: TransportDB):
    return save_allocation(db, school_id, session_id, payload.student_id, payload, create=True)


@router.get("", response_model=StudentAllocationListResult)
def list_allocations(
    school_id: PositiveInt, session_id: PositiveInt, class_id: PositiveInt, db: TransportDB,
    section_id: PositiveInt | None = None,
    allocated: bool | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = student_rows(db, school_id, session_id).filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)
    if allocated is not None:
        query = query.filter(TransportStudentAllocation.id.is_not(None) if allocated
                             else TransportStudentAllocation.id.is_(None))
    total_records = query.count()
    rows = query.options(
        joinedload(TransportStudentAllocation.assignment).joinedload(TransportVehicleAssignment.route),
        joinedload(TransportStudentAllocation.assignment).joinedload(TransportVehicleAssignment.vehicle),
        joinedload(TransportStudentAllocation.route_stop).joinedload(TransportRouteStop.stop),
    ).order_by(func.lower(Student.first_name), func.lower(Student.last_name), Student.id).offset(offset).limit(limit).all()
    return {"total": len(rows), "total_records": total_records,
            "data": [allocation_row(student, item) for student, item in rows]}


@router.get("/{student_id}", response_model=StudentAllocationRow)
def get_allocation(school_id: PositiveInt, session_id: PositiveInt, student_id: PositiveInt, db: TransportDB):
    return allocation_row(*find_student_row(db, school_id, session_id, student_id))


@router.put("/{student_id}", response_model=StudentAllocationRow)
def update_allocation(
    school_id: PositiveInt, session_id: PositiveInt, student_id: PositiveInt, payload: StudentAllocationWrite,
    db: TransportDB,
):
    return save_allocation(db, school_id, session_id, student_id, payload, create=False)


@router.delete("/{student_id}", status_code=204)
def delete_allocation(school_id: PositiveInt, session_id: PositiveInt, student_id: PositiveInt, db: TransportDB):
    _, item = find_student_row(db, school_id, session_id, student_id, lock=True)
    if item is None:
        raise HTTPException(404, "Student stop allocation not found")
    db.delete(item)
    db.commit()
