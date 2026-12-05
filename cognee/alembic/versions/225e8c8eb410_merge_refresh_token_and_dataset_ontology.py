"""Merge the user_refresh_token and dataset ontology branches

Revision ID: 225e8c8eb410
Revises: dc20c253a525, 7a3c9e2f4b61
Create Date: 2026-12-05 14:30:00.000000

Both revisions follow 3cb1c5e71f26: dc20c253a525 is upstream's (1.6.12) and
7a3c9e2f4b61 is the fork's (1.6.11+custom.1). A database on either release
has one of them applied; this merge gives the chain one head, so ``upgrade
head`` applies whichever branch the database lacks. No schema change of its own.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "225e8c8eb410"
down_revision: str | Sequence[str] | None = ("dc20c253a525", "7a3c9e2f4b61")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
