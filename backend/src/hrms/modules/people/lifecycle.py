"""
Keep lifecycle dates and milestones in step with personnel actions.

A hire on probation opens only the probation milestone. Confirmation then opens the first
increment. Someone hired already active gets only an increment, or only a contract renewal.
Extending probation moves that same row. Notice and separation pause or
cancel what is still open, and an overdue row stays on the board until it is completed or
marked as an exception. The owner is the line manager, then the department head, then an
HR account — whoever can actually act.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, text
from sqlmodel import col, select

from hrms.core.datetime_utils import business_today
from hrms.modules.people.models import (
    Employment,
    EmploymentState,
    LifecycleMilestone,
    LifecycleMilestoneKind,
    LifecycleMilestoneStatus,
    LifecyclePolicy,
    PersonnelAction,
    PersonnelActionType,
)

DUE_SOON_DAYS = 30
OPEN = (
    LifecycleMilestoneStatus.UPCOMING,
    LifecycleMilestoneStatus.DUE_SOON,
    LifecycleMilestoneStatus.OVERDUE,
)
PAUSED = "Paused while the employee is on notice or leaving"
REPLACED = "Replaced when the employee rejoined"
ENDED = "Cancelled: employment ended"

_START = {PersonnelActionType.HIRE, PersonnelActionType.REHIRE}
_HANDLED = _START | {
    PersonnelActionType.EXTEND_PROBATION,
    PersonnelActionType.CONFIRM,
    PersonnelActionType.PROMOTION,
    PersonnelActionType.PLACE_ON_NOTICE,
    PersonnelActionType.SEPARATION,
    PersonnelActionType.INCREMENT,
    PersonnelActionType.CONTRACT_RENEWAL,
}


@dataclass(frozen=True)
class PolicyView:
    probation_days: int = 180
    increment_cycle_months: int = 12
    reminder_offsets: tuple[int, ...] = (30, 15, 7)
    id: UUID | None = None
    legal_entity_id: UUID | None = None
    employee_type: str | None = None
    version: int = 0
    is_default: bool = True


def add_months(day: date, months: int) -> date:
    """The same day `months` later, clamped to the last day of a shorter month."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def as_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def effective_status(stored: str, due: date, today: date | None = None) -> str:
    """COMPLETED and EXCEPTION are sticky. Everything else follows the due date."""
    if stored in (LifecycleMilestoneStatus.COMPLETED, LifecycleMilestoneStatus.EXCEPTION):
        return stored
    today = today or business_today()
    left = (due - today).days
    if left < 0:
        return LifecycleMilestoneStatus.OVERDUE
    if left <= DUE_SOON_DAYS:
        return LifecycleMilestoneStatus.DUE_SOON
    return LifecycleMilestoneStatus.UPCOMING


def effective_status_sql(alias: str = "m") -> str:
    return f"""CASE
        WHEN {alias}.status IN ('COMPLETED', 'EXCEPTION') THEN {alias}.status
        WHEN {alias}.due_date < CAST(:today AS date) THEN 'OVERDUE'
        WHEN {alias}.due_date <= CAST(:today AS date) + {DUE_SOON_DAYS} THEN 'DUE_SOON'
        ELSE 'UPCOMING'
    END"""


def default_board_sql(alias: str = "m") -> str:
    """The default board: due within 30 days, or already overdue. Far-future rows stay off it."""
    return f"({effective_status_sql(alias)}) IN ('DUE_SOON', 'OVERDUE')"


def _best_policy(
    rows: list[LifecyclePolicy], legal_entity_id: UUID | None, employee_type: str | None
) -> PolicyView:
    ranked: list[tuple[int, LifecyclePolicy]] = []
    for row in rows:
        if row.legal_entity_id not in (None, legal_entity_id):
            continue
        if row.employee_type not in (None, employee_type):
            continue
        ranked.append(((row.legal_entity_id is not None) + (row.employee_type is not None), row))
    if not ranked:
        return PolicyView()
    _, row = max(ranked, key=lambda item: item[0])
    offsets = tuple(int(n) for n in (row.reminder_offsets or [30, 15, 7]))
    return PolicyView(
        probation_days=row.probation_days,
        increment_cycle_months=row.increment_cycle_months,
        reminder_offsets=offsets or (30, 15, 7),
        id=row.id,
        legal_entity_id=row.legal_entity_id,
        employee_type=row.employee_type,
        version=row.version,
        is_default=False,
    )


