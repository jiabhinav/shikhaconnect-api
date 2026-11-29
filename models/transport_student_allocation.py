from sqlalchemy import CheckConstraint, Column, Date, ForeignKey, ForeignKeyConstraint, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship

from database.database import Base
from models.transport_vehicle_assignment import TransportVehicleAssignment
from models.transport_route_stop import TransportRouteStop


class TransportStudentAllocation(Base):
    __tablename__ = "transport_student_allocations"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    assignment_id = Column(Integer, ForeignKey(
        "transport_vehicle_assignments.id", deferrable=True, initially="DEFERRED",
    ), nullable=False, index=True)
    route_id = Column(Integer, nullable=False)
    stop_id = Column(Integer, nullable=False)
    enable_date = Column(Date, nullable=False)
    trip_type = Column(String(20), nullable=False)
    slot = Column(Integer, nullable=False)

    assignment = relationship(TransportVehicleAssignment)
    route_stop = relationship(TransportRouteStop)

    __table_args__ = (
        UniqueConstraint("student_id", name="uq_transport_allocation_student"),
        ForeignKeyConstraint(
            ["route_id", "stop_id"], ["transport_route_stops.route_id", "transport_route_stops.stop_id"],
            deferrable=True, initially="DEFERRED", name="fk_transport_student_allocation_route_stop",
        ),
        CheckConstraint("slot > 0", name="ck_transport_student_allocation_slot"),
        CheckConstraint("trip_type IN ('pickup', 'drop_off', 'round_trip')", name="ck_transport_student_trip_type"),
    )
