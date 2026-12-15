from alembic import op

from anvil.config import ROOT

revision = "126"
down_revision = "125"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/126_standard_evaluator_confirmations.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Evaluator confirmations must be retained")
