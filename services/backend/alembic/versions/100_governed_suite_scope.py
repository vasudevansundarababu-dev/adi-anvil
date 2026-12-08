from alembic import op

from anvil.config import ROOT

revision = "100"
down_revision = "099"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/100_governed_suite_scope.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only governed suite scope")
