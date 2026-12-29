from alembic import op

from anvil.config import ROOT

revision = "135"
down_revision = "134"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/135_zen_case_answers.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Pinned case answers must be retained")
