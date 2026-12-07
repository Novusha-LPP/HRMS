"""
Exit management.

  GET   /v1/exits
  POST  /v1/exits
  GET   /v1/exits/{id}
  PUT   /v1/exits/{id}/clearance/{item_id}
  PUT   /v1/exits/{id}/interview
  PUT   /v1/exits/{id}/fnf
  POST  /v1/exits/{id}/exception
  POST  /v1/exits/{id}/complete
  POST  /v1/exits/{id}/letters/{kind}
  POST  /v1/exits/{id}/letters/{kind}/upload
  GET   /v1/exits/{id}/letters/{kind}
"""

import csv
import io
from datetime import date
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlmodel import col, select
from starlette.concurrency import run_in_threadpool

from hrms.core import document_store
from hrms.core.authn import CurrentUser
from hrms.core.authz import ScopeDep, authorize_employment, require_permission
from hrms.core.database import SessionDep
from hrms.core.datetime_utils import business_today
from hrms.core.ids import to_typed_id, to_uuid
from hrms.core.tenancy import TenantDep
from hrms.modules.branding.models import DocumentSignatory
from hrms.modules.branding.resolve import context as brand_context
from hrms.modules.exit import letters, service
from hrms.modules.exit.models import ClearanceStatus, ExitCase, ExitCaseStatus, FnfStatus
from hrms.modules.people.models import Employment, EmploymentState
from hrms.modules.time.snapshots import csv_cell

router = APIRouter(tags=["Exit"])

PAGE = 5000

_FROM = """
    FROM exit_cases c
    JOIN employments e ON e.tenant_id = c.tenant_id AND e.id = c.employment_id
    JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
    LEFT JOIN LATERAL (
        SELECT a.org_unit_id, a.job_id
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
"""

_DEPT = "CASE WHEN ou.type = 'TEAM' THEN parent_ou.name ELSE ou.name END"
_NAME = "p.legal_first_name || ' ' || p.legal_last_name"


class ResignationIn(BaseModel):
    employment_id: str
    resignation_date: date
    notice_period_days: int = Field(default=30, ge=0, le=365)
    reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)


class ClearanceIn(BaseModel):
    status: Literal["PENDING", "CLEARED", "EXCEPTION"]
    remarks: str | None = Field(default=None, max_length=500)


class InterviewIn(BaseModel):
    reason_for_leaving: str | None = Field(default=None, max_length=2000)
    feedback: str | None = Field(default=None, max_length=2000)
    suggestions: str | None = Field(default=None, max_length=2000)
    recommend_company: bool = False
    rehire_eligible: bool = False


class FnfIn(BaseModel):
    status: Literal["PENDING", "IN_PROGRESS", "COMPLETED"]
    remarks: str | None = Field(default=None, max_length=2000)


class ExceptionIn(BaseModel):
    exception_reason: str = Field(min_length=1, max_length=500)


def _filters(q: str | None, department: str | None, status: str | None) -> tuple[str, dict]:
    parts = ["TRUE"]
    params: dict = {}
    if q:
        parts.append(
            f"(e.employee_number ILIKE :q OR ({_NAME}) ILIKE :q"
            " OR COALESCE(c.reason, '') ILIKE :q)"
        )
        params["q"] = f"%{q}%"
    if department:
        parts.append(f"({_DEPT}) = :dept")
        params["dept"] = department
    if status:
        parts.append("c.status = :status")
        params["status"] = status
    return " AND ".join(parts), params


