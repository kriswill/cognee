"""Revision 7a3c9e2f4b61 adds ontology_key and ontology_owner_id to dataset_configurations.

SQLite DDL is not transactional, so a process that dies between two statements
leaves the earlier ones in place. Each column is guarded on its own, and these
tests rerun the revision from the states an interruption can leave behind. Real
in-memory SQLite, no cognee engine.
"""

import importlib.util
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "7a3c9e2f4b61_add_dataset_ontology.py"
)
_SPEC = importlib.util.spec_from_file_location("dataset_ontology_migration", _MIGRATION_PATH)
assert _SPEC is not None and _SPEC.loader is not None
migration = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(migration)

NEW = {"ontology_key", "ontology_owner_id"}


def _engine_before_upgrade() -> sa.Engine:
    """dataset_configurations as the previous head has it, with one row."""
    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    sa.Table("datasets", meta, sa.Column("id", sa.Uuid, primary_key=True))
    sa.Table(
        "dataset_configurations",
        meta,
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("dataset_id", sa.Uuid, sa.ForeignKey("datasets.id"), unique=True),
        sa.Column("graph_schema", sa.JSON, nullable=True),
        sa.Column("custom_prompt", sa.Text, nullable=True),
    )
    meta.create_all(engine)
    dataset_id = uuid4()
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO datasets (id) VALUES (:id)"), {"id": dataset_id.hex})
        conn.execute(
            sa.text(
                "INSERT INTO dataset_configurations (id, dataset_id, custom_prompt) "
                "VALUES (:id, :dataset_id, 'kept')"
            ),
            {"id": uuid4().hex, "dataset_id": dataset_id.hex},
        )
    return engine


def _run(engine: sa.Engine, fn) -> None:
    with engine.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            fn()


def _columns(engine: sa.Engine) -> set[str]:
    return {col["name"] for col in sa.inspect(engine).get_columns("dataset_configurations")}


def _prompts(engine: sa.Engine) -> list[str]:
    with engine.connect() as conn:
        return [
            row[0]
            for row in conn.execute(sa.text("SELECT custom_prompt FROM dataset_configurations"))
        ]


def test_upgrade_adds_both_columns_and_keeps_the_rows():
    engine = _engine_before_upgrade()

    _run(engine, migration.upgrade)

    assert NEW <= _columns(engine)
    assert _prompts(engine) == ["kept"]


def test_upgrade_is_idempotent_and_finishes_after_an_interruption():
    engine = _engine_before_upgrade()
    # An upgrade that died after its first column.
    with engine.begin() as conn:
        conn.execute(
            sa.text("ALTER TABLE dataset_configurations ADD COLUMN ontology_key VARCHAR(128)")
        )

    _run(engine, migration.upgrade)
    _run(engine, migration.upgrade)

    assert NEW <= _columns(engine)
    assert _prompts(engine) == ["kept"]


def test_downgrade_removes_both_columns_and_can_be_repeated():
    engine = _engine_before_upgrade()
    _run(engine, migration.upgrade)

    _run(engine, migration.downgrade)
    _run(engine, migration.downgrade)

    assert not NEW & _columns(engine)
    assert _prompts(engine) == ["kept"]
