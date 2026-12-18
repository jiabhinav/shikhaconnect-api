import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import JSON, Integer, String, and_, case, cast, func, or_, select, type_coerce
from sqlalchemy.orm import Session

from dependencies.auth import get_current_user
from dependencies.db import get_db_session
from models.fee_head import FeeHead
from models.school import School
from models.class_section import SchoolClass, Section
from models.school_mapping import SchoolMapping, SchoolMappingStatus
from models.student import Student
from models.student_fee import StudentFee, StudentFeeHead, StudentFeeChequePayment, StudentFeeReceipt
from models.staff import Staff
from models.user import LoginUser, User, UserRole, UserStatus
from routers.fee_structures import fee_school, fee_structure_school
from schemas.enums import PaymentMode
from schemas.student_fee import (
    CashierListResult, ChequePaymentScreenResult, PaymentListRequest, PaymentListResult, StudentFeeChequeResponse, StudentFeeReceiptListResult,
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


def receipt_matches_heads(db, ids):
    receipt = StudentFeeReceipt
    expand = func.json_each if db.get_bind().dialect.name == "sqlite" else func.json_array_elements
    heads = expand(receipt.payment_details["fee_head_ids"]).table_valued("value")
    exact = select(1).select_from(heads).where(
        cast(cast(heads.c.value, String), Integer).in_(ids)
    ).correlate(receipt).exists()

    # Older receipts only recorded months, so use paid heads in those months.
    months = expand(receipt.payment_details["payment_data"]).table_valued("value")
    legacy = select(1).select_from(months).join(
        StudentFee, StudentFee.fee_month == type_coerce(months.c.value, JSON)["fee_month"].as_string(),
    ).join(StudentFeeHead, StudentFeeHead.student_fee_id == StudentFee.id).where(
        StudentFee.school_id == receipt.school_id,
        StudentFee.academic_session_id == receipt.session_id,
        StudentFee.student_id == receipt.student_id,
        StudentFeeHead.paid_amount > 0,
        StudentFeeHead.fee_head_id.in_(ids),
    ).correlate(receipt).exists()
    return or_(exact, and_(receipt.payment_details["fee_head_ids"].as_string().is_(None), legacy))


@router.post("/student_fees/payment_list", response_model=PaymentListResult)
def post_student_fee_payments(
    payload: PaymentListRequest,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
):
    fee_school(payload.school_id, db, user)
    fee_structure_school(payload.school_id, payload.session_id, db)
    require_payment_access(payload.school_id, db, user)
    return build_payment_list(db, **payload.model_dump())


@router.get("/student_fees/payment_list", response_model=PaymentListResult)
def list_student_fee_payments(
    filters: PaymentListRequest = Query(),
    db: Session = Depends(payment_list_school),
):
    """Repeat fee_head_ids or comma-separate them. Matching receipts count in full."""
    return build_payment_list(db, **filters.model_dump())


def build_payment_list(db, *, school_id, session_id, start_date, end_date, source, tag,
                       cashier_id, class_id, section_id, fee_head_ids, offset, limit):
    if start_date is not None or end_date is not None:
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

    is_bulk = func.lower(func.trim(func.coalesce(receipt.tag, ""))).in_(("bulk", "bulk upload"))
    if tag == "Bulk":
        query = query.filter(is_bulk)
    elif tag == "Other":
        query = query.filter(~is_bulk)
    if fee_head_ids:
        query = query.filter(receipt_matches_heads(db, set(fee_head_ids)))

    groups = query.with_entities(
        receipt.payment_mode, receipt.status, is_bulk, func.count(receipt.id), func.sum(receipt.payment_amount),
    ).group_by(receipt.payment_mode, receipt.status, is_bulk).all()
    amounts = {name: Decimal("0.00") for name in ("cash", "online", "cheque", "bank_deposit", "other")}
    total_records = 0
    pending = Decimal("0.00")
    bulk_amount = Decimal("0.00")
    for mode, status, bulk, count, amount in groups:
        total_records += count
        if mode == PaymentMode.CHEQUE and status == "PENDING":
            pending += amount
        elif status != "PAID":
            continue
        amounts[PAYMENT_METHOD_GROUPS.get(mode, "other")] += amount
        if bulk:
            bulk_amount += amount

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
        receipt.payment_details, is_bulk.label("is_bulk"),
        Student.admission_number, Student.first_name, Student.middle_name, Student.last_name,
        Student.father_name, SchoolClass.name.label("class_name"), Section.name.label("section_name"),
        payment_source.label("source"),
    ).order_by(
        receipt.payment_date.desc(), receipt.payment_at.desc().nulls_last(), receipt.id.desc(),
    )
    rows = payments.offset(offset).limit(limit).all()
    # Keep only page-level details while accumulating totals across all matching receipts.
    breakdowns = {row.id: [] for row in rows}
    head_totals = defaultdict(Decimal)
    head_names = {}
    extras = {key: Decimal("0.00") for key in (
        "carry_forward_paid_amount", "penalty_paid_amount", "late_fee_paid_amount",
    )}
    paid_rows = query.filter(receipt.status == "PAID").with_entities(
        receipt.id, receipt.student_id, receipt.status, receipt.payment_details, receipt.payment_amount,
    )
    for batch in db.execute(paid_rows.statement.execution_options(yield_per=500)).partitions(500):
        for row in batch:
            for key in extras:
                extras[key] += Decimal(str((row.payment_details or {}).get(key) or 0))
        for receipt_id, heads in payment_head_breakdowns(db, school_id, session_id, batch).items():
            if receipt_id in breakdowns:
                breakdowns[receipt_id] = heads
            for head in heads:
                head_id = head["fee_head_id"]
                head_names[head_id] = head["fee_head_name"]
                head_totals[head_id] += head["paid_amount"]
    summary.update(extras)
    summary["bulk_payment_amount"] = bulk_amount
    summary["other_payment_amount"] = total_amount - bulk_amount
    summary["pending_cheque_amount"] = pending
    summary["fee_head_total"] = sum(head_totals.values(), Decimal("0.00"))
    summary["unallocated_amount"] = total_amount - pending - summary["fee_head_total"] - sum(extras.values())
    summary["fee_heads"] = [
        {"fee_head_id": key, "fee_head_name": head_names[key], "paid_amount": head_totals[key]}
        for key in sorted(head_totals, key=lambda key: (head_names[key].casefold(), key))
    ]

    return {
        "total": total_records,
        "offset": offset,
        "limit": limit,
        "summary": {"total_amount": total_amount, **summary},
        "data": [payment_list_row(row, breakdowns[row.id]) for row in rows],
    }


