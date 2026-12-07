"""Offline contract tests for run-rlgym-benchmark. No network, credentials, or paid dispatch."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

entry = Path(__file__).resolve().parents[1] / "scripts/gym_run.py"
spec = importlib.util.spec_from_file_location("gym_run", entry)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
WS = "/api/v1/workspaces/fixture"
DIGEST = "a" * 64
CASES = ["fixture-a", "fixture-b"]
PDF = b"%PDF-1.7\nOffline fixture"
STAMP = "2030-01-01T00:00:00+00:00"


def launch_plan():
    return {
        "api_base": "https://gym.invalid", "web_origin": "https://gym.invalid",
        "workspace": "fixture", "actors": {"configurer": "admin-one", "starter": "admin-two"},
        "project_id": "project", "suite_version_id": "suite", "suite_sha256": DIGEST,
        "environment_version": "sandbox@1", "scope": "pilot", "case_ids": CASES,
        "dataset": {"alias": "dataset", "version": 1}, "trust_and_safety": False,
        "models": [{"system_id": family, "system_version": 1, "provider": "together", "model_id": f"/{family}",
                    "config_sha256": DIGEST, "approval_id": f"la-{family}", "approval_per_run_cap_usd": 4,
                    "approval_total_cap_usd": 4} for family in ("deepseek", "qwen", "kimi")],
        "attempts": 2, "budget_usd": 12, "run_name": "fixture-test-job", "episode_timeout_min": 10, "infra_retries": 0,
    }


class OfflineGym:
    def __init__(self, plan):
        self.plan = plan
        self.role = "starter"
        self.actor_id = "admin-two"
        self.profile = "admin"
        self.calls = []
        self.systems = {}
        self.approvals = []
        self.active_lanes, self.waiting_lanes, self.lane_workers = 0, 0, 4
        self.enabled = True
        self.safety = False
        self.case_ids = CASES
        self.outcome = "admitted"
        self.actual = None
        self.admission_pass = True
        self.live_judge = False
        self.lost_response = False
        self.admission_episodes = 12
        self.model_costs = {"deepseek": 3, "qwen": 3, "kimi": 3}
        self.report_mismatch = False
        for pin in plan.get("models") or []:
            model = {k: pin[k] for k in ("provider", "model_id", "config_sha256")}
            version = {**model, "version": pin["system_version"]}
            self.systems[pin["system_id"]] = {
                "system_id": pin["system_id"], "enabled": True, "latest": version, "versions": [version],
            }
            self.approvals.append({"id": pin["approval_id"], "state": "active", "provider": pin["provider"],
                "model_id": pin["model_id"], "uses": ["agent"], "approved_by": "admin-one",
                "per_run_cap_usd": "4.0", "total_cap_usd": "4", "remaining_usd": "4"})

    def call(self, method, path, body=None, *, key=None, pdf=False, optional=False):
        self.calls.append((method, path, copy.deepcopy(body), key))
        result = self.dispatch(method, path, body, key)
        return copy.deepcopy(result)

    def dispatch(self, method, path, body, key):
        if path == "/api/v1/rlgym/me":
            return {"id": self.actor_id, "workspaces": [{"slug": "fixture", "profile": self.profile}]}
        if path == WS + "/suite-versions/suite":
            return {"id": "suite", "project_id": "project", "state": "saved", "suite_sha256": DIGEST,
                    "ts": {"enabled": self.safety}}
        if path == WS + "/suite-versions/suite/case-set":
            return {"environment": "sandbox@1", "cases": [
                {"case_id": case, "case_ref": {"dataset_alias": "dataset", "dataset_version": 1}}
                for case in self.case_ids]}
        if path == WS + "/systems" and method == "POST":
            assert key and body["test"] is False
            row = {k: body[k] for k in ("provider", "model_id")}
            row.update(config_sha256=DIGEST, version=1)
            self.systems[body["system_id"]] = {"system_id": body["system_id"], "enabled": True, "latest": row, "versions": [row]}
            return {"system": self.systems[body["system_id"]], "probe": None}
        if path.startswith(WS + "/systems/"):
            return self.systems.get(path.rsplit("/", 1)[-1])
        if path == WS + "/live/approvals":
            if method == "GET":
                return {"live_enabled": self.enabled, "items": self.approvals}
            assert key
            approval = {**body, "state": "active", "id": "la-created", "approved_by": self.actor_id}
            self.approvals.insert(0, approval)
            return approval
        if path == WS + "/runner-settings":
            return {"max_lanes": 4, "lanes_per_model": 1, "runner_mode": "on", "lane_workers": self.lane_workers,
                    "active_lanes": self.active_lanes, "waiting_lanes": self.waiting_lanes}
        if path == WS + "/runs/admission-check":
            assert method == "POST" and not key
            check = {"key": "judge_approval" if self.live_judge else "budget", "ok": self.admission_pass}
            return {"passed": self.admission_pass, "items": [check], "uses": {
                "trust_and_safety": "off", "environment": {"version_id": "sandbox@1"}},
                "episodes": self.admission_episodes, "projected_usd": sum(self.model_costs.values()),
                "unmatched_cases": [], "per_model": [
                    {"system_id": row["system_id"], "version": row["system_version"], "episodes": 4,
                     "projected_usd": self.model_costs[row["system_id"]]}
                    for row in body["model_set"]["members"]]}
        if path.startswith(WS + "/runs?"):
            return {"items": [{"id": "run-1", "name": self.actual["name"]}] if self.actual else []}
        if path == WS + "/runs" and method == "POST":
            assert key and len(body["model_set"]["members"]) == 3 and body["leaderboard"] is False
            self.actual = {**body, "project_id": "project", "suite_version_id": "suite", "id": "run-1",
                           "created_by": self.actor_id, "execution_mode": "live", "manifest_sha256": "b" * 64,
                           "manifest": {"suite": {"suite_sha256": DIGEST}, "environment": {"version_id": "sandbox@1"},
                                        "trust_and_safety": {"enabled": False}, "data_plan": {"case_ids": CASES},
                                        "attempts": 2, "episode_timeout_s": 600, "infra_retries": 0,
                                        "models": [
                                            {"system_id": m["system_id"], "version": m["system_version"],
                                             "provider": m["provider"], "model_id": m["model_id"], "config_sha256": DIGEST,
                                             "live": {"approval_id": m["approval_id"]}} for m in self.plan["models"]]},
                           "counts": {"queued": 12}, "cost_so_far_usd": 0,
                           "lanes": [{"system_id": m["system_id"], "state": "active"} for m in self.plan["models"]]}
            if self.lost_response:
                raise runner.Blocked("fixture lost response after commit")
            return {"run": {"id": self.actual["id"]}}
        if path == WS + "/runs/run-1":
            passes = [{"pass": 1, "reason": "initial", "finished_at": STAMP}] if self.outcome == "completed" else []
            return {**self.actual, "state": self.outcome, "passes": passes}
        if path == WS + "/runs/run-1/report/benchmark":
            return {"header": {"run_id": "run-1"}}
        if path == WS + "/runs/run-1/report/pdf" and method == "POST":
            assert body == {"scope": "summary"} and key
            return {"run_id": "run-1", "revision": 1, "pages": 11,
                    "pdf_sha256": DIGEST if self.report_mismatch else runner.sha(PDF)}
        if path == WS + "/runs/run-1/report/pdf/1":
            return PDF
        raise AssertionError((method, path))


class RunTests(unittest.TestCase):
    def setUp(self):
        self.plan = launch_plan()
        self.gym = OfflineGym(self.plan)
        self.benchmark = runner.Benchmark(self.gym, self.plan, DIGEST)

    def starts(self):
        return [call for call in self.gym.calls if call[0:2] == ("POST", WS + "/runs")]

    def test_inspect_then_start_one_run_and_reuse(self):
        self.assertEqual(self.benchmark.inspect()["episodes"], 12)
        self.assertFalse(self.starts())
        started = self.benchmark.start()
        self.assertEqual(started["status"], "admitted")
        self.assertEqual(len(started["lanes"]), 3)
        self.assertTrue(self.benchmark.start()["reused"])
        self.assertEqual(len(self.starts()), 1)

    def test_budget_and_admin_separation_fail_closed(self):
        self.plan["budget_usd"] = 0
        with self.assertRaisesRegex(runner.Blocked, "positive USD"):
            self.benchmark.start()
        self.plan["budget_usd"] = 12
        self.gym.approvals[0]["approved_by"] = "admin-two"
        with self.assertRaisesRegex(runner.Blocked, "launch actor"):
            self.benchmark.start()
        self.assertFalse(self.starts())

    def test_scope_safety_lane_capacity_and_live_judge_fail_closed(self):
        for field, bad in (("case_ids", CASES[::-1]), ("safety", True), ("live_judge", True),
                           ("lane_workers", 1), ("waiting_lanes", 2), ("admission_episodes", 13)):
            with self.subTest(field=field):
                original = getattr(self.gym, field)
                setattr(self.gym, field, bad)
                with self.assertRaises(runner.Blocked):
                    self.benchmark.start()
                setattr(self.gym, field, original)
        self.assertFalse(self.starts())

    def test_native_admission_refusal_never_calls_start(self):
        self.gym.admission_pass = False
        receipt = self.benchmark.start()
        self.assertEqual(receipt["status"], "admission_blocked")
        self.assertEqual(receipt["failed_checks"], ["budget"])
        self.assertFalse(self.starts())

    def test_overall_estimate_can_fit_but_scaled_lane_budget_still_blocks(self):
        self.plan["budget_usd"] = 10
        self.gym.model_costs = {"deepseek": 4, "qwen": 2, "kimi": 2}
        receipt = self.benchmark.start()
        self.assertEqual(receipt["status"], "admission_blocked")
        self.assertEqual(receipt["failed_checks"], ["parallel_lane_budget"])
        self.assertEqual(receipt["per_model"][0]["lane_cap_usd"], "3.333333")
        self.assertFalse(self.starts())

    def test_lost_start_response_reconciles_without_duplicate(self):
        self.gym.lost_response = True
        receipt = self.benchmark.start()
        self.assertTrue(receipt["reused"])
        self.assertEqual(receipt["run_id"], "run-1")
        self.assertEqual(len(self.starts()), 1)

    def test_report_waits_for_pass_and_verifies_pdf_digest(self):
        self.benchmark.start()
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            with self.assertRaisesRegex(runner.Blocked, "finalized"):
                self.benchmark.report("run-1", output)
            self.gym.outcome, self.gym.report_mismatch = "completed", True
            with self.assertRaisesRegex(runner.Blocked, "PDF digest"):
                self.benchmark.report("run-1", output)
            self.assertFalse(list(output.iterdir()))
            self.gym.report_mismatch = False
            report = self.benchmark.report("run-1", output)
            self.assertEqual(Path(report["report_pdf"]).read_bytes(), PDF)
            self.assertEqual(report["scoring_pass"], 1)

    def test_configure_uses_admin_one_and_disables_probes(self):
        pin = {"system_id": "model", "system_version": 1, "provider": "together", "model_id": "model/id",
               "config_sha256": DIGEST}
        model = {"provider": "together", "model_id": "model/id", "kind": "open_weight", "test": True}
        approval = {"provider": "together", "model_id": "model/id", "uses": ["agent"], "per_run_cap_usd": 4,
                    "total_cap_usd": 4, "price_in_per_mtok_usd": 1, "price_out_per_mtok_usd": 2,
                    "prices_note": "Fixture values", "expires_at": STAMP}
        self.plan["configuration"] = [{"system": pin, "model_body": model, "live_approval": approval}]
        with self.assertRaisesRegex(runner.Blocked, "reviewed workspace Admin"):
            self.benchmark.configure()
        self.gym.actor_id = "admin-one"
        result = self.benchmark.configure()
        self.assertEqual(result["models"][0]["approval_id"], "la-created")
        self.benchmark.configure()
        writes = [call for call in self.gym.calls if call[0] == "POST"]
        self.assertEqual([row[1] for row in writes], [WS + "/systems", WS + "/live/approvals"])
        self.assertIs(writes[0][2]["test"], False)


class CliTests(unittest.TestCase):
    def test_start_requires_approved_plan_before_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan = root / "plan.json"
            plan.write_text(json.dumps(launch_plan()))
            arguments = [str(entry), "start", str(plan), "--env-file", str(root / "missing.env")]
            with patch.object(sys, "argv", arguments), patch("sys.stdout", new_callable=io.StringIO) as out, \
                 patch.object(runner, "read_session") as session:
                self.assertEqual(runner.main(), 2)
                self.assertIn("explicit approval", out.getvalue())
                session.assert_not_called()

    def test_env_reader_uses_only_the_selected_identity(self):
        plan = launch_plan()
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / "sessions.env"
            env.write_text(f"RL_GYM_API_BASE='{plan['api_base']}'\nRL_GYM_WEB_ORIGIN='{plan['web_origin']}'\n"
                           f"RL_GYM_STAFF_COOKIE={'a' * 64}\nRL_GYM_CSRF_TOKEN={'b' * 43}\n"
                           f"RL_GYM_ADMIN2_COOKIE=anvil_session={'x' * 64}\nRL_GYM_ADMIN2_CSRF_TOKEN={'y' * 43}\n"
                           "RL_GYM_ADMIN2_AUTHORIZATION=unused-fixture\n")
            env.chmod(0o600)
            _, headers = runner.read_session(env, "starter", plan)
            self.assertEqual(headers["Cookie"], "anvil_session=" + "x" * 64)
            self.assertEqual(headers["X-CSRF-Token"], "y" * 43)
            self.assertNotIn("Authorization", headers)


if __name__ == "__main__":
    unittest.main(verbosity=2)
