from sqlalchemy import CheckConstraint, Column, Date, ForeignKey, Index, Integer, Numeric, String, func

from database.database import Base


class TransportVehicle(Base):
    __tablename__ = "transport_vehicles"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    registration_number = Column(String(50), nullable=False)
    seat_count = Column(Integer, nullable=False)
    purchase_date = Column(Date, nullable=True)
    renewal_date = Column(Date, nullable=True)
    insurance_expiry_date = Column(Date, nullable=True)
    last_service_date = Column(Date, nullable=True)
    puc_expiry_date = Column(Date, nullable=True)
    meter_reading = Column(Numeric(12, 2), nullable=True)
    last_service_reading = Column(Numeric(12, 2), nullable=True)
    description = Column(String(1000), nullable=True)

    __table_args__ = (
        Index(
            "uq_transport_vehicle_scope_registration", school_id, session_id,
            func.upper(func.trim(registration_number)), unique=True,
        ),
        CheckConstraint("seat_count > 0", name="ck_transport_vehicle_seat_count"),
        CheckConstraint("meter_reading >= 0", name="ck_transport_vehicle_meter_reading"),
        CheckConstraint("last_service_reading >= 0", name="ck_transport_vehicle_last_service_reading"),
    )
