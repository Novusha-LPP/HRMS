"""
Employee lifecycle board.

  GET  /v1/lifecycle/milestones              open and closed events, with summary counts
  POST /v1/lifecycle/milestones              add one by hand
  POST /v1/lifecycle/milestones/{id}/exception
  GET  /v1/lifecycle/policy
  PUT  /v1/lifecycle/policy

Reads recompute UPCOMING / DUE_SOON / OVERDUE from the due date, so a row that slips past its
date stays on the board. COMPLETED and EXCEPTION stay as they were recorded.
"""

import csv
import io
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlmodel import select

from hrms.core.authn import CurrentUser
from hrms.core.authz import ScopeDep, authorize_employment, require_permission
from hrms.core.database import SessionDep
from hrms.core.datetime_utils import business_today
from hrms.core.ids import to_typed_id, to_uuid
from hrms.core.tenancy import TenantDep
from hrms.modules.people.lifecycle import (
    DUE_SOON_DAYS,
    default_board_sql,
    effective_status,
    effective_status_sql,
    owner_user_id,
    resolve_policy,
)
from hrms.modules.people.lifecycle import (
    _open as find_open,
)
from hrms.modules.people.models import (
    Employment,
    LifecycleMilestone,
    LifecycleMilestoneKind,
    LifecycleMilestoneStatus,
    LifecyclePolicy,
)
from hrms.modules.time.snapshots import csv_cell

router = APIRouter(tags=["People"])

Format = Literal["json", "csv"]
PAGE = 5000
UPCOMING_HORIZON_DAYS = 60

_EFF = effective_status_sql("m")
_DEPT = "CASE WHEN ou.type = 'TEAM' THEN parent_ou.name ELSE ou.name END"
_FROM = """
    FROM lifecycle_milestones m
    JOIN employments e ON e.tenant_id = m.tenant_id AND e.id = m.employment_id
    JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
    LEFT JOIN LATERAL (
        SELECT a.org_unit_id, a.job_id, a.grade_id, a.position_id, a.id AS assignment_id
        FROM assignments a
        WHERE a.tenant_id = e.tenant_id AND a.employment_id = e.id
          AND a.effective_from <= GREATEST(CURRENT_DATE, e.hire_date)
          AND (a.effective_to IS NULL OR a.effective_to > GREATEST(CURRENT_DATE, e.hire_date))
        ORDER BY a.effective_from DESC
        LIMIT 1
    ) a ON TRUE
    LEFT JOIN org_units ou ON ou.tenant_id = e.tenant_id AND ou.id = a.org_unit_id
    LEFT JOIN org_units parent_ou
      ON parent_ou.tenant_id = ou.tenant_id AND parent_ou.id = ou.parent_id
    LEFT JOIN jobs j ON j.tenant_id = e.tenant_id AND j.id = a.job_id
    LEFT JOIN grades g ON g.tenant_id = e.tenant_id AND g.id = a.grade_id
    LEFT JOIN positions pos ON pos.tenant_id = e.tenant_id AND pos.id = a.position_id
    LEFT JOIN assignment_managers am
      ON am.tenant_id = e.tenant_id AND am.assignment_id = a.assignment_id
     AND am.manager_type = 'LINE' AND am.effective_to IS NULL
    LEFT JOIN user_accounts owner_ua
      ON owner_ua.tenant_id = m.tenant_id AND owner_ua.id = m.owner_user_id
    LEFT JOIN employments oe ON oe.tenant_id = owner_ua.tenant_id AND oe.id = owner_ua.employment_id
    LEFT JOIN persons op ON op.tenant_id = oe.tenant_id AND op.id = oe.person_id
"""


class MilestoneCreate(BaseModel):
    employment_id: str
    kind: LifecycleMilestoneKind
    due_date: date


class ExceptionBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class PolicyWrite(BaseModel):
    legal_entity_id: str | None = None
    employee_type: str | None = Field(default=None, max_length=50)
    probation_days: int = Field(default=180, ge=1, le=730)
    increment_cycle_months: int = Field(default=12, ge=1, le=60)
    reminder_offsets: list[int] = Field(
        default_factory=lambda: [30, 15, 7], min_length=1, max_length=8
    )
    version: int = 0

    @field_validator("employee_type")
    @classmethod
    def _blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text_value = value.strip()
        return text_value or None

    @field_validator("reminder_offsets")
    @classmethod
    def _offsets(cls, value: list[int]) -> list[int]:
        cleaned = sorted({int(n) for n in value})
        if any(n < 0 or n > 365 for n in cleaned):
            raise ValueError("Reminder offsets must be between 0 and 365 days")
        return cleaned


