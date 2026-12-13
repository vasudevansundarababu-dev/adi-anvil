from alembic import op

from anvil.config import ROOT

revision = "105"
down_revision = "104"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/105_c4_oidc.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("C4 logout receipts are append-only")
