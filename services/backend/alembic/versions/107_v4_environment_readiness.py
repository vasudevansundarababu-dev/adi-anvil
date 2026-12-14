from alembic import op

from anvil.config import ROOT

revision = "107"
down_revision = "106"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/107_v4_environment_readiness.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("V4 environment identities and qualification receipts are append-only")
