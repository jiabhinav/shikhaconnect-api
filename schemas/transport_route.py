from pydantic import BaseModel, ConfigDict, Field


class TransportRouteWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)


class TransportRouteResponse(TransportRouteWrite):
    model_config = ConfigDict(from_attributes=True)

    id: int
    school_id: int
    session_id: int


class TransportRouteResult(BaseModel):
    message: str
    data: TransportRouteResponse


class TransportRouteListResult(BaseModel):
    total: int
    total_records: int
    total_routes: int
    data: list[TransportRouteResponse]
