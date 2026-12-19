from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.auth.models import User
from app.modules.departments.models import Department, StaffAvailability, StaffProfile, TicketCategory


class DepartmentRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, department_id: str) -> Department | None:
        return self.db.get(Department, department_id)

    def get_by_code(self, code: str) -> Department | None:
        stmt = select(Department).where(Department.code == code.upper().strip())
        return self.db.scalar(stmt)

    def get_confidential_handler(self) -> Department | None:
        stmt = select(Department).where(
            Department.is_confidential_handler == True,  # noqa: E712
            Department.is_active == True,  # noqa: E712
        )
        return self.db.scalar(stmt)

    def list_all(self, active_only: bool = True) -> list[Department]:
        stmt = select(Department)
        if active_only:
            stmt = stmt.where(Department.is_active == True)  # noqa: E712
        return list(self.db.scalars(stmt.order_by(Department.name)).all())

    def create(self, department: Department) -> Department:
        self.db.add(department)
        self.db.commit()
        self.db.refresh(department)
        return department


class CategoryRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, category_id: str) -> TicketCategory | None:
        return self.db.get(TicketCategory, category_id)

    def get_by_code(self, code: str) -> TicketCategory | None:
        stmt = select(TicketCategory).where(TicketCategory.code == code.upper().strip())
        return self.db.scalar(stmt)

    def list_all(self, department_id: str | None = None, active_only: bool = True) -> list[TicketCategory]:
        stmt = select(TicketCategory)
        if department_id:
            stmt = stmt.where(TicketCategory.department_id == department_id)
        if active_only:
            stmt = stmt.where(TicketCategory.is_active == True)  # noqa: E712
        return list(self.db.scalars(stmt.order_by(TicketCategory.name)).all())

    def list_active_with_active_department(self) -> list[TicketCategory]:
        """Return active categories whose parent department is also active, ordered deterministically."""
        stmt = (
            select(TicketCategory)
            .join(Department, Department.id == TicketCategory.department_id)
            .where(
                TicketCategory.is_active == True,  # noqa: E712
                Department.is_active == True,  # noqa: E712
            )
            .order_by(TicketCategory.code.asc())
        )
        return list(self.db.scalars(stmt).all())

    def create(self, category: TicketCategory) -> TicketCategory:
        self.db.add(category)
        self.db.commit()
        self.db.refresh(category)
        return category


class StaffProfileRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_user_id(self, user_id: str) -> StaffProfile | None:
        stmt = select(StaffProfile).where(StaffProfile.user_id == user_id)
        return self.db.scalar(stmt)

    def list_by_department(
        self,
        department_id: str,
        only_available: bool = False,
        only_sensitive_cleared: bool = False,
    ) -> list[StaffProfile]:
        stmt = (
            select(StaffProfile)
            .join(User, User.id == StaffProfile.user_id)
            .where(
                StaffProfile.department_id == department_id,
                User.is_active == True,  # noqa: E712
            )
        )
        if only_available:
            stmt = stmt.where(StaffProfile.availability_status == StaffAvailability.AVAILABLE)
        if only_sensitive_cleared:
            stmt = stmt.where(StaffProfile.can_handle_sensitive == True)  # noqa: E712
        return list(self.db.scalars(stmt).all())

    def list_sensitive_cleared_staff(self) -> list[StaffProfile]:
        stmt = (
            select(StaffProfile)
            .join(User, User.id == StaffProfile.user_id)
            .where(
                StaffProfile.can_handle_sensitive == True,  # noqa: E712
                User.is_active == True,  # noqa: E712
            )
        )
        return list(self.db.scalars(stmt).all())

    def save(self, profile: StaffProfile) -> StaffProfile:
        self.db.add(profile)
        self.db.commit()
        self.db.refresh(profile)
        return profile
