"""Preset report catalogue.

Each report reads tables that already exist (people, attendance, leave, payroll,
exit, recruitment, KYC). Rows stay inside the caller's tenant and the intersection
of `reports.read` and any stricter module permission. Salary amounts are opened
with the payroll cipher; KYC number columns are not selected for any other report.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col, select

from hrms.core.authz import Scope
from hrms.core.field_crypto import FieldCryptoError, open_amount
from hrms.core.ids import to_typed_id, to_uuid
from hrms.modules.kyc.models import EmployeeKycRecord

_NAME = "p.legal_first_name || ' ' || p.legal_last_name"
_EMP_WHERE = "e.tenant_id = CAST(:tid AS uuid) AND e.archived_at IS NULL"
_LATEST = """
LEFT JOIN LATERAL (
    SELECT assignment.org_unit_id, assignment.job_id, assignment.location_id
    FROM assignments assignment
    WHERE assignment.tenant_id = e.tenant_id
      AND assignment.employment_id = e.id
    ORDER BY assignment.effective_from DESC, assignment.recorded_at DESC, assignment.id
    LIMIT 1
) a ON TRUE
LEFT JOIN org_units ou ON ou.tenant_id = e.tenant_id AND ou.id = a.org_unit_id
LEFT JOIN jobs j ON j.tenant_id = e.tenant_id AND j.id = a.job_id
LEFT JOIN locations l ON l.tenant_id = e.tenant_id AND l.id = a.location_id
""".strip()
_PEOPLE = f"""
FROM employments e
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
{_LATEST}
""".strip()
_ASOF = """
LEFT JOIN LATERAL (
    SELECT assignment.org_unit_id, assignment.job_id, assignment.location_id
    FROM assignments assignment
    WHERE assignment.tenant_id = e.tenant_id
      AND assignment.employment_id = e.id
      AND assignment.effective_from <= ad.work_date
      AND (
          assignment.effective_to IS NULL
          OR assignment.effective_to > ad.work_date
      )
    ORDER BY assignment.effective_from DESC, assignment.recorded_at DESC, assignment.id
    LIMIT 1
) a ON TRUE
LEFT JOIN org_units ou ON ou.tenant_id = e.tenant_id AND ou.id = a.org_unit_id
LEFT JOIN jobs j ON j.tenant_id = e.tenant_id AND j.id = a.job_id
LEFT JOIN locations l ON l.tenant_id = e.tenant_id AND l.id = a.location_id
""".strip()
_ATT = f"""
FROM attendance_days ad
JOIN employments e ON e.tenant_id = ad.tenant_id AND e.id = ad.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
{_ASOF}
""".strip()
_ATT_WHERE = "ad.tenant_id = CAST(:tid AS uuid)"
_LEAVE = f"""
FROM leave_applications la
JOIN employments e ON e.tenant_id = la.tenant_id AND e.id = la.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
JOIN leave_types lt ON lt.tenant_id = la.tenant_id AND lt.id = la.leave_type_id
{_LATEST}
""".strip()
_LEAVE_WHERE = (
    "la.tenant_id = CAST(:tid AS uuid) AND la.archived_at IS NULL AND e.archived_at IS NULL"
)
_PAY_JOIN = """
JOIN LATERAL (
    SELECT ec.id, ec.structure_id, ec.effective_from, ec.currency
    FROM employee_compensations ec
    WHERE ec.tenant_id = e.tenant_id
      AND ec.employment_id = e.id
      AND ec.effective_from <= CURRENT_DATE
      AND (ec.effective_to IS NULL OR ec.effective_to > CURRENT_DATE)
    ORDER BY ec.effective_from DESC, ec.id
    LIMIT 1
) ec ON TRUE
JOIN salary_structures ss
    ON ss.tenant_id = e.tenant_id AND ss.id = ec.structure_id
""".strip()
_PAY = f"{_PEOPLE}\n{_PAY_JOIN}"
_PAY_SELECT = f"""
e.employee_number,
{_NAME} AS employee_name,
ou.name AS department,
j.title AS designation,
ss.name AS structure_name,
ec.effective_from,
ec.currency,
ec.id AS compensation_id,
to_char(CURRENT_DATE, 'YYYY-MM') AS period
""".strip()
_TDS_SELECT = (
    _PAY_SELECT
    + """,
(
    SELECT string_agg(pc.name, ', ' ORDER BY pc.payslip_order, pc.name)
    FROM salary_structure_lines sl
    JOIN pay_components pc
        ON pc.tenant_id = sl.tenant_id AND pc.id = sl.component_id
    WHERE sl.tenant_id = e.tenant_id
      AND sl.structure_id = ec.structure_id
      AND pc.taxable
      AND pc.kind = 'EARNING'
      AND pc.archived_at IS NULL
) AS taxable_earnings,
'Not calculated' AS tds,
'Not calculated' AS professional_tax"""
)
_EXIT = f"""
FROM exit_cases c
JOIN employments e ON e.tenant_id = c.tenant_id AND e.id = c.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
{_LATEST}
""".strip()
_EXIT_WHERE = "c.tenant_id = CAST(:tid AS uuid) AND e.archived_at IS NULL"
_INCR = (
    _PEOPLE
    + """
LEFT JOIN LATERAL (
    SELECT pa.type, pa.effective_date
    FROM personnel_actions pa
    WHERE pa.tenant_id = e.tenant_id
      AND pa.employment_id = e.id
      AND pa.type IN ('INCREMENT', 'PROMOTION')
      AND pa.status IN ('SCHEDULED', 'APPROVED', 'PENDING_APPROVAL')
    ORDER BY pa.effective_date, pa.id
    LIMIT 1
) sched ON TRUE
"""
)
_DUE = """CASE
    WHEN e.confirmation_date IS NULL THEN e.probation_end_date
    WHEN e.probation_end_date IS NULL THEN e.confirmation_date
    ELSE LEAST(e.confirmation_date, e.probation_end_date)
END"""
_OPENING = """
FROM job_openings o
LEFT JOIN org_units ou ON ou.tenant_id = o.tenant_id AND ou.id = o.org_unit_id
LEFT JOIN jobs j ON j.tenant_id = o.tenant_id AND j.id = o.job_id
LEFT JOIN locations l ON l.tenant_id = o.tenant_id AND l.id = o.location_id
""".strip()
_APP = """
FROM job_applications ja
JOIN candidates c ON c.tenant_id = ja.tenant_id AND c.id = ja.candidate_id
JOIN job_openings o ON o.tenant_id = ja.tenant_id AND o.id = ja.opening_id
JOIN recruitment_stages s ON s.tenant_id = ja.tenant_id AND s.id = ja.stage_id
LEFT JOIN org_units ou ON ou.tenant_id = o.tenant_id AND ou.id = o.org_unit_id
LEFT JOIN jobs j ON j.tenant_id = o.tenant_id AND j.id = o.job_id
""".strip()
_NOTE = """
LEFT JOIN LATERAL (
    SELECT ev.details->>'body' AS feedback
    FROM recruitment_events ev
    WHERE ev.tenant_id = ja.tenant_id
      AND ev.application_id = ja.id
      AND ev.action = 'NOTE'
    ORDER BY ev.created_at DESC
    LIMIT 1
) note ON TRUE
""".strip()
_HOLIDAY = """
FROM holidays h
LEFT JOIN legal_entities le ON le.tenant_id = h.tenant_id AND le.id = h.legal_entity_id
""".strip()
_KYC = (
    _PEOPLE
    + """