async def _summary(session, tenant_id: UUID, where: str, params: dict) -> dict:
    today = business_today()
    month_start = today.replace(day=1)
    row = (
        await session.execute(
            text(f"""
                SELECT
                  COUNT(*) FILTER (WHERE c.status <> 'COMPLETED') AS resignations,
                  COUNT(*) FILTER (WHERE c.status = 'NOTICE') AS on_notice,
                  COUNT(*) FILTER (
                    WHERE c.status <> 'COMPLETED' AND EXISTS (
                      SELECT 1 FROM jsonb_array_elements(c.clearance_items) elem
                      WHERE elem->>'status' = 'PENDING'
                    )
                  ) AS clearance_pending,
                  COUNT(*) FILTER (WHERE c.status = 'FNF_PENDING') AS fnf_pending,
                  COUNT(*) FILTER (
                    WHERE c.status = 'COMPLETED'
                      AND COALESCE(c.approved_lwd, c.expected_lwd) >= :month
                      AND COALESCE(c.approved_lwd, c.expected_lwd) <= :today
                  ) AS exited_this_month,
                  COUNT(*) FILTER (WHERE c.status = 'SUBMITTED') AS submitted,
                  COUNT(*) FILTER (WHERE c.status = 'CLEARANCE') AS clearance,
                  COUNT(*) FILTER (WHERE c.status = 'COMPLETED') AS completed
                {_FROM}
                WHERE c.tenant_id = CAST(:tid AS uuid) AND {where}
            """),
            {"tid": tenant_id, "month": month_start, "today": today, **params},
        )
    ).mappings().one()
    return {
        "resignations": row["resignations"],
        "on_notice": row["on_notice"],
        "clearance_pending": row["clearance_pending"],
        "fnf_pending": row["fnf_pending"],
        "exited_this_month": row["exited_this_month"],
        "chart": {
            "submitted": row["submitted"],
            "on_notice": row["on_notice"],
            "clearance": row["clearance"],
            "fnf": row["fnf_pending"],
            "completed": row["completed"],
        },
    }


def _list_item(row) -> dict:
    cleared = int(row["cleared"] or 0)
    total = int(row["item_count"] or 0)
    return {
        "id": to_typed_id("exit_case", row["id"]),
        "employment_id": to_typed_id("employment", row["employment_id"]),
        "employee_number": row["employee_number"],
        "name": row["name"],
        "department": row["department"],
        "last_working_date": row["approved_lwd"] or row["expected_lwd"],
        "notice_end": row["expected_lwd"],
        "clearance": f"{cleared}/{total}",
        "fnf_status": row["fnf_status"] or FnfStatus.PENDING,
        "status": row["status"],
        "exception_reason": row["exception_reason"],
    }


async def _load_case(session, tenant_id: UUID, exit_id: str) -> ExitCase:
    raw = to_uuid(exit_id)
    case = (
        await session.execute(
            select(ExitCase).where(ExitCase.tenant_id == tenant_id).where(ExitCase.id == raw)
        )
    ).scalar_one_or_none()
    if case is None:
        raise HTTPException(status_code=404, detail="Exit case not found.")
    return case


async def _employment(session, tenant_id: UUID, employment_id: UUID) -> Employment:
    emp = (
        await session.execute(
            select(Employment)
            .where(Employment.tenant_id == tenant_id)
            .where(Employment.id == employment_id)
        )
    ).scalar_one_or_none()
    if emp is None:
        raise HTTPException(status_code=404, detail="Employee not found.")
    return emp


async def _detail(session, tenant_id: UUID, case: ExitCase) -> dict:
    row = (
        await session.execute(
            text(f"""
                SELECT e.employee_number, {_NAME} AS name, ({_DEPT}) AS department,
                       j.title AS designation, e.hire_date, e.legal_entity_id, e.employment_state
                {_FROM}
                WHERE c.tenant_id = CAST(:tid AS uuid) AND c.id = CAST(:cid AS uuid)
            """),
            {"tid": tenant_id, "cid": case.id},
        )
    ).mappings().one()
    return {
        "id": to_typed_id("exit_case", case.id),
        "employment_id": to_typed_id("employment", case.employment_id),
        "employee_number": row["employee_number"],
        "name": row["name"],
        "department": row["department"],
        "designation": row["designation"],
        "hire_date": row["hire_date"],
        "employment_state": row["employment_state"],
        "resignation_date": case.resignation_date,
        "notice_period_days": case.notice_period_days,
        "expected_lwd": case.expected_lwd,
        "approved_lwd": case.approved_lwd,
        "reason": case.reason,
        "status": case.status,
        "rehire_eligible": case.rehire_eligible,
        "exception_reason": case.exception_reason,
        "notes": case.notes,
        "clearance": [
            {
                "id": to_typed_id("exit_clearance", UUID(item["id"])),
                "category": item.get("category"),
                "item_name": item.get("item_name"),
                "status": item.get("status"),
                "remarks": item.get("remarks"),
                "cleared_at": item.get("cleared_at"),
            }
            for item in service.sorted_items(case.clearance_items)
        ],
        "interview": {
            "reason_for_leaving": case.interview_reason_for_leaving,
            "feedback": case.interview_feedback,
            "suggestions": case.interview_suggestions,
            "recommend_company": case.interview_recommend_company,
            "rehire_eligible": case.rehire_eligible,
        },
        "fnf": {
            "status": case.fnf_status,
            "remarks": case.fnf_remarks,
            "relieving_letter": bool(case.relieving_letter_doc_id),
            "experience_letter": bool(case.experience_letter_doc_id),
        },
    }