async def resolve_policy(
    session, tenant_id: UUID, legal_entity_id: UUID | None, employee_type: str | None
) -> PolicyView:
    rows = list(
        (
            await session.execute(
                select(LifecyclePolicy).where(LifecyclePolicy.tenant_id == tenant_id)
            )
        ).scalars()
    )
    return _best_policy(rows, legal_entity_id, employee_type)


async def _worker_type(session, tenant_id, employment_id, changes: dict, asof: date) -> str:
    raw = (changes or {}).get("worker_type")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().upper()
    found = (
        await session.execute(
            text("""
                SELECT worker_type FROM assignments
                WHERE tenant_id = :tid AND employment_id = :eid
                  AND effective_from <= :asof
                  AND (effective_to IS NULL OR effective_to > :asof)
                ORDER BY effective_from DESC
                LIMIT 1
            """),
            {"tid": tenant_id, "eid": employment_id, "asof": asof},
        )
    ).scalar()
    return str(found or "PERMANENT").upper()


async def owner_user_id(session, tenant_id: UUID, employment_id: UUID, asof: date) -> UUID | None:
    """Line manager, otherwise the department head, otherwise any HR account in the tenant."""
    params = {"tid": tenant_id, "eid": employment_id, "asof": asof}
    manager = (
        await session.execute(
            text("""
                SELECT mua.id
                FROM assignments a
                JOIN assignment_managers am
                  ON am.tenant_id = a.tenant_id AND am.assignment_id = a.id
                 AND am.manager_type = 'LINE'
                 AND am.effective_from <= :asof
                 AND (am.effective_to IS NULL OR am.effective_to > :asof)
                JOIN user_accounts mua
                  ON mua.tenant_id = am.tenant_id
                 AND mua.employment_id = am.manager_employment_id
                 AND mua.status = 'ACTIVE'
                WHERE a.tenant_id = :tid AND a.employment_id = :eid
                  AND a.effective_from <= :asof
                  AND (a.effective_to IS NULL OR a.effective_to > :asof)
                LIMIT 1
            """),
            params,
        )
    ).scalar()
    if manager:
        return manager
    head = (
        await session.execute(
            text("""
                SELECT hua.id
                FROM assignments a
                JOIN org_units ou ON ou.tenant_id = a.tenant_id AND ou.id = a.org_unit_id
                LEFT JOIN org_units parent
                  ON parent.tenant_id = ou.tenant_id AND parent.id = ou.parent_id
                JOIN employments he ON he.tenant_id = a.tenant_id AND he.id = COALESCE(
                    CASE WHEN ou.type = 'DEPARTMENT' THEN ou.head_employment_id END,
                    parent.head_employment_id, ou.head_employment_id)
                JOIN user_accounts hua
                  ON hua.tenant_id = he.tenant_id AND hua.employment_id = he.id
                 AND hua.status = 'ACTIVE'
                WHERE a.tenant_id = :tid AND a.employment_id = :eid
                  AND a.effective_from <= :asof
                  AND (a.effective_to IS NULL OR a.effective_to > :asof)
                LIMIT 1
            """),
            params,
        )
    ).scalar()
    if head:
        return head
    return (
        await session.execute(
            text("""
                SELECT ua.id
                FROM user_accounts ua
                JOIN role_assignments ra
                  ON ra.tenant_id = ua.tenant_id AND ra.user_account_id = ua.id
                JOIN roles r ON r.tenant_id = ra.tenant_id AND r.id = ra.role_id
                WHERE ua.tenant_id = :tid AND ua.status = 'ACTIVE'
                  AND r.name IN ('HR_MANAGER', 'SUPER_ADMIN')
                ORDER BY CASE r.name WHEN 'HR_MANAGER' THEN 0 ELSE 1 END
                LIMIT 1
            """),
            {"tid": tenant_id},
        )
    ).scalar()


