from alembic import op

from anvil.config import ROOT

revision = "129"
down_revision = "128"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/129_zen_setup_send_backs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
