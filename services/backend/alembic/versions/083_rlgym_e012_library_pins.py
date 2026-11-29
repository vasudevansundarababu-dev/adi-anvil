from alembic import op

from anvil.config import ROOT

revision = "083"
down_revision = "082"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/083_rlgym_e012_library_pins.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 E-012 pinned library revisions")
