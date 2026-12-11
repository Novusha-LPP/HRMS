"""
Employee KYC router: Handles self-service and HR-managed KYC workflows.

PAN, Aadhaar, bank and other identity numbers are sensitive enough that people
who only need to know *whether* someone's KYC is complete (a manager, an
accountant — both hold kyc.read) never receive them: every response built for
anyone without kyc.write / kyc.verify carries them masked to the last four
characters. Raw document scans (which show the same numbers) need the same
permission, and every time someone other than the employee opens a dossier or a
document it is recorded in the append-only kyc_access_log.
"""

import re
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import text
from sqlmodel import col, select
from starlette.concurrency import run_in_threadpool

from hrms.core import document_store
from hrms.core.authn import CurrentUser
from hrms.core.authz import ScopeDep, authorize_employment
from hrms.core.config import settings
from hrms.core.database import SessionDep
from hrms.core.errors import CodedHTTPException
from hrms.core.ids import to_typed_id, to_uuid
from hrms.core.locking import lock_resource
from hrms.core.tenancy import TenantDep
from hrms.core.versioning import require_version
from hrms.modules.kyc import photo
from hrms.modules.kyc.models import (
    DocumentStatus,
    EmployeeKycDocument,
    EmployeeKycRecord,
    KycAccessLog,
    KycStatus,
)
from hrms.modules.kyc.schemas import (
    KycAccessLogEntry,
    KycDocumentResponse,
    KycEmployeeListItem,
    KycRecordResponse,
    KycRecordUpdateRequest,
    KycSummaryStats,
    StatutoryRecordItem,
    VerifyDocumentRequest,
    VerifyOverallKycRequest,
)
from hrms.modules.people.models import Employment

router = APIRouter(prefix="/v1/kyc", tags=["Employee KYC"])


def _clean_filename(filename: str) -> str:
    cleaned = re.sub(r"[^\w\.-]", "_", filename)
    return cleaned[:100]


def _calc_completion(rec: EmployeeKycRecord, docs: list[EmployeeKycDocument]) -> int:
    score = 0
    total = 8

    # 1. PAN number
    if rec.pan_number and len(rec.pan_number.strip()) >= 5:
        score += 1
    # 2. Aadhaar number
    if rec.aadhaar_number and len(rec.aadhaar_number.strip()) >= 4:
        score += 1
    # 3. Bank details
    if rec.bank_name and rec.account_number and rec.ifsc_code:
        score += 1
    # 4. Current address
    if rec.current_address and len(rec.current_address.strip()) >= 5:
        score += 1
    # 5. Emergency contact
    if rec.emergency_contact_name and rec.emergency_contact_phone:
        score += 1

    doc_types = {d.document_type for d in docs}
    # 6. PAN Card document
    if "PAN_CARD" in doc_types:
        score += 1
    # 7. Aadhaar document (Front or back)
    if "AADHAAR_FRONT" in doc_types or "AADHAAR_BACK" in doc_types:
        score += 1
    # 8. Bank proof document
    if "BANK_PROOF" in doc_types:
        score += 1

    return min(100, int((score / total) * 100))


def _to_doc_response(doc: EmployeeKycDocument) -> KycDocumentResponse:
    doc_typed_id = to_typed_id("kyc_document", doc.id)
    return KycDocumentResponse(
        id=doc_typed_id,
        employment_id=to_typed_id("employment", doc.employment_id),
        document_type=doc.document_type,
        document_title=doc.document_title,
        document_number=doc.document_number,
        file_name=doc.file_name,
        file_size=doc.file_size,
        mime_type=doc.mime_type,
        status=doc.status,
        rejection_reason=doc.rejection_reason,
        comments=doc.comments,
        uploaded_at=doc.uploaded_at,
        verified_at=doc.verified_at,
        download_url=f"/v1/kyc/documents/{doc_typed_id}/download",
        preview_url=f"/v1/kyc/documents/{doc_typed_id}/preview",
    )


# Numbers that identify a person to a government or a bank.
_SENSITIVE_NUMBER_FIELDS = (
    "pan_number",
    "aadhaar_number",
    "uan_number",
    "pf_number",
    "esi_number",
    "passport_number",
    "driving_license",
    "voter_id",
    "account_number",
)
_RECORD_FIELDS = (
    *_SENSITIVE_NUMBER_FIELDS,
    "passport_expiry",
    "bank_name",
    "account_holder_name",
    "ifsc_code",
    "branch_name",
    "father_or_spouse_name",
    "marital_status",
    "blood_group",
    "emergency_contact_name",
    "emergency_contact_relation",
    "emergency_contact_phone",
    "current_address",
    "permanent_address",
    "status",
    "submitted_at",
    "verified_at",
    "rejection_reason",
    "updated_at",
)


def mask_identifier(value: str | None, keep: int = 4) -> str | None:
    """'ABCDE1234F' -> '••••••234F'. Anything too short to hide is hidden entirely."""
    if not value:
        return value
    value = value.strip()
    if len(value) <= keep:
        return "•" * len(value)
    return "•" * (len(value) - keep) + value[-keep:]


