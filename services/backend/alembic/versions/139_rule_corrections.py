from alembic import op

from anvil.config import ROOT

revision = "139"
down_revision = "138"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/139_rule_corrections.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Rule correction receipts must be retained")
