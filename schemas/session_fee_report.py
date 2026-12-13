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


class DiscountReportSummary(BaseModel):
    total_discount_amount: Decimal


class DiscountReportRow(BaseModel):
    serial_number: int
    student_id: int
    class_id: int
    class_name: str | None
    section_id: int | None
    section_name: str | None
    admission_number: str | None
    student_name: str
    months: str
    discount_amount: Decimal


class DiscountReportResult(BaseModel):
    summary: DiscountReportSummary
    total: int
    offset: int
    limit: int
    data: list[DiscountReportRow]


class ReportDropdownOption(BaseModel):
    id: int
    name: str


class ReportFilterChoice(BaseModel):
    value: str
    label: str


class DiscountReportFilters(BaseModel):
    classes: list[ReportDropdownOption]
    sections: list[ReportDropdownOption]
    admission_types: list[ReportFilterChoice]
    student_statuses: list[ReportFilterChoice]
