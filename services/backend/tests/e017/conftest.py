"""E-017 tests against a disposable, fully migrated PostgreSQL (never the stack's database).

They run only when E017_DB=1 and DATABASE_URL / MIGRATION_DATABASE_URL point at a database whose name ends in
"_local" on a port other than the stack's (5542). Start one with:
  docker run -d --name rlgym-e017-proof-pg -p 127.0.0.1:55472:5432 -e POSTGRES_DB=anvil_local \
    -e POSTGRES_USER=anvil_migration -e POSTGRES_PASSWORD=<random> postgres:17.6-bookworm
then `python -m anvil.cli migrate` with those URLs. Synthetic data only: controlled mock agents, an in-memory
environment, no containers, no model calls, no spend.
"""

import os
import uuid
from urllib.parse import urlsplit

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def _guard():
    if os.environ.get("E017_DB") != "1":
        pytest.skip("E-017 database tests: set E017_DB=1 with a disposable database (see conftest)")
    for name in ("DATABASE_URL", "MIGRATION_DATABASE_URL"):
        u = urlsplit(os.environ.get(name, ""))
        if u.port in (None, 5542) or not (u.path or "").endswith("_local"):
            pytest.exit(
                f"{name} must point at a disposable database, never the stack's (port {u.port})", 3
            )


@pytest.fixture(scope="session")
def owner():
    """A superuser connection for seeding (foreign keys and triggers off: synthetic rows only)."""
    _guard()
    c = psycopg.connect(os.environ["MIGRATION_DATABASE_URL"], row_factory=dict_row, autocommit=True)
    c.execute("SET session_replication_role = replica")
    yield c
    c.close()


@pytest.fixture
def ws(owner):
    w = str(uuid.uuid4())
    owner.execute(
        "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,%s,'dev')",
        (w, "e017-" + w[:8], "E-017 test"),
    )
    return w


def seed_run(
    owner, ws, *, models, cases, attempts=1, laned=True, budget=5, state="running", tasks=("t1",)
):
    """A running controlled-mock run: one episode per (task, case, model, attempt), queued in a fixed order. With
    `laned`, one waiting lane per model (as prepare_runs makes); else one instance for the run (before E-017)."""
    run_id = f"run-{uuid.uuid4().int % 10**12:012d}"  # runs.runs: ^run-[0-9]{4,}$; unique across test sessions
    manifest = {
        "tasks": [],
        "models": [
            {
                "system_id": s,
                "version": 1,
                "provider": "mock",
                "model_id": m,
                "synthetic": True,
                "config_sha256": "c" * 64,
            }
            for s, m in models
        ],
        "environment": {"version_id": "test-env@1"},
        "execution_mode": "controlled_mock",
        "note": "E-017 test: synthetic, controlled mock",
    }
    owner.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
           episode_timeout_s,infra_retries,execution_mode,state,created_by,started_at)
           VALUES(%s,%s,'prj-e017','E-017 test',%s,%s,%s,%s,600,0,'controlled_mock',%s,'test',now())""",
        (run_id, ws, str(uuid.uuid4()), Jsonb({"members": []}), attempts, budget, state),
    )
    owner.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
        (run_id, ws, Jsonb(manifest), uuid.uuid4().hex + uuid.uuid4().hex),
    )
    n = 0
    for task in tasks:
        for case in cases:
            for s, _m in models:
                for a in range(1, attempts + 1):
                    n += 1
                    owner.execute(
                        """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
                           case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,
                           queued_at) VALUES(%s,%s,%s,'case',%s,%s,1,%s,'individual','complete','{}',%s,1,%s,'queued',
                           now() + make_interval(secs => %s))""",
                        (
                            f"{run_id}-e{n:04d}",
                            run_id,
                            ws,
                            str(uuid.uuid4()),
                            task,
                            case,
                            s,
                            a,
                            n / 1000,
                        ),
                    )
    if laned:
        from anvil.rlgym.common import system_scope
        from anvil.rlgym.runs import lanes

        with system_scope(ws) as c:
            lanes.create(c, ws, run_id)
    else:
        owner.execute(
            """INSERT INTO runs.instances(id,workspace_id,run_id,environment_version_id,local_image_id,container,
               idle_timeout_s) VALUES(%s,%s,%s,'test-env@1','test-image',%s,900)""",
            (f"inst-{uuid.uuid4().hex[:10]}", ws, run_id, f"test-legacy-{run_id}"),
        )
    return run_id


def seed_approval(
    owner, ws, *, per_run=1, total=1, aid=None, provider="anthropic", model="claude-test"
):
    aid = aid or f"la-{uuid.uuid4().hex[:10]}"
    owner.execute(
        """INSERT INTO systems.live_approvals(id,workspace_id,provider,model_id,uses,per_run_cap_usd,total_cap_usd,
           price_in_per_mtok_usd,price_out_per_mtok_usd,prices_note,approved_by,expires_at)
           VALUES(%s,%s,%s,%s,ARRAY['agent','judge','generator','probe'],%s,%s,1,1,'test prices','owner',
           now() + interval '1 day')""",
        (aid, ws, provider, model, per_run, total),
    )
    return owner.execute(
        "SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s", (ws, aid)
    ).fetchone()