LEFT JOIN LATERAL (
    SELECT kr.status, kr.submitted_at, kr.verified_at
    FROM employee_kyc_records kr
    WHERE kr.tenant_id = e.tenant_id AND kr.employment_id = e.id
    ORDER BY kr.updated_at DESC
    LIMIT 1
) k ON TRUE
"""
)
_WHO = f"e.employee_number, {_NAME} AS employee_name, ou.name AS department"
_LEAVE_SEARCH = (_NAME, "e.employee_number", "ou.name", "lt.name")
_APP_SEARCH = ("c.first_name || ' ' || c.last_name", "o.title", "s.name", "c.email")
_MONTH_ON = {
    "attendance_month": "ad.work_date",
    "joining_month": "e.hire_date",
    "correction_month": "cr.work_date",
}
_CELEBRATION = """
(
    (
        p.date_of_birth IS NOT NULL
        AND (
            make_date(
                EXTRACT(YEAR FROM CAST(:date_from AS date))::int,
                EXTRACT(MONTH FROM p.date_of_birth)::int,
                LEAST(EXTRACT(DAY FROM p.date_of_birth)::int, 28)
            ) BETWEEN CAST(:date_from AS date) AND CAST(:date_to AS date)
            OR make_date(
                EXTRACT(YEAR FROM CAST(:date_to AS date))::int,
                EXTRACT(MONTH FROM p.date_of_birth)::int,
                LEAST(EXTRACT(DAY FROM p.date_of_birth)::int, 28)
            ) BETWEEN CAST(:date_from AS date) AND CAST(:date_to AS date)
        )
    )
    OR (
        make_date(
            EXTRACT(YEAR FROM CAST(:date_from AS date))::int,
            EXTRACT(MONTH FROM e.hire_date)::int,
            LEAST(EXTRACT(DAY FROM e.hire_date)::int, 28)
        ) BETWEEN CAST(:date_from AS date) AND CAST(:date_to AS date)
        OR make_date(
            EXTRACT(YEAR FROM CAST(:date_to AS date))::int,
            EXTRACT(MONTH FROM e.hire_date)::int,
            LEAST(EXTRACT(DAY FROM e.hire_date)::int, 28)
        ) BETWEEN CAST(:date_from AS date) AND CAST(:date_to AS date)
    )
)
""".strip()
_MISSING = """
(
    ad.status = 'MISSED_PUNCH'
    OR (
        ad.first_punch_in IS NOT NULL
        AND ad.last_punch_out IS NULL
        AND ad.status NOT IN ('HOLIDAY', 'WEEKEND', 'ABSENT', 'ON_LEAVE')
    )
)
""".strip()

WORKFORCE = "Employee & Workforce"
ATTENDANCE = "Attendance"
LEAVE = "Leave"
PAYROLL = "Payroll & Statutory"
EXIT = "Exit & Lifecycle"
RECRUIT = "Recruitment & KYC"

EMP_STATUS = ("ACTIVE", "PROBATION", "NOTICE", "ON_HOLD", "SEPARATED")
ATT_STATUS = (
    "PRESENT",
    "ABSENT",
    "HALF_DAY",
    "LATE",
    "ON_LEAVE",
    "HOLIDAY",
    "WEEKEND",
    "EARLY_DEPARTURE",
    "MISSED_PUNCH",
    "OFF_DAY_WORKED",
    "PENDING",
)
LEAVE_STATUS = (
    "DRAFT",
    "PENDING_L1",
    "PENDING_L2",
    "PENDING_L3",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
    "CANCEL_PENDING_L1",
    "CANCEL_PENDING_L2",
    "CANCEL_PENDING_L3",
    "CANCEL_REJECTED",
)
CORR_STATUS = (
    "DRAFT",
    "PENDING_L1",
    "PENDING_L2",
    "PENDING_L3",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
)
EXIT_STATUS = ("SUBMITTED", "NOTICE", "CLEARANCE", "FNF_PENDING", "COMPLETED")
FNF_STATUS = ("PENDING", "IN_PROGRESS", "COMPLETED")
OPEN_STATUS = (
    "DRAFT",
    "PENDING_APPROVAL",
    "REJECTED",
    "OPEN",
    "ON_HOLD",
    "FILLED",
    "CLOSED",
)
KYC_STATUS = (
    "NOT_SUBMITTED",
    "DRAFT",
    "SUBMITTED",
    "VERIFIED",
    "REJECTED",
    "ACTION_REQUIRED",
)
STAGE_CAT = ("ACTIVE", "HIRED", "REJECTED", "WITHDRAWN")
_RATE_FIELDS = {
    "PF_EMPLOYEE_RATE": "pf_employee_rate",
    "PF_EMPLOYER_RATE": "pf_employer_rate",
    "ESIC_EMPLOYEE_RATE": "esic_employee_rate",
    "ESIC_EMPLOYER_RATE": "esic_employer_rate",
    "ESIC_WAGE_CEILING": "esic_wage_ceiling",
}


class CatalogueFilters(BaseModel):
    dates: bool
    department: bool
    employee: bool
    designation: bool
    status: bool


class CatalogueItem(BaseModel):
    key: str
    name: str
    category: str
    description: str
    statuses: list[str]
    requires: str | None = None
    filters: CatalogueFilters


class CatalogueColumn(BaseModel):
    field: str
    label: str


class CatalogueResult(BaseModel):
    key: str
    name: str
    columns: list[CatalogueColumn]
    rows: list[dict[str, Any]]
    total_rows: int
    truncated: bool


class CatalogueEmployeeOption(BaseModel):
    id: str
    employee_number: str
    name: str


class CatalogueOptions(BaseModel):
    departments: list[str]
    designations: list[str]
    employees: list[CatalogueEmployeeOption]


class CatalogueQuery(BaseModel):
    date_from: date | None = None
    date_to: date | None = None
    department: str | None = Field(default=None, max_length=255)
    employment_id: str | None = Field(default=None, max_length=80)
    designation: str | None = Field(default=None, max_length=255)
    status: str | None = Field(default=None, max_length=40)
    search: str | None = Field(default=None, max_length=200)
    limit: int = Field(default=500, ge=1, le=2000)

    @field_validator(
        "department", "employment_id", "designation", "status", "search", mode="before"
    )
    @classmethod
    def _blank(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        return stripped or None


@dataclass(frozen=True)
class Spec:
    key: str
    name: str
    category: str
    description: str
    columns: tuple[tuple[str, str], ...]
    select_sql: str
    from_sql: str
    where_sql: str
    order_sql: str
    date_expr: str | None = None
    status_expr: str | None = None
    statuses: tuple[str, ...] = ()
    search_exprs: tuple[str, ...] = ()
    people: bool = True
    dates: bool = True
    requires: str | None = None
    scope_kind: str = "employment"
    predicate: str = ""
    group_sql: str = ""
    special: str = ""
    after: str = ""


def _cols(*pairs: tuple[str, str]) -> tuple[tuple[str, str], ...]:
    return pairs


_PERSON = _cols(
    ("employee_number", "Employee No."),
    ("employee_name", "Employee"),
    ("department", "Department"),
    ("designation", "Designation"),
)
_DAY = _PERSON + _cols(
    ("work_date", "Date"),
    ("status", "Status"),
    ("first_punch_in", "Check in"),
    ("last_punch_out", "Check out"),
    ("effective_minutes", "Worked (minutes)"),
    ("late_by_minutes", "Late (minutes)"),
    ("early_departure_minutes", "Early (minutes)"),
    ("ot_minutes", "Overtime (minutes)"),
)

SPECS: tuple[Spec, ...] = (
    Spec(
        key="employee_directory",
        name="Employee Directory",
        category=WORKFORCE,
        description="Current employee list with department, designation and location.",
        columns=_PERSON
        + _cols(
            ("location", "Location"),
            ("hire_date", "Hire date"),
            ("employment_state", "Status"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
l.name AS location,
e.hire_date,
e.employment_state
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        date_expr="e.hire_date",
        status_expr="e.employment_state",
        statuses=EMP_STATUS,
    ),
    Spec(
        key="new_joiners",
        name="New Joiners",
        category=WORKFORCE,
        description=(
            "People who joined in the selected dates. With no dates, this is the current month."
        ),
        columns=_PERSON
        + _cols(
            ("location", "Location"),
            ("hire_date", "Hire date"),
            ("employment_state", "Status"),
            ("days_since_joining", "Days since joining"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
l.name AS location,
e.hire_date,
e.employment_state,
(CURRENT_DATE - e.hire_date) AS days_since_joining
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="e.hire_date DESC, e.employee_number",
        date_expr="e.hire_date",
        status_expr="e.employment_state",
        statuses=EMP_STATUS,
        special="joining_month",
    ),
    Spec(
        key="active_exited",
        name="Active/Exited Employees",
        category=WORKFORCE,
        description="Active and separated employees. Use status to keep one group.",
        columns=_PERSON
        + _cols(
            ("location", "Location"),
            ("hire_date", "Hire date"),
            ("separation_date", "Separation date"),
            ("employment_state", "Status"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
l.name AS location,
e.hire_date,
e.separation_date,
e.employment_state
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="e.employment_state, e.employee_number",
        date_expr="e.hire_date",
        status_expr="e.employment_state",
        statuses=EMP_STATUS,
    ),
    Spec(
        key="headcount",
        name="Headcount by Department/Designation/Location",
        category=WORKFORCE,
        description=(
            "Headcount by department, designation and location. "
            "Dates keep people employed during that range."
        ),
        columns=_cols(
            ("department", "Department"),
            ("designation", "Designation"),
            ("location", "Location"),
            ("headcount", "Headcount"),
            ("active", "Active"),
            ("probation", "Probation"),
            ("on_notice", "On notice"),
            ("exited", "Exited"),
        ),
        select_sql="""
