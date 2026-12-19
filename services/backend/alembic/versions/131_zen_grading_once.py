from alembic import op

from anvil.config import ROOT

revision = "131"
down_revision = "130"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/131_zen_grading_once.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
