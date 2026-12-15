from alembic import op

from anvil.config import ROOT

# Branches from 109 like the parallel builds' revisions; the coordinator re-points down_revision when merging.
revision = "113"
down_revision = "109"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/113_v4_custom_evaluators.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Custom evaluator versions and people's approvals must be retained")
