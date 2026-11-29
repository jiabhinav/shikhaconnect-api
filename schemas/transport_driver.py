from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, PositiveInt, field_validator, model_validator

from schemas.enums import TransportStaffRole
from schemas.transport_date import OptionalTransportDate, TransportDate


Name = Annotated[str, Field(min_length=1, max_length=100)]


class TransportDriverAddress(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    line_1: str = Field(min_length=1, max_length=500)
    line_2: str | None = Field(default=None, max_length=500)
    country: Name
    state: Name
    city: Name
    district: str | None = Field(default=None, max_length=100)
    landmark: str | None = Field(default=None, max_length=255)
    pin_code: str = Field(min_length=1, max_length=20)


class TransportDriverFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    first_name: Name
    middle_name: str | None = Field(default=None, max_length=100)
    last_name: Name
    father_name: str = Field(min_length=1, max_length=255)
    mother_name: str = Field(min_length=1, max_length=255)
    qualification: str | None = Field(default=None, max_length=150)
    contact_number: str = Field(min_length=1, max_length=25)
    alternate_contact_number: str | None = Field(default=None, max_length=25)
    date_of_birth: TransportDate
    is_active: bool = True
    role: TransportStaffRole
    email: EmailStr | None = Field(default=None, max_length=255)
    licence_number: str | None = Field(default=None, max_length=100)
    joining_date: OptionalTransportDate = None
    licence_expiry_date: OptionalTransportDate = None
    aadhaar_number: str | None = Field(default=None, max_length=20)
    nationality: Name
    imei_number: str | None = Field(default=None, pattern=r"^[0-9]{15}$")
    device_id: Name | None = None
    salary: Decimal | None = Field(default=None, ge=0, max_digits=12, decimal_places=2)
    permanent_address: TransportDriverAddress
    current_address: TransportDriverAddress
    route_id: PositiveInt | None = None

    @field_validator("email", "imei_number", "licence_number", "device_id", mode="before")
    @classmethod
    def normalize_optional_text(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("role", mode="before")
    @classmethod
    def normalize_role(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class TransportDriverWrite(TransportDriverFields):
    @model_validator(mode="after")
    def require_driver_licence(self):
        if self.role == TransportStaffRole.DRIVER and self.licence_number is None:
            raise ValueError("Licence number is required when role is driver")
        return self


class TransportDriverResponse(TransportDriverFields):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    session_id: int


class TransportDriverResult(BaseModel):
    message: str
    data: TransportDriverResponse


class TransportDriverListResult(BaseModel):
    total: int
    total_records: int
    total_drivers: int
    data: list[TransportDriverResponse]