def _asof(pa: PersonnelAction) -> date:
    return max(business_today(), pa.effective_date)


async def _rows(session, tenant_id, employment_id, *, kind: str | None = None, statuses=None):
    stmt = (
        select(LifecycleMilestone)
        .where(LifecycleMilestone.tenant_id == tenant_id)
        .where(LifecycleMilestone.employment_id == employment_id)
    )
    if kind is not None:
        stmt = stmt.where(LifecycleMilestone.kind == kind)
    if statuses is not None:
        stmt = stmt.where(col(LifecycleMilestone.status).in_(tuple(statuses)))
    return list((await session.execute(stmt)).scalars())


async def _open(session, tenant_id, employment_id, kind: str, *, include_exception: bool):
    statuses = (*OPEN, LifecycleMilestoneStatus.EXCEPTION) if include_exception else OPEN
    rows = await _rows(session, tenant_id, employment_id, kind=kind, statuses=statuses)
    return rows[0] if rows else None


async def _save(
    session,
    tenant_id,
    emp: Employment,
    pa: PersonnelAction,
    kind: str,
    due: date,
    *,
    reopen: bool = False,
) -> None:
    today = business_today()
    row = await _open(session, tenant_id, emp.id, kind, include_exception=reopen)
    status = effective_status(
        LifecycleMilestoneStatus.UPCOMING, due, today
    )
    owner = await owner_user_id(session, tenant_id, emp.id, _asof(pa))
    if row is None:
        session.add(
            LifecycleMilestone(
                tenant_id=tenant_id,
                id=uuid4(),
                employment_id=emp.id,
                kind=kind,
                due_date=due,
                status=status,
                owner_user_id=owner,
                personnel_action_id=pa.id,
            )
        )
        return
    row.due_date = due
    row.status = status
    row.exception_reason = None
    row.completed_at = None
    row.owner_user_id = owner or row.owner_user_id
    row.personnel_action_id = pa.id
    row.version += 1
    session.add(row)


async def _complete(session, tenant_id, employment_id, kind: str, pa: PersonnelAction) -> None:
    for row in await _rows(session, tenant_id, employment_id, kind=kind, statuses=OPEN):
        row.status = LifecycleMilestoneStatus.COMPLETED
        row.completed_at = datetime.now(UTC)
        row.personnel_action_id = pa.id
        row.version += 1
        session.add(row)
    await session.flush()


async def _park(session, tenant_id, employment_id, pa: PersonnelAction, reason: str, *, kind=None):
    rows = await _rows(session, tenant_id, employment_id, kind=kind, statuses=OPEN)
    for row in rows:
        row.status = LifecycleMilestoneStatus.EXCEPTION
        row.exception_reason = reason
        row.personnel_action_id = pa.id
        row.version += 1
        session.add(row)
    await session.flush()


async def _start(session, tenant_id, emp: Employment, pa: PersonnelAction) -> None:
    """One open milestone. Probation first, or an increment / contract when already active."""
    if pa.type == PersonnelActionType.REHIRE:
        await _park(session, tenant_id, emp.id, pa, REPLACED)
    changes = pa.changes or {}
    asof = _asof(pa)
    worker = await _worker_type(session, tenant_id, emp.id, changes, asof)
    policy = await resolve_policy(session, tenant_id, emp.legal_entity_id, worker)
    contract = as_date(changes.get("contract_end_date"))
    is_contract = worker == "CONTRACT" or contract is not None
    emp.confirmation_date = None
    if emp.employment_state == EmploymentState.PROBATION:
        end = pa.effective_date + timedelta(days=policy.probation_days)
        emp.probation_end_date = end
        emp.contract_end_date = contract
        emp.next_increment_date = None
        session.add(emp)
        await _save(session, tenant_id, emp, pa, LifecycleMilestoneKind.PROBATION, end)
        return
    emp.probation_end_date = None
    if is_contract:
        emp.contract_end_date = contract
        emp.next_increment_date = None
        session.add(emp)
        if contract is not None:
            await _save(
                session, tenant_id, emp, pa, LifecycleMilestoneKind.CONTRACT_RENEWAL, contract
            )
        return
    emp.contract_end_date = None
    emp.next_increment_date = add_months(pa.effective_date, policy.increment_cycle_months)
    session.add(emp)
    await _save(
        session, tenant_id, emp, pa, LifecycleMilestoneKind.INCREMENT, emp.next_increment_date
    )


