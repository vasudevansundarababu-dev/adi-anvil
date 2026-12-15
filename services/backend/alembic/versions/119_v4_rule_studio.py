from alembic import op

from anvil.config import ROOT

revision = "119"
down_revision = "109"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/119_v4_rule_studio.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Rule Studio drafts and approvals must be retained")
