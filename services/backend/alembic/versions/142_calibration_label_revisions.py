from alembic import op

from anvil.config import ROOT

revision = "142"
down_revision = "141"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/142_calibration_label_revisions.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    # The old unique keys cannot represent the revision history. Keep that history intact.
    raise NotImplementedError("Calibration label and approval revisions cannot be downgraded")