async def _extend(session, tenant_id, emp: Employment, pa: PersonnelAction) -> None:
    """Another extension moves the same probation date; it does not add a row."""
    changes = pa.changes or {}
    until = as_date(changes.get("probation_extended_until"))
    if until is None:
        policy = await resolve_policy(session, tenant_id, emp.legal_entity_id, None)
        base = emp.probation_end_date or pa.effective_date
        until = base + timedelta(days=policy.probation_days)
    emp.probation_end_date = until
    session.add(emp)
    await _save(
        session, tenant_id, emp, pa, LifecycleMilestoneKind.PROBATION, until, reopen=True
    )


async def _confirm(session, tenant_id, emp: Employment, pa: PersonnelAction) -> None:
    emp.confirmation_date = pa.effective_date
    await _complete(session, tenant_id, emp.id, LifecycleMilestoneKind.PROBATION, pa)
    await _complete(session, tenant_id, emp.id, LifecycleMilestoneKind.CONFIRMATION, pa)
    worker = await _worker_type(session, tenant_id, emp.id, pa.changes or {}, _asof(pa))
    if worker != "CONTRACT":
        policy = await resolve_policy(session, tenant_id, emp.legal_entity_id, worker)
        emp.next_increment_date = add_months(pa.effective_date, policy.increment_cycle_months)
        await _save(
            session,
            tenant_id,
            emp,
            pa,
            LifecycleMilestoneKind.INCREMENT,
            emp.next_increment_date,
        )
    session.add(emp)


async def _roll_increment(session, tenant_id, emp: Employment, pa: PersonnelAction) -> None:
    await _complete(session, tenant_id, emp.id, LifecycleMilestoneKind.INCREMENT, pa)
    worker = await _worker_type(session, tenant_id, emp.id, pa.changes or {}, _asof(pa))
    policy = await resolve_policy(session, tenant_id, emp.legal_entity_id, worker)
    nxt = add_months(pa.effective_date, policy.increment_cycle_months)
    emp.next_increment_date = nxt
    session.add(emp)
    await _save(session, tenant_id, emp, pa, LifecycleMilestoneKind.INCREMENT, nxt)


async def _renew(session, tenant_id, emp: Employment, pa: PersonnelAction) -> None:
    new_end = as_date((pa.changes or {}).get("contract_end_date"))
    if new_end is None or new_end <= pa.effective_date:
        raise HTTPException(400, "Choose the date the renewed contract ends")
    await _complete(session, tenant_id, emp.id, LifecycleMilestoneKind.CONTRACT_RENEWAL, pa)
    emp.contract_end_date = new_end
    session.add(emp)
    await _save(session, tenant_id, emp, pa, LifecycleMilestoneKind.CONTRACT_RENEWAL, new_end)


