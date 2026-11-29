from sqlalchemy import Column, ForeignKey, Index, Integer, String, func

from database.database import Base


class TransportRoute(Base):
    __tablename__ = "transport_routes"

    id = Column(Integer, primary_key=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    description = Column(String(1000), nullable=True)

    __table_args__ = (
        Index("uq_transport_route_scope_name", school_id, session_id, func.lower(func.trim(name)), unique=True),
    )
