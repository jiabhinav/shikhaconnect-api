import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from dependencies.auth import get_current_user
from models.class_section import SchoolClass
from models.school_mapping import SchoolMapping, SchoolMappingStatus
from models.student import Student
from models.student_fee import StudentFee, StudentFeeChequePayment, StudentFeeReceipt
from models.user import User, UserRole
from routers.fee_structures import fee_structure_school
from schemas.enums import PaymentMode
from schemas.student_fee import (
    ChequePaymentScreenResult, PaymentListResult, StudentFeeChequeResponse, StudentFeeReceiptListResult,
    display_payment_timestamp,
)
from utils.dates import payment_timezone


router = APIRouter(tags=["Configure Fees"])


def payment_day_start(day):
    return datetime.combine(day, time.min, tzinfo=payment_timezone()).astimezone(timezone.utc)


@router.get("/student_fees/receipts", response_model=StudentFeeReceiptListResult)
def list_student_fee_receipts(
    school_id: int,
    session_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    search: str | None = Query(None, max_length=250),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(fee_structure_school),
):
    """Return monthly student_fees rows that have a receipt number."""
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(422, "end_date must be on or after start_date")

    query = db.query(*StudentFee.__table__.columns).filter(
        StudentFee.school_id == school_id,
        StudentFee.academic_session_id == session_id,
        StudentFee.receipt_number.is_not(None),
    )
    if start_date is not None or end_date is not None:
        query = query.filter(StudentFee.payment_date.is_not(None))
    if start_date is not None and start_date > date.min:
        query = query.filter(StudentFee.payment_date >= payment_day_start(start_date))
    if end_date is not None and end_date < date.max:
        query = query.filter(StudentFee.payment_date < payment_day_start(end_date + timedelta(days=1)))

    term = (search or "").strip()
    if term or class_id is not None or section_id is not None:
        query = query.join(Student, and_(Student.id == StudentFee.student_id, Student.school_id == school_id))
    if class_id is not None:
        query = query.filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)
    if term:
        name_match = and_(*(or_(
            Student.first_name.icontains(part, autoescape=True),
            Student.middle_name.icontains(part, autoescape=True),
            Student.last_name.icontains(part, autoescape=True),
        ) for part in term.split()))
        conditions = [
            name_match,
            Student.admission_number.icontains(term, autoescape=True),
            StudentFee.receipt_number.icontains(term, autoescape=True),
        ]
        amount = term.removeprefix("₹").replace(",", "").strip()
        if re.fullmatch(r"\d{1,16}(?:\.\d{1,2})?", amount):
            conditions.append(StudentFee.paid_amount == Decimal(amount))
        query = query.filter(or_(*conditions))

    total = query.count()
    undated = StudentFee.payment_date.is_(None)
    prefix = func.rtrim(StudentFee.receipt_number, "0123456789")
    suffix = func.ltrim(func.substr(StudentFee.receipt_number, func.length(prefix) + 1), "0")
    records = query.order_by(
        StudentFee.payment_date.desc().nulls_last(),
        case((undated, prefix)).desc(),
        case((undated, func.length(suffix))).desc(),
        case((undated, suffix)).desc(),
        StudentFee.id.desc(),
    ).offset(offset).limit(limit).all()
    return {"total": total, "offset": offset, "limit": limit, "data": records}


PAYMENT_METHOD_GROUPS = {
    PaymentMode.CASH: "cash",
    PaymentMode.CHEQUE: "cheque",
    PaymentMode.BANK_DEPOSIT: "bank_deposit",
    PaymentMode.CREDIT_CARD: "online",
    PaymentMode.DEBIT_CARD: "online",
    PaymentMode.UPI: "online",
    PaymentMode.NET_BANKING: "online",
    PaymentMode.RAZORPAY: "online",
}


def payment_list_school(
    school_id: int,
    db: Session = Depends(fee_structure_school),
    user: User = Depends(get_current_user),
):
    if user.role != UserRole.SUPER_ADMIN:
        if user.role not in (UserRole.ADMIN, UserRole.SUB_ADMIN) or db.query(SchoolMapping.id).filter_by(
            school_id=school_id, user_id=user.login_user_id, status=SchoolMappingStatus.ACTIVE,
        ).first() is None:
            raise HTTPException(403, "You cannot view payments for this school")
    return db


