"""Exit management: one exit_cases row holds the checklist, interview and F&F.

Revision ID: 0079
Revises: 0078
"""

from alembic import op

from hrms.db import migration_kit as kit

revision = "0079"
down_revision = "0078"
branch_labels = None
depends_on = None

CASE_STATUS = ("SUBMITTED", "NOTICE", "CLEARANCE", "FNF_PENDING", "COMPLETED")
FNF_STATUS = ("PENDING", "IN_PROGRESS", "COMPLETED")


def upgrade() -> None:
    for sql in kit.tenant_table(
        "exit_cases",
        """
        employment_id uuid NOT NULL,
        resignation_date date NOT NULL,
        notice_period_days integer NOT NULL,
        expected_lwd date NOT NULL,
        approved_lwd date,
        reason varchar(500),
        status varchar(20) NOT NULL,
        rehire_eligible boolean NOT NULL DEFAULT false,
        exception_reason varchar(500),
        notes varchar(2000),
        clearance_items jsonb NOT NULL DEFAULT '[]'::jsonb,
        interview_reason_for_leaving varchar(2000),
        interview_feedback varchar(2000),
        interview_suggestions varchar(2000),
        interview_recommend_company boolean NOT NULL DEFAULT false,
        fnf_status varchar(20) NOT NULL DEFAULT 'PENDING',
        fnf_remarks varchar(2000),
        relieving_letter_doc_id varchar(500),
        experience_letter_doc_id varchar(500),
        created_by uuid,
        created_at timestamptz NOT NULL,
        updated_at timestamptz NOT NULL,
        version integer NOT NULL DEFAULT 0
        """,
        comment="A resignation, its clearance checklist, interview and full-and-final.",
        references={"employment_id": "employments", "created_by": "user_accounts"},
    ):
        op.execute(sql)
    for sql in kit.add_check(
        "exit_cases", "ck_exit_cases_status", kit.check_in("status", CASE_STATUS)
    ):
        op.execute(sql)
    for sql in kit.add_check(
        "exit_cases", "ck_exit_cases_fnf_status", kit.check_in("fnf_status", FNF_STATUS)
    ):
        op.execute(sql)
    for sql in kit.add_check(
        "exit_cases",
        "ck_exit_cases_notice_days",
        "notice_period_days >= 0 AND notice_period_days <= 365",
    ):
        op.execute(sql)
    op.execute(
        kit.index(
            "exit_cases",
            ["tenant_id", "employment_id"],
            unique=True,
            where="status <> 'COMPLETED'",
            name="uq_exit_cases_one_open",
        )
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fnf_settlements")
    op.execute("DROP TABLE IF EXISTS exit_interviews")
    op.execute("DROP TABLE IF EXISTS exit_clearance_items")
    op.execute("DROP TABLE IF EXISTS exit_cases")
