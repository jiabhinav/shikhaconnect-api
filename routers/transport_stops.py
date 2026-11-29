from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import PositiveInt
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from dependencies.transport import TransportDB
from models.transport_stop import TransportStop
from schemas.transport_stop import TransportStopListResult, TransportStopResult, TransportStopWrite

router = APIRouter(prefix="/transport-stops", tags=["Transport"])


def find_stop(db, school_id, session_id, stop_id, *, lock=False):
    query = db.query(TransportStop).filter_by(id=stop_id, school_id=school_id, session_id=session_id)
    if lock:
        query = query.with_for_update()
    stop = query.one_or_none()
    if stop is None:
        raise HTTPException(404, "Transport stop not found in this school session")
    return stop


def save_stop(db, stop, message):
    try:
        db.add(stop)
        db.flush()
        db.refresh(stop)
        result = TransportStopResult(message=message, data=stop)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Stop name already exists in this school session or its session no longer exists") from exc
    return result


@router.post("", status_code=201, response_model=TransportStopResult)
def create_stop(school_id: PositiveInt, session_id: PositiveInt, payload: TransportStopWrite, db: TransportDB):
    stop = TransportStop(school_id=school_id, session_id=session_id, **payload.model_dump())
    return save_stop(db, stop, "Transport stop created")


@router.get("", response_model=TransportStopListResult)
def list_stops(
    school_id: PositiveInt,
    session_id: PositiveInt,
    db: TransportDB,
    stop_id: PositiveInt | None = None,
    search: Annotated[str | None, Query(max_length=250)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    query = db.query(TransportStop).filter_by(school_id=school_id, session_id=session_id)
    total_stops = query.count()
    if stop_id is not None:
        query = query.filter_by(id=stop_id)
    term = (search or "").strip()
    if term:
        query = query.filter(or_(
            TransportStop.name.icontains(term, autoescape=True),
            TransportStop.description.icontains(term, autoescape=True),
            TransportStop.address.icontains(term, autoescape=True),
        ))
    total_records = query.count() if stop_id is not None or term else total_stops
    stops = query.order_by(func.lower(TransportStop.name), TransportStop.id).offset(offset).limit(limit).all()
    return {"total": len(stops), "total_records": total_records, "total_stops": total_stops, "data": stops}


@router.get("/{stop_id}", response_model=TransportStopResult)
def get_stop(school_id: PositiveInt, session_id: PositiveInt, stop_id: PositiveInt, db: TransportDB):
    return {"message": "Transport stop fetched", "data": find_stop(db, school_id, session_id, stop_id)}


@router.put("/{stop_id}", response_model=TransportStopResult)
def update_stop(
    school_id: PositiveInt, session_id: PositiveInt, stop_id: PositiveInt, payload: TransportStopWrite,
    db: TransportDB,
):
    stop = find_stop(db, school_id, session_id, stop_id, lock=True)
    for field, value in payload.model_dump().items():
        setattr(stop, field, value)
    return save_stop(db, stop, "Transport stop updated")


@router.delete("/{stop_id}", status_code=204)
def delete_stop(school_id: PositiveInt, session_id: PositiveInt, stop_id: PositiveInt, db: TransportDB):
    stop = find_stop(db, school_id, session_id, stop_id, lock=True)
    try:
        db.delete(stop)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Transport stop is in use and cannot be deleted") from exc
