from sqlalchemy import CheckConstraint, Column, ForeignKey, ForeignKeyConstraint, Identity, Index, Integer, Time, UniqueConstraint
from sqlalchemy.orm import relationship

from database.database import Base
from models.transport_stop import TransportStop


class TransportRouteStopMapping(Base):
    __tablename__ = "transport_route_stop_mappings"

    id = Column(Integer, primary_key=True)
    route_id = Column(Integer, ForeignKey("transport_routes.id", ondelete="CASCADE"), nullable=False, unique=True)
    school_id = Column(Integer, ForeignKey("schools.id", ondelete="CASCADE"), nullable=False)
    session_id = Column(Integer, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        Index("ix_transport_route_stop_mapping_scope", school_id, session_id),
        UniqueConstraint("id", "route_id", name="uq_transport_mapping_id_route"),
    )


class TransportRouteStop(Base):
    __tablename__ = "transport_route_stops"

    id = Column(Integer, Identity(), primary_key=True)
    mapping_id = Column(Integer, nullable=False, index=True)
    route_id = Column(Integer, ForeignKey("transport_routes.id", ondelete="CASCADE"), nullable=False)
    stop_id = Column(Integer, ForeignKey("transport_stops.id", ondelete="CASCADE"), nullable=False, index=True)
    pickup_order = Column(Integer, nullable=True)
    drop_off_order = Column(Integer, nullable=True)
    pickup_time = Column(Time, nullable=True)
    drop_off_time = Column(Time, nullable=True)
    stop = relationship(TransportStop)

    __table_args__ = (
        ForeignKeyConstraint(
            ["route_id"], ["transport_route_stop_mappings.route_id"],
            ondelete="CASCADE", name="fk_transport_route_stop_mapping",
        ),
        ForeignKeyConstraint(
            ["mapping_id", "route_id"], ["transport_route_stop_mappings.id", "transport_route_stop_mappings.route_id"],
            ondelete="CASCADE", name="fk_transport_route_stop_mapping_id",
        ),
        UniqueConstraint("route_id", "stop_id", name="uq_transport_route_stop"),
        UniqueConstraint("route_id", "pickup_order", name="uq_transport_pickup_order"),
        UniqueConstraint("route_id", "drop_off_order", name="uq_transport_drop_off_order"),
        CheckConstraint("pickup_order > 0", name="ck_transport_pickup_order"),
        CheckConstraint("drop_off_order > 0", name="ck_transport_drop_off_order"),
        CheckConstraint("pickup_order IS NOT NULL OR drop_off_order IS NOT NULL", name="ck_transport_stop_direction"),
        {"sqlite_autoincrement": True},
    )
