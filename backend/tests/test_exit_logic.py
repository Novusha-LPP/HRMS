"""Pure rules for last working day, clearance status and the separation guard."""

from datetime import date

from hrms.modules.exit.letters import render_letter
from hrms.modules.exit.service import (
    derive_status,
    expected_last_day,
    merge_clearance_item,
    separation_blocked,
)


def test_letter_pdf_is_written_without_weasyprint():
    data = render_letter(
        "relieving",
        {
            "company": "Acme",
            "logo": None,
            "employee_name": "Asha Rao",
            "employee_number": "E001",
            "designation": "Analyst",
            "department": "Finance",
            "joining_date": date(2020, 1, 6),
            "last_working_day": date(2026, 3, 31),
            "signatory": "HR Head",
            "signatory_title": "Manager",
        },
    )
    assert data.startswith(b"%PDF")
    assert b"Asha Rao" in data or b"Relieving" in data


def test_expected_last_day_adds_the_notice_period():
    assert expected_last_day(date(2026, 1, 1), 30) == date(2026, 1, 31)


def test_pending_clearance_blocks_separation_until_an_exception_is_recorded():
    assert separation_blocked(2, None) is True
    assert separation_blocked(2, "   ") is True
    assert separation_blocked(2, "Laptop waived by IT head") is False
    assert separation_blocked(0, None) is False


def test_clearance_patch_changes_only_the_matching_item():
    laptop = {"id": "laptop", "item_name": "Laptop", "status": "PENDING", "remarks": None}
    keys = {"id": "keys", "item_name": "Keys", "status": "PENDING", "remarks": None}
    updated = merge_clearance_item(
        [laptop, keys], "laptop", {"status": "CLEARED", "remarks": "Returned"}
    )
    assert updated[0]["status"] == "CLEARED"
    assert updated[0]["remarks"] == "Returned"
    assert updated[1] is keys
    assert updated[1]["status"] == "PENDING"


def test_status_follows_the_checklist():
    assert derive_status("NOTICE", ["PENDING", "PENDING"], False) == "NOTICE"
    assert derive_status("NOTICE", ["CLEARED", "PENDING"], False) == "CLEARANCE"
    assert derive_status("CLEARANCE", ["CLEARED", "EXCEPTION"], False) == "FNF_PENDING"
    assert derive_status("FNF_PENDING", ["CLEARED"], True) == "COMPLETED"
    assert derive_status("SUBMITTED", ["PENDING"], False) == "SUBMITTED"
