from sqlalchemy import CheckConstraint, Column, Float, ForeignKey, Index, Integer, Numeric, String, func

from database.database import Base


class TransportStop(Base):
    __tablename__ = "transport_stops"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    student_one_way_fare = Column(Numeric(12, 2), nullable=True)
    student_round_trip_fare = Column(Numeric(12, 2), nullable=True)
    description = Column(String(1000), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    address = Column(String(500), nullable=True)

    __table_args__ = (
        Index("uq_transport_stop_scope_name", school_id, session_id, func.lower(func.trim(name)), unique=True),
        CheckConstraint("student_one_way_fare >= 0", name="ck_transport_stop_one_way_fare"),
        CheckConstraint("student_round_trip_fare >= 0", name="ck_transport_stop_round_trip_fare"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_transport_stop_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_transport_stop_longitude"),
    )
