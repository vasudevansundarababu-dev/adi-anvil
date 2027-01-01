from alembic import op

from anvil.config import ROOT

revision = "141"
down_revision = "140"


def upgrade():
    op.get_bind().exec_driver_sql(
        (ROOT / "services/backend/migrations/141_v4_run_cancelled.sql").read_text(),
        execution_options={"no_parameters": True},
    )


def downgrade():
    op.execute("""
        UPDATE results.v4_runs SET state = 'failed' WHERE state = 'cancelled';
        ALTER TABLE results.v4_runs DROP CONSTRAINT v4_runs_state_check;
        ALTER TABLE results.v4_runs ADD CONSTRAINT v4_runs_state_check
            CHECK (state IN ('queued','running','graded','failed'));
    """)
