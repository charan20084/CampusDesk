from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.dependencies import require_roles, verify_n8n_request
from app.modules.auth.models import User, UserRole
from app.modules.reporting.schemas import (
    DailyUnresolvedReportResponse,
    DepartmentTicketSummary,
    OverviewReportResponse,
)
from app.modules.reporting.service import ReportingService

router = APIRouter(tags=["Reporting & Analytics"])


@router.get("/reports/overview", response_model=OverviewReportResponse)
def get_overview_report(
    _admin: User = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
) -> OverviewReportResponse:
    return ReportingService(db).get_overview_report()


@router.get("/reports/departments/{department_id}", response_model=DepartmentTicketSummary)
def get_department_report(
    department_id: str,
    actor: User = Depends(require_roles(UserRole.ADMIN, UserRole.STAFF)),
    db: Session = Depends(get_db),
) -> DepartmentTicketSummary:
    return ReportingService(db).get_department_report(department_id, actor)


@router.get(
    "/internal/reports/daily-unresolved",
    response_model=DailyUnresolvedReportResponse,
    dependencies=[Depends(verify_n8n_request)],
)
def get_daily_unresolved_report(db: Session = Depends(get_db)) -> DailyUnresolvedReportResponse:
    return ReportingService(db).get_daily_unresolved_report()
