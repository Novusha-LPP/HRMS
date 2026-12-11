"""Employee lifecycle dates, policies and milestones.

Expand only:

- employments gains the dates the board counts from (probation end, confirmation, contract end,
  next increment). Existing rows stay NULL until the next hire, confirmation or renewal;
- personnel action types gain INCREMENT and CONTRACT_RENEWAL;
- lifecycle_policies: probation length, increment cycle and reminder offsets, per company and
  worker type (both optional, so one row can cover every company);
- lifecycle_milestones: one dated event per employee. At most one open row (upcoming, due soon
  or overdue) per employee and event; completed and exception rows stay as history;
- reminder triggers gain the four lifecycle dates.

Revision ID: 0078
Revises: 0077
"""

from alembic import op

from hrms.db import migration_kit as kit

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None

OLD_ACTIONS = (
    "HIRE",
    "TRANSFER",
    "PROMOTION",
    "DEMOTION",
    "CONFIRM",
    "EXTEND_PROBATION",
    "PLACE_ON_NOTICE",
    "REHIRE",
    "SEPARATION",
    "CHANGE_MANAGER",
    "CHANGE_GRADE",
    "CHANGE_COST_CENTRE",
    "CHANGE_JOB",
)
NEW_ACTIONS = (*OLD_ACTIONS, "INCREMENT", "CONTRACT_RENEWAL")

OLD_TRIGGERS = ("BIRTHDAY", "WORK_ANNIVERSARY", "NEW_JOINER", "EXIT")
NEW_TRIGGERS = (
    *OLD_TRIGGERS,
    "PROBATION_DUE",
    "CONFIRMATION_DUE",
    "INCREMENT_DUE",
    "CONTRACT_EXPIRY",
)

MILESTONE_KINDS = ("PROBATION", "CONFIRMATION", "INCREMENT", "PROMOTION", "CONTRACT_RENEWAL")
MILESTONE_STATUSES = ("UPCOMING", "DUE_SOON", "OVERDUE", "COMPLETED", "EXCEPTION")


def upgrade() -> None:
    op.execute("ALTER TABLE employments ADD COLUMN probation_end_date date")
    op.execute("ALTER TABLE employments ADD COLUMN confirmation_date date")
    op.execute("ALTER TABLE employments ADD COLUMN contract_end_date date")
    op.execute("ALTER TABLE employments ADD COLUMN next_increment_date date")

    op.execute("ALTER TABLE personnel_actions DROP CONSTRAINT ck_personnel_actions_type")
    for sql in kit.add_check(
        "personnel_actions", "ck_personnel_actions_type", kit.check_in("type", NEW_ACTIONS)
    ):
        op.execute(sql)

    for sql in kit.tenant_table(
        "lifecycle_policies",
        """
        legal_entity_id uuid,
        employee_type varchar(50),
        probation_days integer NOT NULL DEFAULT 180,
        increment_cycle_months integer NOT NULL DEFAULT 12,
        reminder_offsets smallint[] NOT NULL DEFAULT '{30,15,7}',
        version integer NOT NULL DEFAULT 0,
        created_by uuid,
        updated_by uuid,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_lifecycle_policies_probation CHECK (probation_days BETWEEN 1 AND 730),
        CONSTRAINT ck_lifecycle_policies_cycle CHECK (increment_cycle_months BETWEEN 1 AND 60),
        CONSTRAINT ck_lifecycle_policies_offsets CHECK (
            cardinality(reminder_offsets) BETWEEN 1 AND 8)
        """,
        comment=(
            "How long probation lasts, how often pay is reviewed, and how many days ahead to "
            "remind, for one company and worker type. A blank company or type means all of them."
        ),
        references={
            "legal_entity_id": "legal_entities",
            "created_by": "user_accounts",
            "updated_by": "user_accounts",
        },
    ):
        op.execute(sql)
    op.execute(
        "CREATE UNIQUE INDEX uq_lifecycle_policies_scope ON lifecycle_policies "
        "(tenant_id, COALESCE(legal_entity_id, '00000000-0000-0000-0000-000000000000'), "
        "COALESCE(employee_type, ''))"
    )

    for sql in kit.tenant_table(
        "lifecycle_milestones",
        f"""
        employment_id uuid NOT NULL,
        kind varchar(30) NOT NULL,
        due_date date NOT NULL,
        status varchar(20) NOT NULL,
        owner_user_id uuid,
        personnel_action_id uuid,
        exception_reason varchar(500),
        completed_at timestamptz,
        recorded_at timestamptz NOT NULL DEFAULT now(),
        version integer NOT NULL DEFAULT 0,
        CONSTRAINT ck_lifecycle_milestones_kind CHECK ({kit.check_in("kind", MILESTONE_KINDS)}),
        CONSTRAINT ck_lifecycle_milestones_status
            CHECK ({kit.check_in("status", MILESTONE_STATUSES)})
        """,
        comment=(
            "A dated lifecycle event for one employment. An open event stays on the board, "
            "including after its date, until it is completed or marked as an exception."
        ),
        references={
            "employment_id": "employments",
            "owner_user_id": "user_accounts",
            "personnel_action_id": "personnel_actions",
        },
    ):
        op.execute(sql)
    op.execute(
        "CREATE UNIQUE INDEX uq_lifecycle_milestones_open ON lifecycle_milestones "
        "(tenant_id, kind, employment_id) "
        "WHERE status IN ('UPCOMING', 'DUE_SOON', 'OVERDUE')"
    )
    op.execute(kit.index("lifecycle_milestones", ["tenant_id", "due_date"]))

    op.execute("ALTER TABLE reminder_rules DROP CONSTRAINT ck_reminder_rules_trigger")
    for sql in kit.add_check(
        "reminder_rules", "ck_reminder_rules_trigger", kit.check_in("trigger", NEW_TRIGGERS)
    ):
        op.execute(sql)


def downgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (
            SELECT 1 FROM personnel_actions WHERE type IN ('INCREMENT', 'CONTRACT_RENEWAL')
          ) OR EXISTS (
            SELECT 1 FROM reminder_rules
            WHERE trigger IN (
              'PROBATION_DUE', 'CONFIRMATION_DUE', 'INCREMENT_DUE', 'CONTRACT_EXPIRY'
            )
          ) THEN
            RAISE EXCEPTION 'lifecycle actions or reminders exist; cannot roll back';
          END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE reminder_rules DROP CONSTRAINT ck_reminder_rules_trigger")
    for sql in kit.add_check(
        "reminder_rules", "ck_reminder_rules_trigger", kit.check_in("trigger", OLD_TRIGGERS)
    ):
        op.execute(sql)
    op.execute("DROP TABLE lifecycle_milestones")
    op.execute("DROP TABLE lifecycle_policies")
    op.execute("ALTER TABLE personnel_actions DROP CONSTRAINT ck_personnel_actions_type")
    for sql in kit.add_check(
        "personnel_actions", "ck_personnel_actions_type", kit.check_in("type", OLD_ACTIONS)
    ):
        op.execute(sql)
    op.execute("ALTER TABLE employments DROP COLUMN next_increment_date")
    op.execute("ALTER TABLE employments DROP COLUMN contract_end_date")
    op.execute("ALTER TABLE employments DROP COLUMN confirmation_date")
    op.execute("ALTER TABLE employments DROP COLUMN probation_end_date")
