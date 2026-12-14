from alembic import op

from anvil.config import ROOT

revision = "106"
down_revision = "105"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/106_v4_export_snapshots.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("V4 approved export snapshots are append-only")
