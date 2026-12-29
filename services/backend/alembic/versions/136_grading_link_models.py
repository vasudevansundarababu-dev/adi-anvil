from alembic import op

from anvil.config import ROOT

revision = "136"
down_revision = "135"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/136_grading_link_models.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Released grading link models must be retained")
