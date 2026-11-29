from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class VehicleAssignmentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    route_id: PositiveInt
    vehicle_id: PositiveInt
    driver_id: PositiveInt
    conductor_id: PositiveInt
    slot_count: int = Field(gt=0, le=2_147_483_647)


class VehicleAssignmentResponse(VehicleAssignmentWrite):
    id: int
    school_id: int
    session_id: int
    route_name: str
    vehicle_name: str
    registration_number: str
    driver_name: str
    conductor_name: str


class VehicleAssignmentResult(BaseModel):
    message: str
    data: VehicleAssignmentResponse


class VehicleAssignmentListResult(BaseModel):
    total: int
    total_records: int
    data: list[VehicleAssignmentResponse]
