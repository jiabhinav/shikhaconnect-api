from sqlalchemy import CheckConstraint, Column, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import relationship

from database.database import Base
from models.transport_driver import TransportDriver
from models.transport_vehicle import TransportVehicle
from models.transport_route import TransportRoute


class TransportVehicleAssignment(Base):
    __tablename__ = "transport_vehicle_assignments"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    route_id = Column(Integer, ForeignKey("transport_routes.id", ondelete="CASCADE"), nullable=False)
    vehicle_id = Column(Integer, ForeignKey("transport_vehicles.id", ondelete="CASCADE"), nullable=False, index=True)
    driver_id = Column(Integer, ForeignKey("transport_drivers.id", ondelete="CASCADE"), nullable=False, index=True)
    conductor_id = Column(Integer, ForeignKey("transport_drivers.id", ondelete="CASCADE"), nullable=False, index=True)
    slot_count = Column(Integer, nullable=False)

    route = relationship(TransportRoute)
    vehicle = relationship(TransportVehicle)
    driver = relationship(TransportDriver, foreign_keys=[driver_id])
    conductor = relationship(TransportDriver, foreign_keys=[conductor_id])

    __table_args__ = (
        UniqueConstraint("route_id", "vehicle_id", name="uq_transport_assignment_route_vehicle"),
        CheckConstraint("slot_count > 0", name="ck_transport_assignment_slot_count"),
        CheckConstraint("driver_id <> conductor_id", name="ck_transport_assignment_distinct_staff"),
    )
