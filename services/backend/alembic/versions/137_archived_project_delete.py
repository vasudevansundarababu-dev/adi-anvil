from alembic import op

from anvil.config import ROOT

revision = "137"
down_revision = "136"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/137_archived_project_delete.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    raise RuntimeError("Deleted project records cannot be restored by a downgrade")
