"""Verification checks run as background jobs with a visible status (run 3, 25 Nov 2026: every reference agent / G-01 /
G-02 / probe click ended in "Internal S... is not valid JSON" because the proxy dropped the long request, although the
check finished, and once it looked like a failure). A person queues a job (POST returns at once with it); a
verification thread runs queued jobs one at a time in their workspace; the page polls the job list."""

import inspect
from pathlib import Path

from anvil.rlgym.verification import jobs

ROOT = Path(__file__).resolve().parents[4]


class FakeConn:
    def __init__(self):
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append((" ".join(sql.split()), params))

        class R:
            def fetchone(self_inner):
                return None

            def fetchall(self_inner):
                return []

        return R()


def test_the_four_checks_are_jobs():
    assert set(jobs.RUNNERS) == {"reference", "lookup", "bulletin_blind", "probe_invents"}
    sql = (ROOT / "services/backend/migrations/073_rlgym_verification_jobs.sql").read_text()
    assert "CREATE TABLE verification.jobs" in sql and "ENABLE ROW LEVEL SECURITY" in sql


def test_a_job_ends_done_with_its_result():
    c = FakeConn()
    jobs.finish(c, {"id": "vj-1", "workspace_id": "ws"}, result={"id": "rr-1"})
    sql, params = c.sql[-1]
    assert "SET state='done'" in sql and params[0] == "rr-1"


def test_a_failed_job_keeps_the_reason():
    c = FakeConn()
    jobs.finish(c, {"id": "vj-1", "workspace_id": "ws"}, error="No case has a gradable reference")
    sql, params = c.sql[-1]
    assert "SET state='failed'" in sql and params[0] == "No case has a gradable reference"


def test_the_runner_maps_each_kind_to_its_check():
    src = inspect.getsource(jobs)
    for fn in ("reference_run.run(", "lookup.run(", "bulletin_blind.run(", "probe.run("):
        assert fn in src


def test_routes_queue_jobs_and_list_them():
    from anvil.rlgym.suites import routes

    src = inspect.getsource(routes)
    assert "jobs.enqueue(" in src and "verification-jobs" in src
    # A person queues a check; the checks themselves no longer run inside the request.
    for name in ("reference_run.run(", "lookup.run(", "bulletin_blind.run(", "probe.run("):
        assert name not in src


def test_the_api_starts_the_verification_thread_and_recovers_interrupted_jobs():
    from anvil import api

    assert "start_verification_runner" in inspect.getsource(api)
    assert "interrupted" in inspect.getsource(jobs.recover)


def test_the_pages_poll_the_job():
    ref = (ROOT / "apps/web/src/components/rlgym/Reference.tsx").read_text()
    assert "verification-jobs" in ref and "useJob(" in ref