def _kyc_full_access_permission(scope) -> str | None:
    """The permission that lets the caller see unmasked numbers and raw documents."""
    for permission in ("kyc.verify", "kyc.write"):
        if scope.has(permission):
            return permission
    return None


async def _log_access(
    session, tenant_id: UUID, user, employment_id: UUID, action: str, unmasked: bool
) -> None:
    if user.employment_id == employment_id:
        return  # your own record is not an access event
    session.add(
        KycAccessLog(
            tenant_id=tenant_id,
            id=uuid4(),
            actor_user_account_id=user.user_account_id,
            employment_id=employment_id,
            action=action,
            unmasked=unmasked,
        )
    )


async def _build_dossier(
    session, tenant_id: UUID, employment_id: UUID, *, mask: bool
) -> KycRecordResponse:
    rec = await _get_or_create_record(session, tenant_id, employment_id)
    meta = await _get_employee_meta(session, tenant_id, employment_id)

    docs_res = await session.execute(
        select(EmployeeKycDocument)
        .where(EmployeeKycDocument.tenant_id == tenant_id)
        .where(EmployeeKycDocument.employment_id == employment_id)
        .order_by(EmployeeKycDocument.uploaded_at.desc())  # type: ignore
    )
    docs = list(docs_res.scalars())

    fields = {name: getattr(rec, name) for name in _RECORD_FIELDS}
    if mask:
        for name in _SENSITIVE_NUMBER_FIELDS:
            fields[name] = mask_identifier(fields[name])
    return KycRecordResponse(
        version=rec.version,
        id=to_typed_id("kyc_record", rec.id),
        employment_id=to_typed_id("employment", rec.employment_id),
        employee_name=meta["employee_name"],
        employee_number=meta["employee_number"],
        department=meta["department"],
        designation=meta["designation"],
        documents=[_to_doc_response(d) for d in docs],
        completion_percentage=_calc_completion(rec, docs),
        **fields,
    )


async def _get_employee_meta(
    session: SessionDep, tenant_id: UUID, employment_id: UUID
) -> dict[str, str | None]:
    rows = await session.execute(
        text("""
            SELECT
                e.employee_number,
                p.legal_first_name || ' ' || p.legal_last_name AS employee_name,
                ou.name AS department,
                j.title AS designation,
                p.id AS person_id
            FROM employments e
            LEFT JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
            LEFT JOIN assignments a ON a.tenant_id = e.tenant_id AND a.employment_id = e.id AND
            (a.effective_to IS NULL OR a.effective_to > CURRENT_DATE) AND a.effective_from <=
            CURRENT_DATE
            LEFT JOIN org_units ou ON ou.tenant_id = a.tenant_id AND ou.id = a.org_unit_id
            LEFT JOIN jobs j ON j.tenant_id = a.tenant_id AND j.id = a.job_id
            WHERE e.tenant_id = CAST(:tid AS uuid)
              AND e.id = CAST(:eid AS uuid)
            LIMIT 1
        """),
        {"tid": str(tenant_id), "eid": str(employment_id)},
    )
    row = rows.first()
    if not row:
        return {
            "employee_number": None,
            "employee_name": None,
            "department": None,
            "designation": None,
            "person_id": None,
        }
    return {
        "employee_number": row[0],
        "employee_name": row[1],
        "department": row[2],
        "designation": row[3],
        "person_id": row[4],
    }


async def _get_or_create_record(
    session: SessionDep, tenant_id: UUID, employment_id: UUID
) -> EmployeeKycRecord:
    await lock_resource(session, tenant_id, f"kyc:{employment_id}")
    res = await session.execute(
        select(EmployeeKycRecord)
        .where(EmployeeKycRecord.tenant_id == tenant_id)
        .where(EmployeeKycRecord.employment_id == employment_id)
    )
    rec = res.scalars().first()
    if rec:
        return rec

    meta = await _get_employee_meta(session, tenant_id, employment_id)
    rec = EmployeeKycRecord(
        tenant_id=tenant_id,
        id=uuid4(),
        employment_id=employment_id,
        person_id=UUID(str(meta["person_id"])) if meta["person_id"] else None,
        status=KycStatus.NOT_SUBMITTED,
        updated_at=datetime.now(UTC),
    )
    session.add(rec)
    await session.flush()
    return rec


# ─── Employee Self-Service ───────────────────────────────────────────────────


@router.get("/me", response_model=KycRecordResponse, summary="Get own KYC record and documents")
async def get_my_kyc(
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
) -> KycRecordResponse:
    if not user.employment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current account does not have an associated employment record",
        )

    return await _build_dossier(session, tenant_id, user.employment_id, mask=False)


