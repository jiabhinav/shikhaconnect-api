from calendar import month_abbr, month_name, monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, extract, func, or_
from sqlalchemy.orm import Session

from dependencies.auth import get_current_user
from dependencies.db import get_db_session
from models.user import User
from routers.fee_structures import fee_school, fee_structure_school
from models.class_section import ClassSectionMapping, SchoolClass, Section
from models.session import Session as SchoolSession
from models.student import Student
from models.student_fee import StudentFeeReceipt
from models.student_fee_adjustment import StudentFeeAdjustment
from routers.fee_assignments import fee_payment_months, late_fee_settings
from routers.student_fee_receipts import PAYMENT_METHOD_GROUPS, payment_list_school, require_payment_access, student_name_match
from schemas.enums import FeeAdjustmentType, StudentFeeStatus, StudentStatus
from schemas.session_fee_report import DiscountReportFilters, DiscountReportResult, FeeDashboardResult, OutstandingReportRequest, OutstandingReportResult, SessionFeeReportResult, StudentSuggestionResult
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
        else:
            # Legacy school settings allow zero and values beyond the month's length.
            day = max(1, min(last_day, settings.payment_due_day))
            due_date = max(session.start_date, date(year, number, day))
        if today > due_date:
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


@router.get("/student_fees/outstanding_report/student_suggestions", response_model=StudentSuggestionResult)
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


def report_students(db, school_id, session_id, class_id, section_id, student_type, student, student_id, admission_type="all"):
    query = filter_students(session_students(db, school_id, session_id), class_id, section_id, student_type, student, admission_type)
    if student_id is not None:
        query = query.filter(Student.id == student_id)
    query = query.with_entities(
        Student.id, Student.class_id, Student.section_id, Student.admission_number,
        Student.first_name, Student.middle_name, Student.last_name, Student.mobile_number,
        SchoolClass.name.label("class_name"),
    )
    return query.order_by(
        SchoolClass.class_order.asc().nulls_last(), func.lower(SchoolClass.name), Student.class_id,
        Student.section_id, func.lower(Student.first_name), func.lower(Student.last_name), Student.id,
    )


def outstanding_lines(balance):
    """Yield each outstanding charge once, keeping unallocated credits separate."""
    head_ids = set()
    for head in balance.fee_heads:
        head_ids.add(head.fee_head_id)
        yield head.fee_head_id, head.fee_head_name, head.due_amount
    for line in balance.fee_adjustment:
        if line.tag == "penalty":
            # Penalties on an existing head are already included in its due amount.
            if line.fee_head_id is None or line.fee_head_id not in head_ids:
                yield line.fee_head_id, line.fee_head_name, line.due_amount
        elif line.tag == "discount" and line.fee_head_id is None:
            yield None, "Monthly discount", -line.effective_discount_amount
    if balance.carry_forward:
        yield None, balance.carry_forward.fee_head_name, balance.carry_forward.due_amount


def outstanding_head_rows(totals):
    return [
        {"fee_head_id": head_id, "fee_head_name": name, "due_amount": due}
        for (head_id, name), due in totals.items() if due
    ]


