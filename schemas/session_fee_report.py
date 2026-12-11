from decimal import Decimal

from pydantic import BaseModel


class SessionFeeReportSummary(BaseModel):
    total_dues_amount: Decimal
    total_collected_amount: Decimal
    cash_collected: Decimal
    cheque_collection: Decimal
    online_payments: Decimal
    bank_deposit: Decimal
    other_modes: Decimal


class SessionFeeReportRow(BaseModel):
    student_id: int
    class_id: int | None
    class_name: str | None
    section_id: int | None
    admission_number: str | None
    student_name: str
    mobile_number: str
    amount_payable: Decimal
    fee_month: str


class SessionFeeReportResult(BaseModel):
    summary: SessionFeeReportSummary
    total: int
    offset: int
    limit: int
    data: list[SessionFeeReportRow]


class StudentSuggestion(BaseModel):
    student_id: int
    student_name: str
    admission_number: str | None
    class_name: str | None
    section_name: str | None


class StudentSuggestionResult(BaseModel):
    data: list[StudentSuggestion]
