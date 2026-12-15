from alembic import op

from anvil.config import ROOT

revision = "123"
down_revision = "122"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/123_v4_case_proofs.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Case proof and request history must be retained")