@router.get("/student_fees/outstanding_report", response_model=OutstandingReportResult)
def get_outstanding_report(
    school_id: int,
    session_id: int,
    class_id: int | None = Query(None, gt=0),
    section_id: int | None = Query(None, gt=0),
    student_id: int | None = Query(None, gt=0),
    student: str | None = Query(None, max_length=250, description="Student name or admission number"),
    admission_type: Literal["all", "old", "new"] = "all",
    fee_head_id: list[str] | None = Query(None, description="Repeat or comma-separate positive fee head IDs"),
    fee_head_ids: list[str] | None = Query(None, description="Alias for fee_head_id"),
    fee_status: Literal["all_due", "overdue", "minimum", "minimum_due", "minimum_due_amount"] | None = None,
    fee_month: str | None = Query(None, description="Inclusive cutoff, e.g. Dec, December or 2026-12"),
    minimum_due_amount: Decimal | None = Query(None, ge=0, max_digits=18, decimal_places=2),
    student_type: Literal["active", "all", "left"] = "active",
    search: str | None = Query(None, max_length=250, description="Search report rows by name, admission number, mobile or class"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(payment_list_school),
):
    """Sum current dues from session start through fee_month (default session end).
    Minimum due includes students whose cumulative balance equals or exceeds the amount.
    Supplying only minimum_due_amount selects minimum due automatically. The months list includes only unpaid or partially paid months.
    With fee heads selected, only their combined charges and adjustments count toward the minimum."""
    selected_heads = set()
    for group in (fee_head_id or []) + (fee_head_ids or []):
        for token in group.split(","):
            token = token.strip()
            if not token.isdecimal() or len(token) > 19 or int(token) <= 0:
                raise HTTPException(422, "Fee head IDs must be positive integers")
            selected_heads.add(int(token))

    return build_outstanding_report(
        db, school_id=school_id, session_id=session_id, class_id=class_id, section_id=section_id,
        student_id=student_id, student=student, admission_type=admission_type, selected_heads=selected_heads,
        fee_status=fee_status, fee_month=fee_month, minimum_due_amount=minimum_due_amount,
        student_type=student_type, search=search, offset=offset, limit=limit,
    )


@router.post("/student_fees/outstanding_report", response_model=OutstandingReportResult)
def post_outstanding_report(
    payload: OutstandingReportRequest,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
):
    """Run the outstanding report using JSON filters. Omit fee_head_ids or send [] for all heads."""
    fee_school(payload.school_id, db, user)
    fee_structure_school(payload.school_id, payload.session_id, db)
    require_payment_access(payload.school_id, db, user)
    selected_heads = set(payload.fee_head_ids or [])
    if payload.fee_head_id is not None:
        selected_heads.add(payload.fee_head_id)
    return build_outstanding_report(
        db, selected_heads=selected_heads, **payload.model_dump(exclude={"fee_head_id", "fee_head_ids"}),
    )


def build_outstanding_report(
    db, *, school_id, session_id, class_id, section_id, student_id, student, admission_type,
    selected_heads, fee_status, fee_month, minimum_due_amount, student_type, search, offset, limit,
):
    if fee_status is None:
        fee_status = "minimum_due" if minimum_due_amount is not None else "all_due"
    elif fee_status in ("minimum", "minimum_due_amount"):
        fee_status = "minimum_due"
    if fee_status == "minimum_due" and minimum_due_amount is None:
        raise HTTPException(422, "minimum_due_amount is required for the minimum_due filter")

    scope = {"school_id": school_id, "session_id": session_id}
    session = db.query(SchoolSession).filter_by(id=session_id, school_id=school_id).one()
    months = list(session_months(session.start_date, session.end_date))
    if fee_month is not None:
        selected = fee_month.strip().casefold()
        matches = []
        for index, key in enumerate(months):
            number = int(key[-2:])
            if selected in (key, month_abbr[number].casefold(), month_name[number].casefold()):
                matches.append(index)
        if not matches:
            raise HTTPException(422, "fee_month is not part of this academic session")
        if len(matches) > 1:
            raise HTTPException(422, "This month occurs twice in the session. Use YYYY-MM.")
        months = months[:matches[0] + 1]
    cutoff = months[-1]
    if fee_status == "overdue":
        settings = late_fee_settings(db, scope)
        overdue = overdue_months(months, session, settings, datetime.now(payment_timezone()).date())
        months = [month for month in months if month in overdue]

    query = report_students(db, school_id, session_id, class_id, section_id, student_type, student, student_id, admission_type)
    query = query.outerjoin(Section, and_(
        Section.id == Student.section_id,
        Section.school_id == Student.school_id,
        Section.session_id == Student.session_id,
    )).add_columns(Section.name.label("section_name"))
    search_term = (search or "").strip().casefold()
    report_heads = defaultdict(Decimal)
    total_due = ZERO
    total = 0
    data = []
    for row in query.all() if months else ():
        name = student_name(row)
        matches_search = not search_term or any(
            search_term in value.casefold()
            for value in (name, row.admission_number, row.mobile_number, row.class_name) if value
        )
        if not matches_search:
            continue
        balances = fee_payment_months(db, **scope, student_id=row.id, months=months, match_student_assignment=True)
        due_months = []
        amount = ZERO
        student_heads = defaultdict(Decimal)
        for balance in balances:
            if not selected_heads and balance.due_amount <= ZERO:
                continue
            due = ZERO
            for head_id, head_name, value in outstanding_lines(balance):
                if selected_heads and head_id not in selected_heads:
                    continue
                student_heads[head_id, head_name] += value
                due += value
            if due > ZERO:
                due_months.append(balance.fee_month)
                amount += due
        if not due_months or (fee_status == "minimum_due" and amount < minimum_due_amount):
            continue
        for key, value in student_heads.items():
            report_heads[key] += value
        total_due += amount
        if offset <= total < offset + limit:
            data.append({
                **row._mapping, "student_id": row.id, "student_name": name,
                "fee_heads": outstanding_head_rows(student_heads),
                "amount_payable": amount, "fee_month": cutoff, "months": due_months,
            })
        total += 1

    return {
        "summary": {"total_dues_amount": total_due, "fee_heads": outstanding_head_rows(report_heads)},
        "total": total, "offset": offset, "limit": limit, "data": data,
    }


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

    query = report_students(db, school_id, session_id, class_id, section_id, student_type, student, student_id)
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


@dataclass
class DashboardTotals:
    invoice: Decimal = ZERO
    collected: Decimal = ZERO
    due: Decimal = ZERO
    carry_forward_due: Decimal = ZERO
    penalty_due: Decimal = ZERO

    def add(self, balance):
        if balance.carry_forward is not None:
            self.carry_forward_due += balance.carry_forward.due_amount
        self.penalty_due += balance.penalty_due_amount
        self.collected += balance.paid_amount - balance.late_fee_paid_amount
        self.invoice += balance.payable_amount - balance.late_fee_paid_amount
        self.due += balance.due_amount

    def amounts(self):
        def percentage(amount):
            return (amount * 100 / self.invoice).quantize(Decimal("0.01")) if self.invoice else ZERO

        return {
            "invoice_amount": self.invoice,
            "collection_amount": self.collected,
            "applied_amount": self.collected,
            "due_amount": self.due,
            # The balance already includes head-linked penalties and all discounts.
            "fee_head_due_amount": self.due - self.carry_forward_due - self.penalty_due,
            "carry_forward_due_amount": self.carry_forward_due,
            "penalty_due_amount": self.penalty_due,
            "collection_percentage": percentage(self.collected),
            "due_percentage": percentage(self.due),
        }


class DashboardGroup:
    def __init__(self, months, upcoming_months=()):
        self.student_count = 0
        self.total = DashboardTotals()
        self.monthly = {month: DashboardTotals() for month in months}
        self.upcoming_months = frozenset(upcoming_months)

    def add(self, balance):
        self.total.add(balance)
        self.monthly[balance.fee_month].add(balance)

    def summary(self):
        upcoming = sum((self.monthly[m].due for m in self.upcoming_months), ZERO)
        return {
            "student_count": self.student_count,
            **self.total.amounts(),
            "due_through_current_month": self.total.due - upcoming,
            "upcoming_due_amount": upcoming,
        }

    def month_lists(self):
        rows = [{"fee_month": month, **values.amounts()} for month, values in self.monthly.items()]
        return {
            "months": rows,
            "upcoming_months": [row for row in rows if row["fee_month"] in self.upcoming_months],
        }


@router.get("/student_fees/overview", response_model=FeeDashboardResult, summary="Fee management overview")
@router.get("/student_fees/dashboard", response_model=FeeDashboardResult)
def fee_dashboard(
    school_id: int,
    session_id: int,
    student_type: Literal["active", "all", "left"] = "active",
    db: Session = Depends(payment_list_school),
):
    """Show school, class and section totals for the full session.

    Only summary.due_amount is limited to fee months through the current calendar month.
    Invoices and collections exclude late fees and retain penalties.
    Collections follow the fee months covered by each payment, regardless of receipt date.
    Applied amount is the portion of invoices settled for the fee period.
    """
    session = db.query(SchoolSession).filter_by(id=session_id, school_id=school_id).one()
    today = datetime.now(payment_timezone()).date()
    current_month = today.strftime("%Y-%m")
    all_months = list(session_months(session.start_date, session.end_date))
    settings = late_fee_settings(db, {"school_id": school_id, "session_id": session_id})
    overdue = overdue_months(all_months, session, settings, today)
    upcoming_months = [month for month in all_months if month not in overdue]
    summary = DashboardGroup(all_months, upcoming_months)
    classes = defaultdict(lambda: DashboardGroup(all_months, upcoming_months))
    sections = defaultdict(lambda: defaultdict(lambda: DashboardGroup(all_months, upcoming_months)))
    students = filter_students(
        session_students(db, school_id, session_id), None, None, student_type, None,
    ).outerjoin(Section, and_(
        Section.id == Student.section_id, Section.school_id == Student.school_id,
        Section.session_id == Student.session_id,
    )).with_entities(
        Student.id, Student.class_id, Student.section_id,
        SchoolClass.name.label("class_name"), Section.name.label("section_name"),
    ).order_by(SchoolClass.class_order.asc().nulls_last(), SchoolClass.name, Student.class_id, Section.name, Student.section_id)

    for student in students:
        class_key = (student.class_id, student.class_name)
        section_key = (student.section_id, student.section_name)
        groups = (summary, classes[class_key], sections[class_key][section_key])
        for group in groups:
            group.student_count += 1
        for balance in fee_payment_months(
            db, school_id, session_id, student.id, match_student_assignment=True,
        ):
            for group in groups:
                group.add(balance)

    return {
        "start_month": session.start_date.strftime("%Y-%m"),
        "through_month": all_months[-1],
        "summary": {
            **summary.summary(),
            "due_amount": sum((row.due for month, row in summary.monthly.items() if month <= current_month), ZERO),
        },
        **summary.month_lists(),
        "classes": [
            {
                "class_id": key[0], "class_name": key[1], **values.summary(),
                **values.month_lists(),
                "sections": [
                    {"section_id": sid, "section_name": name, **totals.summary(), **totals.month_lists()}
                    for (sid, name), totals in sections[key].items()
                ],
            }
            for key, values in classes.items()
        ],
    }
