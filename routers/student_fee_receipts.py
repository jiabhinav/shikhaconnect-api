import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session

from dependencies.auth import get_current_user
from dependencies.db import get_db_session
from models.school import School
from models.class_section import SchoolClass, Section
from models.school_mapping import SchoolMapping, SchoolMappingStatus
from models.student import Student
from models.student_fee import StudentFee, StudentFeeChequePayment, StudentFeeReceipt
from models.staff import Staff
from models.user import LoginUser, User, UserRole, UserStatus
from routers.fee_structures import fee_structure_school
from schemas.enums import PaymentMode
from schemas.student_fee import (
    CashierListResult, ChequePaymentScreenResult, PaymentListResult, StudentFeeChequeResponse, StudentFeeReceiptListResult,
    FeeStudentSearchResult, StudentPaymentHistoryResult, display_payment_timestamp,
)
from utils.dates import payment_timezone


router = APIRouter(tags=["Configure Fees"])


def student_name_match(term):
    return and_(*(or_(
        Student.first_name.icontains(part, autoescape=True),
        Student.middle_name.icontains(part, autoescape=True),
        Student.last_name.icontains(part, autoescape=True),
    ) for part in term.split()))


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
    student_id: int | None = Query(None, gt=0, description="Exact internal student ID"),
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
    if student_id is not None:
        query = query.filter(StudentFee.student_id == student_id)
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
        conditions = [
            student_name_match(term),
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
    return require_payment_access(school_id, db, user)


def require_payment_access(school_id: int, db: Session, user: User):
    if user.role != UserRole.SUPER_ADMIN:
        if user.role not in (UserRole.ADMIN, UserRole.SUB_ADMIN) or db.query(SchoolMapping.id).filter_by(
            school_id=school_id, user_id=user.login_user_id, status=SchoolMappingStatus.ACTIVE,
        ).first() is None:
            raise HTTPException(403, "You cannot view payments for this school")
    return db


@router.get("/student_fees/cashier_list", response_model=CashierListResult)
def list_fee_cashiers(
    school_id: int,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
):
    """List active school cashiers by login ID, including staff with job-specific roles."""
    require_payment_access(school_id, db, user)
    if db.query(School.id).filter_by(id=school_id).first() is None:
        raise HTTPException(404, "School not found")
    return {"data": school_cashiers(db, school_id)}


def school_cashiers(db: Session, school_id: int):
    assigned = db.query(SchoolMapping.user_id).filter_by(
        school_id=school_id, status=SchoolMappingStatus.ACTIVE,
    )
    staff = db.query(Staff.login_user_id).filter_by(school_id=school_id)
    accounts = db.query(
        LoginUser.id, LoginUser.first_name, LoginUser.middle_name, LoginUser.last_name, LoginUser.role,
        LoginUser.id.in_(assigned).label("assigned"), LoginUser.id.in_(staff).label("is_staff"),
    ).filter(
        LoginUser.status == UserStatus.ACTIVE,
        or_(LoginUser.id.in_(assigned), LoginUser.id.in_(staff)),
    ).order_by(LoginUser.first_name, LoginUser.last_name, LoginUser.id)
    data = []
    for account in accounts:
        if account.role == UserRole.SUPER_ADMIN:
            continue
        if account.role in (UserRole.ADMIN, UserRole.SUB_ADMIN):
            if not account.assigned:
                continue
            role = account.role.value
        elif account.is_staff:
            role = "Staff"
        else:
            continue
        name = " ".join(part.strip() for part in (
            account.first_name, account.middle_name, account.last_name,
        ) if part and part.strip())
        data.append({"user_id": account.id, "name": name or f"{role} #{account.id}", "role": role})
    return data


@router.get("/student_fees/student_search", response_model=FeeStudentSearchResult)
def search_fee_students(
    school_id: int,
    session_id: int,
    search: str | None = Query(None, max_length=250),
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    include_total: bool = Query(True, description="Set false for autocomplete to skip counting matches"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Search by admission number, mobile or name, or select both class and section."""
    term = (search or "").strip()
    if not term and (class_id is None or section_id is None):
        raise HTTPException(422, "Enter a search term or select both class and section")

    query = db.query(Student).filter_by(school_id=school_id, session_id=session_id)
    if class_id is not None:
        query = query.filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)
    if term:
        query = query.filter(or_(
            Student.admission_number.icontains(term, autoescape=True),
            Student.mobile_number.contains(term, autoescape=True),
            student_name_match(term),
        ))

    # Limit student rows before looking up class and section labels.
    columns = [
        Student.id, Student.first_name, Student.middle_name, Student.last_name,
        Student.admission_number, Student.mobile_number, Student.class_id, Student.section_id,
    ]
    if include_total:
        columns.append(func.count().over().label("total_records"))

    def name_order(student):
        return (func.lower(student.first_name), func.lower(student.middle_name),
                func.lower(student.last_name), student.id)

    page = query.with_entities(*columns).order_by(*name_order(Student)).offset(offset).limit(limit).subquery()
    rows = db.query(
        page, SchoolClass.name.label("class_name"), Section.name.label("section_name"),
    ).outerjoin(SchoolClass, SchoolClass.id == page.c.class_id).outerjoin(
        Section, Section.id == page.c.section_id,
    ).order_by(*name_order(page.c)).all()

    total = None
    if include_total:
        # An offset beyond the last match leaves no row carrying the window count.
        total = rows[0].total_records if rows else (query.count() if offset else 0)
    return {
        "total_records": total, "offset": offset, "limit": limit,
        "data": [{
            "student_id": row.id,
            "student_name": " ".join(filter(None, (row.first_name, row.middle_name, row.last_name))),
            "admission_number": row.admission_number,
            "mobile_number": row.mobile_number,
            "class_id": row.class_id,
            "class_name": row.class_name,
            "section_id": row.section_id,
            "section_name": row.section_name,
        } for row in rows],
    }


def receipt_source():
    receipt = StudentFeeReceipt
    return case(
        (receipt.source.is_not(None), receipt.source),
        (receipt.payment_mode == PaymentMode.RAZORPAY, None),
        else_="cashier",
    )


@router.get("/student_fees/payment_history", response_model=StudentPaymentHistoryResult)
def student_payment_history(
    school_id: int,
    session_id: int,
    student_id: int = Query(..., gt=0),
    start_date: date | None = None,
    end_date: date | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Return individual transactions, including pending and bounced cheques."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "end_date must be on or after start_date")

    receipt = StudentFeeReceipt
    query = db.query(receipt, receipt_source()).filter_by(
        school_id=school_id, session_id=session_id, student_id=student_id,
    )
    if start_date:
        query = query.filter(receipt.payment_date >= start_date)
    if end_date:
        query = query.filter(receipt.payment_date <= end_date)
    rows = query.order_by(
        receipt.payment_date.desc(), receipt.payment_at.desc().nulls_last(), receipt.id.desc(),
    ).offset(offset).limit(limit).all()

    data = []
    for row, source in rows:
        details = row.payment_details or {}
        data.append({
            "id": row.id,
            "school_id": row.school_id,
            "academic_session_id": row.session_id,
            "student_id": row.student_id,
            "receipt_number": row.receipt_number,
            "payment_date": display_payment_timestamp(row.payment_at) if row.payment_at else row.payment_date,
            "payment_amount": row.payment_amount,
            "paid_amount": row.payment_amount if row.status == "PAID" else Decimal("0.00"),
            "source": source,
            "payment_mode": row.payment_mode,
            "collected_by": row.collected_by,
            "tag": row.tag,
            "description": details.get("description"),
            "status": row.status,
            "fee_status": details.get("status"),
            "fee_months": [item["fee_month"] for item in details.get("payment_data", [])],
        })
    return {"offset": offset, "limit": limit, "data": data}


@router.get("/student_fees/payment_list", response_model=PaymentListResult)
def list_student_fee_payments(
    school_id: int,
    session_id: int,
    start_date: date | None = None,
    end_date: date | None = None,
    source: Literal["all", "app", "web", "offline", "cashier"] = "all",
    cashier_id: int | None = Query(None, gt=0),
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Without dates, list the full session for cashiers and today for other sources."""
    if start_date is None and end_date is None:
        if source != "cashier":
            start_date = end_date = datetime.now(payment_timezone()).date()
    else:
        start_date = start_date or end_date
        end_date = end_date or start_date
        if start_date > end_date:
            raise HTTPException(422, "end_date must be on or after start_date")

    receipt = StudentFeeReceipt
    payment_source = receipt_source()
    query = db.query(receipt).join(Student, and_(
        Student.id == receipt.student_id, Student.school_id == receipt.school_id,
    )).filter(
        receipt.school_id == school_id,
        receipt.session_id == session_id,
    )
    if start_date is not None:
        query = query.filter(receipt.payment_date.between(start_date, end_date))
    if source != "all":
        query = query.filter(payment_source == source)
    if cashier_id is not None:
        cashier = next((item for item in school_cashiers(db, school_id) if item["user_id"] == cashier_id), None)
        if cashier is None:
            raise HTTPException(422, "Select an active cashier from this school")
        # Historical receipts store the collector as text, sometimes without the role suffix.
        name = cashier["name"].lower()
        names = {name, name.removesuffix(" " + cashier["role"].lower()).strip()}
        query = query.filter(func.lower(func.trim(receipt.collected_by)).in_(names))
    if class_id is not None:
        query = query.filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)

    groups = query.with_entities(
        receipt.payment_mode, receipt.status, func.count(receipt.id), func.sum(receipt.payment_amount),
    ).group_by(receipt.payment_mode, receipt.status).all()
    amounts = {name: Decimal("0.00") for name in ("cash", "online", "cheque", "bank_deposit", "other")}
    total_records = 0
    for mode, status, count, amount in groups:
        total_records += count
        if status == "PAID" or (mode == PaymentMode.CHEQUE and status == "PENDING"):
            amounts[PAYMENT_METHOD_GROUPS.get(mode, "other")] += amount

    total_amount = sum(amounts.values(), Decimal("0.00"))
    summary = {
        name: {
            "amount": amount,
            "percentage": (amount * 100 / total_amount).quantize(Decimal("0.01")) if total_amount else Decimal("0.00"),
        }
        for name, amount in amounts.items()
    }

    payments = query.outerjoin(SchoolClass, and_(
        SchoolClass.id == Student.class_id, SchoolClass.school_id == Student.school_id,
        SchoolClass.session_id == receipt.session_id,
    )).outerjoin(Section, and_(
        Section.id == Student.section_id, Section.school_id == Student.school_id,
        Section.session_id == receipt.session_id,
    )).with_entities(
        receipt.id, receipt.receipt_number, receipt.status, receipt.payment_date, receipt.student_id,
        receipt.payment_mode, receipt.payment_amount, receipt.collected_by,
        receipt.payment_details["description"].as_string().label("notes"),
        Student.admission_number, Student.first_name, Student.middle_name, Student.last_name,
        Student.father_name, SchoolClass.name.label("class_name"), Section.name.label("section_name"),
        payment_source.label("source"),
    ).order_by(
        receipt.payment_date.desc(), receipt.payment_at.desc().nulls_last(), receipt.id.desc(),
    )
    rows = payments.offset(offset).limit(limit).all()

    return {
        "total": total_records,
        "offset": offset,
        "limit": limit,
        "summary": {"total_amount": total_amount, **summary},
        "data": [payment_list_row(row) for row in rows],
    }


def payment_list_row(row):
    return {
        "receipt_id": row.id,
        "status": row.status,
        "receipt_number": row.receipt_number,
        "payment_date": row.payment_date,
        "student_id": row.student_id,
        "admission_number": row.admission_number,
        "student_name": " ".join(filter(None, (row.first_name, row.middle_name, row.last_name))),
        "father_name": row.father_name,
        "class_name": row.class_name,
        "section_name": row.section_name,
        "payment_method": row.payment_mode,
        "amount": row.payment_amount,
        "collected_by": row.collected_by,
        "notes": row.notes,
        "source": row.source,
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
            "receipt_number": item.receipt_number,
        })
    return {"total": query.count(), "offset": offset, "limit": limit, "data": data}
