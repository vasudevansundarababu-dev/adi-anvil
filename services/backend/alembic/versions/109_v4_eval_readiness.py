from alembic import op

from anvil.config import ROOT

revision = "109"
down_revision = "108"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/109_v4_eval_readiness.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Evaluation readiness receipts must be retained")