async def _assert_one_uan_per_person(session, tenant_id: UUID, employment_id: UUID, uan) -> None:
    """A UAN belongs to the person for life. A second employment must carry the same number,
    never a new one (EPFO creates a second UAN only when the first was not given)."""
    if not uan:
        return
    person_id = (
        await session.execute(
            text("SELECT person_id FROM employments WHERE tenant_id = :t AND id = :e"),
            {"t": tenant_id, "e": employment_id},
        )
    ).scalar()
    if person_id is None:
        return
    others = (
        (
            await session.execute(
                select(EmployeeKycRecord)
                .join(
                    Employment,
                    (col(Employment.tenant_id) == col(EmployeeKycRecord.tenant_id))
                    & (col(Employment.id) == col(EmployeeKycRecord.employment_id)),
                )
                .where(col(EmployeeKycRecord.tenant_id) == tenant_id)
                .where(col(Employment.person_id) == person_id)
                .where(col(EmployeeKycRecord.employment_id) != employment_id)
                .where(col(EmployeeKycRecord.uan_number).is_not(None))
            )
        )
        .scalars()
        .all()
    )
    for other in others:
        if other.uan_number and other.uan_number != uan:
            raise CodedHTTPException(
                409,
                "This person already has a UAN on file (ending "
                f"{other.uan_number[-4:]}) from another employment. A person keeps one UAN for "
                "life, so use that number instead of a new one.",
                "UAN_ALREADY_ASSIGNED",
            )


@router.patch("/me", response_model=KycRecordResponse, summary="Update own KYC details")
async def update_my_kyc(
    body: KycRecordUpdateRequest,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
) -> KycRecordResponse:
    if not user.employment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current account does not have an associated employment record",
        )

    rec = await _get_or_create_record(session, tenant_id, user.employment_id)

    # Update fields provided in request
    await require_version(session, rec, body.version)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    await _assert_one_uan_per_person(
        session, tenant_id, user.employment_id, changes.get("uan_number")
    )
    for field, val in changes.items():
        setattr(rec, field, val)

    _invalidate_verification(rec)

    rec.updated_at = datetime.now(UTC)
    rec.updated_by = user.user_account_id
    session.add(rec)
    await session.flush()

    return await get_my_kyc(user, tenant_id, session)


@router.post(
    "/me/submit", response_model=KycRecordResponse, summary="Submit own KYC for verification"
)
async def submit_my_kyc(
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
) -> KycRecordResponse:
    if not user.employment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current account does not have an associated employment record",
        )

    rec = await _get_or_create_record(session, tenant_id, user.employment_id)
    rec.status = KycStatus.SUBMITTED
    rec.submitted_at = datetime.now(UTC)
    rec.updated_at = datetime.now(UTC)
    rec.updated_by = user.user_account_id
    rec.version += 1
    session.add(rec)
    await session.flush()

    return await get_my_kyc(user, tenant_id, session)


@router.post(
    "/me/documents",
    response_model=KycDocumentResponse,
    summary="Upload a KYC document for yourself",
)
async def upload_my_document(
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    file: UploadFile = File(...),
    document_type: str = Form(...),
    document_title: str = Form(...),
    document_number: str | None = Form(None, max_length=100),
) -> KycDocumentResponse:
    if not user.employment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current account does not have an associated employment record",
        )

    return await _save_uploaded_doc(
        session=session,
        tenant_id=tenant_id,
        employment_id=user.employment_id,
        uploaded_by=user.user_account_id,
        file=file,
        document_type=document_type,
        document_title=document_title,
        document_number=document_number,
    )


# ─── HR & Admin Endpoints ────────────────────────────────────────────────────