@router.get("/student_fees/payment_list", response_model=PaymentListResult)
def list_student_fee_payments(
    school_id: int,
    session_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
    source: Literal["all", "app", "web", "cashier"] = "all",
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """List posted receipts for an inclusive date range, defaulting to today."""
    if start_date is None and end_date is None:
        start_date = end_date = datetime.now(payment_timezone()).date()
    elif start_date is None:
        start_date = end_date
    elif end_date is None:
        end_date = start_date

    if start_date > end_date:
        raise HTTPException(422, "end_date must be on or after start_date")

    receipt = StudentFeeReceipt
    payment_source = case(
        (receipt.source.is_not(None), receipt.source),
        (receipt.payment_mode == PaymentMode.RAZORPAY, None),
        else_="cashier",
    )
    query = db.query(receipt).join(Student, and_(
        Student.id == receipt.student_id, Student.school_id == receipt.school_id,
    )).filter(
        receipt.school_id == school_id,
        receipt.session_id == session_id,
        receipt.payment_date.between(start_date, end_date),
    )
    if source != "all":
        query = query.filter(payment_source == source)
    if class_id is not None:
        query = query.filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)

    groups = query.with_entities(
        receipt.payment_mode, func.count(receipt.id), func.sum(receipt.payment_amount),
    ).group_by(receipt.payment_mode).all()
    amounts = {name: Decimal("0.00") for name in ("cash", "online", "cheque", "bank_deposit", "other")}
    for mode, _, amount in groups:
        amounts[PAYMENT_METHOD_GROUPS.get(mode, "other")] += amount

    total_amount = sum(amounts.values(), Decimal("0.00"))
    summary = {
        name: {
            "amount": amount,
            "percentage": (amount * 100 / total_amount).quantize(Decimal("0.01")) if total_amount else Decimal("0"),
        }
        for name, amount in amounts.items()
    }

    rows = query.outerjoin(SchoolClass, and_(
        SchoolClass.id == Student.class_id, SchoolClass.school_id == Student.school_id,
    )).with_entities(
        receipt.id, receipt.receipt_number, receipt.payment_date, receipt.student_id,
        receipt.payment_mode, receipt.payment_amount, receipt.collected_by,
        receipt.payment_details["description"].as_string().label("notes"),
        Student.admission_number, Student.first_name, Student.middle_name, Student.last_name,
        Student.father_name, SchoolClass.name.label("class_name"), payment_source.label("source"),
    ).order_by(
        receipt.payment_date.desc(), receipt.payment_at.desc().nulls_last(), receipt.id.desc(),
    ).offset(offset).limit(limit).all()

    return {
        "total": sum(count for _, count, _ in groups),
        "offset": offset,
        "limit": limit,
        "summary": {"total_amount": total_amount, **summary},
        "data": [
            {
                "receipt_id": row.id,
                "receipt_number": row.receipt_number,
                "payment_date": row.payment_date,
                "student_id": row.student_id,
                "admission_number": row.admission_number,
                "student_name": " ".join(filter(None, (row.first_name, row.middle_name, row.last_name))),
                "father_name": row.father_name,
                "class_name": row.class_name,
                "payment_method": row.payment_mode,
                "amount": row.payment_amount,
                "collected_by": row.collected_by,
                "notes": row.notes,
                "source": row.source,
            }
            for row in rows
        ],
    }


CHEQUE_DISPLAY_STATUSES = {"PENDING": "processing", "SUCCESS": "cleared", "BOUNCED": "rejected"}


@router.get("/student_fees/cheque_payment_list", response_model=ChequePaymentScreenResult)
def list_cheque_payments_for_screen(
    school_id: int,
    session_id: int,
    start_date: date,
    end_date: date,
    status: Literal["all", "cleared", "rejected"] = "all",
    tag: Literal["all", "ALL", "Bulk"] = Query("all", description="Bulk selects cheques tagged Bulk Upload."),
    processing_offset: int = Query(0, ge=0),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """List processing and resolved cheques by submission date in the payment timezone."""
    if start_date > end_date:
        raise HTTPException(422, "end_date must be on or after start_date")

    cheque = StudentFeeChequePayment
    query = db.query(
        cheque, Student.first_name, Student.middle_name, Student.last_name,
        Student.father_name, SchoolClass.name.label("class_name"),
    ).join(Student, and_(
        Student.id == cheque.student_id, Student.school_id == cheque.school_id,
    )).outerjoin(SchoolClass, and_(
        SchoolClass.id == Student.class_id, SchoolClass.school_id == Student.school_id,
    )).filter(cheque.school_id == school_id, cheque.session_id == session_id)
    if start_date > date.min:
        query = query.filter(cheque.created_at >= payment_day_start(start_date))
    if end_date < date.max:
        query = query.filter(cheque.created_at < payment_day_start(end_date + timedelta(days=1)))

    if tag == "Bulk":
        query = query.filter(cheque.tag == "Bulk Upload")

    resolved_statuses = tuple(
        stored for stored in ("SUCCESS", "BOUNCED")
        if status in ("all", CHEQUE_DISPLAY_STATUSES[stored])
    )
    return {
        "processing_cheques": cheque_payment_page(query.filter(cheque.status == "PENDING"), processing_offset, limit),
        "cheque_payment_list": cheque_payment_page(query.filter(cheque.status.in_(resolved_statuses)), offset, limit),
    }


def cheque_payment_page(query, offset, limit):
    cheque = StudentFeeChequePayment
    rows = query.order_by(cheque.created_at.desc(), cheque.id.desc()).offset(offset).limit(limit).all()
    data = []
    for serial_number, (item, first_name, middle_name, last_name, father_name, class_name) in enumerate(rows, offset + 1):
        payment = StudentFeeChequeResponse.model_validate(item)
        data.append({
            "serial_number": serial_number,
            "cheque_id": item.id,
            "cheque_number": item.cheque_number,
            "date": display_payment_timestamp(item.created_at).date(),
            "student_id": item.student_id,
            "student_name": " ".join(filter(None, (first_name, middle_name, last_name))),
            "father_name": father_name,
            "class_name": class_name,
            "description": item.description,
            "amount": payment.payment_amount,
            "payment_status": CHEQUE_DISPLAY_STATUSES[item.status],
            "collected_by": item.collected_by,
            "actions": ["SUCCESS", "BOUNCED"] if item.status == "PENDING" else [],
            "receipt_number": item.receipt_number if item.status == "SUCCESS" else None,
        })
    return {"total": query.count(), "offset": offset, "limit": limit, "data": data}
