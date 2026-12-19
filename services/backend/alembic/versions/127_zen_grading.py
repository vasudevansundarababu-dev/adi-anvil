from alembic import op

from anvil.config import ROOT

revision = "127"
down_revision = "126"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/127_zen_grading.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
