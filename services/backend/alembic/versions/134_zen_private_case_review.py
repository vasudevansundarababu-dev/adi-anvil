from alembic import op

from anvil.config import ROOT

revision = "134"
down_revision = "133"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/134_zen_private_case_review.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Grading and scenario review records must be retained")
