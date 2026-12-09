from alembic import op

from anvil.config import ROOT

revision = "098"
down_revision = "097"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/098_episode_records.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only sealed episode records")
