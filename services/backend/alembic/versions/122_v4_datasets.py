from alembic import op

from anvil.config import ROOT

revision = "122"
down_revision = ("120", "121")


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/122_v4_datasets.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Saved dataset versions must be retained")
