from alembic import op

from anvil.config import ROOT

revision = "104"
down_revision = "103"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/104_gate9_certificates.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Gate 9 certification is append-only")
