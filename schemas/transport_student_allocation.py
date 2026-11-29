from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from schemas.enums import StudentStatus, TransportTripType
from schemas.transport_date import TransportDate


class StudentAllocationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignment_id: PositiveInt
    stop_id: PositiveInt
    enable_date: TransportDate
    trip_type: TransportTripType
    slot: int = Field(gt=0, le=2_147_483_647)


class StudentAllocationCreate(StudentAllocationWrite):
    student_id: PositiveInt


class StudentAllocationResponse(StudentAllocationWrite):
    id: int
    route_id: int
    route_name: str
    stop_name: str
    vehicle_id: int
    registration_number: str


class StudentAllocationRow(BaseModel):
    student_id: int
    student_name: str
    admission_number: str | None
    class_id: int
    section_id: int | None
    status: StudentStatus
    allocation: StudentAllocationResponse | None


class StudentAllocationListResult(BaseModel):
    total: int
    total_records: int
    data: list[StudentAllocationRow]
