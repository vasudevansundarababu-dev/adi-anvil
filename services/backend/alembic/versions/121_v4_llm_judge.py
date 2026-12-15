from alembic import op

from anvil.config import ROOT

revision = "121"
down_revision = "113"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/121_v4_llm_judge.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Judge verdicts, labels and calibration receipts must be retained")
