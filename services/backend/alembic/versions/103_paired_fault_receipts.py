from alembic import op

from anvil.config import ROOT

revision = "103"
down_revision = "102"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/103_paired_fault_receipts.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Paired fault evidence is append-only")