def _guard_company(scope, legal_entity_id: UUID | None) -> None:
    if scope.is_all:
        return
    allowed = set(scope.legal_entity_ids or ())
    if legal_entity_id is None or legal_entity_id not in allowed:
        raise HTTPException(403, "You can only change the lifecycle policy of a company you manage")


def _policy_body(view, *, version: int | None = None) -> dict:
    return {
        "id": to_typed_id("lifecycle_policy", view.id) if view.id else None,
        "legal_entity_id": to_typed_id("legal_entity", view.legal_entity_id)
        if view.legal_entity_id
        else None,
        "employee_type": view.employee_type,
        "probation_days": view.probation_days,
        "increment_cycle_months": view.increment_cycle_months,
        "reminder_offsets": list(view.reminder_offsets),
        "version": view.version if version is None else version,
        "is_default": view.is_default,
        "due_soon_days": DUE_SOON_DAYS,
    }


def _filters(
    q: str | None,
    department: str | None,
    kind: str | None,
    status: str | None,
    *,
    due_only: bool,
):
    """`due_only` with no status is the default board: due within 30 days, and overdue."""
    clauses = [f"({_EFF}) IS NOT NULL"]
    params: dict = {}
    if q:
        clauses.append(
            "(e.employee_number ILIKE :q"
            " OR (p.legal_first_name || ' ' || p.legal_last_name) ILIKE :q)"
        )
        params["q"] = f"%{q.strip()}%"
    if department:
        clauses.append(f"{_DEPT} = :department")
        params["department"] = department
    if kind:
        clauses.append("m.kind = :kind")
        params["kind"] = kind
    if status == "UPCOMING":
        clauses.append(
            f"({_EFF}) = 'UPCOMING'"
            f" AND m.due_date <= CAST(:today AS date) + {UPCOMING_HORIZON_DAYS}"
        )
    elif status:
        clauses.append(f"({_EFF}) = :status")
        params["status"] = status
    elif due_only:
        clauses.append(default_board_sql("m"))
    return " AND ".join(clauses), params


_SELECT = f"""
    SELECT m.id, e.id AS employment_id, e.employee_number, e.employment_state, e.hire_date,
           e.legal_entity_id, p.legal_first_name || ' ' || p.legal_last_name AS name,
           {_DEPT} AS department, m.kind, m.due_date, ({_EFF}) AS status, m.exception_reason,
           a.job_id, j.title AS designation, a.grade_id, g.name AS grade,
           a.position_id, pos.title AS position_title, am.manager_employment_id,
           op.legal_first_name || ' ' || op.legal_last_name AS owner_name
"""


def _item(row, today: date) -> dict:
    due = row["due_date"]
    return {
        "id": to_typed_id("lifecycle_milestone", row["id"]),
        "employment_id": to_typed_id("employment", row["employment_id"]),
        "employee_number": row["employee_number"],
        "name": row["name"],
        "department": row["department"],
        "employment_state": row["employment_state"],
        "hire_date": row["hire_date"].isoformat(),
        "legal_entity_id": to_typed_id("legal_entity", row["legal_entity_id"]),
        "job_id": to_typed_id("job", row["job_id"]) if row["job_id"] else None,
        "designation": row["designation"],
        "grade_id": to_typed_id("grade", row["grade_id"]) if row["grade_id"] else None,
        "grade": row["grade"],
        "position_id": to_typed_id("position", row["position_id"]) if row["position_id"] else None,
        "position_title": row["position_title"],
        "manager_employment_id": to_typed_id("employment", row["manager_employment_id"])
        if row["manager_employment_id"]
        else None,
        "kind": row["kind"],
        "due_date": due.isoformat(),
        "days_left": (due - today).days,
        "status": row["status"],
        "owner_name": row["owner_name"],
        "exception_reason": row["exception_reason"],
    }


def _card_counts() -> str:
    """Cards strictly count due-soon (within 30 days) and overdue records only."""
    return """
                  COUNT(*) FILTER (WHERE kind = 'PROBATION' AND eff IN ('DUE_SOON', 'OVERDUE'))
                    AS probation_due,
                  COUNT(*) FILTER (WHERE kind = 'CONFIRMATION' AND eff IN ('DUE_SOON', 'OVERDUE'))
                    AS confirmation_due,
                  COUNT(*) FILTER (WHERE kind = 'INCREMENT' AND eff IN ('DUE_SOON', 'OVERDUE'))
                    AS increment_due,
                  COUNT(*) FILTER (WHERE kind = 'PROMOTION' AND eff IN ('DUE_SOON', 'OVERDUE'))
                    AS promotion_due,
                  COUNT(*) FILTER (WHERE eff = 'OVERDUE') AS overdue
    """


