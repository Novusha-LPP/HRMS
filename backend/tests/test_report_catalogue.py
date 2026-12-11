"""Catalogue reports compile to scoped SQL without touching the database."""

from datetime import date
from uuid import uuid4

import pytest
from fastapi import HTTPException

from hrms.core.authz import Scope
from hrms.core.ids import to_typed_id
from hrms.modules.reports.catalogue import (
    SPEC_BY_KEY,
    CatalogueQuery,
    _spec,
    compile_catalogue,
    list_catalogue,
)

PERMS = frozenset({"reports.read", "payroll.read", "kyc.read", "recruitment.read"})
ALL = Scope(True, frozenset(), None, PERMS, None, frozenset())

EXPECTED = {
    "Employee Directory",
    "New Joiners",
    "Active/Exited Employees",
    "Headcount by Department/Designation/Location",
    "Birthday & Anniversary Report",
    "Daily Attendance",
    "Monthly Register",
    "Late Coming",
    "Early Leaving",
    "Absenteeism",
    "Overtime",
    "Missing Punch",
    "Regularization",
    "Leave Summary",
    "Employee-wise Leave",
    "Leave Balance",
    "Leave Applications",
    "Approval/Rejection",
    "Leave Encashment",
    "Holiday Calendar",
    "Monthly Payroll Register",
    "Employee Salary/CTC",
    "Department-wise Salary",
    "PF & ESIC Report",
    "TDS & Professional Tax",
    "Resignation",
    "Notice Period",
    "Clearance",
    "F&F Settlement",
    "Probation Due",
    "Confirmation Due",
    "Increment/Promotion Due",
    "Open Vacancies",
    "Candidate Pipeline",
    "Interview Schedule/Feedback",
    "Offer Report",
    "Employee Document/KYC Status",
}


def test_catalogue_lists_the_preset_reports():
    items = list_catalogue()
    assert {item.name for item in items} == EXPECTED
    assert len({item.key for item in items}) == len(items)


def test_every_report_compiles_inside_tenant_scope():
    for item in list_catalogue():
        sql, params = compile_catalogue(SPEC_BY_KEY[item.key], CatalogueQuery(), ALL)
        assert "CAST(:tid AS uuid)" in sql
        assert "LIMIT :limit" in sql
        assert params["limit"] == 501
        searched, search_params = compile_catalogue(
            SPEC_BY_KEY[item.key], CatalogueQuery(search="ann"), ALL
        )
        assert "ILIKE :search" in searched
        assert search_params["search"] == "%ann%"


def test_reversed_dates_and_unknown_status_are_rejected():
    spec = SPEC_BY_KEY["daily_attendance"]
    with pytest.raises(HTTPException) as reversed_dates:
        compile_catalogue(
            spec, CatalogueQuery(date_from=date(2026, 2, 1), date_to=date(2026, 1, 1)), ALL
        )
    assert reversed_dates.value.status_code == 422
    with pytest.raises(HTTPException) as unknown:
        compile_catalogue(spec, CatalogueQuery(status="NOPE"), ALL)
    assert unknown.value.status_code == 422


def test_directory_filters_are_bound_and_scope_is_enforced():
    emp = uuid4()
    scope = Scope(
        False, frozenset(), frozenset({emp}), frozenset({"reports.read"}), None, frozenset()
    )
    sql, params = compile_catalogue(
        SPEC_BY_KEY["employee_directory"],
        CatalogueQuery(
            department="Engineering",
            employment_id=to_typed_id("employment", emp),
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 31),
        ),
        scope,
    )
    assert "ou.name = :department" in sql
    assert params["department"] == "Engineering"
    assert params["employment_id"] == str(emp)
    assert ":rep_scope_employment_ids" in sql
    assert params["rep_scope_employment_ids"] == [str(emp)]
    empty = Scope(False, frozenset(), frozenset(), frozenset({"reports.read"}), None, frozenset())
    denied, _ = compile_catalogue(SPEC_BY_KEY["employee_directory"], CatalogueQuery(), empty)
    assert "FALSE" in denied


def test_salary_sql_does_not_read_the_sealed_amount():
    sql, _ = compile_catalogue(SPEC_BY_KEY["employee_salary"], CatalogueQuery(), ALL)
    assert "employee_compensations" in sql
    assert "annual_ctc" not in sql
    with pytest.raises(HTTPException) as denied:
        compile_catalogue(
            SPEC_BY_KEY["employee_salary"],
            CatalogueQuery(),
            Scope(True, frozenset(), None, frozenset({"reports.read"}), None, frozenset()),
        )
    assert denied.value.status_code == 403


def test_sensitive_identifiers_stay_out_of_sql():
    for key in ("pf_esic", "kyc_status", "employee_directory"):
        sql, _ = compile_catalogue(SPEC_BY_KEY[key], CatalogueQuery(), ALL)
        assert "pan_number" not in sql
        assert "aadhaar_number" not in sql
        assert "account_number" not in sql


def test_defaults_and_search_escaping():
    daily, _ = compile_catalogue(SPEC_BY_KEY["daily_attendance"], CatalogueQuery(), ALL)
    assert "ad.work_date = CURRENT_DATE" in daily
    ranged, _ = compile_catalogue(
        SPEC_BY_KEY["daily_attendance"],
        CatalogueQuery(date_from=date(2026, 1, 1), date_to=date(2026, 1, 2)),
        ALL,
    )
    assert "ad.work_date = CURRENT_DATE" not in ranged
    openings, _ = compile_catalogue(SPEC_BY_KEY["open_vacancies"], CatalogueQuery(), ALL)
    assert "ON_HOLD" in openings
    filled, params = compile_catalogue(
        SPEC_BY_KEY["open_vacancies"], CatalogueQuery(status="FILLED"), ALL
    )
    assert params["status"] == "FILLED"
    assert "ON_HOLD" not in filled
    _sql, params = compile_catalogue(
        SPEC_BY_KEY["employee_directory"], CatalogueQuery(search="100%_a"), ALL
    )
    assert params["search"] == "%100\\%\\_a%"
    with pytest.raises(HTTPException):
        compile_catalogue(
            SPEC_BY_KEY["employee_directory"], CatalogueQuery(employment_id="not-an-employee"), ALL
        )
    with pytest.raises(HTTPException) as missing:
        _spec("not-a-report")
    assert missing.value.status_code == 404
