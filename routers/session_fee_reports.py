from calendar import month_name, monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, extract, func, or_
from sqlalchemy.orm import Session

from models.class_section import ClassSectionMapping, SchoolClass, Section
from models.session import Session as SchoolSession
from models.student import Student
from models.student_fee import StudentFeeReceipt
from models.student_fee_adjustment import StudentFeeAdjustment
from routers.fee_assignments import fee_payment_months, late_fee_settings
from routers.student_fee_receipts import PAYMENT_METHOD_GROUPS, payment_list_school, student_name_match
from schemas.enums import FeeAdjustmentType, StudentFeeStatus, StudentStatus
from schemas.session_fee_report import DiscountReportFilters, DiscountReportResult, SessionFeeReportResult, StudentSuggestionResult
from utils.dates import payment_timezone
from utils.fee_months import session_months


router = APIRouter(tags=["Configure Fees"])
ZERO = Decimal("0.00")


def collection_totals(db, school_id, session_id):
    receipt = StudentFeeReceipt
    groups = db.query(receipt.payment_mode, func.sum(receipt.payment_amount)).filter(
        receipt.school_id == school_id, receipt.session_id == session_id, receipt.status == "PAID",
    ).group_by(receipt.payment_mode)

    amounts = dict.fromkeys(("cash", "cheque", "online", "bank_deposit", "other"), ZERO)
    for mode, amount in groups:
        amounts[PAYMENT_METHOD_GROUPS.get(mode, "other")] += amount
    return {
        "total_collected_amount": sum(amounts.values(), ZERO),
        "cash_collected": amounts["cash"],
        "cheque_collection": amounts["cheque"],
        "online_payments": amounts["online"],
        "bank_deposit": amounts["bank_deposit"],
        "other_modes": amounts["other"],
    }


def overdue_months(months, session, settings, today):
    result = set()
    for month in months:
        year, number = map(int, month.split("-"))
        last_day = monthrange(year, number)[1]
        if settings is None:
            due_date = min(date(year, number, last_day), session.end_date)
            overdue = today > due_date
        else:
            generation = max(date(year, number, min(last_day, settings.generation_day)), session.start_date)
            overdue = (today - generation).days > settings.payment_due_day
        if overdue:
            result.add(month)
    return result


def filter_students(query, class_id, section_id, student_type, search, admission_type="all"):
    if class_id is not None:
        query = query.filter(Student.class_id == class_id)
    if section_id is not None:
        query = query.filter(Student.section_id == section_id)
    if admission_type != "all":
        query = query.filter(func.lower(func.trim(Student.student_type)) == admission_type)
    if student_type != "all":
        status = StudentStatus.ACTIVE if student_type == "active" else StudentStatus.INACTIVE
        query = query.filter(Student.status == status)
    term = (search or "").strip()
    if term:
        query = query.filter(or_(student_name_match(term), Student.admission_number.icontains(term, autoescape=True)))

    return query


def session_students(db, school_id, session_id):
    return db.query(Student).outerjoin(SchoolClass, and_(
        SchoolClass.id == Student.class_id,
        SchoolClass.school_id == Student.school_id,
        SchoolClass.session_id == Student.session_id,
    )).filter(Student.school_id == school_id, Student.session_id == session_id)


@router.get("/student_fees/discount_report/student_suggestions", response_model=StudentSuggestionResult)
@router.get("/student_fees/session_report/student_suggestions", response_model=StudentSuggestionResult)
def suggest_session_students(
    school_id: int,
    session_id: int,
    search: str | None = Query(None, max_length=250),
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    student_type: Literal["active", "all", "left"] = "active",
    admission_type: Literal["all", "old", "new"] = "all",
    limit: int = Query(20, ge=1, le=50),
    db: Session = Depends(payment_list_school),
):
    """Suggest students by name or admission number. An empty search lists the first matches."""
    query = filter_students(session_students(db, school_id, session_id), class_id, section_id, student_type, search, admission_type)
    rows = query.outerjoin(Section, and_(
        Section.id == Student.section_id,
        Section.school_id == Student.school_id,
        Section.session_id == Student.session_id,
    )).with_entities(
        Student.id, Student.first_name, Student.middle_name, Student.last_name,
        Student.admission_number, SchoolClass.name.label("class_name"), Section.name.label("section_name"),
    ).order_by(
        func.lower(Student.first_name), func.lower(Student.middle_name), func.lower(Student.last_name), Student.id,
    ).limit(limit).all()
    return {"data": [{
        "student_id": row.id,
        "student_name": student_name(row),
        "admission_number": row.admission_number,
        "class_name": row.class_name,
        "section_name": row.section_name,
    } for row in rows]}