async def _summary(
    session, tenant_id, today, clause, params
) -> dict:
    """Card counts strictly reflect due-soon and overdue; the chart keeps every status."""
    binds = {"tid": str(tenant_id), "today": today}
    row = (
        await session.execute(
            text(f"""
                SELECT
                  {_card_counts()}
                FROM (
                    SELECT m.kind, ({_EFF}) AS eff
                    {_FROM}
                    WHERE m.tenant_id = CAST(:tid AS uuid)
                      {clause}
                ) counted
            """),
            {**binds, **params},
        )
    ).mappings().one()
    chart = (
        await session.execute(
            text(f"""
                SELECT
                  COUNT(*) FILTER (
                    WHERE eff = 'UPCOMING'
                      AND due_date <= CAST(:today AS date) + {UPCOMING_HORIZON_DAYS}
                  ) AS open,
                  COUNT(*) FILTER (WHERE eff = 'DUE_SOON') AS in_progress,
                  COUNT(*) FILTER (WHERE eff = 'COMPLETED') AS completed,
                  COUNT(*) FILTER (WHERE eff = 'EXCEPTION') AS pending,
                  COUNT(*) FILTER (WHERE eff = 'OVERDUE') AS overdue
                FROM (
                    SELECT m.due_date, ({_EFF}) AS eff
                    {_FROM}
                    WHERE m.tenant_id = CAST(:tid AS uuid)
                      {clause}
                ) counted
            """),
            {**binds, **params},
        )
    ).mappings().one()
    return {
        "probation_due": row["probation_due"],
        "confirmation_due": row["confirmation_due"],
        "increment_due": row["increment_due"],
        "promotion_due": row["promotion_due"],
        "overdue": row["overdue"],
        "chart": {
            "open": chart["open"],
            "in_progress": chart["in_progress"],
            "completed": chart["completed"],
            "pending": chart["pending"],
            "overdue": chart["overdue"],
        },
    }


@router.get("/v1/lifecycle/milestones", dependencies=[require_permission("people.read")])
async def list_lifecycle_milestones(
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=100),
    department: str | None = Query(default=None, max_length=200),
    kind: LifecycleMilestoneKind | None = Query(default=None),
    status: LifecycleMilestoneStatus | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    format: Format = Query(default="json"),
):
    scope = scope.for_permission("people.read")
    today = business_today()
    scope_sql, scope_params = scope.employment_filter_sql("e")
    kind_value = kind.value if kind else None
    status_value = status.value if status else None
    where, params = _filters(q, department, kind_value, status_value, due_only=True)
    chart_where, chart_params = _filters(q, department, kind_value, None, due_only=False)
    base = {"tid": str(tenant_id), "today": today, **scope_params, **params}
    summary = await _summary(
        session,
        tenant_id,
        today,
        f"AND {chart_where} {scope_sql}",
        {**scope_params, **chart_params},
    )
    cap = PAGE if format == "csv" else limit
    skip = 0 if format == "csv" else offset
    rows = (
        await session.execute(
            text(f"""
                {_SELECT}
                {_FROM}
                WHERE m.tenant_id = CAST(:tid AS uuid)
                  AND {where}
                  {scope_sql}
                ORDER BY m.due_date, e.employee_number
                LIMIT :lim OFFSET :off
            """),
            {**base, "lim": cap + (0 if format == "csv" else 0), "off": skip},
        )
    ).mappings().all()
    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        header = [
            "Employee ID", "Name", "Department", "Event", "Due Date", "Days Left", "Status",
        ]
        writer.writerow(header)
        for row in rows[:PAGE]:
            item = _item(row, today)
            writer.writerow(
                [
                    csv_cell(item["employee_number"]),
                    csv_cell(item["name"]),
                    csv_cell(item["department"]),
                    csv_cell(item["kind"]),
                    item["due_date"],
                    item["days_left"],
                    item["status"],
                ]
            )
        return Response(
            out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="lifecycle-{today:%Y%m%d}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )
    total = (
        await session.execute(
            text(f"""
                SELECT COUNT(*)
                {_FROM}
                WHERE m.tenant_id = CAST(:tid AS uuid) AND {where} {scope_sql}
            """),
            base,
        )
    ).scalar()
    return {
        "summary": summary,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_item(row, today) for row in rows],
    }


