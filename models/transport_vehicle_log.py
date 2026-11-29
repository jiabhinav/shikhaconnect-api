from sqlalchemy import CheckConstraint, Column, Date, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import relationship

from database.database import Base


class TransportVehicleLog(Base):
    __tablename__ = "transport_vehicle_logs"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    vehicle_id = Column(
        Integer, ForeignKey("transport_vehicles.id", deferrable=True, initially="DEFERRED"), nullable=False, index=True,
    )
    driver_id = Column(
        Integer, ForeignKey("transport_drivers.id", deferrable=True, initially="DEFERRED"), nullable=False, index=True,
    )
    log_type = Column(String(20), nullable=False)
    date = Column(Date, nullable=False)
    quantity_litres = Column(Numeric(12, 3), nullable=True)
    amount = Column(Numeric(12, 2), nullable=False)
    meter_reading = Column(Numeric(12, 2), nullable=False)
    description = Column(String(1000), nullable=False)

    vehicle = relationship("TransportVehicle")
    driver = relationship("TransportDriver")

    __table_args__ = (
        CheckConstraint("log_type IN ('fuel_refill', 'servicing')", name="ck_transport_log_type"),
        CheckConstraint("quantity_litres > 0", name="ck_transport_log_quantity_positive"),
        CheckConstraint("log_type <> 'fuel_refill' OR quantity_litres IS NOT NULL", name="ck_transport_fuel_quantity"),
        CheckConstraint("amount >= 0 AND meter_reading >= 0", name="ck_transport_log_values"),
    )