def student_name(row):
    return " ".join(filter(None, (row.first_name, row.middle_name, row.last_name)))


@router.get("/student_fees/session_report", response_model=SessionFeeReportResult)
def get_session_fee_report(
    school_id: int,
    session_id: int,
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    student_id: int | None = Query(None, gt=0),
    student: str | None = Query(None, max_length=250, description="Student name or admission number"),
    fee_status: Literal["fully_paid", "overdue", "minimum_due"] = "overdue",
    fee_month: str | None = Query(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    minimum_due_amount: Decimal | None = Query(None, ge=0, max_digits=18, decimal_places=2),
    student_type: Literal["active", "all", "left"] = "active",
    search: str | None = Query(None, max_length=250, description="Search report rows by name, admission number, mobile or class"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Report monthly fee balances and school-wide posted collections for a session."""
    if fee_status == "minimum_due" and minimum_due_amount is None:
        raise HTTPException(422, "minimum_due_amount is required for the minimum_due filter")

    scope = {"school_id": school_id, "session_id": session_id}
    session = db.query(SchoolSession).filter_by(id=session_id, school_id=school_id).one()
    months = list(session_months(session.start_date, session.end_date))
    if fee_month is not None:
        if fee_month not in months:
            raise HTTPException(422, "fee_month is not part of this academic session")
        months = [fee_month]
    if fee_status == "overdue":
        settings = late_fee_settings(db, scope)
        overdue = overdue_months(months, session, settings, datetime.now(payment_timezone()).date())
        months = [month for month in months if month in overdue]

    query = filter_students(session_students(db, school_id, session_id), class_id, section_id, student_type, student)
    if student_id is not None:
        query = query.filter(Student.id == student_id)
    query = query.with_entities(
        Student.id, Student.class_id, Student.section_id, Student.admission_number,
        Student.first_name, Student.middle_name, Student.last_name, Student.mobile_number,
        SchoolClass.name.label("class_name"),
    )
    query = query.order_by(
        SchoolClass.class_order.asc().nulls_last(), func.lower(SchoolClass.name), Student.class_id,
        Student.section_id, func.lower(Student.first_name), func.lower(Student.last_name), Student.id,
    )

    search_term = (search or "").strip().casefold()
    total_due = ZERO
    total = 0
    data = []
    for row in query.all() if months else ():
        name = student_name(row)
        matches_search = not search_term or any(
            search_term in value.casefold()
            for value in (name, row.admission_number, row.mobile_number, row.class_name) if value
        )
        for balance in fee_payment_months(db, **scope, student_id=row.id, months=months, match_student_assignment=True):
            due = balance.due_amount
            if fee_status == "fully_paid":
                if balance.status != StudentFeeStatus.PAID or balance.payable_amount == ZERO:
                    continue
            elif due <= ZERO or (fee_status == "minimum_due" and due < minimum_due_amount):
                continue

            total_due += due
            if matches_search:
                if offset <= total < offset + limit:
                    data.append({
                        "student_id": row.id,
                        "class_id": row.class_id,
                        "class_name": row.class_name,
                        "section_id": row.section_id,
                        "admission_number": row.admission_number,
                        "student_name": name,
                        "mobile_number": row.mobile_number,
                        "amount_payable": due,
                        "fee_month": balance.fee_month,
                    })
                total += 1

    return {
        "summary": {"total_dues_amount": total_due, **collection_totals(db, school_id, session_id)},
        "total": total,
        "offset": offset,
        "limit": limit,
        "data": data,
    }


def discount_month_amounts(db, school_id, session_id, student_ids):
    labels = {student_id: [] for student_id in student_ids}
    if not labels:
        return labels

    discount = StudentFeeAdjustment
    year = extract("year", discount.date)
    month = extract("month", discount.date)
    monthly = db.query(discount.student_id, month, func.sum(discount.amount)).filter(
        discount.school_id == school_id, discount.session_id == session_id,
        discount.type == FeeAdjustmentType.DISCOUNT, discount.student_id.in_(student_ids),
    ).group_by(discount.student_id, year, month).order_by(year, month)
    for student_id, number, amount in monthly:
        display_amount = f"{amount:.2f}".removesuffix(".00")
        labels[student_id].append(f"{month_name[int(number)]} ({display_amount})")
    return {student_id: ", ".join(parts) for student_id, parts in labels.items()}


@router.get("/student_fees/discount_report", response_model=DiscountReportResult)
def discount_report(
    school_id: int,
    session_id: int,
    p: Literal["filter"] | None = Query(None, description="Use filter to list rows even with all options selected"),
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    student_id: int | None = Query(None, gt=0),
    student: str | None = Query(None, max_length=250, description="Student name or admission number"),
    admission_type: Literal["all", "old", "new"] = "all",
    student_type: Literal["active", "all", "left"] = "all",
    search: str | None = Query(None, max_length=250, description="Name, admission number or class"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Return totals by default. A filter or p=filter adds one row per student with monthly discount amounts."""
    discount = StudentFeeAdjustment
    term = (search or "").strip()
    show_rows = (
        p == "filter" or class_id is not None or section_id is not None or student_id is not None
        or student_type != "all" or admission_type != "all" or term or (student or "").strip()
    )
    if not show_rows:
        total, amount = db.query(func.count(discount.student_id.distinct()), func.sum(discount.amount)).filter(
            discount.school_id == school_id, discount.session_id == session_id,
            discount.type == FeeAdjustmentType.DISCOUNT,
        ).one()
        return {
            "summary": {"total_discount_amount": amount or ZERO},
            "total": total, "offset": offset, "limit": limit, "data": [],
        }

    query = filter_students(
        session_students(db, school_id, session_id), class_id, section_id, student_type, student, admission_type,
    )
    query = query.join(discount, and_(
        discount.student_id == Student.id,
        discount.school_id == Student.school_id,
        discount.session_id == Student.session_id,
    )).filter(discount.type == FeeAdjustmentType.DISCOUNT)
    if student_id is not None:
        query = query.filter(Student.id == student_id)
    if term:
        query = query.filter(or_(
            student_name_match(term),
            Student.admission_number.icontains(term, autoescape=True),
            SchoolClass.name.icontains(term, autoescape=True),
        ))

    total, amount = query.with_entities(func.count(discount.student_id.distinct()), func.sum(discount.amount)).one()
    rows = query.outerjoin(Section, and_(
        Section.id == Student.section_id,
        Section.school_id == Student.school_id,
        Section.session_id == Student.session_id,
    )).with_entities(
        func.sum(discount.amount).label("amount"),
        Student.id.label("student_id"), Student.first_name, Student.middle_name, Student.last_name,
        Student.admission_number, Student.class_id, Student.section_id,
        SchoolClass.name.label("class_name"), Section.name.label("section_name"),
    ).group_by(
        Student.id, Student.first_name, Student.middle_name, Student.last_name,
        Student.admission_number, Student.class_id, Student.section_id, SchoolClass.name, Section.name,
    ).order_by(func.max(discount.date).desc(), Student.id).offset(offset).limit(limit).all()
    months = discount_month_amounts(db, school_id, session_id, [row.student_id for row in rows])
    return {
        "summary": {"total_discount_amount": amount or ZERO},
        "total": total, "offset": offset, "limit": limit,
        "data": [{
            "serial_number": number,
            "student_id": row.student_id,
            "student_name": student_name(row),
            "admission_number": row.admission_number,
            "class_id": row.class_id,
            "class_name": row.class_name,
            "section_id": row.section_id,
            "section_name": row.section_name,
            "months": months[row.student_id],
            "discount_amount": row.amount,
        } for number, row in enumerate(rows, offset + 1)],
    }


@router.get("/student_fees/discount_report/filters", response_model=DiscountReportFilters)
def discount_report_filters(
    school_id: int,
    session_id: int,
    class_id: int | None = Query(None, gt=0),
    db: Session = Depends(payment_list_school),
):
    """Load filter choices. Send class_id to narrow the section dropdown."""
    scope = {"school_id": school_id, "session_id": session_id}
    classes = db.query(SchoolClass.id, SchoolClass.name).filter_by(**scope).order_by(
        SchoolClass.class_order, SchoolClass.name, SchoolClass.id,
    ).all()
    sections = db.query(Section.id, Section.name).filter_by(**scope)
    if class_id is not None:
        if not any(item.id == class_id for item in classes):
            raise HTTPException(404, "Class not found for this school session")
        mapped = db.query(ClassSectionMapping.section_id).filter_by(**scope, class_id=class_id)
        enrolled = db.query(Student.section_id).filter_by(**scope, class_id=class_id)
        sections = sections.filter(or_(Section.id.in_(mapped), Section.id.in_(enrolled)))
    return {
        "classes": classes,
        "sections": sections.order_by(Section.name, Section.id).all(),
        "admission_types": [
            {"value": "all", "label": "All types"},
            {"value": "old", "label": "Old"},
            {"value": "new", "label": "New"},
        ],
        "student_statuses": [
            {"value": "active", "label": "Active"},
            {"value": "all", "label": "All"},
            {"value": "left", "label": "Left"},
        ],
    }
