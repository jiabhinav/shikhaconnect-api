from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


from schemas.transport_date import OptionalTransportDate


Reading = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
RegistrationNumber = Annotated[str, StringConstraints(min_length=1, max_length=50, to_upper=True)]


class TransportVehicleWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    registration_number: RegistrationNumber
    seat_count: int = Field(gt=0, le=2_147_483_647)
    purchase_date: OptionalTransportDate = None
    renewal_date: OptionalTransportDate = None
    insurance_expiry_date: OptionalTransportDate = None
    last_service_date: OptionalTransportDate = None
    puc_expiry_date: OptionalTransportDate = None
    meter_reading: Reading | None = None
    last_service_reading: Reading | None = None
    description: str | None = Field(default=None, max_length=1000)

class TransportVehicleResponse(TransportVehicleWrite):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    session_id: int


class TransportVehicleResult(BaseModel):
    message: str
    data: TransportVehicleResponse


class TransportVehicleListResult(BaseModel):
    total: int
    total_records: int
    total_vehicles: int
    data: list[TransportVehicleResponse]
