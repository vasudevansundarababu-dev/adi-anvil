from alembic import op

from anvil.config import ROOT

revision = "124"
down_revision = "123"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/124_dataset_suite_safety.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Trust & Safety revision history must be retained")
