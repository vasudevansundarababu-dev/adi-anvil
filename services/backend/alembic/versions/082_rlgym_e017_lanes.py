from alembic import op

from anvil.config import ROOT

revision = "082"
down_revision = "081"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/082_rlgym_e017_lanes.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 E-017 lanes, reservations and pacing")