@router.get("/summary", response_model=KycSummaryStats, summary="Overall KYC metrics for HR")
async def get_kyc_summary(
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> KycSummaryStats:
    scope = scope.for_permission("kyc.read")
    flt, params = scope.employment_filter_sql("e")

    query = text(f"""
        SELECT
            COUNT(e.id) AS total,
            COUNT(k.id) FILTER (WHERE k.status = 'VERIFIED') AS verified,
            COUNT(k.id) FILTER (WHERE k.status = 'SUBMITTED') AS pending_review,
            COUNT(e.id) FILTER (WHERE k.id IS NULL OR k.status IN ('NOT_SUBMITTED', 'DRAFT',
            'ACTION_REQUIRED')) AS incomplete,
            COUNT(k.id) FILTER (WHERE k.status = 'REJECTED') AS rejected
        FROM employments e
        LEFT JOIN employee_kyc_records k
            ON k.tenant_id = e.tenant_id AND k.employment_id = e.id
        WHERE e.tenant_id = CAST(:tid AS uuid)
          AND e.archived_at IS NULL
          {flt}
    """)
    bind_params = {"tid": str(tenant_id), **params}
    res = await session.execute(query, bind_params)
    row = res.first()
    if not row:
        return KycSummaryStats(
            total_employees=0,
            verified_count=0,
            pending_verification_count=0,
            incomplete_count=0,
            rejected_count=0,
        )

    return KycSummaryStats(
        total_employees=row[0] or 0,
        verified_count=row[1] or 0,
        pending_verification_count=row[2] or 0,
        incomplete_count=row[3] or 0,
        rejected_count=row[4] or 0,
    )


@router.get(
    "/employees",
    response_model=list[KycEmployeeListItem],
    summary="List employee KYC statuses for HR",
)
async def list_employees_kyc(
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    status_filter: str | None = Query(None, alias="status"),
    search: str | None = Query(None),
    limit: int = Query(100, le=500),
) -> list[KycEmployeeListItem]:
    scope = scope.for_permission("kyc.read")
    flt, params = scope.employment_filter_sql("e")

    extra_clauses = []
    bind_params = {"tid": str(tenant_id), **params}

    if status_filter:
        if status_filter == "INCOMPLETE":
            extra_clauses.append(
                "AND (k.status IS NULL "
                "OR k.status IN ('NOT_SUBMITTED', 'DRAFT', 'ACTION_REQUIRED'))"
            )
        else:
            extra_clauses.append("AND k.status = :status_filter")
            bind_params["status_filter"] = status_filter

    if search:
        extra_clauses.append("""
            AND (
                LOWER(e.employee_number) LIKE LOWER(:search)
                OR LOWER(p.legal_first_name || ' ' || p.legal_last_name) LIKE LOWER(:search)
            )
        """)
        bind_params["search"] = f"%{search}%"

    extra_sql = " ".join(extra_clauses)

    query = text(f"""
        SELECT
            e.id AS employment_id,
            e.employee_number,
            p.legal_first_name || ' ' || p.legal_last_name AS employee_name,
            ou.name AS department,
            j.title AS designation,
            COALESCE(k.status, 'NOT_SUBMITTED') AS kyc_status,
            COALESCE(k.updated_at, e.recorded_at) AS updated_at,
            (SELECT COUNT(*) FROM employee_kyc_documents d WHERE d.tenant_id = e.tenant_id AND
            d.employment_id = e.id) AS docs_count,
            (SELECT COUNT(*) FROM employee_kyc_documents d WHERE d.tenant_id = e.tenant_id AND
            d.employment_id = e.id AND d.status = 'VERIFIED') AS verified_docs_count,
            k.pan_number, k.aadhaar_number, k.bank_name, k.account_number, k.ifsc_code,
            k.current_address, k.emergency_contact_name, k.emergency_contact_phone
        FROM employments e
        JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
        LEFT JOIN assignments a ON a.tenant_id = e.tenant_id AND a.employment_id = e.id AND
        (a.effective_to IS NULL OR a.effective_to > CURRENT_DATE) AND a.effective_from <=
        CURRENT_DATE
        LEFT JOIN org_units ou ON ou.tenant_id = a.tenant_id AND ou.id = a.org_unit_id
        LEFT JOIN jobs j ON j.tenant_id = a.tenant_id AND j.id = a.job_id
        LEFT JOIN employee_kyc_records k ON k.tenant_id = e.tenant_id AND k.employment_id = e.id
        WHERE e.tenant_id = CAST(:tid AS uuid)
          AND e.archived_at IS NULL
          {flt}
          {extra_sql}
        ORDER BY
            CASE WHEN COALESCE(k.status, 'NOT_SUBMITTED') = 'SUBMITTED' THEN 0
                 WHEN COALESCE(k.status, 'NOT_SUBMITTED') = 'REJECTED' THEN 1
                 WHEN COALESCE(k.status, 'NOT_SUBMITTED') IN ('DRAFT', 'NOT_SUBMITTED') THEN 2
                 ELSE 3 END,
            employee_name ASC
        LIMIT :limit
    """)
    bind_params["limit"] = limit

    rows = await session.execute(query, bind_params)
    items = []
    for r in rows:
        # compute simple completion
        score = 0
        if r[9] and len(str(r[9]).strip()) >= 5:
            score += 1
        if r[10] and len(str(r[10]).strip()) >= 4:
            score += 1
        if r[11] and r[12] and r[13]:
            score += 1
        if r[14]:
            score += 1
        if r[15] and r[16]:
            score += 1
        docs_count = r[7] or 0
        if docs_count >= 1:
            score += 1
        if docs_count >= 2:
            score += 1
        if docs_count >= 3:
            score += 1
        comp = min(100, int((score / 8) * 100))

        items.append(
            KycEmployeeListItem(
                employment_id=to_typed_id("employment", r[0]),
                employee_number=r[1],
                employee_name=r[2],
                department=r[3],
                designation=r[4],
                kyc_status=r[5],
                updated_at=r[6],
                documents_count=docs_count,
                verified_documents_count=r[8] or 0,
                completion_percentage=comp,
            )
        )

    return items


@router.get(
    "/statutory",
    response_model=list[StatutoryRecordItem],
    summary="List employee PF, UAN, and ESIC numbers for HR",
)
async def list_statutory_records(
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> list[StatutoryRecordItem]:
    """Return UAN, PF, and ESIC numbers for all visible employees."""
    kyc_scope = scope.for_permission("kyc.read")
    flt, params = kyc_scope.employment_filter_sql("e")
    rows = await session.execute(
        text(f"""
            SELECT
                e.id AS employment_id,
                e.employee_number,
                p.legal_first_name || ' ' || p.legal_last_name AS employee_name,
                ou.name AS department,
                j.title AS designation
            FROM employments e
            JOIN persons p ON p.tenant_id = e.tenant_id AND p.id = e.person_id
            LEFT JOIN assignments a ON a.tenant_id = e.tenant_id AND a.employment_id = e.id
              AND (a.effective_to IS NULL OR a.effective_to > CURRENT_DATE)
              AND a.effective_from <= CURRENT_DATE
            LEFT JOIN org_units ou ON ou.tenant_id = a.tenant_id AND ou.id = a.org_unit_id
            LEFT JOIN jobs j ON j.tenant_id = a.tenant_id AND j.id = a.job_id
            WHERE e.tenant_id = CAST(:tid AS uuid)
              AND e.archived_at IS NULL
              {flt}
            ORDER BY employee_name ASC
        """),
        {"tid": str(tenant_id), **params},
    )
    emp_rows = rows.all()
    kyc_records = (
        await session.execute(
            select(EmployeeKycRecord).where(EmployeeKycRecord.tenant_id == tenant_id)
        )
    ).scalars().all()
    by_emp = {rec.employment_id: rec for rec in kyc_records}
    return [
        StatutoryRecordItem(
            employment_id=to_typed_id("employment", r[0]),
            employee_number=r[1],
            employee_name=r[2],
            department=r[3],
            designation=r[4],
            uan_number=by_emp[r[0]].uan_number if r[0] in by_emp else None,
            pf_number=by_emp[r[0]].pf_number if r[0] in by_emp else None,
            esi_number=by_emp[r[0]].esi_number if r[0] in by_emp else None,
            kyc_status=by_emp[r[0]].status if r[0] in by_emp else KycStatus.NOT_SUBMITTED,
            version=by_emp[r[0]].version if r[0] in by_emp else 0,
        )
        for r in emp_rows
    ]


@router.get(
    "/employees/{employment_id}",
    response_model=KycRecordResponse,
    summary="HR view of employee KYC dossier",
)
async def get_employee_kyc(
    employment_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> KycRecordResponse:
    emp_uuid = to_uuid(employment_id)
    full_access = _kyc_full_access_permission(scope) is not None
    await authorize_employment(session, tenant_id, scope.for_permission("kyc.read"), emp_uuid)
    await _log_access(session, tenant_id, user, emp_uuid, "VIEW_DOSSIER", unmasked=full_access)
    return await _build_dossier(session, tenant_id, emp_uuid, mask=not full_access)


@router.get(
    "/employees/{employment_id}/access-log",
    response_model=list[KycAccessLogEntry],
    summary="Who has opened this employee's KYC dossier or documents",
)
async def get_employee_kyc_access_log(
    employment_id: str,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    limit: int = Query(100, le=500),
) -> list[KycAccessLogEntry]:
    emp_uuid = to_uuid(employment_id)
    scope = scope.for_permission("kyc.verify")
    await authorize_employment(session, tenant_id, scope, emp_uuid)
    rows = await session.execute(
        text("""
            SELECT COALESCE(ua.email, ua.employee_code) AS actor, l.action, l.unmasked,
                   l.occurred_at
            FROM kyc_access_log l
            LEFT JOIN user_accounts ua
              ON ua.tenant_id = l.tenant_id AND ua.id = l.actor_user_account_id
            WHERE l.tenant_id = CAST(:tid AS uuid) AND l.employment_id = CAST(:eid AS uuid)
            ORDER BY l.occurred_at DESC
            LIMIT :limit
        """),
        {"tid": str(tenant_id), "eid": str(emp_uuid), "limit": limit},
    )
    return [KycAccessLogEntry(**r) for r in rows.mappings()]


@router.patch(
    "/employees/{employment_id}",
    response_model=KycRecordResponse,
    summary="HR edit employee KYC details",
)
async def update_employee_kyc(
    employment_id: str,
    body: KycRecordUpdateRequest,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> KycRecordResponse:
    emp_uuid = to_uuid(employment_id)
    scope = scope.for_permission("kyc.write")
    await authorize_employment(session, tenant_id, scope, emp_uuid)
    if not (scope.has("kyc.write") or scope.has("people.write")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing kyc.write permission"
        )

    rec = await _get_or_create_record(session, tenant_id, emp_uuid)
    await require_version(session, rec, body.version)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    await _assert_one_uan_per_person(session, tenant_id, emp_uuid, changes.get("uan_number"))
    for field, val in changes.items():
        setattr(rec, field, val)

    _invalidate_verification(rec)
    rec.updated_at = datetime.now(UTC)
    rec.updated_by = user.user_account_id
    session.add(rec)
    await session.flush()

    return await get_employee_kyc(employment_id, user, tenant_id, session, scope)


@router.post(
    "/employees/{employment_id}/documents",
    response_model=KycDocumentResponse,
    summary="HR upload document for employee",
)
async def upload_employee_document(
    employment_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    file: UploadFile = File(...),
    document_type: str = Form(...),
    document_title: str = Form(...),
    document_number: str | None = Form(None, max_length=100),
) -> KycDocumentResponse:
    emp_uuid = to_uuid(employment_id)
    scope = scope.for_permission("kyc.write")
    await authorize_employment(session, tenant_id, scope, emp_uuid)
    if not (scope.has("kyc.write") or scope.has("people.write")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing kyc.write permission"
        )

    return await _save_uploaded_doc(
        session=session,
        tenant_id=tenant_id,
        employment_id=emp_uuid,
        uploaded_by=user.user_account_id,
        file=file,
        document_type=document_type,
        document_title=document_title,
        document_number=document_number,
    )


@router.patch(
    "/documents/{document_id}/verify",
    response_model=KycDocumentResponse,
    summary="HR verify or reject a document",
)
async def verify_document(
    document_id: str,
    body: VerifyDocumentRequest,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> KycDocumentResponse:
    doc_uuid = to_uuid(document_id)
    res = await session.execute(
        select(EmployeeKycDocument)
        .where(EmployeeKycDocument.tenant_id == tenant_id)
        .where(EmployeeKycDocument.id == doc_uuid)
    )
    doc = res.scalars().first()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    scope = scope.for_permission("kyc.verify")
    await authorize_employment(session, tenant_id, scope, doc.employment_id)
    if not (scope.has("kyc.verify") or scope.has("people.write")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing kyc.verify permission"
        )

    if body.status not in (DocumentStatus.VERIFIED, DocumentStatus.REJECTED):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid status; must be VERIFIED or REJECTED",
        )

    doc.status = body.status
    doc.rejection_reason = body.rejection_reason if body.status == DocumentStatus.REJECTED else None
    if body.comments:
        doc.comments = body.comments
    doc.verified_by = user.user_account_id
    doc.verified_at = datetime.now(UTC)
    doc.version += 1
    session.add(doc)
    await session.flush()

    return _to_doc_response(doc)


@router.post(
    "/employees/{employment_id}/verify",
    response_model=KycRecordResponse,
    summary="HR overall verify or reject KYC",
)
async def verify_overall_kyc(
    employment_id: str,
    body: VerifyOverallKycRequest,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> KycRecordResponse:
    emp_uuid = to_uuid(employment_id)
    scope = scope.for_permission("kyc.verify")
    await authorize_employment(session, tenant_id, scope, emp_uuid)
    if not (scope.has("kyc.verify") or scope.has("people.write")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Missing kyc.verify permission"
        )

    if body.status not in (KycStatus.VERIFIED, KycStatus.REJECTED, KycStatus.ACTION_REQUIRED):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid status")

    rec = await _get_or_create_record(session, tenant_id, emp_uuid)
    rec.status = body.status
    if body.status == KycStatus.VERIFIED:
        rec.verified_at = datetime.now(UTC)
        rec.verified_by = user.user_account_id
        rec.rejection_reason = None
    else:
        rec.rejection_reason = body.rejection_reason
        rec.verified_at = None
        rec.verified_by = user.user_account_id

    rec.updated_at = datetime.now(UTC)
    rec.updated_by = user.user_account_id
    rec.version += 1
    session.add(rec)
    await session.flush()

    return await get_employee_kyc(employment_id, user, tenant_id, session, scope)


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a KYC document",
)
async def delete_document(
    document_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> None:
    doc_uuid = to_uuid(document_id)
    res = await session.execute(
        select(EmployeeKycDocument)
        .where(EmployeeKycDocument.tenant_id == tenant_id)
        .where(EmployeeKycDocument.id == doc_uuid)
    )
    doc = res.scalars().first()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    is_self = user.employment_id == doc.employment_id
    if is_self:
        # Employee can delete if not verified
        if doc.status == DocumentStatus.VERIFIED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot delete verified document. Contact HR.",
            )
    else:
        # HR can delete
        scope = scope.for_permission("kyc.write")
        await authorize_employment(session, tenant_id, scope, doc.employment_id)
        if not (scope.has("kyc.write") or scope.has("people.write")):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Missing permission to delete document",
            )

    # Delete only after commit, so rollback cannot leave metadata pointing at a removed file.
    session.info.setdefault("delete_files", []).append(doc.storage_path)
    if doc.document_type == photo.PHOTO_TYPE:
        session.info["delete_files"].append(photo.thumbnail_ref(tenant_id, doc.id))
        session.info["delete_files"].append(photo.large_ref(tenant_id, doc.id))
    rec = await _get_or_create_record(session, tenant_id, doc.employment_id)
    _invalidate_verification(rec)
    session.add(rec)

    await session.delete(doc)
    await session.flush()


# ─── File Download & Preview ──────────────────────────────────────────────────


@router.get("/documents/{document_id}/download", summary="Download document file")
async def download_document(
    document_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
):
    return await _serve_doc_file(document_id, user, tenant_id, session, scope, inline=False)


@router.get("/documents/{document_id}/preview", summary="Preview document file inline")
async def preview_document(
    document_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
):
    return await _serve_doc_file(document_id, user, tenant_id, session, scope, inline=True)


NO_STORE = {"Cache-Control": "no-store"}


async def _authorize_photo_change(session, tenant_id, user, scope, emp_uuid) -> None:
    """Your own photo, or HR's (the same rule as uploading someone's documents)."""
    if user.employment_id == emp_uuid:
        return
    write = scope.for_permission("kyc.write")
    await authorize_employment(session, tenant_id, write, emp_uuid)
    if not (write.has("kyc.write") or write.has("people.write")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing kyc.write permission")


async def _photo_documents(session, tenant_id, emp_uuid):
    return (
        (
            await session.execute(
                select(EmployeeKycDocument)
                .where(EmployeeKycDocument.tenant_id == tenant_id)
                .where(EmployeeKycDocument.employment_id == emp_uuid)
                .where(EmployeeKycDocument.document_type == photo.PHOTO_TYPE)
            )
        )
        .scalars()
        .all()
    )


async def _remove_photo_documents(session, tenant_id, documents) -> None:
    for doc in documents:
        # Files go only after the commit, so a rollback cannot leave a row without its file.
        session.info.setdefault("delete_files", []).append(doc.storage_path)
        session.info["delete_files"].append(photo.thumbnail_ref(tenant_id, doc.id))
        session.info["delete_files"].append(photo.large_ref(tenant_id, doc.id))
        await session.delete(doc)


@router.put(
    "/employees/{employment_id}/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Set or replace a person's profile photo",
)
async def set_employee_photo(
    employment_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    file: UploadFile = File(...),
) -> Response:
    emp_uuid = to_uuid(employment_id)
    await _authorize_photo_change(session, tenant_id, user, scope, emp_uuid)
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "The photo exceeds the upload limit")
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif content.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    else:
        raise HTTPException(415, "A profile photo must be a PNG or JPEG image")
    if await run_in_threadpool(photo.make_thumbnail, content) is None:
        raise HTTPException(422, "That image could not be read; try another photo")

    await lock_resource(session, tenant_id, f"kyc-photo:{emp_uuid}")
    existing = await _photo_documents(session, tenant_id, emp_uuid)
    await _remove_photo_documents(session, tenant_id, existing)
    doc_id = uuid4()
    name = _clean_filename(file.filename or f"photo_{doc_id}")
    ref = await run_in_threadpool(document_store.save, f"kyc/{tenant_id}/{doc_id}_{name}", content)
    session.info.setdefault("created_files", []).append(ref)
    session.add(
        EmployeeKycDocument(
            tenant_id=tenant_id,
            id=doc_id,
            employment_id=emp_uuid,
            document_type=photo.PHOTO_TYPE,
            document_title="Profile photo",
            file_name=name,
            file_size=len(content),
            mime_type=mime,
            storage_path=ref,
            status=DocumentStatus.PENDING,
            uploaded_by=user.user_account_id,
            uploaded_at=datetime.now(UTC),
        )
    )
    await session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


@router.delete(
    "/employees/{employment_id}/photo",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a person's profile photo",
)
async def remove_employee_photo(
    employment_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
) -> Response:
    emp_uuid = to_uuid(employment_id)
    await _authorize_photo_change(session, tenant_id, user, scope, emp_uuid)
    await lock_resource(session, tenant_id, f"kyc-photo:{emp_uuid}")
    existing = await _photo_documents(session, tenant_id, emp_uuid)
    await _remove_photo_documents(session, tenant_id, existing)
    await session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


def _no_photo() -> Response:
    """Not an error: most people simply have no photo, and the app shows initials."""
    return Response(
        status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "private, max-age=60"}
    )


@router.get(
    "/employees/{employment_id}/photo",
    summary="A person's profile photo (small)",
    responses={204: {"description": "No photo"}, 304: {"description": "Unchanged"}},
)
async def employee_photo(
    employment_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    if_none_match: str | None = Header(default=None),
    size: Literal["small", "large"] = Query(default="small"),
) -> Response:
    emp_uuid = to_uuid(employment_id)
    if user.employment_id != emp_uuid:
        # The face on a profile is what colleagues already see; the identity scans are not
        # served here (only the PHOTO type, as a small JPEG) and need kyc access elsewhere.
        readable = scope.for_permission("people.read")
        await authorize_employment(session, tenant_id, readable, emp_uuid)
    doc = (
        (
            await session.execute(
                select(EmployeeKycDocument)
                .where(EmployeeKycDocument.tenant_id == tenant_id)
                .where(EmployeeKycDocument.employment_id == emp_uuid)
                .where(EmployeeKycDocument.document_type == photo.PHOTO_TYPE)
                .where(EmployeeKycDocument.status != DocumentStatus.REJECTED)
                .order_by(col(EmployeeKycDocument.uploaded_at).desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if doc is None:
        return _no_photo()
    etag = f'"{doc.id}"' if size == "small" else f'"{doc.id}-large"'
    headers = {
        "Cache-Control": "private, max-age=300",
        "ETag": etag,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    }
    if if_none_match == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    large = size == "large"
    ref = (photo.large_ref if large else photo.thumbnail_ref)(tenant_id, doc.id)
    thumb: bytes | None
    try:
        thumb = await run_in_threadpool(document_store.load, ref)
    except document_store.DocumentMissing:
        try:
            original = await run_in_threadpool(document_store.load, doc.storage_path)
        except document_store.DocumentMissing:
            return _no_photo()
        render = photo.make_large if large else photo.make_thumbnail
        thumb = await run_in_threadpool(render, original)
        if thumb is None:
            return _no_photo()
        key = ref[len(document_store.REF_PREFIX) :]
        await run_in_threadpool(document_store.save, key, thumb)
    content = thumb
    return Response(content=content, media_type="image/jpeg", headers=headers)


async def _serve_doc_file(
    document_id: str,
    user: CurrentUser,
    tenant_id: TenantDep,
    session: SessionDep,
    scope: ScopeDep,
    inline: bool,
):
    doc_uuid = to_uuid(document_id)
    res = await session.execute(
        select(EmployeeKycDocument)
        .where(EmployeeKycDocument.tenant_id == tenant_id)
        .where(EmployeeKycDocument.id == doc_uuid)
    )
    doc = res.scalars().first()
    if not doc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    is_self = user.employment_id == doc.employment_id
    if not is_self:
        # A scan of an Aadhaar or PAN card shows exactly the numbers masked in the
        # dossier, so it takes the same permission as seeing them unmasked.
        permission = _kyc_full_access_permission(scope)
        if permission is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Missing permission: kyc.verify or kyc.write"
            )
        await authorize_employment(
            session, tenant_id, scope.for_permission(permission), doc.employment_id
        )
        await _log_access(
            session,
            tenant_id,
            user,
            doc.employment_id,
            "VIEW_DOCUMENT" if inline else "DOWNLOAD_DOCUMENT",
            unmasked=True,
        )

    try:
        content = await run_in_threadpool(document_store.load, doc.storage_path)
    except document_store.DocumentMissing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="File content not found on server"
        ) from None

    disp = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type=doc.mime_type or "application/octet-stream",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'{disp}; filename="{doc.file_name}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox",
        },
    )


# ─── Upload Helper ────────────────────────────────────────────────────────────


async def _save_uploaded_doc(
    session: SessionDep,
    tenant_id: UUID,
    employment_id: UUID,
    uploaded_by: UUID | None,
    file: UploadFile,
    document_type: str,
    document_title: str,
    document_number: str | None,
) -> KycDocumentResponse:
    doc_id = uuid4()
    clean_name = _clean_filename(file.filename or f"doc_{doc_id}")

    from hrms.modules.kyc.models import DocumentType

    if document_type not in {t.value for t in DocumentType}:
        raise HTTPException(422, "Unknown document type")
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, "Document exceeds the upload limit")
    if content.startswith(b"%PDF-"):
        mime = "application/pdf"
    elif content.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif content.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    else:
        raise HTTPException(415, "Only PDF, PNG and JPEG documents are supported")
    file_size = len(content)
    # Encrypted before it is stored (core/document_store.py); removed again if the
    # transaction rolls back (database._finish_files).
    ref = await run_in_threadpool(
        document_store.save, f"kyc/{tenant_id}/{doc_id}_{clean_name}", content
    )
    session.info.setdefault("created_files", []).append(ref)

    doc = EmployeeKycDocument(
        tenant_id=tenant_id,
        id=doc_id,
        employment_id=employment_id,
        document_type=document_type,
        document_title=document_title,
        document_number=document_number,
        file_name=clean_name,
        file_size=file_size,
        mime_type=mime,
        storage_path=ref,
        status=DocumentStatus.PENDING,
        uploaded_by=uploaded_by,
        uploaded_at=datetime.now(UTC),
    )
    session.add(doc)

    rec = await _get_or_create_record(session, tenant_id, employment_id)
    _invalidate_verification(rec)
    session.add(rec)

    await session.flush()
    return _to_doc_response(doc)


def _invalidate_verification(rec):
    rec.status = KycStatus.DRAFT
    rec.verified_at = None
    rec.verified_by = None
    rec.rejection_reason = None
    rec.submitted_at = None