@router.get("/v1/exits", dependencies=[require_permission("people.read")])
async def list_exits(
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    q: str | None = Query(default=None, max_length=200),
    department: str | None = Query(default=None, max_length=200),
    status: ExitCaseStatus | None = None,
    limit: int = Query(default=10, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    format: Literal["json", "csv"] | None = None,
):
    scope_sql, scope_params = scope.employment_filter_sql("e")
    where, params = _filters(q, department, status.value if status else None)
    base = {"tid": tenant_id, **params, **scope_params}
    cap = PAGE if format == "csv" else limit
    skip = 0 if format == "csv" else offset
    rows = (
        await session.execute(
            text(f"""
                SELECT c.id, c.employment_id, e.employee_number, {_NAME} AS name,
                       ({_DEPT}) AS department, c.expected_lwd, c.approved_lwd, c.status,
                       c.exception_reason, c.fnf_status,
                       (SELECT COUNT(*) FROM jsonb_array_elements(c.clearance_items) elem
                       ) AS item_count,
                       (SELECT COUNT(*) FROM jsonb_array_elements(c.clearance_items) elem
                         WHERE elem->>'status' = 'CLEARED') AS cleared
                {_FROM}
                WHERE c.tenant_id = CAST(:tid AS uuid) AND {where} {scope_sql}
                ORDER BY c.expected_lwd, e.employee_number
                LIMIT :lim OFFSET :off
            """),
            {**base, "lim": cap, "off": skip},
        )
    ).mappings().all()
    if format == "csv":
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(
            [
                "Employee ID", "Name", "Department", "Last Working Date", "Notice End",
                "Clearance", "F&F", "Status",
            ]
        )
        for row in rows[:PAGE]:
            item = _list_item(row)
            writer.writerow(
                [
                    csv_cell(item["employee_number"]),
                    csv_cell(item["name"]),
                    csv_cell(item["department"]),
                    item["last_working_date"],
                    item["notice_end"],
                    item["clearance"],
                    item["fnf_status"],
                    item["status"],
                ]
            )
        return Response(
            out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="exits.csv"'},
        )
    card_where, card_params = _filters(q, department, None)
    summary = await _summary(
        session, tenant_id, f"{card_where} {scope_sql}", {**card_params, **scope_params}
    )
    total = (
        await session.execute(
            text(f"""
                SELECT COUNT(*) {_FROM}
                WHERE c.tenant_id = CAST(:tid AS uuid) AND {where} {scope_sql}
            """),
            base,
        )
    ).scalar()
    return {
        "summary": summary,
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_list_item(row) for row in rows],
    }