async def on_applied(session, tenant_id: UUID, emp: Employment, pa: PersonnelAction) -> None:
    action = PersonnelActionType(pa.type)
    if action not in _HANDLED:
        return
    if action in _START:
        await _start(session, tenant_id, emp, pa)
    elif action == PersonnelActionType.EXTEND_PROBATION:
        await _extend(session, tenant_id, emp, pa)
    elif action == PersonnelActionType.CONFIRM:
        await _confirm(session, tenant_id, emp, pa)
    elif action == PersonnelActionType.PROMOTION:
        pending = await _rows(
            session, tenant_id, emp.id, kind=LifecycleMilestoneKind.PROMOTION, statuses=OPEN
        )
        if pending:
            await _complete(session, tenant_id, emp.id, LifecycleMilestoneKind.PROMOTION, pa)
        else:
            # Nothing was waiting: the promotion already happened, so it is history, not "due".
            session.add(
                LifecycleMilestone(
                    tenant_id=tenant_id,
                    id=uuid4(),
                    employment_id=emp.id,
                    kind=LifecycleMilestoneKind.PROMOTION,
                    due_date=pa.effective_date,
                    status=LifecycleMilestoneStatus.COMPLETED,
                    completed_at=datetime.now(UTC),
                    personnel_action_id=pa.id,
                    owner_user_id=await owner_user_id(session, tenant_id, emp.id, _asof(pa)),
                )
            )
    elif action == PersonnelActionType.PLACE_ON_NOTICE:
        await _park(
            session, tenant_id, emp.id, pa, PAUSED, kind=LifecycleMilestoneKind.INCREMENT
        )
    elif action == PersonnelActionType.SEPARATION:
        await _park(session, tenant_id, emp.id, pa, ENDED)
        paused = await _rows(
            session,
            tenant_id,
            emp.id,
            statuses=(LifecycleMilestoneStatus.EXCEPTION,),
        )
        for row in paused:
            if row.exception_reason == PAUSED:
                row.exception_reason = ENDED
                row.personnel_action_id = pa.id
                session.add(row)
    elif action == PersonnelActionType.INCREMENT:
        await _roll_increment(session, tenant_id, emp, pa)
    elif action == PersonnelActionType.CONTRACT_RENEWAL:
        await _renew(session, tenant_id, emp, pa)
    await session.flush()


async def on_scheduled(session, tenant_id: UUID, emp: Employment, pa: PersonnelAction) -> None:
    """A future hire or promotion shows on the board now. A resignation pauses the next increment.

    Extensions and contract renewals wait until they are applied, so cancelling them cannot
    wipe the milestone that was already there.
    """
    action = PersonnelActionType(pa.type)
    if action == PersonnelActionType.HIRE:
        await _start(session, tenant_id, emp, pa)
    elif action == PersonnelActionType.PROMOTION:
        await _save(
            session, tenant_id, emp, pa, LifecycleMilestoneKind.PROMOTION, pa.effective_date
        )
    elif action in (PersonnelActionType.PLACE_ON_NOTICE, PersonnelActionType.SEPARATION):
        await _park(
            session, tenant_id, emp.id, pa, PAUSED, kind=LifecycleMilestoneKind.INCREMENT
        )
    await session.flush()


async def on_cancelled(session, tenant_id: UUID, pa: PersonnelAction) -> None:
    action = PersonnelActionType(pa.type)
    if action in (PersonnelActionType.PLACE_ON_NOTICE, PersonnelActionType.SEPARATION):
        rows = await _rows(session, tenant_id, pa.employment_id)
        for row in rows:
            if row.personnel_action_id == pa.id and row.exception_reason == PAUSED:
                row.status = effective_status(LifecycleMilestoneStatus.UPCOMING, row.due_date)
                row.exception_reason = None
                row.version += 1
                session.add(row)
        await session.flush()
        return
    if action == PersonnelActionType.HIRE:
        emp = (
            await session.execute(
                select(Employment)
                .where(Employment.tenant_id == tenant_id)
                .where(Employment.id == pa.employment_id)
            )
        ).scalars().one()
        emp.probation_end_date = None
        emp.confirmation_date = None
        emp.contract_end_date = None
        emp.next_increment_date = None
        session.add(emp)
    if action in (PersonnelActionType.HIRE, PersonnelActionType.PROMOTION):
        await session.execute(
            delete(LifecycleMilestone)
            .where(col(LifecycleMilestone.tenant_id) == tenant_id)
            .where(col(LifecycleMilestone.personnel_action_id) == pa.id)
            .where(col(LifecycleMilestone.status) != LifecycleMilestoneStatus.COMPLETED)
        )
        await session.flush()
