from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


Fare = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class TransportStopWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    student_one_way_fare: Fare | None = None
    student_round_trip_fare: Fare | None = None
    description: str | None = Field(default=None, max_length=1000)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    address: str | None = Field(default=None, max_length=500)


class TransportStopResponse(TransportStopWrite):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    session_id: int


class TransportStopResult(BaseModel):
    message: str
    data: TransportStopResponse


class TransportStopListResult(BaseModel):
    total: int
    total_records: int
    total_stops: int
    data: list[TransportStopResponse]
