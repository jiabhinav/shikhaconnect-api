from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator

from schemas.enums import TransportVehicleLogType
from schemas.transport_date import TransportDate


class VehicleLogWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    vehicle_id: PositiveInt
    driver_id: PositiveInt
    log_type: TransportVehicleLogType = TransportVehicleLogType.FUEL_REFILL
    date: TransportDate
    quantity_litres: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=3)
    amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    meter_reading: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    description: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def require_fuel_quantity(self):
        if self.log_type == TransportVehicleLogType.FUEL_REFILL and self.quantity_litres is None:
            raise ValueError("quantity_litres is required for fuel refills")
        return self


class VehicleLogResponse(VehicleLogWrite):
    id: int
    school_id: int
    session_id: int
    vehicle_name: str
    registration_number: str
    driver_name: str


class VehicleLogResult(BaseModel):
    message: str
    data: VehicleLogResponse


class VehicleLogListResult(BaseModel):
    total: int
    total_records: int
    data: list[VehicleLogResponse]