@router.post(
    "/v1/lifecycle/milestones",
    status_code=201,
    dependencies=[require_permission("people.write")],
)
async def create_lifecycle_milestone(
    body: MilestoneCreate,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    scope = scope.for_permission("people.write")
    employment_id = to_uuid(body.employment_id)
    await authorize_employment(session, tenant_id, scope, employment_id)
    emp = (
        await session.execute(
            select(Employment)
            .where(Employment.tenant_id == tenant_id)
            .where(Employment.id == employment_id)
        )
    ).scalars().first()
    if emp is None or emp.archived_at is not None:
        raise HTTPException(404, "Employee not found")
    if emp.employment_state == "SEPARATED":
        raise HTTPException(409, "This employment has ended")
    if await find_open(session, tenant_id, employment_id, body.kind.value, include_exception=False):
        raise HTTPException(409, "An open milestone of this type already exists")
    today = business_today()
    row = LifecycleMilestone(
        tenant_id=tenant_id,
        id=uuid4(),
        employment_id=employment_id,
        kind=body.kind.value,
        due_date=body.due_date,
        status=effective_status(LifecycleMilestoneStatus.UPCOMING, body.due_date, today),
        owner_user_id=await owner_user_id(
            session, tenant_id, employment_id, max(today, body.due_date)
        ),
        recorded_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    return {"id": to_typed_id("lifecycle_milestone", row.id), "status": row.status}


@router.post(
    "/v1/lifecycle/milestones/{milestone_id}/exception",
    dependencies=[require_permission("people.write")],
)
async def mark_lifecycle_exception(
    milestone_id: str,
    body: ExceptionBody,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    scope = scope.for_permission("people.write")
    row = (
        await session.execute(
            select(LifecycleMilestone)
            .where(LifecycleMilestone.tenant_id == tenant_id)
            .where(LifecycleMilestone.id == to_uuid(milestone_id))
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(404, "Milestone not found")
    await authorize_employment(session, tenant_id, scope, row.employment_id)
    if row.status == LifecycleMilestoneStatus.COMPLETED:
        raise HTTPException(409, "A completed milestone can't be marked as an exception")
    row.status = LifecycleMilestoneStatus.EXCEPTION
    row.exception_reason = body.reason.strip()
    row.version += 1
    session.add(row)
    await session.flush()
    return {
        "id": to_typed_id("lifecycle_milestone", row.id),
        "status": row.status,
        "exception_reason": row.exception_reason,
    }


@router.get("/v1/lifecycle/policy", dependencies=[require_permission("people.read")])
async def get_lifecycle_policy(
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    legal_entity_id: str | None = Query(default=None),
    employee_type: str | None = Query(default=None, max_length=50),
):
    scope = scope.for_permission("people.read")
    entity = to_uuid(legal_entity_id) if legal_entity_id else None
    if entity is not None:
        _guard_company(scope, entity)
    view = await resolve_policy(session, tenant_id, entity, (employee_type or "").strip() or None)
    return _policy_body(view)


@router.put("/v1/lifecycle/policy", dependencies=[require_permission("people.write")])
async def save_lifecycle_policy(
    body: PolicyWrite,
    principal: CurrentUser,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    scope = scope.for_permission("people.write")
    entity = to_uuid(body.legal_entity_id) if body.legal_entity_id else None
    _guard_company(scope, entity)
    rows = list(
        (
            await session.execute(
                select(LifecyclePolicy).where(LifecyclePolicy.tenant_id == tenant_id)
            )
        ).scalars()
    )
    worker = body.employee_type
    current = next(
        (
            row
            for row in rows
            if row.legal_entity_id == entity and (row.employee_type or None) == worker
        ),
        None,
    )
    now = datetime.now(UTC)
    if current is None:
        current = LifecyclePolicy(
            tenant_id=tenant_id,
            id=uuid4(),
            legal_entity_id=entity,
            employee_type=worker,
            created_by=principal.user_account_id,
            created_at=now,
        )
    elif body.version != current.version:
        raise HTTPException(409, "This policy was saved by someone else. Reload it and try again.")
    current.probation_days = body.probation_days
    current.increment_cycle_months = body.increment_cycle_months
    current.reminder_offsets = body.reminder_offsets
    current.updated_by = principal.user_account_id
    current.updated_at = now
    current.version += 1
    session.add(current)
    await session.flush()
    fresh = await resolve_policy(session, tenant_id, entity, worker)
    return _policy_body(fresh, version=current.version)
