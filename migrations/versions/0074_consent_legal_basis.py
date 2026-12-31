"""The legal basis of a consent record and the withdrawal of a photo consent.

Revision ID: 0074_consent_legal_basis
Revises: 0073_document_logos

- `consent_record.legal_configuration_version_id`: the version of the legal
  configuration in force when a person acknowledged the notice of a public
  order. Several versions may carry the same text version with another legal
  basis, so the text version alone does not name it. Existing records get the
  version that was activated last before them, as the audit log has it, if
  its text version is theirs; otherwise the column stays NULL: none on file.
- `commitment.photo_consent_revoked_at`: when the buyer withdrew the consent
  to photos, or an erasure ended it. The consent itself stays as evidence.

The downgrade refuses while a photo consent is withdrawn: without the column
the photos would count as allowed again.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0074_consent_legal_basis"
down_revision: str | None = "0073_document_logos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE consent_record
            ADD COLUMN legal_configuration_version_id uuid
                REFERENCES legal_configuration_version (id) ON DELETE RESTRICT
        """
    )
    op.execute(
        """
        UPDATE consent_record AS consent
        SET legal_configuration_version_id = version.id
        FROM legal_configuration_version AS version
        WHERE consent.purpose = 'public_order_fulfilment'
          AND consent.legal_basis_status = 'confirmed'
          AND version.consent_text_version = consent.text_version
          AND version.id = (
              SELECT event.entity_id
              FROM audit_event AS event
              WHERE event.event_type = 'legal_configuration_activated'
                AND event.occurred_at <= consent.granted_at
              ORDER BY event.occurred_at DESC, event.id DESC
              LIMIT 1
          )
        """
    )
    op.execute(
        """
        ALTER TABLE commitment
            ADD COLUMN photo_consent_revoked_at timestamptz,
            ADD CONSTRAINT ck_commitment_photo_consent_revoked CHECK (
                photo_consent_revoked_at IS NULL
                OR photo_consent_revoked_at >= photo_consent_at
            )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM commitment WHERE photo_consent_revoked_at IS NOT NULL
            ) THEN
                RAISE EXCEPTION
                    '0074 downgrade refused: a photo consent is withdrawn';
            END IF;
        END;
        $$;
        """
    )
    op.execute("ALTER TABLE commitment DROP COLUMN photo_consent_revoked_at")
    op.execute("ALTER TABLE consent_record DROP COLUMN legal_configuration_version_id")
