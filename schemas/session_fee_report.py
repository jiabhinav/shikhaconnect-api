from decimal import Decimal

from typing import Literal

from pydantic import BaseModel, Field, PositiveInt, computed_field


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


class OutstandingReportRequest(BaseModel):
    school_id: PositiveInt
    session_id: PositiveInt
    class_id: PositiveInt | None = None
    section_id: PositiveInt | None = None
    student_id: PositiveInt | None = None
    student: str | None = Field(None, max_length=250)
    admission_type: Literal["all", "old", "new"] = "all"
    fee_head_id: PositiveInt | None = None
    fee_head_ids: list[PositiveInt] | None = None
    fee_status: Literal["all_due", "overdue", "minimum", "minimum_due", "minimum_due_amount"] | None = None
    fee_month: str | None = None
    minimum_due_amount: Decimal | None = Field(None, ge=0, max_digits=18, decimal_places=2)
    student_type: Literal["active", "all", "left"] = "active"
    search: str | None = Field(None, max_length=250)
    offset: int = Field(0, ge=0)
    limit: int = Field(50, ge=1, le=200)


class OutstandingFeeHead(BaseModel):
    fee_head_id: int | None
    fee_head_name: str
    due_amount: Decimal


class OutstandingReportSummary(BaseModel):
    fee_heads: list[OutstandingFeeHead]
    total_dues_amount: Decimal


class OutstandingReportRow(SessionFeeReportRow):
    section_name: str | None
    fee_heads: list[OutstandingFeeHead]
    months: list[str]


class OutstandingReportResult(BaseModel):
    summary: OutstandingReportSummary
    total: int
    offset: int
    limit: int
    data: list[OutstandingReportRow]


class DashboardAmounts(BaseModel):
    fee_head_due_amount: Decimal = Field(description="Unpaid fee principal after discounts, excluding penalties and carry-forward")
    carry_forward_due_amount: Decimal = Field(description="Unpaid balance carried into this session")
    penalty_due_amount: Decimal = Field(description="Unpaid penalties, including those linked to fee heads")
    invoice_amount: Decimal
    collection_amount: Decimal = Field(description="Payments allocated to the fee period, excluding late fees")
    applied_amount: Decimal = Field(description="Amount settled against this period's invoices")
    due_amount: Decimal
    collection_percentage: Decimal = Field(description="Percentage of fees paid for the fee period")
    due_percentage: Decimal


class DashboardMonth(DashboardAmounts):
    fee_month: str

    @computed_field
    @property
    def paid_amount(self) -> Decimal:
        """Amount paid toward this fee month, excluding late fees."""
        return self.collection_amount


class DashboardSummary(DashboardAmounts):
    upcoming_due_amount: Decimal = Field(description="Unpaid fees whose payment deadline has not passed")
    due_through_current_month: Decimal = Field(description="Outstanding session fees past their payment deadline")
    student_count: int


class DashboardSection(DashboardSummary):
    months: list[DashboardMonth]
    upcoming_months: list[DashboardMonth]
    section_id: int | None
    section_name: str | None


class DashboardClass(DashboardSummary):
    months: list[DashboardMonth]
    upcoming_months: list[DashboardMonth]
    class_id: int | None
    class_name: str | None
    sections: list[DashboardSection]


class FeeDashboardResult(BaseModel):
    start_month: str
    through_month: str | None
    summary: DashboardSummary
    months: list[DashboardMonth]
    upcoming_months: list[DashboardMonth]
    classes: list[DashboardClass]
