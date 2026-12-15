"""Persist signed Studio publication and fit snapshots."""

from alembic import op

from anvil.config import ROOT

revision = "110"
down_revision = "109"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/110_v4_registry_snapshots.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Registry snapshot history must be retained")
