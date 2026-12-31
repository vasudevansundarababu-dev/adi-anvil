from alembic import op

from anvil.config import ROOT

revision = "139"
down_revision = "138"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/139_retired_version_pins.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    op.execute("""
        DROP TRIGGER guard_retired_binding_environment ON suites.suite_bindings;
        DROP TRIGGER guard_retired_suite_environment ON suites.suite_versions;
        DROP TRIGGER guard_retired_export_template ON projects.v4_export_snapshots;
        DROP TRIGGER guard_retired_project_template ON projects.projects;
        DROP FUNCTION catalog.guard_retired_version_pin();
    """)
