from datetime import datetime, time

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, field_validator, model_validator


from utils.dates import payment_timezone


class RouteStopWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stop_id: PositiveInt
    pickup_order: PositiveInt | None = None
    drop_off_order: PositiveInt | None = None
    pickup_time: time | None = Field(default=None, examples=["07:30:00"])
    drop_off_time: time | None = Field(default=None, examples=["15:15:00"])

    @field_validator("pickup_time", "drop_off_time")
    @classmethod
    def to_local_time(cls, value: time | None) -> time | None:
        if value is None or value.tzinfo is None:
            return value
        local_timezone = payment_timezone()
        local_date = datetime.now(local_timezone).date()
        return datetime.combine(local_date, value).astimezone(local_timezone).time()

    @model_validator(mode="after")
    def validate_directions(self):
        if self.pickup_order is None and self.drop_off_order is None:
            raise ValueError("Each stop requires a pickup order or drop-off order")
        if self.pickup_time is not None and self.pickup_order is None:
            raise ValueError("Pickup time requires a pickup order")
        if self.drop_off_time is not None and self.drop_off_order is None:
            raise ValueError("Drop-off time requires a drop-off order")
        return self


class RouteStopsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    stop_count: int | None = Field(default=None, ge=1, le=200)
    stops: list[RouteStopWrite] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def validate_stop_list(self):
        if self.stop_count is not None and self.stop_count != len(self.stops):
            raise ValueError("stop_count must match the number of stops")
        if len({stop.stop_id for stop in self.stops}) != len(self.stops):
            raise ValueError("stop_id values must be unique within the route")
        return self


class RouteStopsCreate(RouteStopsWrite):
    route_id: PositiveInt


class RouteStopResponse(BaseModel):
    id: int
    mapping_id: int
    stop_id: int
    stop_name: str
    pickup_order: int | None
    drop_off_order: int | None
    pickup_time: time | None
    drop_off_time: time | None


class RouteMappingSummary(BaseModel):
    id: int = Field(description="Database ID of the saved route–stop mapping.")
    route_id: int
    route_name: str
    stop_count: int
    stops: list[RouteStopResponse]


class RouteMappingResult(RouteMappingSummary):
    school_id: int
    session_id: int


class RouteMappingPostResult(RouteMappingResult):
    message: str
    skipped_stop_ids: list[int]


class RouteMappingListResult(BaseModel):
    total: int
    total_records: int
    total_routes: int
    data: list[RouteMappingResult]