COALESCE(ou.name, 'Unassigned') AS department,
COALESCE(j.title, 'Unassigned') AS designation,
COALESCE(l.name, 'Unassigned') AS location,
COUNT(DISTINCT e.id) AS headcount,
COUNT(DISTINCT e.id) FILTER (WHERE e.employment_state = 'ACTIVE') AS active,
COUNT(DISTINCT e.id) FILTER (WHERE e.employment_state = 'PROBATION') AS probation,
COUNT(DISTINCT e.id) FILTER (WHERE e.employment_state = 'NOTICE') AS on_notice,
COUNT(DISTINCT e.id) FILTER (WHERE e.employment_state = 'SEPARATED') AS exited
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="department, designation, location",
        status_expr="e.employment_state",
        statuses=EMP_STATUS,
        group_sql=(
            "COALESCE(ou.name, 'Unassigned'), COALESCE(j.title, 'Unassigned'), "
            "COALESCE(l.name, 'Unassigned')"
        ),
        special="employed_during",
    ),
    Spec(
        key="birthday_anniversary",
        name="Birthday & Anniversary Report",
        category=WORKFORCE,
        description=(
            "Birthdays and work anniversaries. Dates match the month and day, "
            "including a range that crosses the new year."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("date_of_birth", "Date of birth"),
            ("hire_date", "Hire date"),
            ("age_years", "Age"),
            ("service_years", "Years of service"),
        ),
        select_sql=f"""
e.employee_number,
{_NAME} AS employee_name,
ou.name AS department,
p.date_of_birth,
e.hire_date,
CASE
    WHEN p.date_of_birth IS NULL THEN NULL
    ELSE EXTRACT(YEAR FROM age(CURRENT_DATE, p.date_of_birth))::int
END AS age_years,
EXTRACT(YEAR FROM age(CURRENT_DATE, e.hire_date))::int AS service_years
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql=(
            "EXTRACT(MONTH FROM COALESCE(p.date_of_birth, e.hire_date)), "
            "EXTRACT(DAY FROM COALESCE(p.date_of_birth, e.hire_date)), e.employee_number"
        ),
        special="celebration",
    ),
    Spec(
        key="daily_attendance",
        name="Daily Attendance",
        category=ATTENDANCE,
        description="Attendance for the selected dates. With no dates, this is today.",
        columns=_DAY,
        select_sql=f"""
{_WHO},
j.title AS designation,
ad.work_date,
ad.status,
ad.first_punch_in,
ad.last_punch_out,
ad.effective_minutes,
ad.late_by_minutes,
ad.early_departure_minutes,
ad.ot_minutes
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, e.employee_number",
        date_expr="ad.work_date",
        status_expr="ad.status",
        statuses=ATT_STATUS,
        special="daily_default",
    ),
    Spec(
        key="monthly_register",
        name="Monthly Register",
        category=ATTENDANCE,
        description=(
            "Attendance totals for the selected dates. With no dates, this is the current month."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("present_days", "Present"),
            ("absent_days", "Absent"),
            ("late_days", "Late marks"),
            ("early_days", "Early marks"),
            ("leave_days", "On leave"),
            ("missing_punch_days", "Missing punch"),
            ("worked_minutes", "Worked (minutes)"),
            ("overtime_minutes", "Overtime (minutes)"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
COUNT(*) FILTER (WHERE ad.status = 'PRESENT') AS present_days,
COUNT(*) FILTER (WHERE ad.status = 'ABSENT') AS absent_days,
COUNT(*) FILTER (WHERE ad.late_by_minutes > 0) AS late_days,
COUNT(*) FILTER (WHERE ad.early_departure_minutes > 0) AS early_days,
COUNT(*) FILTER (WHERE ad.status = 'ON_LEAVE') AS leave_days,
COUNT(*) FILTER (WHERE ad.status = 'MISSED_PUNCH') AS missing_punch_days,
COALESCE(SUM(ad.effective_minutes), 0) AS worked_minutes,
COALESCE(SUM(ad.ot_minutes), 0) AS overtime_minutes
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="e.employee_number",
        date_expr="ad.work_date",
        status_expr="ad.status",
        statuses=ATT_STATUS,
        group_sql=(
            "e.id, e.employee_number, p.legal_first_name, p.legal_last_name, ou.name, j.title"
        ),
        special="attendance_month",
    ),
    Spec(
        key="late_coming",
        name="Late Coming",
        category=ATTENDANCE,
        description="Days with a late arrival. With no dates, this is the current month.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("work_date", "Date"),
            ("status", "Status"),
            ("late_by_minutes", "Late (minutes)"),
            ("first_punch_in", "Check in"),
        ),
        select_sql=f"""
{_WHO},
ad.work_date,
ad.status,
ad.late_by_minutes,
ad.first_punch_in
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, ad.late_by_minutes DESC, e.employee_number",
        date_expr="ad.work_date",
        status_expr="ad.status",
        statuses=ATT_STATUS,
        predicate="ad.late_by_minutes > 0",
        special="attendance_month",
    ),
    Spec(
        key="early_leaving",
        name="Early Leaving",
        category=ATTENDANCE,
        description="Days with an early departure. With no dates, this is the current month.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("work_date", "Date"),
            ("status", "Status"),
            ("early_departure_minutes", "Early (minutes)"),
            ("last_punch_out", "Check out"),
        ),
        select_sql=f"""
{_WHO},
ad.work_date,
ad.status,
ad.early_departure_minutes,
ad.last_punch_out
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, e.employee_number",
        date_expr="ad.work_date",
        status_expr="ad.status",
        statuses=ATT_STATUS,
        predicate="ad.early_departure_minutes > 0",
        special="attendance_month",
    ),
    Spec(
        key="absenteeism",
        name="Absenteeism",
        category=ATTENDANCE,
        description="Days marked absent. With no dates, this is the current month.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("work_date", "Date"),
            ("status", "Status"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
ad.work_date,
ad.status
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, e.employee_number",
        date_expr="ad.work_date",
        predicate="ad.status = 'ABSENT'",
        special="attendance_month",
    ),
    Spec(
        key="overtime",
        name="Overtime",
        category=ATTENDANCE,
        description="Days with overtime minutes. With no dates, this is the current month.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("work_date", "Date"),
            ("status", "Status"),
            ("ot_minutes", "Overtime (minutes)"),
            ("ot_status", "Overtime status"),
            ("effective_minutes", "Worked (minutes)"),
        ),
        select_sql=f"""
{_WHO},
ad.work_date,
ad.status,
ad.ot_minutes,
ad.ot_status,
ad.effective_minutes
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, ad.ot_minutes DESC, e.employee_number",
        date_expr="ad.work_date",
        status_expr="ad.ot_status",
        statuses=("NONE", "PENDING", "APPROVED", "REJECTED", "INFO"),
        predicate="ad.ot_minutes > 0",
        special="attendance_month",
    ),
    Spec(
        key="missing_punch",
        name="Missing Punch",
        category=ATTENDANCE,
        description=(
            "Missed punches and open punch-ins. With no dates, this is the current month."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("work_date", "Date"),
            ("status", "Status"),
            ("first_punch_in", "Check in"),
            ("last_punch_out", "Check out"),
        ),
        select_sql=f"""
{_WHO},
ad.work_date,
ad.status,
ad.first_punch_in,
ad.last_punch_out
""".strip(),
        from_sql=_ATT,
        where_sql=_ATT_WHERE,
        order_sql="ad.work_date DESC, e.employee_number",
        date_expr="ad.work_date",
        predicate=_MISSING,
        special="attendance_month",
    ),
    Spec(
        key="regularization",
        name="Regularization",
        category=ATTENDANCE,
        description=(
            "Attendance correction requests. With no dates, this is the current month."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("work_date", "Date"),
            ("correction_type", "Type"),
            ("status", "Status"),
            ("reason", "Reason"),
            ("requested_punch_in", "Requested in"),
            ("requested_punch_out", "Requested out"),
            ("submitted_at", "Submitted"),
        ),
        select_sql=f"""
{_WHO},
cr.work_date,
cr.correction_type,
cr.status,
cr.reason,
cr.requested_punch_in,
cr.requested_punch_out,
cr.submitted_at
""".strip(),
        from_sql=f"""
FROM attendance_correction_requests cr
JOIN employments e ON e.tenant_id = cr.tenant_id AND e.id = cr.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
{_LATEST}
""".strip(),
        where_sql=(
            "cr.tenant_id = CAST(:tid AS uuid) AND cr.archived_at IS NULL "
            "AND e.archived_at IS NULL"
        ),
        order_sql="cr.work_date DESC, e.employee_number",
        date_expr="cr.work_date",
        status_expr="cr.status",
        statuses=CORR_STATUS,
        search_exprs=(_NAME, "e.employee_number", "ou.name", "cr.reason"),
        special="correction_month",
    ),
    Spec(
        key="leave_summary",
        name="Leave Summary",
        category=LEAVE,
        description="Application counts and days by leave type and status.",
        columns=_cols(
            ("leave_type", "Leave type"),
            ("status", "Status"),
            ("applications", "Applications"),
            ("days", "Days"),
        ),
        select_sql="""
lt.name AS leave_type,
la.status,
COUNT(*) AS applications,
COALESCE(SUM(la.days_requested), 0) AS days
""".strip(),
        from_sql=_LEAVE,
        where_sql=_LEAVE_WHERE,
        order_sql="leave_type, status",
        status_expr="la.status",
        statuses=LEAVE_STATUS,
        search_exprs=_LEAVE_SEARCH,
        group_sql="lt.name, la.status",
        special="leave_overlap",
    ),
    Spec(
        key="employee_leave",
        name="Employee-wise Leave",
        category=LEAVE,
        description="Approved, pending and rejected days for each employee and leave type.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("leave_type", "Leave type"),
            ("applications", "Applications"),
            ("approved_days", "Approved days"),
            ("pending_days", "Pending days"),
            ("rejected_days", "Rejected days"),
        ),
        select_sql=f"""
{_WHO},
lt.name AS leave_type,
COUNT(*) AS applications,
COALESCE(SUM(la.days_requested) FILTER (WHERE la.status = 'APPROVED'), 0) AS approved_days,
COALESCE(SUM(la.days_requested) FILTER (WHERE la.status LIKE 'PENDING%'), 0) AS pending_days,
COALESCE(SUM(la.days_requested) FILTER (WHERE la.status = 'REJECTED'), 0) AS rejected_days
""".strip(),
        from_sql=_LEAVE,
        where_sql=_LEAVE_WHERE,
        order_sql="e.employee_number, leave_type",
        status_expr="la.status",
        statuses=LEAVE_STATUS,
        search_exprs=_LEAVE_SEARCH,
        group_sql=(
            "e.id, e.employee_number, p.legal_first_name, p.legal_last_name, ou.name, lt.name"
        ),
        special="leave_overlap",
    ),
    Spec(
        key="leave_balance",
        name="Leave Balance",
        category=LEAVE,
        description="Allocated, used and remaining balance by employee, type and year.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("leave_type", "Leave type"),
            ("year", "Year"),
            ("allocated_days", "Allocated"),
            ("carry_forward_days", "Carried"),
            ("used_days", "Used"),
            ("pending_days", "Pending"),
            ("balance", "Balance"),
        ),
        select_sql=f"""
{_WHO},
lt.name AS leave_type,
lb.year,
lb.allocated_days,
lb.carry_forward_days,
lb.used_days,
lb.pending_days,
(lb.allocated_days + lb.carry_forward_days - lb.used_days - lb.pending_days) AS balance
""".strip(),
        from_sql=f"""
FROM leave_balances lb
JOIN employments e ON e.tenant_id = lb.tenant_id AND e.id = lb.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
JOIN leave_types lt ON lt.tenant_id = lb.tenant_id AND lt.id = lb.leave_type_id
{_LATEST}
""".strip(),
        where_sql=(
            "lb.tenant_id = CAST(:tid AS uuid) AND lb.archived_at IS NULL "
            "AND e.archived_at IS NULL"
        ),
        order_sql="e.employee_number, lt.name, lb.year",
        search_exprs=_LEAVE_SEARCH,
        special="balance_year",
    ),
    Spec(
        key="leave_applications",
        name="Leave Applications",
        category=LEAVE,
        description="Leave applications. Dates keep requests that overlap the range.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("leave_type", "Leave type"),
            ("from_date", "From"),
            ("to_date", "To"),
            ("days_requested", "Days"),
            ("status", "Status"),
            ("applied_at", "Applied"),
        ),
        select_sql=f"""
{_WHO},
lt.name AS leave_type,
la.from_date,
la.to_date,
la.days_requested,
la.status,
la.applied_at
""".strip(),
        from_sql=_LEAVE,
        where_sql=_LEAVE_WHERE,
        order_sql="la.from_date DESC, e.employee_number",
        status_expr="la.status",
        statuses=LEAVE_STATUS,
        search_exprs=_LEAVE_SEARCH,
        special="leave_overlap",
    ),
    Spec(
        key="leave_approval",
        name="Approval/Rejection",
        category=LEAVE,
        description="Leave approval actions. Dates filter the day the action was taken.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("leave_type", "Leave type"),
            ("from_date", "From"),
            ("to_date", "To"),
            ("days_requested", "Days"),
            ("action", "Action"),
            ("actioned_at", "Actioned"),
            ("comments", "Comments"),
            ("status", "Application status"),
        ),
        select_sql=f"""
{_WHO},
lt.name AS leave_type,
la.from_date,
la.to_date,
la.days_requested,
act.action_type AS action,
act.actioned_at,
act.comments,
la.status
""".strip(),
        from_sql=f"""
FROM leave_approval_actions act
JOIN leave_applications la
    ON la.tenant_id = act.tenant_id AND la.id = act.application_id
JOIN employments e ON e.tenant_id = la.tenant_id AND e.id = la.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
JOIN leave_types lt ON lt.tenant_id = la.tenant_id AND lt.id = la.leave_type_id
{_LATEST}
""".strip(),
        where_sql=(
            "act.tenant_id = CAST(:tid AS uuid) AND act.archived_at IS NULL "
            "AND la.archived_at IS NULL AND e.archived_at IS NULL"
        ),
        order_sql="act.actioned_at DESC",
        date_expr="act.actioned_at::date",
        status_expr="la.status",
        statuses=LEAVE_STATUS,
        search_exprs=_LEAVE_SEARCH,
    ),
    Spec(
        key="leave_encashment",
        name="Leave Encashment",
        category=LEAVE,
        description="Leave days converted to a payout record.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("leave_type", "Leave type"),
            ("days", "Days"),
            ("effective_date", "Effective date"),
            ("notes", "Notes"),
        ),
        select_sql=f"""
{_WHO},
lt.name AS leave_type,
en.days,
en.effective_date,
en.notes
""".strip(),
        from_sql=f"""
FROM leave_encashments en
JOIN employments e ON e.tenant_id = en.tenant_id AND e.id = en.employment_id
JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
JOIN leave_types lt ON lt.tenant_id = en.tenant_id AND lt.id = en.leave_type_id
{_LATEST}
""".strip(),
        where_sql="en.tenant_id = CAST(:tid AS uuid) AND e.archived_at IS NULL",
        order_sql="en.effective_date DESC, e.employee_number",
        date_expr="en.effective_date",
        search_exprs=_LEAVE_SEARCH,
    ),
    Spec(
        key="holiday_calendar",
        name="Holiday Calendar",
        category=LEAVE,
        description="Holiday list. Department, employee and designation filters do not apply.",
        columns=_cols(
            ("holiday_date", "Date"),
            ("name", "Holiday"),
            ("holiday_type", "Type"),
            ("status", "Day"),
            ("company", "Company"),
            ("library_only", "Library only"),
        ),
        select_sql="""
h.holiday_date,
h.name,
h.holiday_type,
CASE WHEN h.is_optional THEN 'OPTIONAL' ELSE 'MANDATORY' END AS status,
COALESCE(le.name, 'All companies') AS company,
CASE WHEN h.is_library THEN 'Yes' ELSE 'No' END AS library_only
""".strip(),
        from_sql=_HOLIDAY,
        where_sql="h.tenant_id = CAST(:tid AS uuid) AND h.archived_at IS NULL",
        order_sql="h.holiday_date, h.name",
        date_expr="h.holiday_date",
        status_expr="CASE WHEN h.is_optional THEN 'OPTIONAL' ELSE 'MANDATORY' END",
        statuses=("OPTIONAL", "MANDATORY"),
        search_exprs=("h.name", "le.name", "h.holiday_type"),
        people=False,
        scope_kind="holiday",
    ),
    Spec(
        key="monthly_payroll",
        name="Monthly Payroll Register",
        category=PAYROLL,
        description=(
            "Current salary on file for this month. Payroll stores compensation, "
            "not a processed pay run."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("period", "Period"),
            ("structure_name", "Structure"),
            ("annual_ctc", "Annual CTC"),
            ("monthly_ctc", "Monthly CTC"),
            ("currency", "Currency"),
            ("effective_from", "Effective from"),
        ),
        select_sql=_PAY_SELECT,
        from_sql=_PAY,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        requires="payroll.read",
        special="pay_overlap",
        after="payroll",
    ),
    Spec(
        key="employee_salary",
        name="Employee Salary/CTC",
        category=PAYROLL,
        description="Current annual and monthly CTC from employee compensation.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("structure_name", "Structure"),
            ("annual_ctc", "Annual CTC"),
            ("monthly_ctc", "Monthly CTC"),
            ("currency", "Currency"),
            ("effective_from", "Effective from"),
        ),
        select_sql=_PAY_SELECT,
        from_sql=_PAY,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        requires="payroll.read",
        special="pay_overlap",
        after="payroll",
    ),
    Spec(
        key="department_salary",
        name="Department-wise Salary",
        category=PAYROLL,
        description="Current CTC summed by department. Unreadable salaries are counted aside.",
        columns=_cols(
            ("department", "Department"),
            ("employees", "Employees"),
            ("annual_ctc", "Annual CTC"),
            ("monthly_ctc", "Monthly CTC"),
            ("unreadable", "Unreadable"),
        ),
        select_sql=_PAY_SELECT,
        from_sql=_PAY,
        where_sql=_EMP_WHERE,
        order_sql="ou.name, e.employee_number",
        requires="payroll.read",
        special="pay_overlap",
        after="payroll_department",
    ),
    Spec(
        key="pf_esic",
        name="PF & ESIC Report",
        category=PAYROLL,
        description=(
            "UAN, PF and ESIC numbers from KYC, plus the statutory rates on file. "
            "Dates filter by hire date."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("uan_number", "UAN"),
            ("pf_number", "PF number"),
            ("esi_number", "ESIC number"),
            ("kyc_status", "KYC status"),
            ("pf_employee_rate", "PF employee %"),
            ("pf_employer_rate", "PF employer %"),
            ("esic_employee_rate", "ESIC employee %"),
            ("esic_employer_rate", "ESIC employer %"),
            ("esic_wage_ceiling", "ESIC wage ceiling"),
        ),
        select_sql=f"""
e.id AS employment_uuid,
{_WHO},
j.title AS designation
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        date_expr="e.hire_date",
        requires="kyc.read",
        after="pf",
    ),
    Spec(
        key="tds_professional_tax",
        name="TDS & Professional Tax",
        category=PAYROLL,
        description=(
            "Taxable earnings on the current structure. Professional tax and TDS "
            "are not calculated by payroll yet."
        ),
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("annual_ctc", "Annual CTC"),
            ("monthly_ctc", "Monthly CTC"),
            ("taxable_earnings", "Taxable earnings"),
            ("tds", "TDS"),
            ("professional_tax", "Professional tax"),
        ),
        select_sql=_TDS_SELECT,
        from_sql=_PAY,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        requires="payroll.read",
        special="pay_overlap",
        after="payroll",
    ),
    Spec(
        key="resignation",
        name="Resignation",
        category=EXIT,
        description="Resignation date, reason and status for each exit case.",
        columns=_PERSON
        + _cols(
            ("resignation_date", "Resignation date"),
            ("reason", "Reason"),
            ("status", "Status"),
            ("expected_lwd", "Expected last day"),
            ("rehire", "Rehire"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
c.resignation_date,
c.reason,
c.status,
c.expected_lwd,
CASE WHEN c.rehire_eligible THEN 'Yes' ELSE 'No' END AS rehire
""".strip(),
        from_sql=_EXIT,
        where_sql=_EXIT_WHERE,
        order_sql="c.resignation_date DESC, e.employee_number",
        date_expr="c.resignation_date",
        status_expr="c.status",
        statuses=EXIT_STATUS,
        search_exprs=(_NAME, "e.employee_number", "ou.name", "c.reason"),
    ),
    Spec(
        key="notice_period",
        name="Notice Period",
        category=EXIT,
        description="Notice length and last working day. Dates filter the expected last day.",
        columns=_PERSON
        + _cols(
            ("resignation_date", "Resignation date"),
            ("notice_period_days", "Notice days"),
            ("expected_lwd", "Expected last day"),
            ("approved_lwd", "Approved last day"),
            ("days_left", "Days left"),
            ("status", "Status"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
c.resignation_date,
c.notice_period_days,
c.expected_lwd,
c.approved_lwd,
(c.expected_lwd - CURRENT_DATE) AS days_left,
c.status
""".strip(),
        from_sql=_EXIT,
        where_sql=_EXIT_WHERE,
        order_sql="c.expected_lwd, e.employee_number",
        date_expr="c.expected_lwd",
        status_expr="c.status",
        statuses=EXIT_STATUS,
    ),
    Spec(
        key="clearance",
        name="Clearance",
        category=EXIT,
        description="Clearance checklist progress for each exit case.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("expected_lwd", "Expected last day"),
            ("status", "Status"),
            ("clearance_items", "Items"),
            ("cleared_items", "Cleared"),
            ("checklist", "Checklist"),
        ),
        select_sql=f"""
{_WHO},
c.expected_lwd,
c.status,
(
    SELECT COUNT(*) FROM jsonb_array_elements(c.clearance_items) elem
) AS clearance_items,
(
    SELECT COUNT(*) FROM jsonb_array_elements(c.clearance_items) elem
    WHERE elem->>'status' = 'CLEARED'
) AS cleared_items,
(
    SELECT string_agg(
        elem->>'category' || ': ' || COALESCE(elem->>'item_name', '')
        || ' (' || COALESCE(elem->>'status', '') || ')',
        '; ' ORDER BY elem->>'category', elem->>'item_name'
    )
    FROM jsonb_array_elements(c.clearance_items) elem
) AS checklist
""".strip(),
        from_sql=_EXIT,
        where_sql=_EXIT_WHERE,
        order_sql="c.expected_lwd, e.employee_number",
        date_expr="c.expected_lwd",
        status_expr="c.status",
        statuses=EXIT_STATUS,
    ),
    Spec(
        key="fnf_settlement",
        name="F&F Settlement",
        category=EXIT,
        description="Full-and-final status and whether relieving letters are on file.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("expected_lwd", "Expected last day"),
            ("fnf_status", "F&F status"),
            ("fnf_remarks", "Remarks"),
            ("relieving_letter", "Relieving letter"),
            ("experience_letter", "Experience letter"),
            ("status", "Exit status"),
        ),
        select_sql=f"""
{_WHO},
c.expected_lwd,
c.fnf_status,
c.fnf_remarks,
CASE WHEN c.relieving_letter_doc_id IS NULL THEN 'No' ELSE 'Yes' END AS relieving_letter,
CASE WHEN c.experience_letter_doc_id IS NULL THEN 'No' ELSE 'Yes' END AS experience_letter,
c.status
""".strip(),
        from_sql=_EXIT,
        where_sql=_EXIT_WHERE,
        order_sql="c.expected_lwd, e.employee_number",
        date_expr="c.resignation_date",
        status_expr="c.fnf_status",
        statuses=FNF_STATUS,
    ),
    Spec(
        key="probation_due",
        name="Probation Due",
        category=EXIT,
        description="Probation end dates for people still active or on probation.",
        columns=_PERSON
        + _cols(
            ("hire_date", "Hire date"),
            ("probation_end_date", "Probation ends"),
            ("employment_state", "Status"),
            ("days_remaining", "Days remaining"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
e.hire_date,
e.probation_end_date,
e.employment_state,
(e.probation_end_date - CURRENT_DATE) AS days_remaining
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql="e.probation_end_date, e.employee_number",
        date_expr="e.probation_end_date",
        status_expr="e.employment_state",
        statuses=("ACTIVE", "PROBATION"),
        predicate=(
            "e.probation_end_date IS NOT NULL "
            "AND e.employment_state IN ('PROBATION', 'ACTIVE')"
        ),
    ),
    Spec(
        key="confirmation_due",
        name="Confirmation Due",
        category=EXIT,
        description="Confirmation dates, and probation end dates where confirmation is still open.",
        columns=_PERSON
        + _cols(
            ("hire_date", "Hire date"),
            ("probation_end_date", "Probation ends"),
            ("confirmation_date", "Confirmation date"),
            ("employment_state", "Status"),
            ("days_remaining", "Days remaining"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
e.hire_date,
e.probation_end_date,
e.confirmation_date,
e.employment_state,
({_DUE} - CURRENT_DATE) AS days_remaining
""".strip(),
        from_sql=_PEOPLE,
        where_sql=_EMP_WHERE,
        order_sql=(
            "e.probation_end_date NULLS LAST, e.confirmation_date NULLS LAST, e.employee_number"
        ),
        date_expr=_DUE,
        status_expr="e.employment_state",
        statuses=EMP_STATUS,
        predicate=(
            "e.employment_state <> 'SEPARATED' AND ("
            "e.confirmation_date IS NOT NULL OR ("
            "e.employment_state = 'PROBATION' AND e.probation_end_date IS NOT NULL))"
        ),
    ),
    Spec(
        key="increment_promotion_due",
        name="Increment/Promotion Due",
        category=EXIT,
        description="Next increment date and any scheduled increment or promotion.",
        columns=_PERSON
        + _cols(
            ("employment_state", "Status"),
            ("next_increment_date", "Next increment"),
            ("scheduled_type", "Scheduled action"),
            ("scheduled_on", "Scheduled on"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
e.employment_state,
e.next_increment_date,
sched.type AS scheduled_type,
sched.effective_date AS scheduled_on
""".strip(),
        from_sql=_INCR,
        where_sql=_EMP_WHERE,
        order_sql="COALESCE(sched.effective_date, e.next_increment_date), e.employee_number",
        date_expr="COALESCE(sched.effective_date, e.next_increment_date)",
        status_expr="e.employment_state",
        statuses=("ACTIVE", "PROBATION", "NOTICE", "ON_HOLD"),
        predicate=(
            "e.employment_state <> 'SEPARATED' AND ("
            "e.next_increment_date IS NOT NULL OR sched.effective_date IS NOT NULL)"
        ),
    ),
    Spec(
        key="open_vacancies",
        name="Open Vacancies",
        category=RECRUIT,
        description="Openings that are open or on hold. Pick another status to see the rest.",
        columns=_cols(
            ("code", "Code"),
            ("title", "Opening"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("location", "Location"),
            ("positions", "Positions"),
            ("hired", "Hired"),
            ("status", "Status"),
            ("employment_type", "Employment type"),
            ("work_mode", "Work mode"),
            ("priority", "Priority"),
            ("target_start_date", "Target start"),
        ),
        select_sql="""
o.code,
o.title,
ou.name AS department,
j.title AS designation,
l.name AS location,
o.positions,
(
    SELECT COUNT(*)
    FROM job_applications ja
    JOIN recruitment_stages st
        ON st.tenant_id = ja.tenant_id AND st.id = ja.stage_id
    WHERE ja.tenant_id = o.tenant_id
      AND ja.opening_id = o.id
      AND st.category = 'HIRED'
) AS hired,
o.status,
o.employment_type,
o.work_mode,
o.priority,
o.target_start_date
""".strip(),
        from_sql=_OPENING,
        where_sql="o.tenant_id = CAST(:tid AS uuid)",
        order_sql="o.code",
        date_expr="o.created_at::date",
        status_expr="o.status",
        statuses=OPEN_STATUS,
        search_exprs=("o.title", "o.code", "ou.name", "j.title"),
        requires="recruitment.read",
        scope_kind="opening",
        special="open_default",
    ),
    Spec(
        key="candidate_pipeline",
        name="Candidate Pipeline",
        category=RECRUIT,
        description="Candidates in each opening, with stage and source.",
        columns=_cols(
            ("candidate_name", "Candidate"),
            ("opening", "Opening"),
            ("department", "Department"),
            ("stage", "Stage"),
            ("category", "Category"),
            ("rating", "Rating"),
            ("source", "Source"),
            ("applied_at", "Applied"),
            ("stage_changed_at", "Stage since"),
        ),
        select_sql="""
c.first_name || ' ' || c.last_name AS candidate_name,
o.title AS opening,
ou.name AS department,
s.name AS stage,
s.category,
ja.rating,
c.source,
ja.applied_at,
ja.stage_changed_at
""".strip(),
        from_sql=_APP,
        where_sql="ja.tenant_id = CAST(:tid AS uuid)",
        order_sql="s.sequence, ja.stage_changed_at DESC",
        date_expr="ja.applied_at::date",
        status_expr="s.category",
        statuses=STAGE_CAT,
        search_exprs=_APP_SEARCH,
        requires="recruitment.read",
        scope_kind="opening",
    ),
    Spec(
        key="interview_feedback",
        name="Interview Schedule/Feedback",
        category=RECRUIT,
        description=(
            "Candidates in a stage whose name contains Interview, "
            "with the latest note as feedback. Stage since is the date they entered it."
        ),
        columns=_cols(
            ("candidate_name", "Candidate"),
            ("opening", "Opening"),
            ("department", "Department"),
            ("stage", "Stage"),
            ("stage_changed_at", "In stage since"),
            ("rating", "Rating"),
            ("feedback", "Feedback"),
            ("email", "Email"),
            ("phone", "Phone"),
        ),
        select_sql="""
c.first_name || ' ' || c.last_name AS candidate_name,
o.title AS opening,
ou.name AS department,
s.name AS stage,
ja.stage_changed_at,
ja.rating,
note.feedback,
c.email,
c.phone
""".strip(),
        from_sql=f"{_APP}\n{_NOTE}",
        where_sql="ja.tenant_id = CAST(:tid AS uuid)",
        order_sql="ja.stage_changed_at DESC",
        date_expr="ja.stage_changed_at::date",
        search_exprs=_APP_SEARCH,
        requires="recruitment.read",
        scope_kind="opening",
        predicate="s.name ILIKE '%interview%'",
    ),
    Spec(
        key="offer_report",
        name="Offer Report",
        category=RECRUIT,
        description="Candidates in a stage whose name contains Offer, with the CTC they quoted.",
        columns=_cols(
            ("candidate_name", "Candidate"),
            ("opening", "Opening"),
            ("department", "Department"),
            ("stage", "Stage"),
            ("stage_changed_at", "In stage since"),
            ("current_ctc", "Current CTC"),
            ("expected_ctc", "Expected CTC"),
            ("notice_period_days", "Notice days"),
            ("source", "Source"),
        ),
        select_sql="""
c.first_name || ' ' || c.last_name AS candidate_name,
o.title AS opening,
ou.name AS department,
s.name AS stage,
ja.stage_changed_at,
c.current_ctc,
c.expected_ctc,
c.notice_period_days,
c.source
""".strip(),
        from_sql=_APP,
        where_sql="ja.tenant_id = CAST(:tid AS uuid)",
        order_sql="ja.stage_changed_at DESC",
        date_expr="ja.stage_changed_at::date",
        search_exprs=_APP_SEARCH,
        requires="recruitment.read",
        scope_kind="opening",
        predicate="s.name ILIKE '%offer%'",
    ),
    Spec(
        key="kyc_status",
        name="Employee Document/KYC Status",
        category=RECRUIT,
        description="KYC status and document counts. Identity numbers are not included.",
        columns=_cols(
            ("employee_number", "Employee No."),
            ("employee_name", "Employee"),
            ("department", "Department"),
            ("designation", "Designation"),
            ("kyc_status", "KYC status"),
            ("submitted_at", "Submitted"),
            ("verified_at", "Verified"),
            ("documents", "Documents"),
            ("verified_documents", "Verified"),
            ("pending_documents", "Pending"),
            ("rejected_documents", "Rejected"),
        ),
        select_sql=f"""
{_WHO},
j.title AS designation,
COALESCE(k.status, 'NOT_SUBMITTED') AS kyc_status,
k.submitted_at,
k.verified_at,
(
    SELECT COUNT(*) FROM employee_kyc_documents d
    WHERE d.tenant_id = e.tenant_id AND d.employment_id = e.id
) AS documents,
(
    SELECT COUNT(*) FROM employee_kyc_documents d
    WHERE d.tenant_id = e.tenant_id AND d.employment_id = e.id
      AND d.status = 'VERIFIED'
) AS verified_documents,
(
    SELECT COUNT(*) FROM employee_kyc_documents d
    WHERE d.tenant_id = e.tenant_id AND d.employment_id = e.id
      AND d.status = 'PENDING'
) AS pending_documents,
(
    SELECT COUNT(*) FROM employee_kyc_documents d
    WHERE d.tenant_id = e.tenant_id AND d.employment_id = e.id
      AND d.status = 'REJECTED'
) AS rejected_documents
""".strip(),
        from_sql=_KYC,
        where_sql=_EMP_WHERE,
        order_sql="e.employee_number",
        date_expr="e.hire_date",
        status_expr="COALESCE(k.status, 'NOT_SUBMITTED')",
        statuses=KYC_STATUS,
        requires="kyc.read",
    ),
)

SPEC_BY_KEY: dict[str, Spec] = {spec.key: spec for spec in SPECS}
if len(SPEC_BY_KEY) != len(SPECS):
    raise RuntimeError("Duplicate catalogue report keys")


def list_catalogue() -> list[CatalogueItem]:
    return [
        CatalogueItem(
            key=spec.key,
            name=spec.name,
            category=spec.category,
            description=spec.description,
            statuses=list(spec.statuses),
            requires=spec.requires,
            filters=CatalogueFilters(
                dates=spec.dates,
                department=spec.people,
                employee=spec.people,
                designation=spec.people,
                status=bool(spec.statuses),
            ),
        )
        for spec in SPECS
    ]


def _spec(key: str) -> Spec:
    found = SPEC_BY_KEY.get(key)
    if found is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return found


def _bounds(query: CatalogueQuery) -> tuple[date | None, date | None]:
    start, end = query.date_from, query.date_to
    if start and end and start > end:
        raise HTTPException(status_code=422, detail="Date from is after date to")
    return start, end


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _employment_id(value: str) -> UUID:
    if not value.startswith("emp_"):
        raise HTTPException(status_code=422, detail="Supply a valid employee identifier")
    return to_uuid(value)


def _search_exprs(spec: Spec) -> tuple[str, ...]:
    if spec.search_exprs:
        return spec.search_exprs
    if spec.scope_kind != "employment":
        return ()
    return (_NAME, "e.employee_number", "ou.name", "j.title")


def _filter_clauses(spec: Spec, query: CatalogueQuery) -> tuple[list[str], dict[str, Any]]:
    if (query.date_from or query.date_to) and not spec.dates:
        raise HTTPException(status_code=422, detail="This report has no date filter")
    start, end = _bounds(query)
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if spec.people and query.department:
        clauses.append("ou.name = :department")
        params["department"] = query.department
    if spec.people and query.designation:
        clauses.append("j.title = :designation")
        params["designation"] = query.designation
    if spec.people and query.employment_id:
        params["employment_id"] = str(_employment_id(query.employment_id))
        if spec.scope_kind == "opening":
            clauses.append(
                "(o.hiring_manager_employment_id = CAST(:employment_id AS uuid)"
                " OR o.requester_employment_id = CAST(:employment_id AS uuid))"
            )
        else:
            clauses.append("e.id = CAST(:employment_id AS uuid)")
    if query.status:
        if not spec.statuses or spec.status_expr is None:
            raise HTTPException(status_code=422, detail="This report has no status filter")
        if query.status not in spec.statuses:
            raise HTTPException(status_code=422, detail="Unknown status for this report")
        clauses.append(f"({spec.status_expr}) = :status")
        params["status"] = query.status
    exprs = _search_exprs(spec)
    if query.search and exprs:
        parts = [
            f"COALESCE(({expr})::text, '') ILIKE :search ESCAPE '\\\\'" for expr in exprs
        ]
        clauses.append("(" + " OR ".join(parts) + ")")
        params["search"] = _like(query.search)
    month_default = spec.special in _MONTH_ON and start is None and end is None
    if spec.date_expr and not month_default:
        if start:
            clauses.append(f"({spec.date_expr}) >= CAST(:date_from AS date)")
            params["date_from"] = start
        if end:
            clauses.append(f"({spec.date_expr}) <= CAST(:date_to AS date)")
            params["date_to"] = end
    if month_default:
        column = _MONTH_ON[spec.special]
        clauses.append(
            f"{column} >= date_trunc('month', CURRENT_DATE)::date"
            f" AND {column} < (date_trunc('month', CURRENT_DATE) + interval '1 month')::date"
        )
    if spec.special == "daily_default" and start is None and end is None:
        clauses.append("ad.work_date = CURRENT_DATE")
    if spec.special == "celebration" and (start or end):
        params["date_from"] = start or end
        params["date_to"] = end or start
        clauses.append(_CELEBRATION)
    if spec.special == "employed_during":
        if start:
            clauses.append(
                "(e.separation_date IS NULL OR e.separation_date >= CAST(:date_from AS date))"
            )
            params["date_from"] = start
        if end:
            clauses.append("e.hire_date <= CAST(:date_to AS date)")
            params["date_to"] = end
    if spec.special == "leave_overlap":
        if start:
            clauses.append("la.to_date >= CAST(:date_from AS date)")
            params["date_from"] = start
        if end:
            clauses.append("la.from_date <= CAST(:date_to AS date)")
            params["date_to"] = end
    if spec.special == "balance_year":
        if start:
            clauses.append("lb.year >= EXTRACT(YEAR FROM CAST(:date_from AS date))::int")
            params["date_from"] = start
        if end:
            clauses.append("lb.year <= EXTRACT(YEAR FROM CAST(:date_to AS date))::int")
            params["date_to"] = end
    if spec.special == "open_default" and not query.status:
        clauses.append("o.status IN ('OPEN', 'ON_HOLD')")
    if spec.special == "pay_overlap":
        if start:
            clauses.append(
                "(ec.effective_to IS NULL OR ec.effective_to > CAST(:date_from AS date))"
            )
            params["date_from"] = start
        if end:
            clauses.append("ec.effective_from <= CAST(:date_to AS date)")
            params["date_to"] = end
    return clauses, params


def _rename(sql: str, params: dict[str, Any], prefix: str) -> tuple[str, dict[str, Any]]:
    renamed: dict[str, Any] = {}
    for key in sorted(params, key=len, reverse=True):
        new = f"{prefix}_{key}"
        sql = sql.replace(f":{key}", f":{new}")
        renamed[new] = params[key]
    return sql, renamed


def _opening_scope(scope: Scope) -> tuple[str, dict[str, Any]]:
    if scope.is_all:
        return "", {}
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if scope.employment_ids:
        clauses.append(
            "(o.hiring_manager_employment_id = ANY(CAST(:scope_employment_ids AS uuid[]))"
            " OR o.requester_employment_id = ANY(CAST(:scope_employment_ids AS uuid[])))"
        )
        params["scope_employment_ids"] = [str(item) for item in scope.employment_ids]
    if scope.legal_entity_ids:
        clauses.append("o.legal_entity_id = ANY(CAST(:scope_entity_ids AS uuid[]))")
        params["scope_entity_ids"] = [str(item) for item in scope.legal_entity_ids]
    if not clauses:
        return "AND FALSE", {}
    return "AND (" + " OR ".join(clauses) + ")", params


def _holiday_scope(scope: Scope) -> tuple[str, dict[str, Any]]:
    if scope.is_all or not scope.legal_entity_ids:
        return "", {}
    return (
        "AND (h.legal_entity_id IS NULL"
        " OR h.legal_entity_id = ANY(CAST(:scope_entity_ids AS uuid[])))",
        {"scope_entity_ids": [str(item) for item in scope.legal_entity_ids]},
    )


def _named_scope(scope: Scope, spec: Spec, prefix: str) -> tuple[str, dict[str, Any]]:
    if spec.scope_kind == "opening":
        sql, params = _opening_scope(scope)
    elif spec.scope_kind == "holiday":
        sql, params = _holiday_scope(scope)
    else:
        sql, params = scope.employment_filter_sql("e")
    return _rename(sql, params, prefix)


def _population(scope: Scope, spec: Spec) -> tuple[str, dict[str, Any]]:
    base = scope.for_permission("reports.read")
    sql, params = _named_scope(base, spec, "rep")
    if spec.requires:
        extra_sql, extra_params = _named_scope(scope.for_permission(spec.requires), spec, "ext")
        sql = f"{sql} {extra_sql}".strip()
        params.update(extra_params)
    return sql, params


def compile_catalogue(
    spec: Spec, query: CatalogueQuery, scope: Scope
) -> tuple[str, dict[str, Any]]:
    """SQL and bind params for a catalogue report. Does not include the tenant id."""
    clauses, params = _filter_clauses(spec, query)
    scope_sql, scope_params = _population(scope, spec)
    params.update(scope_params)
    params["limit"] = query.limit + 1
    extra = (" AND " + " AND ".join(clauses)) if clauses else ""
    predicate = f" AND ({spec.predicate})" if spec.predicate else ""
    group = f"\nGROUP BY {spec.group_sql}" if spec.group_sql else ""
    sql = (
        f"SELECT {spec.select_sql}\n"
        f"{spec.from_sql}\n"
        f"WHERE {spec.where_sql}{predicate}{extra}\n"
        f"  {scope_sql}"
        f"{group}\n"
        f"ORDER BY {spec.order_sql}\n"
        "LIMIT :limit"
    )
    return sql, params


def _cell(value: object) -> object:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.quantize(Decimal("0.01")), "f")
    if isinstance(value, float):
        return value
    if isinstance(value, UUID):
        return str(value)
    return str(value)


def _project(
    rows: list[dict[str, Any]], columns: tuple[tuple[str, str], ...]
) -> list[dict[str, Any]]:
    fields = [field for field, _label in columns]
    return [{field: _cell(row.get(field)) for field in fields} for row in rows]


def _result(spec: Spec, rows: list[dict[str, Any]], truncated: bool) -> CatalogueResult:
    return CatalogueResult(
        key=spec.key,
        name=spec.name,
        columns=[CatalogueColumn(field=field, label=label) for field, label in spec.columns],
        rows=rows,
        total_rows=len(rows),
        truncated=truncated,
    )


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.01")), "f")


def _per_month(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return value / Decimal(12)


def _as_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


async def _ctc_map(
    session: AsyncSession, tenant_id: UUID, ids: list[str]
) -> dict[str, tuple[Decimal | None, bool]]:
    if not ids:
        return {}
    result = await session.execute(
        text("""
            SELECT id::text AS id, annual_ctc
            FROM employee_compensations
            WHERE tenant_id = CAST(:tid AS uuid)
              AND id = ANY(CAST(:ids AS uuid[]))
        """),
        {"tid": str(tenant_id), "ids": ids},
    )
    amounts: dict[str, tuple[Decimal | None, bool]] = {}
    for row in result.mappings():
        try:
            amounts[str(row["id"])] = (open_amount(row["annual_ctc"], "annual_ctc"), False)
        except (FieldCryptoError, InvalidOperation, ValueError):
            amounts[str(row["id"])] = (None, True)
    return amounts


def _apply_ctc(row: dict[str, Any], amounts: dict[str, tuple[Decimal | None, bool]]) -> None:
    key = str(_as_uuid(row.get("compensation_id")) or "")
    amount, bad = amounts.get(key, (None, True))
    if bad or amount is None:
        row["annual_ctc"] = "Unreadable" if bad else None
        row["monthly_ctc"] = None
        return
    row["annual_ctc"] = _money(amount)
    row["monthly_ctc"] = _money(_per_month(amount))


async def _salary_rows(
    session: AsyncSession, tenant_id: UUID, raw: list[dict[str, Any]], spec: Spec
) -> list[dict[str, Any]]:
    ids = [str(comp_id) for row in raw if (comp_id := _as_uuid(row.get("compensation_id")))]
    amounts = await _ctc_map(session, tenant_id, ids)
    built: list[dict[str, Any]] = []
    for row in raw:
        item = dict(row)
        _apply_ctc(item, amounts)
        built.append(item)
    return _project(built, spec.columns)


async def _department_rows(
    session: AsyncSession, tenant_id: UUID, raw: list[dict[str, Any]], spec: Spec
) -> list[dict[str, Any]]:
    ids = [str(item) for row in raw if (item := _as_uuid(row.get("compensation_id")))]
    amounts = await _ctc_map(session, tenant_id, ids)
    buckets: dict[str, dict[str, Any]] = {}
    for row in raw:
        dept = row.get("department") or "Unassigned"
        bucket = buckets.get(str(dept))
        if bucket is None:
            bucket = {"employees": 0, "annual": Decimal(0), "known": False, "unreadable": 0}
            buckets[str(dept)] = bucket
        bucket["employees"] += 1
        key = str(_as_uuid(row.get("compensation_id")) or "")
        amount, bad = amounts.get(key, (None, True))
        if bad or amount is None:
            bucket["unreadable"] += 1
        else:
            bucket["annual"] += amount
            bucket["known"] = True
    built = []
    for dept in sorted(buckets, key=str.casefold):
        bucket = buckets[dept]
        annual = bucket["annual"] if bucket["known"] else None
        built.append(
            {
                "department": dept,
                "employees": bucket["employees"],
                "annual_ctc": _money(annual),
                "monthly_ctc": _money(_per_month(annual)),
                "unreadable": bucket["unreadable"],
            }
        )
    return _project(built, spec.columns)


async def _statutory_rates(session: AsyncSession, tenant_id: UUID) -> dict[str, str | None]:
    result = await session.execute(
        text("""
            SELECT DISTINCT ON (rule_code) rule_code, value
            FROM statutory_rules
            WHERE tenant_id = CAST(:tid AS uuid)
              AND status = 'ACTIVE'
              AND effective_from <= CURRENT_DATE
              AND (effective_to IS NULL OR effective_to > CURRENT_DATE)
              AND rule_code = ANY(CAST(:codes AS text[]))
            ORDER BY rule_code, effective_from DESC
        """),
        {"tid": str(tenant_id), "codes": list(_RATE_FIELDS)},
    )
    rates: dict[str, str | None] = dict.fromkeys(_RATE_FIELDS.values())
    for row in result.mappings():
        field = _RATE_FIELDS.get(str(row["rule_code"]))
        if not field:
            continue
        value = row["value"]
        if not isinstance(value, Decimal):
            value = Decimal(str(value))
        rates[field] = _money(value)
    return rates


def _secret(record: EmployeeKycRecord | None, name: str) -> str | None:
    if record is None:
        return None
    try:
        value = getattr(record, name)
    except FieldCryptoError:
        return "Unreadable"
    if value is None or value == "":
        return None
    return str(value)


async def _pf_rows(
    session: AsyncSession, tenant_id: UUID, raw: list[dict[str, Any]], spec: Spec
) -> list[dict[str, Any]]:
    uuids = [emp_id for row in raw if (emp_id := _as_uuid(row.get("employment_uuid")))]
    by_emp: dict[UUID, EmployeeKycRecord] = {}
    if uuids:
        records = (
            await session.execute(
                select(EmployeeKycRecord)
                .where(EmployeeKycRecord.tenant_id == tenant_id)
                .where(col(EmployeeKycRecord.employment_id).in_(uuids))
            )
        ).scalars().all()
        for found in records:
            current = by_emp.get(found.employment_id)
            if current is None or found.updated_at >= current.updated_at:
                by_emp[found.employment_id] = found
    rates = await _statutory_rates(session, tenant_id)
    built: list[dict[str, Any]] = []
    for row in raw:
        emp = _as_uuid(row.get("employment_uuid"))
        record = by_emp.get(emp) if emp else None
        item = dict(row)
        item["uan_number"] = _secret(record, "uan_number")
        item["pf_number"] = _secret(record, "pf_number")
        item["esi_number"] = _secret(record, "esi_number")
        item["kyc_status"] = record.status if record else "NOT_SUBMITTED"
        item.update(rates)
        built.append(item)
    return _project(built, spec.columns)


async def run_catalogue(
    session: AsyncSession,
    tenant_id: UUID,
    scope: Scope,
    key: str,
    query: CatalogueQuery,
) -> CatalogueResult:
    spec = _spec(key)
    sql, params = compile_catalogue(spec, query, scope)
    params["tid"] = str(tenant_id)
    result = await session.execute(text(sql), params)
    raw = [dict(row._mapping) for row in result]
    truncated = len(raw) > query.limit
    raw = raw[: query.limit]
    if spec.after == "payroll":
        rows = await _salary_rows(session, tenant_id, raw, spec)
    elif spec.after == "payroll_department":
        rows = await _department_rows(session, tenant_id, raw, spec)
    elif spec.after == "pf":
        rows = await _pf_rows(session, tenant_id, raw, spec)
    else:
        rows = _project(raw, spec.columns)
    return _result(spec, rows, truncated)


async def catalogue_options(
    session: AsyncSession, tenant_id: UUID, scope: Scope
) -> CatalogueOptions:
    scope_sql, scope_params = scope.employment_filter_sql("e")
    params: dict[str, Any] = {"tid": str(tenant_id), **scope_params}
    departments = [
        row["name"]
        for row in (
            await session.execute(
                text(f"""
                    SELECT DISTINCT ou.name AS name
                    {_PEOPLE}
                    WHERE {_EMP_WHERE}
                      AND ou.name IS NOT NULL
                      {scope_sql}
                    ORDER BY ou.name
                    LIMIT 500
                """),
                params,
            )
        ).mappings()
    ]
    designations = [
        row["name"]
        for row in (
            await session.execute(
                text(f"""
                    SELECT DISTINCT j.title AS name
                    {_PEOPLE}
                    WHERE {_EMP_WHERE}
                      AND j.title IS NOT NULL
                      {scope_sql}
                    ORDER BY j.title
                    LIMIT 500
                """),
                params,
            )
        ).mappings()
    ]
    employees = [
        CatalogueEmployeeOption(
            id=to_typed_id("employment", row["id"]),
            employee_number=row["employee_number"],
            name=row["name"],
        )
        for row in (
            await session.execute(
                text(f"""
                    SELECT e.id, e.employee_number, {_NAME} AS name
                    FROM employments e
                    JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
                    WHERE {_EMP_WHERE}
                      {scope_sql}
                    ORDER BY name, e.employee_number
                    LIMIT 1000
                """),
                params,
            )
        ).mappings()
    ]
    return CatalogueOptions(
        departments=list(departments),
        designations=list(designations),
        employees=employees,
    )
