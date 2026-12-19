from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError, ValidationError
from app.core.security import create_access_token, hash_password, hash_token, verify_password
from app.modules.auth.models import RefreshToken, User, UserRole
from app.modules.auth.repository import RefreshTokenRepository, UserRepository
from app.modules.auth.schemas import AdminCreateUserRequest, RegisterRequest, TokenResponse

# Precomputed static scrypt hash used to equalize timing when an email is not found
_DUMMY_PASSWORD_HASH = "scrypt$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


class AuthService:
    """Authentication and user lifecycle business logic."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.users = UserRepository(db)
        self.tokens = RefreshTokenRepository(db)
        self.settings = get_settings()

    def register_public_user(self, data: RegisterRequest) -> User:
        if data.role not in (UserRole.STUDENT, UserRole.FACULTY):
            raise ForbiddenError("Self-registration is restricted to STUDENT and FACULTY roles")
        return self._create_user(
            email=data.email,
            university_id=data.university_id,
            full_name=data.full_name,
            password=data.password,
            role=data.role,
        )

    def create_user_by_admin(self, data: AdminCreateUserRequest) -> User:
        return self._create_user(
            email=data.email,
            university_id=data.university_id,
            full_name=data.full_name,
            password=data.password,
            role=data.role,
        )

    def _create_user(
        self,
        email: str,
        university_id: str | None,
        full_name: str,
        password: str,
        role: UserRole,
    ) -> User:
        normalized_email = email.lower().strip()
        if self.users.get_by_email(normalized_email):
            raise ConflictError("A user with this email already exists")
        if university_id and self.users.get_by_university_id(university_id):
            raise ConflictError("A user with this university ID already exists")

        user = User(
            email=normalized_email,
            university_id=university_id.strip() if university_id else None,
            full_name=full_name.strip(),
            password_hash=hash_password(password),
            role=role,
            is_active=True,
        )
        return self.users.create(user)

    def authenticate(self, email: str, password: str) -> TokenResponse:
        user = self.users.get_by_email(email)
        if not user:
            verify_password(password, _DUMMY_PASSWORD_HASH)
            raise UnauthorizedError("Invalid email or password")
        if not verify_password(password, user.password_hash):
            raise UnauthorizedError("Invalid email or password")
        if not user.is_active:
            raise ForbiddenError("User account is inactive")

        return self._issue_tokens(user)

    def refresh(self, raw_refresh_token: str) -> TokenResponse:
        token_record = self.tokens.get_by_hash(hash_token(raw_refresh_token))
        if not token_record:
            raise UnauthorizedError("Invalid or revoked refresh token")
        if token_record.revoked_at is not None:
            # Genuine reuse of an already-rotated token: revoke only this token family
            self.tokens.revoke_family(token_record.family_id)
            raise UnauthorizedError("Refresh token reuse detected; session family revoked")

        expires_at = token_record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at < datetime.now(timezone.utc):
            raise UnauthorizedError("Refresh token has expired")

        user = self.users.get_by_id(token_record.user_id)
        if not user or not user.is_active:
            raise ForbiddenError("User account is inactive or missing")

        access_token = create_access_token(subject=user.id, role=user.role.value)
        raw_refresh = secrets.token_urlsafe(48)
        new_record = RefreshToken(
            user_id=user.id,
            family_id=token_record.family_id,
            token_hash=hash_token(raw_refresh),
            expires_at=datetime.now(timezone.utc) + timedelta(days=self.settings.refresh_token_expire_days),
        )

        # Atomically revoke old token and insert replacement in one transaction.
        # If a concurrent request rotated it first, reject without revoking the winner's new token.
        if not self.tokens.rotate_token(token_record.id, new_record):
            raise UnauthorizedError("Invalid or revoked refresh token")

        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self.settings.access_token_expire_minutes * 60,
        )

    def logout(self, raw_refresh_token: str) -> None:
        token_record = self.tokens.get_by_hash(hash_token(raw_refresh_token))
        if token_record and token_record.revoked_at is None:
            self.tokens.revoke(token_record)

    def get_user(self, user_id: str) -> User:
        user = self.users.get_by_id(user_id)
        if not user:
            raise NotFoundError("User not found")
        return user

    def list_users(self, role: UserRole | None = None, is_active: bool | None = None) -> list[User]:
        return self.users.list_users(role=role, is_active=is_active)

    def set_user_active_status(self, user_id: str, is_active: bool, actor_id: str) -> User:
        user = self.get_user(user_id)
        if user.id == actor_id and not is_active:
            raise ValidationError("Administrators cannot deactivate their own account")
        user.is_active = is_active
        updated = self.users.save(user)
        if not is_active:
            self.tokens.revoke_all_for_user(user.id)
        return updated

    def _issue_tokens(self, user: User, family_id: str | None = None) -> TokenResponse:
        access_token = create_access_token(subject=user.id, role=user.role.value)
        raw_refresh = secrets.token_urlsafe(48)
        refresh_record = RefreshToken(
            user_id=user.id,
            family_id=family_id or str(uuid.uuid4()),
            token_hash=hash_token(raw_refresh),
            expires_at=datetime.now(timezone.utc) + timedelta(days=self.settings.refresh_token_expire_days),
        )
        self.tokens.create(refresh_record)
        return TokenResponse(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in=self.settings.access_token_expire_minutes * 60,
        )
