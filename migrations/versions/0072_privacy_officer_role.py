"""The global role of the club's data protection officer.

Revision ID: 0072_privacy_officer_role
Revises: 0071_team_order_mail

- `user_global_role.role` also accepts `privacy_officer` ("Datenschutz"):
  subject lookup, export, consent revocation and erasure without being a
  system admin.

The downgrade removes the grants of the role first, then the value: a
grant cannot outlive the role it names.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0072_privacy_officer_role"
down_revision: str | None = "0071_team_order_mail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
DATA_MIGRATION_REFERENCE = (
    "upgrade() replaces ck_user_global_role with a wider check in one "
    "statement; every existing row stays valid and no row is changed."
)
BACKUP_REFERENCE = "infra/backup/README.md#schema-changing-migrations"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE user_global_role
            DROP CONSTRAINT ck_user_global_role,
            ADD CONSTRAINT ck_user_global_role CHECK (
                role IN (
                    'system_admin',
                    'finance_reader',
                    'finance_manager',
                    'privacy_officer'
                )
            )
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM user_global_role WHERE role = 'privacy_officer'")
    op.execute(
        """
        ALTER TABLE user_global_role
            DROP CONSTRAINT ck_user_global_role,
            ADD CONSTRAINT ck_user_global_role CHECK (
                role IN ('system_admin', 'finance_reader', 'finance_manager')
            )
        """
    )
