"""The action's recipients of the team mail on a new order.

Revision ID: 0071_team_order_mail
Revises: 0070_order_options

- `action_buyer_mail_configuration.team_order_to` and `team_order_cc`: the
  To and Cc addresses of the club's mail on every new order ("Neue
  Bestellung eingegangen"). An empty To list means no team mail, as before;
  Cc needs a To. At most ten each, stored lowercase; the application checks
  the address form.

The downgrade drops the lists: it is a setting, not evidence.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0071_team_order_mail"
down_revision: str | None = "0070_order_options"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE action_buyer_mail_configuration
            ADD COLUMN team_order_to text[] NOT NULL DEFAULT '{}',
            ADD COLUMN team_order_cc text[] NOT NULL DEFAULT '{}',
            ADD CONSTRAINT ck_buyer_mail_team_recipients CHECK (
                array_position(team_order_to, NULL) IS NULL
                AND array_position(team_order_cc, NULL) IS NULL
                AND cardinality(team_order_to) <= 10
                AND cardinality(team_order_cc) <= 10
                AND (cardinality(team_order_cc) = 0
                    OR cardinality(team_order_to) > 0)
            )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE action_buyer_mail_configuration
            DROP COLUMN team_order_cc,
            DROP COLUMN team_order_to
        """
    )
