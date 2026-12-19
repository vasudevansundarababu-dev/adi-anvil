from alembic import op

from anvil.config import ROOT

revision = "132"
down_revision = "131"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/132_zen_judge_pending.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
