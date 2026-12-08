from alembic import op

from anvil.config import ROOT

revision = "097"
down_revision = "096"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/097_personal_api_tokens.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only personal API token history")
