from alembic import op

from anvil.config import ROOT

revision = "125"
down_revision = "124"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/125_v4_suite_runs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Run results and their gradings must be retained")