def legacy_head_splits(db, school_id, session_id, legacy):
    """Recover the part of each monthly ledger paid by this specific receipt."""
    lines = db.query(
        StudentFee.student_id, StudentFee.fee_month, StudentFee.paid_amount, StudentFee.late_fee_amount,
        StudentFeeHead.fee_head_id, StudentFeeHead.paid_amount,
    ).join(StudentFeeHead, StudentFeeHead.student_fee_id == StudentFee.id).filter(
        StudentFee.school_id == school_id, StudentFee.academic_session_id == session_id,
        StudentFee.student_id.in_({student for student, _, _ in legacy.values()}),
        StudentFeeHead.paid_amount > 0,
    ).order_by(StudentFeeHead.id)
    by_month = defaultdict(dict)
    paid = {}
    for student, month, total, late, head, amount in lines:
        by_month[student, month][head] = amount
        paid[student, month] = total - late

    # Include snapshots outside the report window to find the previous payment,
    # even when a selected receipt covers several months or was backdated.
    history = db.query(StudentFeeReceipt.student_id, StudentFeeReceipt.payment_details).filter(
        StudentFeeReceipt.school_id == school_id, StudentFeeReceipt.session_id == session_id,
        StudentFeeReceipt.student_id.in_({student for student, _ in by_month}),
        StudentFeeReceipt.status == "PAID",
    )
    snapshots = defaultdict(list)
    for student, details in history:
        for item in (details or {}).get("payment_data") or []:
            key = (student, item.get("fee_month"))
            if key in by_month and item.get("paid_amount") is not None:
                snapshots[key].append(Decimal(str(item["paid_amount"])) - Decimal(str(item.get("late_fee_amount") or 0)))

    # The first posting uses insertion order. Reloaded heads use fee_head_id order.
    # Do not infer intervals when other charges are mixed into the monthly balance.
    intervals = {}
    for key, heads in by_month.items():
        if sum(heads.values()) != paid[key]:
            continue
        remaining = heads.copy()
        previous = Decimal("0.00")
        for end in sorted(set(snapshots[key])):
            if end <= previous or end > paid[key]:
                continue
            amount = end - previous
            allocation = {}
            for head in (sorted(remaining) if previous else remaining):
                part = min(remaining[head], amount)
                if part > 0:
                    allocation[head] = part
                    remaining[head] -= part
                    amount -= part
                if not amount:
                    break
            intervals[key, end] = allocation
            previous = end

    recovered = {}
    for receipt_id, (student, items, principal) in legacy.items():
        amounts = defaultdict(Decimal)
        for item in items:
            key = (student, item["fee_month"])
            end = Decimal(str(item.get("paid_amount") or 0)) - Decimal(str(item.get("late_fee_amount") or 0))
            for head, part in intervals.get((key, end), by_month[key]).items():
                amounts[head] += part
        if sum(amounts.values()) == principal:
            recovered[receipt_id] = amounts
    return recovered


def payment_head_breakdowns(db, school_id, session_id, rows):
    splits = {row.id: {} for row in rows}
    legacy = {}
    for row in rows:
        details = row.payment_details or {}
        if row.status != "PAID":
            continue
        if "fee_head_amounts" in details:
            splits[row.id] = {int(k): Decimal(v) for k, v in details["fee_head_amounts"].items()}
            continue
        principal = details.get("fee_head_paid_amount")
        if principal is None:
            principal = row.payment_amount - sum(Decimal(str(details.get(key) or 0)) for key in (
                "carry_forward_paid_amount", "penalty_paid_amount", "late_fee_paid_amount",
            ))
        principal = Decimal(str(principal))
        if principal <= 0:
            continue
        ids = details.get("fee_head_ids") or []
        if len(ids) == 1 and details.get("fee_head_paid_amount") is not None:
            splits[row.id] = {int(ids[0]): principal}
        else:
            snapshots = [item for item in details.get("payment_data") or [] if item.get("fee_month")]
            if snapshots:
                legacy[row.id] = (row.student_id, snapshots, principal)

    if legacy:
        splits.update(legacy_head_splits(db, school_id, session_id, legacy))

    head_ids = {head for split in splits.values() for head in split}
    names = dict(db.query(FeeHead.id, FeeHead.fee_head_name).filter(
        FeeHead.school_id == school_id, FeeHead.session_id == session_id, FeeHead.id.in_(head_ids),
    ).all()) if head_ids else {}
    return {
        receipt_id: [
            {"fee_head_id": head, "fee_head_name": names[head], "paid_amount": paid.quantize(Decimal("0.01"))}
            for head, paid in sorted(split.items()) if head in names
        ]
        for receipt_id, split in splits.items()
    }


def payment_list_row(row, fee_heads):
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
        "notes": (row.payment_details or {}).get("description"),
        "is_bulk": row.is_bulk,
        "fee_heads": fee_heads,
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
