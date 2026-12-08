from alembic import op

from anvil.config import ROOT

revision = "095"
down_revision = "094"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/095_v3_archive.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only project archive")
