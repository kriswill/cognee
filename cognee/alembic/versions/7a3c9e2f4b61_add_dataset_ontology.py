"""Add a dataset's ontology to dataset_configurations

Revision ID: 7a3c9e2f4b61
Revises: 3cb1c5e71f26
Create Date: 2026-12-01 18:45:00.000000

An uploaded ontology belongs to the account that uploaded it, and a cognify run
used one only when its caller named it. A dataset can now name one: its key and
the account it was uploaded under. Extraction on the dataset uses it whenever the
call names none, whoever writes (see cognee.modules.ontology.dataset_ontology).

Idempotent: each column is inspector-guarded on its own, so an upgrade or
downgrade interrupted between the two statements finishes on rerun.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7a3c9e2f4b61"
down_revision: str | None = "3cb1c5e71f26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "dataset_configurations"
COLUMNS = (
    sa.Column("ontology_key", sa.String(length=128), nullable=True),
    sa.Column("ontology_owner_id", sa.Uuid(), nullable=True),
)


def _existing_columns() -> set[str]:
    """A fresh inspector per check: one created before a DDL statement does not see it."""
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE):
        return set()
    return {column["name"] for column in inspector.get_columns(TABLE)}


def upgrade() -> None:
    for column in COLUMNS:
        if column.name not in _existing_columns():
            with op.batch_alter_table(TABLE) as batch:
                batch.add_column(column.copy())


def downgrade() -> None:
    for column in reversed(COLUMNS):
        if column.name in _existing_columns():
            with op.batch_alter_table(TABLE) as batch:
                batch.drop_column(column.name)
