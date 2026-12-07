from alembic import op

from anvil.config import ROOT

revision = "074"
down_revision = "073"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/074_rlgym_cache_prices.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Forward-only RL Gym v2 cache prices")