@router.post("/v1/exits", status_code=201, dependencies=[require_permission("people.write")])
async def create_exit(
    body: ResignationIn,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    principal: CurrentUser,
):
    employment_id = to_uuid(body.employment_id)
    await authorize_employment(session, tenant_id, scope, employment_id)
    emp = await _employment(session, tenant_id, employment_id)
    if await service.open_case(session, tenant_id, emp.id):
        raise HTTPException(status_code=409, detail="This employee already has an open exit.")
    lwd = service.expected_last_day(body.resignation_date, body.notice_period_days)
    await service.place_on_notice(
        session, tenant_id, emp, body.resignation_date, lwd, principal.user_account_id
    )
    case = await service.ensure_case_for_notice(
        session,
        tenant_id,
        emp,
        SimpleNamespace(
            effective_date=body.resignation_date,
            changes={"expected_last_working_day": lwd.isoformat()},
            reason_code=body.reason,
            recorded_by=principal.user_account_id,
        ),
    )
    case.resignation_date = body.resignation_date
    case.notice_period_days = body.notice_period_days
    case.expected_lwd = lwd
    case.reason = body.reason
    case.notes = body.notes
    if emp.employment_state == EmploymentState.NOTICE and case.status == ExitCaseStatus.SUBMITTED:
        case.status = ExitCaseStatus.NOTICE
    case.updated_at = service._now()
    session.add(case)
    return await _detail(session, tenant_id, case)


