from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import PositiveInt
from sqlalchemy.orm import Session

from dependencies.auth import get_current_user
from dependencies.db import get_db_session
from dependencies.school_session import require_school_session
from models.school_mapping import SchoolMapping, SchoolMappingStatus
from models.user import User, UserRole


def transport_db(
    school_id: PositiveInt,
    session_id: PositiveInt,
    db: Annotated[Session, Depends(get_db_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    if user.role != UserRole.SUPER_ADMIN:
        if user.role not in (UserRole.ADMIN, UserRole.SUB_ADMIN) or db.query(SchoolMapping.id).filter_by(
            school_id=school_id, user_id=user.login_user_id, status=SchoolMappingStatus.ACTIVE,
        ).first() is None:
            raise HTTPException(403, "You cannot manage transport data for this school")
    require_school_session(db, school_id, session_id)
    return db


TransportDB = Annotated[Session, Depends(transport_db)]
