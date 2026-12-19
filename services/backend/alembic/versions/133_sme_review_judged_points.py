from alembic import op

from anvil.config import ROOT

revision = "133"
down_revision = "132"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/133_sme_review_judged_points.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading records must be retained")
