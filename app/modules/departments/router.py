from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_roles, verify_n8n_request
from app.modules.auth.models import User, UserRole
from app.modules.departments.schemas import (
    CategoryCreateRequest,
    CategoryResponse,
    DepartmentCreateRequest,
    DepartmentResponse,
    StaffAssignmentRequest,
    StaffAvailabilityUpdateRequest,
    StaffProfileResponse,
    TaxonomyResponse,
)
from app.modules.departments.service import DepartmentService

router = APIRouter(tags=["Departments & Staff"])


@router.post("/departments", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED)
def create_department(
    payload: DepartmentCreateRequest,
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return DepartmentService(db).create_department(payload)


@router.get("/departments", response_model=list[DepartmentResponse])
def list_departments(
    active_only: bool = True,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return DepartmentService(db).list_departments(active_only=active_only)


@router.post("/categories", response_model=CategoryResponse, status_code=status.HTTP_201_CREATED)
def create_category(
    payload: CategoryCreateRequest,
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return DepartmentService(db).create_category(payload)


@router.get("/categories", response_model=list[CategoryResponse])
def list_categories(
    department_id: str | None = None,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list:
    return DepartmentService(db).list_categories(department_id=department_id)


@router.post("/staff/assignments", response_model=StaffProfileResponse)
def assign_staff(
    payload: StaffAssignmentRequest,
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> object:
    return DepartmentService(db).assign_staff_to_department(payload)


@router.get("/departments/{department_id}/staff", response_model=list[StaffProfileResponse])
def list_department_staff(
    department_id: str,
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> list:
    return DepartmentService(db).list_department_staff(department_id, actor=actor)


@router.patch("/staff/me/availability", response_model=StaffProfileResponse)
def update_my_availability(
    payload: StaffAvailabilityUpdateRequest,
    staff_user: User = Depends(require_roles(UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> object:
    return DepartmentService(db).update_my_availability(staff_user.id, payload.availability_status)


@router.get(
    "/internal/departments/taxonomy",
    response_model=TaxonomyResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def get_taxonomy_for_n8n(db: Session = Depends(get_db)) -> TaxonomyResponse:
    return DepartmentService(db).get_active_taxonomy()


@router.get(
    "/internal/departments/{department_id}/eligible-staff",
    response_model=list[str],
    dependencies=[Depends(verify_n8n_request)],
)
def get_eligible_staff_for_n8n(
    department_id: str,
    is_sensitive: bool = False,
    db: Session = Depends(get_db),
) -> list[str]:
    return DepartmentService(db).get_eligible_staff_user_ids(department_id, is_sensitive=is_sensitive)
