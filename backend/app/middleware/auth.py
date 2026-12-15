import uuid

from app.database import get_session
from app.models.user import User, UserRole
from app.services.auth_service import decode_token
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

_bearer = HTTPBearer(auto_error=False)


async def get_optional_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: AsyncSession = Depends(get_session),
) -> User | None:
    if credentials is None:
        return None
    payload = decode_token(credentials.credentials)
    if payload is None:
        return None
    if payload.get("purpose") in ("google_onboarding", "password_reset"):
        return None

    user_id: str | None = payload.get("sub")
    if user_id is None:
        return None

    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        return None

    db_user = await db.get(User, uid)
    if db_user is None:
        return None

    if not getattr(db_user, "is_active", True):
        return None

    token_tv = payload.get("tv")
    if token_tv is not None and token_tv != getattr(db_user, "token_version", 1):
        return None

    return db_user


async def get_current_user(
    user: User | None = Depends(get_optional_user),
) -> User:
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_role(*roles: UserRole):
    async def _role_checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {user.role.value} not permitted",
            )
        return user

    return _role_checker


require_super_admin = require_role(UserRole.super_admin)
require_admin = require_role(UserRole.super_admin, UserRole.admin, UserRole.org_admin)
require_marshal = require_role(UserRole.marshal, UserRole.super_admin, UserRole.admin)
require_admin_or_marshal = require_role(UserRole.super_admin, UserRole.admin, UserRole.org_admin, UserRole.marshal)

# Re-export deep DomainScope policy engine
from app.middleware.domain_scope import DomainScope, get_domain_scope  # noqa: E402, F401
