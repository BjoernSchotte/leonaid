"""Logos on generated documents.

Revision ID: 0073_document_logos
Revises: 0072_privacy_officer_role

- `document_logo`: every uploaded logo once, named by the SHA-256 of its
  cleaned bytes (PNG or JPEG, metadata removed, at most 2 MiB and
  4000 × 4000 px), with the private object-storage version it lives in.
  Rows are never changed or deleted: issued documents name them.
- `legal_configuration_version.issuer_logo_sha256`: the club's logo
  ("Logo des Vereins") of a version. NULL for every existing version: no
  logo, as before. The receiving body's logo lives in the `donations`
  JSON of the version (`logo`), next to the rest of the part "Spenden".

Documents copy the logo reference into their snapshot when they are
issued, so a later logo never changes an issued document.

The downgrade refuses while a logo exists: versions and document snapshots
are immutable evidence and may name it.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0073_document_logos"
down_revision: str | None = "0072_privacy_officer_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE document_logo (
            sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            media_type text NOT NULL
                CHECK (media_type IN ('image/png', 'image/jpeg')),
            width integer NOT NULL CHECK (width BETWEEN 1 AND 4000),
            height integer NOT NULL CHECK (height BETWEEN 1 AND 4000),
            size_bytes integer NOT NULL
                CHECK (size_bytes BETWEEN 1 AND 2097152),
            storage_bucket text NOT NULL CHECK (length(storage_bucket) > 0),
            object_key text NOT NULL UNIQUE CHECK (length(object_key) > 0),
            storage_version_id text NOT NULL
                CHECK (length(storage_version_id) > 0
                    AND storage_version_id <> 'null'),
            uploaded_by_user_id uuid NOT NULL
                REFERENCES user_account (id) ON DELETE RESTRICT,
            uploaded_at timestamptz NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE FUNCTION document_logo_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'document_logo rows are immutable';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER document_logo_immutable
        BEFORE UPDATE OR DELETE ON document_logo
        FOR EACH ROW EXECUTE FUNCTION document_logo_immutable()
        """
    )
    op.execute(
        """
        ALTER TABLE legal_configuration_version
            ADD COLUMN issuer_logo_sha256 text
                REFERENCES document_logo (sha256) ON DELETE RESTRICT
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM document_logo) THEN
                RAISE EXCEPTION '0073 downgrade refused: a document logo exists';
            END IF;
        END;
        $$;
        """
    )
    op.execute("ALTER TABLE legal_configuration_version DROP COLUMN issuer_logo_sha256")
    op.execute("DROP TABLE document_logo")
    op.execute("DROP FUNCTION document_logo_immutable()")
