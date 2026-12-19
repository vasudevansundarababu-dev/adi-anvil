from alembic import op

from anvil.config import ROOT

revision = "128"
down_revision = "127"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/128_zen_export_intake.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
