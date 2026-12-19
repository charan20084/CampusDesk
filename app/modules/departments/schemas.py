from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.modules.departments.models import StaffAvailability


class DepartmentCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=40)
    name: str = Field(..., min_length=2, max_length=120)
    description: str | None = None
    is_confidential_handler: bool = False


class DepartmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    name: str
    description: str | None
    is_confidential_handler: bool
    is_active: bool
    created_at: datetime


class CategoryCreateRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=50)
    name: str = Field(..., min_length=2, max_length=120)
    department_id: str
    default_priority: str = Field(default="MEDIUM", pattern="^(LOW|MEDIUM|HIGH|URGENT)$")
    requires_confidential_handling: bool = False


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    code: str
    name: str
    department_id: str
    default_priority: str
    requires_confidential_handling: bool
    is_active: bool


class StaffAssignmentRequest(BaseModel):
    user_id: str
    department_id: str
    can_handle_sensitive: bool = False


class StaffAvailabilityUpdateRequest(BaseModel):
    availability_status: StaffAvailability


class StaffProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    department_id: str
    availability_status: StaffAvailability
    can_handle_sensitive: bool
    updated_at: datetime


class TaxonomyRequestTypeItem(BaseModel):
    code: str
    description: str


class TaxonomyCategoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    name: str
    default_priority: str
    requires_confidential_handling: bool


class TaxonomyDepartmentItem(BaseModel):
    code: str
    name: str
    description: str | None
    is_confidential_handler: bool
    categories: list[TaxonomyCategoryItem]


class TaxonomyResponse(BaseModel):
    primary_request_types: list[TaxonomyRequestTypeItem]
    departments: list[TaxonomyDepartmentItem]
