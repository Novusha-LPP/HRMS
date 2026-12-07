"""One exit case per resignation (migration 0079). Clearance, interview and F&F live on the row."""

import enum
from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class ExitCaseStatus(enum.StrEnum):
    SUBMITTED = "SUBMITTED"
    NOTICE = "NOTICE"
    CLEARANCE = "CLEARANCE"
    FNF_PENDING = "FNF_PENDING"
    COMPLETED = "COMPLETED"


class ClearanceCategory(enum.StrEnum):
    DEPARTMENT = "DEPARTMENT"
    IT = "IT"
    ADMIN = "ADMIN"
    ACCOUNTS = "ACCOUNTS"
    HR = "HR"


class ClearanceStatus(enum.StrEnum):
    PENDING = "PENDING"
    CLEARED = "CLEARED"
    EXCEPTION = "EXCEPTION"


class FnfStatus(enum.StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"


class ExitCase(SQLModel, table=True):
    __tablename__ = "exit_cases"

    tenant_id: UUID = Field(primary_key=True)
    id: UUID = Field(primary_key=True)
    employment_id: UUID = Field(index=True)
    resignation_date: date
    notice_period_days: int
    expected_lwd: date
    approved_lwd: date | None = Field(default=None)
    reason: str | None = Field(default=None, max_length=500)
    status: str = Field(default=ExitCaseStatus.SUBMITTED, max_length=20)
    rehire_eligible: bool = Field(default=False)
    exception_reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    clearance_items: list = Field(
        default_factory=list,
        sa_column=Column("clearance_items", JSONB, nullable=False),
    )
    interview_reason_for_leaving: str | None = Field(default=None, max_length=2000)
    interview_feedback: str | None = Field(default=None, max_length=2000)
    interview_suggestions: str | None = Field(default=None, max_length=2000)
    interview_recommend_company: bool = Field(default=False)
    fnf_status: str = Field(default=FnfStatus.PENDING, max_length=20)
    fnf_remarks: str | None = Field(default=None, max_length=2000)
    relieving_letter_doc_id: str | None = Field(default=None, max_length=500)
    experience_letter_doc_id: str | None = Field(default=None, max_length=500)
    created_by: UUID | None = Field(default=None)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), nullable=False)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC), nullable=False)
    version: int = Field(default=0)
