from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.modules.auth.models import User, UserRole
from app.modules.auth.repository import UserRepository
from app.modules.departments.models import Department, StaffAvailability, StaffProfile, TicketCategory
from app.modules.departments.repository import CategoryRepository, DepartmentRepository, StaffProfileRepository
from app.modules.departments.schemas import (
    CategoryCreateRequest,
    DepartmentCreateRequest,
    StaffAssignmentRequest,
    TaxonomyCategoryItem,
    TaxonomyDepartmentItem,
    TaxonomyRequestTypeItem,
    TaxonomyResponse,
)

PRIMARY_REQUEST_TYPES: tuple[tuple[str, str], ...] = (
    ("INFORMATIONAL_QUERY", "General college policy, schedule, or campus information question"),
    ("SERVICE_REQUEST", "Actionable request for campus, IT, hostel, or academic service"),
    ("COMPLAINT", "Report of a non-confidential campus issue or service failure"),
    ("SENSITIVE_GRIEVANCE", "Confidential complaint involving harassment, ragging, or threats"),
    ("UNCLEAR", "Ambiguous or low-confidence request requiring clarification or fallback"),
)
ALLOWED_PRIMARY_REQUEST_TYPE_CODES: frozenset[str] = frozenset(code for code, _ in PRIMARY_REQUEST_TYPES)


class DepartmentService:
    """Department, category mapping, and staff membership/availability logic."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.departments = DepartmentRepository(db)
        self.categories = CategoryRepository(db)
        self.staff_profiles = StaffProfileRepository(db)
        self.users = UserRepository(db)

    def create_department(self, data: DepartmentCreateRequest) -> Department:
        code = data.code.upper().strip()
        if self.departments.get_by_code(code):
            raise ConflictError(f"Department with code '{code}' already exists")
        dept = Department(
            code=code,
            name=data.name.strip(),
            description=data.description,
            is_confidential_handler=data.is_confidential_handler,
        )
        return self.departments.create(dept)

    def list_departments(self, active_only: bool = True) -> list[Department]:
        return self.departments.list_all(active_only=active_only)

    def get_department(self, department_id: str) -> Department:
        dept = self.departments.get_by_id(department_id)
        if not dept:
            raise NotFoundError("Department not found")
        return dept

    def create_category(self, data: CategoryCreateRequest) -> TicketCategory:
        code = data.code.upper().strip()
        if self.categories.get_by_code(code):
            raise ConflictError(f"Category with code '{code}' already exists")
        dept = self.get_department(data.department_id)
        if not dept.is_active:
            raise ValidationError("Cannot assign category to an inactive department")

        category = TicketCategory(
            code=code,
            name=data.name.strip(),
            department_id=dept.id,
            default_priority=data.default_priority,
            requires_confidential_handling=data.requires_confidential_handling,
        )
        return self.categories.create(category)

    def list_categories(self, department_id: str | None = None) -> list[TicketCategory]:
        return self.categories.list_all(department_id=department_id)

    def validate_category_and_department(
        self,
        category_id: str,
        department_id: str | None = None,
    ) -> tuple[TicketCategory, Department]:
        """Authoritative backend validation of category-to-department mapping."""
        category = self.categories.get_by_id(category_id)
        if not category or not category.is_active:
            raise ValidationError("Invalid or inactive ticket category")

        target_dept_id = department_id or category.department_id
        if target_dept_id != category.department_id:
            raise ValidationError("Category does not belong to the specified department")

        department = self.departments.get_by_id(target_dept_id)
        if not department or not department.is_active:
            raise ValidationError("Target department is invalid or inactive")

        return category, department

    def resolve_by_codes(
        self,
        category_code: str | None,
        department_code: str | None,
    ) -> tuple[TicketCategory | None, Department | None]:
        """Resolve AI-recommended codes into authoritative DB entities if valid."""
        category = self.categories.get_by_code(category_code) if category_code else None
        if category and not category.is_active:
            category = None

        department = None
        if category:
            department = self.departments.get_by_id(category.department_id)
        elif department_code:
            department = self.departments.get_by_code(department_code)

        if department and not department.is_active:
            department = None
        return category, department

    def assign_staff_to_department(self, data: StaffAssignmentRequest) -> StaffProfile:
        user = self.users.get_by_id(data.user_id)
        if not user:
            raise NotFoundError("User not found")
        if user.role != UserRole.STAFF:
            raise ValidationError("Only users with the STAFF role can be assigned to a department")

        dept = self.get_department(data.department_id)
        if not dept.is_active:
            raise ValidationError("Cannot assign staff to an inactive department")

        profile = self.staff_profiles.get_by_user_id(user.id)
        if profile:
            profile.department_id = dept.id
            profile.can_handle_sensitive = data.can_handle_sensitive
        else:
            profile = StaffProfile(
                user_id=user.id,
                department_id=dept.id,
                can_handle_sensitive=data.can_handle_sensitive,
                availability_status=StaffAvailability.AVAILABLE,
            )
        return self.staff_profiles.save(profile)

    def get_staff_profile(self, user_id: str) -> StaffProfile:
        profile = self.staff_profiles.get_by_user_id(user_id)
        if not profile:
            raise ForbiddenError("Staff user is not assigned to any department")
        return profile

    def update_my_availability(self, user_id: str, availability: StaffAvailability) -> StaffProfile:
        profile = self.get_staff_profile(user_id)
        profile.availability_status = availability
        return self.staff_profiles.save(profile)

    def list_department_staff(self, department_id: str, actor: User | None = None) -> list[StaffProfile]:
        self.get_department(department_id)
        if actor is not None and actor.role == UserRole.STAFF:
            profile = self.get_staff_profile(actor.id)
            if profile.department_id != department_id:
                raise ForbiddenError("Staff can only view staff directory for their own department")
        return self.staff_profiles.list_by_department(department_id)

    def get_eligible_staff_user_ids(self, department_id: str, is_sensitive: bool) -> list[str]:
        """Return user_ids eligible to be notified/claim for a ticket."""
        if is_sensitive:
            profiles = self.staff_profiles.list_sensitive_cleared_staff()
        else:
            profiles = self.staff_profiles.list_by_department(department_id, only_available=False)
        return [p.user_id for p in profiles]

    def get_active_taxonomy(self) -> TaxonomyResponse:
        """Return deterministic active departments, active categories, and allowed primary request types."""
        active_departments = sorted(
            self.departments.list_all(active_only=True),
            key=lambda d: d.code,
        )
        active_categories = self.categories.list_active_with_active_department()
        cats_by_dept: dict[str, list[TaxonomyCategoryItem]] = {}
        for cat in active_categories:
            cats_by_dept.setdefault(cat.department_id, []).append(
                TaxonomyCategoryItem.model_validate(cat)
            )

        dept_items = [
            TaxonomyDepartmentItem(
                code=dept.code,
                name=dept.name,
                description=dept.description,
                is_confidential_handler=dept.is_confidential_handler,
                categories=cats_by_dept.get(dept.id, []),
            )
            for dept in active_departments
        ]
        request_type_items = [
            TaxonomyRequestTypeItem(code=code, description=desc)
            for code, desc in PRIMARY_REQUEST_TYPES
        ]
        return TaxonomyResponse(
            primary_request_types=request_type_items,
            departments=dept_items,
        )
