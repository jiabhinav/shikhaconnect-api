from sqlalchemy import JSON, Boolean, CheckConstraint, Column, Date, ForeignKey, Integer, Numeric, String, true

from database.database import Base


class TransportDriver(Base):
    __tablename__ = "transport_drivers"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    route_id = Column(Integer, ForeignKey("transport_routes.id", ondelete="SET NULL"), nullable=True, index=True)
    first_name = Column(String(100), nullable=False)
    middle_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=False)
    father_name = Column(String(255), nullable=False)
    mother_name = Column(String(255), nullable=False)
    qualification = Column(String(150), nullable=True)
    contact_number = Column(String(25), nullable=False)
    alternate_contact_number = Column(String(25), nullable=True)
    date_of_birth = Column(Date, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True, server_default=true())
    role = Column(String(20), nullable=False)
    email = Column(String(255), nullable=False)
    licence_number = Column(String(100), nullable=True)
    joining_date = Column(Date, nullable=True)
    licence_expiry_date = Column(Date, nullable=True)
    aadhaar_number = Column(String(20), nullable=True)
    nationality = Column(String(100), nullable=False)
    imei_number = Column(String(15), nullable=False)
    device_id = Column(String(100), nullable=False)
    salary = Column(Numeric(12, 2), nullable=True)
    permanent_address = Column(JSON, nullable=False)
    current_address = Column(JSON, nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('driver', 'conductor')", name="ck_transport_driver_role"),
        CheckConstraint("salary >= 0", name="ck_transport_driver_salary"),
    )
