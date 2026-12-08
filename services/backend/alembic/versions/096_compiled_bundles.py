from alembic import op

from anvil.config import ROOT

revision = "096"
down_revision = "095"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/096_compiled_bundles.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only compiled bundle archive")