@router.get("/v1/exits/{exit_id}", dependencies=[require_permission("people.read")])
async def get_exit(
    exit_id: str,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    return await _detail(session, tenant_id, case)


@router.put(
    "/v1/exits/{exit_id}/clearance/{item_id}",
    dependencies=[require_permission("people.write")],
)
async def update_clearance(
    exit_id: str,
    item_id: str,
    body: ClearanceIn,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    principal: CurrentUser,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    if case.status == ExitCaseStatus.COMPLETED:
        raise HTTPException(status_code=409, detail="This exit is already complete.")
    now = service._now()
    patch = {"status": body.status, "remarks": body.remarks}
    if body.status == ClearanceStatus.PENDING:
        patch["cleared_by"] = None
        patch["cleared_at"] = None
    else:
        patch["cleared_by"] = str(principal.user_account_id)
        patch["cleared_at"] = now.isoformat()
    updated = await service.update_clearance_item(
        session, tenant_id, case.id, to_uuid(item_id), patch
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Clearance item not found.")
    await session.refresh(case)
    emp = await _employment(session, tenant_id, case.employment_id)
    await service.refresh_status(session, tenant_id, case, emp)
    return await _detail(session, tenant_id, case)


@router.put("/v1/exits/{exit_id}/interview", dependencies=[require_permission("people.write")])
async def save_interview(
    exit_id: str,
    body: InterviewIn,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    case.interview_reason_for_leaving = body.reason_for_leaving
    case.interview_feedback = body.feedback
    case.interview_suggestions = body.suggestions
    case.interview_recommend_company = body.recommend_company
    case.rehire_eligible = body.rehire_eligible
    case.updated_at = service._now()
    session.add(case)
    return await _detail(session, tenant_id, case)


@router.put("/v1/exits/{exit_id}/fnf", dependencies=[require_permission("people.write")])
async def update_fnf(
    exit_id: str,
    body: FnfIn,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    case.fnf_status = body.status
    case.fnf_remarks = body.remarks
    case.updated_at = service._now()
    session.add(case)
    return await _detail(session, tenant_id, case)


@router.post("/v1/exits/{exit_id}/exception", dependencies=[require_permission("people.write")])
async def mark_exception(
    exit_id: str,
    body: ExceptionIn,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    case.exception_reason = body.exception_reason.strip()
    case.updated_at = service._now()
    session.add(case)
    return await _detail(session, tenant_id, case)


@router.post("/v1/exits/{exit_id}/complete", dependencies=[require_permission("people.write")])
async def complete_exit(
    exit_id: str,
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    principal: CurrentUser,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    if case.status == ExitCaseStatus.COMPLETED:
        return await _detail(session, tenant_id, case)
    await service.assert_can_separate(session, tenant_id, case.employment_id)
    emp = await _employment(session, tenant_id, case.employment_id)
    when = case.approved_lwd or case.expected_lwd
    if when > business_today():
        when = business_today()
    await service.separate(session, tenant_id, emp, when, principal.user_account_id)
    return await _detail(session, tenant_id, case)


async def _letter_context(session, tenant_id: UUID, case: ExitCase) -> dict:
    row = (
        await session.execute(
            text(f"""
                SELECT e.employee_number, {_NAME} AS name, ({_DEPT}) AS department,
                       j.title AS designation, e.hire_date, e.legal_entity_id
                {_FROM}
                WHERE c.tenant_id = CAST(:tid AS uuid) AND c.id = CAST(:cid AS uuid)
            """),
            {"tid": tenant_id, "cid": case.id},
        )
    ).mappings().one()
    brand = await brand_context(session, tenant_id, row["legal_entity_id"])
    logo = None
    if brand.logo is not None:
        logo = await run_in_threadpool(document_store.load, brand.logo.storage_ref)
    signatory = (
        await session.execute(
            select(DocumentSignatory)
            .where(DocumentSignatory.tenant_id == tenant_id)
            .where(col(DocumentSignatory.archived_at).is_(None))
            .where(
                (col(DocumentSignatory.legal_entity_id).is_(None))
                | (col(DocumentSignatory.legal_entity_id) == row["legal_entity_id"])
            )
            .order_by(col(DocumentSignatory.legal_entity_id).is_(None))
        )
    ).scalars().first()
    return {
        "company": brand.company.name,
        "logo": logo,
        "employee_name": row["name"],
        "employee_number": row["employee_number"],
        "designation": row["designation"],
        "department": row["department"],
        "joining_date": row["hire_date"],
        "last_working_day": case.approved_lwd or case.expected_lwd,
        "signatory": signatory.name if signatory else None,
        "signatory_title": signatory.designation if signatory else None,
    }


def _slot(case: ExitCase, kind: str) -> str | None:
    if kind == "relieving":
        return case.relieving_letter_doc_id
    return case.experience_letter_doc_id


def _set_slot(case: ExitCase, kind: str, ref: str) -> None:
    if kind == "relieving":
        case.relieving_letter_doc_id = ref
    else:
        case.experience_letter_doc_id = ref


@router.post(
    "/v1/exits/{exit_id}/letters/{kind}",
    dependencies=[require_permission("people.write")],
)
async def generate_letter(
    exit_id: str,
    kind: Literal["relieving", "experience"],
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    fields = await _letter_context(session, tenant_id, case)
    data = await run_in_threadpool(letters.render_letter, kind, fields)
    ref = await run_in_threadpool(letters.store_letter, tenant_id, case.id, kind, data)
    _set_slot(case, kind, ref)
    case.updated_at = service._now()
    session.add(case)
    filename = "relieving-letter.pdf" if kind == "relieving" else "experience-letter.pdf"
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/v1/exits/{exit_id}/letters/{kind}/upload",
    dependencies=[require_permission("people.write")],
)
async def upload_letter(
    exit_id: str,
    kind: Literal["relieving", "experience"],
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
    file: UploadFile = File(...),
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    content = await file.read()
    if not content or len(content) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Upload a PDF of 8 MB or less.")
    if content[:4] != b"%PDF":
        raise HTTPException(status_code=400, detail="The file must be a PDF.")
    ref = await run_in_threadpool(
        letters.store_letter, tenant_id, case.id, f"{kind}-signed", content
    )
    _set_slot(case, kind, ref)
    case.updated_at = service._now()
    session.add(case)
    return await _detail(session, tenant_id, case)


@router.get("/v1/exits/{exit_id}/letters/{kind}", dependencies=[require_permission("people.read")])
async def download_letter(
    exit_id: str,
    kind: Literal["relieving", "experience"],
    scope: ScopeDep,
    tenant_id: TenantDep,
    session: SessionDep,
):
    case = await _load_case(session, tenant_id, exit_id)
    await authorize_employment(session, tenant_id, scope, case.employment_id)
    ref = _slot(case, kind)
    if not ref:
        raise HTTPException(status_code=404, detail="No letter has been generated yet.")
    data = await run_in_threadpool(document_store.load, ref)
    filename = "relieving-letter.pdf" if kind == "relieving" else "experience-letter.pdf"
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
