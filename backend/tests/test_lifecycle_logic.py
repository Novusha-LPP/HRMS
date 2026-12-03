"""Lifecycle dates and policy choice: pure functions, no database."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from hrms.modules.people.lifecycle import (
    _best_policy,
    add_months,
    default_board_sql,
    effective_status,
)
from hrms.modules.people.models import LifecyclePolicy
from hrms.modules.reminders.models import ReminderTrigger
from hrms.modules.reminders.service import _lifecycle_skipped, due_on


def test_default_board_is_due_within_30_days_and_overdue():
    sql = default_board_sql("m")
    assert sql.endswith("IN ('DUE_SOON', 'OVERDUE')")


def test_add_months_clamps_the_day_in_a_shorter_month():
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2026, 11, 15), 3) == date(2027, 2, 15)


def test_effective_status_follows_the_due_date_unless_it_is_finished():
    today = date(2026, 6, 1)
    assert effective_status("UPCOMING", date(2026, 8, 1), today) == "UPCOMING"
    assert effective_status("UPCOMING", date(2026, 6, 15), today) == "DUE_SOON"
    assert effective_status("DUE_SOON", date(2026, 6, 1), today) == "DUE_SOON"
    assert effective_status("UPCOMING", date(2026, 5, 1), today) == "OVERDUE"
    assert effective_status("COMPLETED", date(2026, 5, 1), today) == "COMPLETED"
    assert effective_status("EXCEPTION", date(2026, 5, 1), today) == "EXCEPTION"


def _policy(**kwargs) -> LifecyclePolicy:
    return LifecyclePolicy(
        tenant_id=uuid4(),
        id=uuid4(),
        reminder_offsets=[30, 15, 7],
        **kwargs,
    )


def test_the_more_specific_lifecycle_policy_wins():
    company = uuid4()
    blank = _policy(probation_days=180)
    typed = _policy(employee_type="CONTRACT", probation_days=90)
    for_company = _policy(legal_entity_id=company, probation_days=60)
    both = _policy(legal_entity_id=company, employee_type="CONTRACT", probation_days=45)
    chosen = _best_policy([blank, typed, for_company, both], company, "CONTRACT")
    assert chosen.probation_days == 45
    assert chosen.is_default is False
    assert _best_policy([blank], company, "PERMANENT").probation_days == 180
    assert _best_policy([], None, None).is_default is True


def test_lifecycle_reminders_skip_the_wrong_state_and_an_exception():
    day = date(2026, 6, 1)
    rule = SimpleNamespace(
        trigger=ReminderTrigger.INCREMENT_DUE,
        frequency="SAME_DAY",
        days_before=0,
        custom_offsets=[],
    )
    row = {
        "employment_id": uuid4(),
        "preferred_name": None,
        "legal_first_name": "Asha",
        "legal_last_name": "Rao",
        "department": "Finance",
        "designation": "Analyst",
        "manager_first": None,
        "manager_last": None,
        "email": "asha@example.com",
        "manager_email": None,
        "employment_state": "NOTICE",
        "next_increment_date": day,
        "increment_milestone_status": "OPEN",
    }
    assert due_on([row], rule, day) == []
    row["employment_state"] = "ACTIVE"
    row["increment_milestone_status"] = "EXCEPTION"
    assert due_on([row], rule, day) == []
    row["increment_milestone_status"] = "OPEN"
    found = due_on([row], rule, day)
    assert len(found) == 1
    assert found[0]["due_date"] == "2026-06-01"
    assert _lifecycle_skipped(
        {"employment_state": "ACTIVE", "probation_milestone_status": "EXCEPTION"},
        ReminderTrigger.PROBATION_DUE,
    )
    assert not _lifecycle_skipped(
        {"employment_state": "PROBATION", "probation_milestone_status": "OPEN"},
        ReminderTrigger.PROBATION_DUE,
    )
