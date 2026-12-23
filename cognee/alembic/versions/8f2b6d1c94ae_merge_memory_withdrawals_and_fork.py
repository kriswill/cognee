"""Merge the memory withdrawals and the fork's merged branches

Revision ID: 8f2b6d1c94ae
Revises: 5c66d4335e22, 225e8c8eb410
Create Date: 2026-12-23 14:35:00.000000

Both branches follow dc20c253a525: a9c1e3f5b7d2 and 5c66d4335e22 are upstream's
(the revision store and its withdrawals, 1.6.17), and
225e8c8eb410 is the fork's merge of 1.6.12+custom.1. A database on either
release has one of them applied; this merge gives the chain one head, so
``upgrade head`` applies whichever branch the database lacks. No schema change
of its own.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "8f2b6d1c94ae"
down_revision: str | Sequence[str] | None = ("5c66d4335e22", "225e8c8eb410")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
