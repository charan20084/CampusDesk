from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.modules.auth.models import RefreshToken, User, UserRole


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, user_id: str) -> User | None:
        return self.db.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email.lower().strip())
        return self.db.scalar(stmt)

    def get_by_university_id(self, university_id: str) -> User | None:
        stmt = select(User).where(User.university_id == university_id.strip())
        return self.db.scalar(stmt)

    def list_users(self, role: UserRole | None = None, is_active: bool | None = None) -> list[User]:
        stmt = select(User)
        if role is not None:
            stmt = stmt.where(User.role == role)
        if is_active is not None:
            stmt = stmt.where(User.is_active == is_active)
        stmt = stmt.order_by(User.created_at.desc())
        return list(self.db.scalars(stmt).all())

    def create(self, user: User) -> User:
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)
        return user

    def save(self, user: User) -> User:
        self.db.add(user)
        self.db.commit()
        self.db.refresh(user)
        return user


class RefreshTokenRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(self, token: RefreshToken) -> RefreshToken:
        self.db.add(token)
        self.db.commit()
        self.db.refresh(token)
        return token

    def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        return self.db.scalar(stmt)

    def revoke(self, token: RefreshToken) -> RefreshToken:
        token.revoked_at = datetime.now(timezone.utc)
        self.db.add(token)
        self.db.commit()
        self.db.refresh(token)
        return token

    def rotate_token(self, old_token_id: str, new_token: RefreshToken) -> bool:
        """Atomically revoke old_token_id and insert new_token in a single transaction.

        Returns False if old_token_id was already revoked concurrently.
        Rolls back cleanly if inserting new_token fails.
        """
        try:
            stmt = (
                update(RefreshToken)
                .where(RefreshToken.id == old_token_id, RefreshToken.revoked_at.is_(None))
                .values(revoked_at=datetime.now(timezone.utc))
            )
            result = self.db.execute(stmt)
            if (result.rowcount or 0) != 1:
                self.db.rollback()
                return False

            self.db.add(new_token)
            self.db.commit()
            self.db.refresh(new_token)
            return True
        except Exception:
            self.db.rollback()
            raise

    def revoke_family(self, family_id: str) -> int:
        """Revoke all active refresh tokens belonging to a token family."""
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(timezone.utc))
        )
        result = self.db.execute(stmt)
        self.db.commit()
        return int(result.rowcount or 0)

    def revoke_all_for_user(self, user_id: str) -> int:
        """Revoke all active refresh tokens belonging to a user."""
        stmt = (
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(timezone.utc))
        )
        result = self.db.execute(stmt)
        self.db.commit()
        return int(result.rowcount or 0)
