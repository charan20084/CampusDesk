from __future__ import annotations

import hmac
from collections.abc import Callable

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import decode_access_token, verify_n8n_signature
from app.modules.auth.models import User, UserRole
from app.modules.auth.repository import UserRepository

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Validate Bearer JWT and return the active authenticated User."""
    if not credentials or not credentials.credentials:
        raise UnauthorizedError("Missing authentication token")

    try:
        payload = decode_access_token(credentials.credentials)
    except ValueError as exc:
        raise UnauthorizedError(str(exc)) from exc

    user_id = payload.get("sub")
    if not user_id:
        raise UnauthorizedError("Invalid token subject")

    user = UserRepository(db).get_by_id(str(user_id))
    if not user:
        raise UnauthorizedError("User not found")
    if not user.is_active:
        raise ForbiddenError("User account is inactive")
    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """FastAPI dependency factory enforcing RBAC role membership."""

    def _checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise ForbiddenError("Insufficient permissions for this operation")
        return current_user

    return _checker


async def verify_n8n_request(
    request: Request,
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
    x_campusdesk_signature: str | None = Header(default=None, alias="X-CampusDesk-Signature"),
) -> None:
    """Authenticate internal callbacks and scheduled calls from n8n.

    Requires a valid X-Service-Token; if X-CampusDesk-Signature is provided
    (or on webhook callbacks), also validates HMAC-SHA256 over the raw body.
    """
    settings = get_settings()
    if not x_service_token or not hmac.compare_digest(x_service_token, settings.n8n_service_token):
        raise UnauthorizedError("Invalid n8n service token")

    if x_campusdesk_signature is not None:
        raw_body = await request.body()
        if not verify_n8n_signature(raw_body, x_campusdesk_signature, settings.n8n_webhook_secret):
            raise UnauthorizedError("Invalid n8n payload signature")
