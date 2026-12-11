"""Resignation cases, the notice hook, and the clearance guard on separation."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import col, select

from hrms.modules.exit.models import (
    ClearanceStatus,
    ExitCase,
    ExitCaseStatus,
    FnfStatus,
)
from hrms.modules.people.models import Employment, EmploymentState

CHECKLIST = (
    ("DEPARTMENT", "Work handover"),
    ("IT", "Laptop"),
    ("IT", "Email/access"),
    ("ADMIN", "ID card"),
    ("ADMIN", "Keys"),
    ("ACCOUNTS", "Advance/loan"),
    ("HR", "HR clearance"),
)

BLOCKED = (
    "Clearance is still pending. Clear every item, or record an approved exception with a reason, "
    "before completing the exit."
)


def expected_last_day(resignation_date: date, notice_period_days: int) -> date:
    return resignation_date + timedelta(days=notice_period_days)


def separation_blocked(pending: int, exception_reason: str | None) -> bool:
    return pending > 0 and not (exception_reason or "").strip()


def derive_status(current: str, item_statuses: list[str], separated: bool) -> str:
    if separated or current == ExitCaseStatus.COMPLETED:
        return ExitCaseStatus.COMPLETED
    if not item_statuses or any(s == ClearanceStatus.PENDING for s in item_statuses):
        if current == ExitCaseStatus.SUBMITTED:
            return ExitCaseStatus.SUBMITTED
        if any(s != ClearanceStatus.PENDING for s in item_statuses):
            return ExitCaseStatus.CLEARANCE
        return ExitCaseStatus.NOTICE
    return ExitCaseStatus.FNF_PENDING


def _now() -> datetime:
    return datetime.now(UTC)


async def open_case(session, tenant_id: UUID, employment_id: UUID) -> ExitCase | None:
    return (
        await session.execute(
            select(ExitCase)
            .where(ExitCase.tenant_id == tenant_id)
            .where(ExitCase.employment_id == employment_id)
            .where(col(ExitCase.status) != ExitCaseStatus.COMPLETED)
        )
    ).scalars().first()


def checklist() -> list[dict]:
    return [
        {
            "id": str(uuid4()),
            "category": category,
            "item_name": name,
            "status": ClearanceStatus.PENDING,
            "cleared_by": None,
            "cleared_at": None,
            "remarks": None,
        }
        for category, name in CHECKLIST
    ]


def merge_clearance_item(items: list[dict], item_id: str, patch: dict) -> list[dict]:
    """Copy the checklist, changing only the object whose id matches."""
    found = False
    merged: list[dict] = []
    for item in items:
        if str(item.get("id")) == item_id:
            found = True
            merged.append({**item, **patch})
        else:
            merged.append(item)
    if not found:
        raise KeyError(item_id)
    return merged


def sorted_items(items: list[dict] | None) -> list[dict]:
    return sorted(
        items or [],
        key=lambda item: (item.get("category", ""), item.get("item_name", "")),
    )


async def ensure_case_for_notice(session, tenant_id: UUID, emp: Employment, pa) -> ExitCase:
    """Called when PLACE_ON_NOTICE is applied. Creates the case if HR started from the profile."""
    case = await open_case(session, tenant_id, emp.id)
    changes = pa.changes or {}
    raw_lwd = changes.get("expected_last_working_day")
    lwd = date.fromisoformat(raw_lwd) if isinstance(raw_lwd, str) else None
    if case is None:
        start = pa.effective_date
        days = (lwd - start).days if lwd and lwd >= start else 30
        days = min(max(days, 0), 365)
        case = ExitCase(
            tenant_id=tenant_id,
            id=uuid4(),
            employment_id=emp.id,
            resignation_date=start,
            notice_period_days=days,
            expected_lwd=lwd or expected_last_day(start, days),
            reason=pa.reason_code,
            status=(
                ExitCaseStatus.NOTICE
                if emp.employment_state == EmploymentState.NOTICE
                else ExitCaseStatus.SUBMITTED
            ),
            clearance_items=checklist(),
            fnf_status=FnfStatus.PENDING,
            created_by=pa.recorded_by,
            created_at=_now(),
            updated_at=_now(),
        )
        session.add(case)
        await session.flush()
        return case
    if case.status == ExitCaseStatus.SUBMITTED:
        case.status = ExitCaseStatus.NOTICE
        case.updated_at = _now()
        session.add(case)
    return case


async def assert_can_separate(session, tenant_id: UUID, employment_id: UUID) -> None:
    case = await open_case(session, tenant_id, employment_id)
    if case is None:
        return
    pending = sum(
        1 for item in (case.clearance_items or []) if item.get("status") == ClearanceStatus.PENDING
    )
    if separation_blocked(pending, case.exception_reason):
        raise HTTPException(status_code=409, detail=BLOCKED)


async def complete_case_for_separation(session, tenant_id: UUID, emp: Employment, pa) -> None:
    case = await open_case(session, tenant_id, emp.id)
    if case is None:
        return
    case.status = ExitCaseStatus.COMPLETED
    case.approved_lwd = case.approved_lwd or pa.effective_date
    case.updated_at = _now()
    session.add(case)


async def update_clearance_item(
    session, tenant_id: UUID, case_id: UUID, item_id: UUID, patch: dict
) -> bool:
    """Lock the case and jsonb_set the one checklist object with this id."""
    result = await session.execute(
        text(
            """
            WITH locked AS (
                SELECT id
                FROM exit_cases
                WHERE tenant_id = :tid AND id = :cid
                FOR UPDATE
            ),
            pos AS (
                SELECT (t.ordinality - 1)::int AS idx
                FROM exit_cases c
                JOIN locked ON locked.id = c.id
                CROSS JOIN LATERAL jsonb_array_elements(c.clearance_items)
                    WITH ORDINALITY AS t(elem, ordinality)
                WHERE c.tenant_id = :tid AND c.id = :cid
                  AND t.elem->>'id' = :item_id
            )
            UPDATE exit_cases AS c
            SET clearance_items = jsonb_set(
                    c.clearance_items,
                    ARRAY[pos.idx::text],
                    (c.clearance_items -> pos.idx) || CAST(:patch AS jsonb),
                    false
                ),
                updated_at = :now
            FROM pos
            WHERE c.tenant_id = :tid AND c.id = :cid
            RETURNING c.id
            """
        ),
        {
            "tid": tenant_id,
            "cid": case_id,
            "item_id": str(item_id),
            "patch": json.dumps(patch),
            "now": _now(),
        },
    )
    return result.first() is not None


async def refresh_status(session, tenant_id: UUID, case: ExitCase, emp: Employment) -> None:
    del tenant_id
    case.status = derive_status(
        case.status,
        [item.get("status", "") for item in (case.clearance_items or [])],
        emp.employment_state == EmploymentState.SEPARATED,
    )
    case.updated_at = _now()
    session.add(case)


async def place_on_notice(session, tenant_id: UUID, emp: Employment, when: date, lwd: date, actor):
    """Reuse the personnel-action path. The apply hook creates or finds the exit case."""
    from hrms.core.datetime_utils import business_today
    from hrms.modules.people.lifecycle import on_scheduled
    from hrms.modules.people.models import (
        PersonnelAction,
        PersonnelActionStatus,
        PersonnelActionType,
    )
    from hrms.modules.people.router import _apply_personnel_action, _reject_conflicting_schedule

    if emp.employment_state == EmploymentState.SEPARATED:
        raise HTTPException(status_code=409, detail="This employee has already left.")
    if emp.employment_state == EmploymentState.NOTICE:
        return None
    await _reject_conflicting_schedule(
        session, tenant_id, emp.id, PersonnelActionType.PLACE_ON_NOTICE, when
    )
    now = _now()
    pa = PersonnelAction(
        tenant_id=tenant_id,
        id=uuid4(),
        employment_id=emp.id,
        type=PersonnelActionType.PLACE_ON_NOTICE,
        reason_code="RESIGNATION",
        effective_date=when,
        changes={"expected_last_working_day": lwd.isoformat()},
        status=PersonnelActionStatus.PENDING_APPROVAL,
        submitted_at=now,
        recorded_by=actor,
    )
    session.add(pa)
    await session.flush()
    if when > business_today():
        pa.status = PersonnelActionStatus.SCHEDULED
        session.add(pa)
        await on_scheduled(session, tenant_id, emp, pa)
        return pa
    await _apply_personnel_action(session, tenant_id, pa, emp)
    pa.status = PersonnelActionStatus.APPLIED
    pa.applied_at = now
    session.add(pa)
    return pa


async def separate(session, tenant_id: UUID, emp: Employment, when: date, actor) -> None:
    from hrms.modules.people.models import (
        PersonnelAction,
        PersonnelActionStatus,
        PersonnelActionType,
    )
    from hrms.modules.people.router import _apply_personnel_action

    if emp.employment_state == EmploymentState.SEPARATED:
        await complete_case_for_separation(
            session, tenant_id, emp, SimpleNamespace(effective_date=when)
        )
        return
    now = _now()
    pa = PersonnelAction(
        tenant_id=tenant_id,
        id=uuid4(),
        employment_id=emp.id,
        type=PersonnelActionType.SEPARATION,
        reason_code="RESIGNATION",
        effective_date=when,
        changes={"last_working_day": when.isoformat()},
        status=PersonnelActionStatus.PENDING_APPROVAL,
        submitted_at=now,
        recorded_by=actor,
    )
    session.add(pa)
    await session.flush()
    await _apply_personnel_action(session, tenant_id, pa, emp)
    pa.status = PersonnelActionStatus.APPLIED
    pa.applied_at = now
    session.add(pa)
