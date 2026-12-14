from alembic import op

from anvil.config import ROOT

revision = "108"
down_revision = "107"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/108_v4_export_arrivals.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Export arrival and refusal history must be retained")
