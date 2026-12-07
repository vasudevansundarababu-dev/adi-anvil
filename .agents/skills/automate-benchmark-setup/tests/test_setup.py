"""Self-contained setup regression fixtures. No platform or provider sessions are used."""
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

entry = Path(__file__).resolve().parents[1] / "scripts/setup.py"
module = importlib.util.spec_from_file_location("benchmark_setup", entry)
setup = importlib.util.module_from_spec(module)
module.loader.exec_module(setup)

CASES = [f"case-{i}" for i in range(8)]
REFS = [{"case_id": case, "fixture_case_id": case, "dataset_alias": "dataset", "dataset_version": 6,
         "sha256": "c" * 64} for case in CASES]
ENV = {"id": "environment@7", "qualification_receipt_id": "qr-1", "spec_sha256": "a" * 64,
       "image_digest": "sha256:" + "c" * 64}
IDENTITY = {"project_id": "project", "task_id": "task", "approved_record_id": "accepted-v6",
            "task_revision": 6, "environment_version": ENV["id"]}
PROTOCOL_INPUT = {"scope": "pilot", "environment_version": ENV["id"], "studio_evidence_sha256": "e" * 64}
COVERAGE_HASH = "6" * 64
PROTOCOL = {**PROTOCOL_INPUT, "schema_id": "rlgym.enterprise-metrics.v1", "authoring_coverage_sha256": COVERAGE_HASH,
            "cases": [{"case_id": case, "task_id": "task", "revision": 6} for case in CASES]}
COVERAGE = {"cases": [{"case_id": case} for case in CASES]}
METRICS = {f"E{i:02d}": "outside_scope" if i in {2, 7} else "reconciled" for i in range(1, 17)}
LINK = {"rlgym_workspace": "fixture", "evaluators": [{"id": "eval", "criterion": "configuration-criterion"}]}
TEMPLATE = "template-v4"
P, T, G, E, S = "/projects/project", "/projects/project/tasks/task", "/api/v1/workspaces/fixture", "/rlgym-export", "/suite-versions/suite"
DIGEST = "d" * 64
EXPORT_TASK = {"recordId": "accepted-v6", "taskId": "task", "revision": 6}
DECISION = {"decision": "APPROVE", "expectedVersion": 3, "expectedRevision": 13, "checklist": {"passed": True}}


def manifest():
    return copy.deepcopy({
        "job_key": "fixture", "project_id": "project", "task_id": "task", "workspace": "fixture", "gym_project_id": "gym-project",
        "release": {"id": "release", "studio_spec_sha256": DIGEST, "authoring_template_id": TEMPLATE,
                    "version": 4, "workflow_name": "UC1", "gym_activation_id": "gym-template@4",
                    "gym_spec_sha256": "b" * 64, "publish_tutorial_disabled": True, "release_providers_disabled": True},
        "environment": ENV, "setup_sections": {"inputs": {"environment": ENV["id"]}}, "move_from_template_id": "old",
        "move_impact": {"drafts": 0, "approved": []},
        "case_scripts": {"alias": "dataset", "version": 6}, "studio_draft_id": "eval-draft",
        "studio_draft_revision_id": "draft-rev", "studio_draft_spec_sha256": DIGEST,
        "studio_link_sha256": setup.digest(LINK),
        "evaluators": [{"id": "eval", "criterion": "configuration-criterion", "binding_criterion": "C1",
                        "version": 2, "config_sha256": DIGEST}],
        "case_ids": CASES, "case_pins": REFS, "expected_metric_checks": METRICS, "restricted_worksheet_sha256": "7" * 64,
        "approved": {"identity": IDENTITY, "coverage_sha256": COVERAGE_HASH, "protocol_input": PROTOCOL_INPUT},
    })


class Fixture:
    def __init__(self):
        self.published = self.deployed = self.cached = self.confirmed = self.registered = self.qualified = True
        self.can_decide = self.admin = self.can_send_back = True
        self.activation_state = "active"
        self.template = self.proposal_id = TEMPLATE
        self.task_status, self.revision, self.submission = "ACCEPTED", 14, 3
        self.old_record = self.live_judge = self.block_pilot = self.saved = False
        self.section = {"environment": ENV["id"]}
        self.draft = copy.deepcopy(COVERAGE)
        self.delivery_link = LINK
        self.own_cases = {"case_ids": CASES.copy()}
        self.omit_order_digest = False
        self.wrong_order_digest = False
        self.case_refs = copy.deepcopy(REFS)
        self.rule_version = 2
        self.exports, self.calls, self.commits = [], [], {}
        self.drop = None
        self.add_export_task = False
        self.mutate_when_saving = False
        self.seed = 0
        self.key_content = None
        self.key_summary = None
        self.cookie = True
        self.auth_status = None
        self.role = None
        self.project_status = None
        self.temporary_password = False
        self.cache_load_state = "loaded"
        self.cache_readback = None
        self.cache_attempts = 0
        self.cache_hidden = False
        self.approval_checks = None
        self.e14 = None
        self.e14_inputs = None
        self.e14_guard_deployed = True
        self.coverage_version = 1
        self.coverage_editable = True
        self.coverage_before_guard = None
        self.coverage_during_put = None

    @property
    def writes(self):
        return [(service, path, key) for service, method, path, key in self.calls
                if method != "GET" and not path.endswith("/protocol")]

    def client(self, service):
        fixture = self

        class Client:
            def require_staff_cookie(self):
                if not fixture.cookie:
                    raise setup.StaffSessionMissing("Supply a genuine Authoring internal staff Cookie session via session_env.")

            def call(self, method, path, body=None, key=None, optional=False):
                fixture.calls.append((service, method, path, key))
                if method == "GET" or path.endswith("/protocol"):
                    return copy.deepcopy(fixture.dispatch(service, method, path, body))
                assert key is not None
                request = service, key
                if request in fixture.commits:
                    prev_path, prev_body, result = fixture.commits[request]
                    assert prev_path == path and prev_body == body
                else:
                    result = fixture.dispatch(service, method, path, body)
                    fixture.commits[request] = path, copy.deepcopy(body), copy.deepcopy(result)
                if fixture.drop == path:
                    fixture.drop = None
                    raise setup.Blocked("Fixture: ambiguous committed response. Read back.")
                return copy.deepcopy(result)
        return Client()

    def make(self, spec=None, apply=True, receipt=None, project_setup_only=False):
        names = ("authoring",) if project_setup_only else ("studio", "authoring", "gym")
        return setup.Setup(spec or manifest(), {x: self.client(x) for x in names}, apply, receipt, project_setup_only)

    def dispatch(self, service, method, path, body):
        if service == "studio":
            if path in {"/releases", "/releases/release", "/releases/release/resume"}:
                if path.endswith("/resume"):
                    assert self.published
                    self.deployed = True
                return {"release_id": "release", "state": "deployed" if self.deployed else "failed",
                        "updated_at": "reviewed-time", "template_revision": {"spec_sha256": DIGEST},
                        "steps": [{"step_key": "praxis_propose", "state": "succeeded",
                                   "result": {"template_version_id": self.proposal_id}},
                                  {"step_key": "anvil_validate", "state": "succeeded"},
                                  {"step_key": "praxis_publish", "state": "failed",
                                   "error": {"code": "HUMAN_AUTHORIZATION_REQUIRED"}}],
                        "praxis": {"lineage_id": "lineage", "version": 4, "sha256": DIGEST,
                                   "publication_state": "published" if self.deployed else "proposed"},
                        "anvil": {"activation_id": "gym-template@4", "spec_sha256": "b" * 64, "receipt_id": "active-receipt"}}
            if path == "/template-drafts/release-draft":
                return {"template_revision": {"id": "frozen", "spec_sha256": DIGEST}, "version": 4}
            if path == "/template-drafts/eval-draft":
                return {"current_revision": True, "spec_sha256": DIGEST, "revision_id": "draft-rev"}
            if path == "/template-drafts/eval-draft/rlgym-link":
                return {"saved": {"id": "link"}, "issues": [], "link": self.delivery_link, "default_workspace": "fixture"}
            if path == "/evaluator-configurations/from-template":
                assert body == {"draft_id": "eval-draft", "criteria": ["configuration-criterion"]}
                self.registered = True
                return {"workspace": "fixture", "items": [{"id": "eval", "version": 2, "config_sha256": DIGEST}]}
        if service == "authoring":
            if path == "/auth/me":
                if self.auth_status:
                    raise setup.ApiError("authoring", self.auth_status)
                return {"user": {"roles": [self.role or ("ADMIN" if self.admin else "PM")],
                                 "mustChangePassword": self.temporary_password,
                                 "email": "private-staff-email-fixture"}}
            if path == f"/templates/{TEMPLATE}":
                return {"id": TEMPLATE, "status": "PUBLISHED" if self.published else "DRAFT",
                        "version": 4, "lineageId": "lineage", "workflowName": "UC1"}
            if path == f"/templates/{TEMPLATE}/publish":
                assert self.admin
                self.published = True
                return {}
            if path == P:
                return {"id": "project", "templateId": self.template}
            if path == P + "/setup":
                if self.project_status:
                    raise setup.ApiError("authoring", self.project_status)
                return {"model": "v2", "sections": [{"key": "inputs", "kind": "inputs"}]}
            if path == P + "/setup/move":
                if method == "GET":
                    return {"current": {"templateId": self.template}, "successor": {"templateId": TEMPLATE},
                            "drafts": 0, "approved": [], "blocking": []}
                self.template = body["toTemplateId"]
                return {}
            if path == P + "/setup/sections/inputs":
                if self.e14:
                    proof = self.e14
                    return {"versions": [{"confirmed": {"role": "PM"}, "content": {
                        "environment": {"id": "environment", "version": "7"}, "dataset": proof["dataset"]}}],
                        "datasets": [{**proof["dataset"], "sha256": proof["dataset_manifest_sha256"]}]}
                if method == "POST":
                    self.section = body["content"]
                    self.confirmed = False
                return {"versions": [{"content": self.section, "version": 4, "confirmed": self.confirmed, "problems": []}]}
            if path == P + "/setup/sections/inputs/versions/4/confirm":
                self.confirmed = True
                return {}
            if path == T + "/case-scripts":
                if self.cache_hidden:
                    return {"versions": []}
                state = self.cache_readback or ({"state": "loaded"} if self.cached else None)
                return {"versions": [{"alias": "dataset", "version": 6, **state}] if state else []}
            if path == P + "/case-scripts/load":
                self.cache_attempts += 1
                self.cached = self.cache_load_state == "loaded"
                self.cache_readback = {"state": self.cache_load_state, "checkedAt": f"checked-{self.cache_attempts}",
                                       "note": "private platform cache details fixture"}
                return {**body, **self.cache_readback, "attempts": self.cache_attempts}
            if path == P + "/forge-tasks/task":
                row = {"taskId": "task", "project": {"id": "project"}, "status": self.task_status,
                        "expectedRevision": self.revision, "expectedVersion": self.submission,
                        "canSendBack": self.can_send_back, "canDecide": self.can_decide}
                if self.e14:
                    proof = self.e14
                    row["template"] = {"agentContext": {"dataset": {**proof["dataset"], "versions": [{
                        "version": proof["dataset"]["version"], "caseHashes": {proof["case_id"]: proof["fixture_sha256"]}}]}}}
                return row
            if path == P + "/setup/profiles":
                profile = self.e14["profile"]
                return {"items": [{"key": profile["key"], "versions": [{
                    "version": profile["version"], "bodySha256": profile["sha256"], "confirmed": {"role": "PM"}}]}]}
            if path == P + "/policy/library-exports":
                library = self.e14["library_revision"]
                return {"items": [{"revision": library["revision"], "sha256": library["sha256"]}]}
            if path == T + "/send-back":
                assert body["expectedRevision"] == self.revision
                self.task_status, self.revision = "REWORK", self.revision + 1
                return {"status": "REWORK", "recordKept": True}
            if path == T + "/case-keys":
                if method == "POST":
                    self.key_content = body["content"]
                    self.key_summary = {"sha256": None, "loadedAt": "loaded-timestamp", "loadedById": "actor-id",
                                        "count": 8, "dataset": {"alias": "dataset", "version": 6}}
                    return self.key_summary
                return {"keys": self.key_summary, "canLoad": self.admin}
            coverage_path = T + "/benchmark-coverage"
            if path == coverage_path or path.startswith(coverage_path + "?"):
                with_projection = path != coverage_path
                if with_projection:
                    assert method == "GET" and path == f"{coverage_path}?e14Case={setup.segment(self.e14['case_id'])}"
                if method == "PUT":
                    if self.e14:
                        assert set(body) == {"expectedVersion", "expectedTaskRevision", "expectedE14Inputs", "coverage"}
                        if self.coverage_before_guard:
                            self.coverage_before_guard(self)
                        if (not self.coverage_editable or body["expectedTaskRevision"] != self.revision
                                or body["expectedVersion"] != self.coverage_version
                                or body["expectedE14Inputs"] != self.e14_inputs):
                            raise setup.ApiError("authoring", 409)
                    else:
                        assert set(body) == {"expectedVersion", "coverage"}
                    if self.e14 and self.coverage_during_put:
                        self.coverage_during_put(self, body)
                    else:
                        self.draft = copy.deepcopy(body["coverage"])
                        self.coverage_version += 1
                record = "accepted-v5" if self.old_record else "accepted-v6"
                content = {**IDENTITY, "approved_record_id": record, "task_revision": 5 if self.old_record else 6,
                           "template_id": TEMPLATE, "template_version": 4, "bindings": COVERAGE}
                result = {"editable": self.coverage_editable, "draft": {"version": self.coverage_version, "content": self.draft},
                          "approved": {"recordId": record, "sha256": COVERAGE_HASH, "content": content}}
                if with_projection and self.e14_guard_deployed:
                    result["e14Inputs"] = self.e14_inputs if self.coverage_editable else None
                return result
            if path == T + "/decision":
                assert self.admin and body == DECISION
                self.task_status, self.revision, self.old_record = "ACCEPTED", self.revision + 1, False
                return {"status": "ACCEPTED", "recordId": "accepted-v6"}
            if path == T + "/benchmark-coverage/protocol":
                assert body == PROTOCOL_INPUT
                return PROTOCOL
            if path == P + "/export-target":
                return {"effective": "fixture", "allowedWorkspaces": ["fixture"],
                        "exports": [{"exportId": r["exportId"], "workspace": r["workspace"], "at": r["createdAt"]}
                                    for r in self.exports]}
            if path == P + E + "s":
                attempt = str(len(self.exports) + 1)
                result = {"id": "attempt-" + attempt, "exportId": "export-" + attempt, "workspace": "fixture",
                          "createdAt": "timestamp-" + attempt,
                          "outcome": "received", "tasks": [EXPORT_TASK], "notSent": [],
                          "receipt": {"blocked": [], "pilotPreparation": {"status": "blocked",
                              "message": "private platform failure sentinel"} if self.block_pilot else
                              {"status": "prepared", "suite_version_id": "suite"}}}
                self.exports.insert(0, result)
                return result
            if path == P + E:
                return {"rlgymProjectId": "gym-project", "canExport": True, "tasks": [EXPORT_TASK] * (2 if self.add_export_task else 1),
                        "rlgymTemplate": {"id": "gym-template", "version": 4, "specSha256": "b" * 64},
                        "runs": self.exports}
        if service == "gym":
            if path == G + "/templates/gym-template/versions/4":
                return {"template_id": "gym-template", "version": 4, "state": self.activation_state, "spec_sha256": "b" * 64}
            if path == G + "/catalog/environments/" + setup.segment(ENV["id"]):
                return {**ENV, "state": "qualified", "qualification": {"receipt_id": "qr-1", "result": "qualified"}}
            if path == G + "/catalog/evaluators/eval/versions/2":
                if not self.registered:
                    return None
                return {"id": "eval", "version": 2, "criterion_id": "configuration-criterion", "config_sha256": DIGEST,
                        "state": "qualified" if self.qualified else "registered",
                        "config": {"live_judge": {"provider": "fixture"}} if self.live_judge else {},
                        "known_case_receipt_id": "kct-1" if self.qualified else None,
                        "receipts": [{"receipt_id": "kct-1", "result": "qualified"}] if self.qualified else []}
            if path == G + "/evaluators/eval/test":
                assert body == {"version": 2}
                self.qualified = True
                return {}
            if path == G + S:
                return {"id": "suite", "project_id": "gym-project", "state": "saved" if self.saved else "draft",
                        "suite_sha256": "f" * 64 if self.saved else None,
                        "bindings": [{"alias": "uc1", "rule_kind": "pinned", "pinned_version_id": ENV["id"],
                                      "binds_now": ENV["id"]}], "ts": {"enabled": False}, "library": {"pinned": None},
                        "tasks": {"count": 1}, "criteria": [], "cells": [],
                        "plan": {"enterprise_metrics": PROTOCOL, "own_cases": copy.deepcopy(self.own_cases),
                                 "sampling_seed": self.seed}}
            if path == G + S + "/case-set":
                result = {"environment": ENV["id"], "cases": [
                    {"case_id": ref["case_id"], "task": {"task_id": "task", "revision": 6},
                     "case_ref": {"case_id": ref["fixture_case_id"], **{k: ref[k] for k in ("dataset_alias", "dataset_version", "sha256")}}}
                    for ref in self.case_refs]}
                if "ordered_case_ids" in self.own_cases and not self.omit_order_digest:
                    result["case_ids_sha256"] = ("0" * 64 if self.wrong_order_digest else
                                                 setup.digest([row["case_id"] for row in result["cases"]]))
                return result
            if path == G + "/projects/gym-project/selection-rules":
                return {"rubric_criteria": [{"criterion_id": "C1", "ok": True, "rule": {"kind": "pinned",
                         "pinned_version": self.rule_version, "configuration_id": "eval"}, "binds_now": self.rule_version}]}
            if path == G + S + "/save":
                self.saved = True
                if "ordered_case_ids" in self.own_cases:
                    self.own_cases = {"ordered_case_ids": [ref["case_id"] for ref in self.case_refs]}
                if self.mutate_when_saving:
                    self.seed += 1
                return {}
        raise AssertionError((service, method, path))


def receipt(result):
    return {"schema_id": "adi.exact-provider-free-replay.v1", "source": "sealed_approved_input", "status": "passed",
            "suite_input_sha256": result["steps"]["suite"]["input_sha256"],
            "suite_version_id": "suite", "export_id": result["steps"]["export"]["id"],
            "coverage_sha256": COVERAGE_HASH, "studio_evidence_sha256": PROTOCOL_INPUT["studio_evidence_sha256"],
            "case_ids": CASES, "metric_checks": METRICS, "providers_enabled": False, "paid_dispatches": 0,
            "attempts_per_case": 1, "safety_enabled": False, "sealed_results_sha256": "8" * 64,
            "restricted_worksheet_sha256": "7" * 64, "e14_official_reference_pass": True,
            "e11_citation_eligibility_verified": True, "private": "fixture private sentinel"}


class ContractTests(unittest.TestCase):
    def test_publish_release_setup_delivery_qualification_export_save_and_reuse(self):
        f = Fixture()
        f.deployed = f.published = f.cached = f.confirmed = f.registered = f.qualified = False
        f.section, f.template = {}, "old"
        spec = manifest()
        pins = spec["release"]
        del pins["id"], pins["authoring_template_id"]
        pins.update(start_draft_id="release-draft", start={"template_revision_id": "frozen", "environments": []})
        pending = f.make(spec).run()
        self.assertIn("replay receipt", pending["blocker"])
        self.assertEqual([path for _, path, _ in f.writes], [
            "/releases", f"/templates/{TEMPLATE}/publish", "/releases/release/resume",
            P + "/setup/move", P + "/setup/sections/inputs", P + "/setup/sections/inputs/versions/4/confirm",
            P + "/case-scripts/load", "/evaluator-configurations/from-template", G + "/evaluators/eval/test", P + E + "s"])
        pins.update(id="release", authoring_template_id=TEMPLATE)
        evidence = receipt(pending)
        ready = f.make(spec, receipt=evidence).run()
        self.assertEqual(ready["status"], "ready_for_owner_review", ready)
        self.assertNotIn("fixture private sentinel", json.dumps(ready))
        before = len(f.writes)
        self.assertEqual(f.make(spec, apply=False, receipt=evidence).run()["status"], "ready_for_owner_review")
        self.assertEqual(f.make(spec, receipt=evidence).run()["status"], "ready_for_owner_review")
        self.assertEqual(len(f.writes), before)

    def test_inspect_at_publish_and_suite_save_has_no_writes(self):
        f = Fixture()
        f.deployed = f.published = False
        self.assertIn("Inspect mode", f.make(apply=False).run()["blocker"])
        self.assertFalse(f.writes)
        f = Fixture()
        pending = f.make().run()
        f.calls.clear()
        self.assertIn("Inspect mode", f.make(apply=False, receipt=receipt(pending)).run()["blocker"])
        self.assertFalse(f.writes)
        self.assertFalse(f.saved)

    def test_lost_studio_start_response_reuses_command_key(self):
        f, spec = Fixture(), manifest()
        pins = spec["release"]
        del pins["id"], pins["authoring_template_id"]
        pins.update(start_draft_id="release-draft", start={"template_revision_id": "frozen", "environments": []})
        f.drop = "/releases"
        self.assertIn("ambiguous", f.make(spec).run()["blocker"])
        self.assertIn("replay receipt", f.make(spec).run()["blocker"])
        attempts = [(path, key) for _, path, key in f.writes if path == "/releases"]
        self.assertEqual(attempts, [("/releases", "fixture:start-release")] * 2)
        self.assertIn(("studio", "fixture:start-release"), f.commits)

    def test_admin_and_proposal_and_tutorial_publish_gates(self):
        for gate, expected in (("role", "authenticated Authoring Admin"), ("proposal", "proposal ID"),
                               ("tutorial", "paid tutorial")):
            with self.subTest(gate=gate):
                f = Fixture()
                f.published = f.deployed = False
                spec = manifest()
                if gate == "role":
                    f.admin = False
                elif gate == "proposal":
                    f.proposal_id = "other-draft"
                else:
                    spec["release"]["publish_tutorial_disabled"] = False
                self.assertIn(expected, f.make(spec).run()["blocker"])
                self.assertFalse(f.writes)

    def test_delivery_link_gate_and_live_judge_guard(self):
        f = Fixture()
        f.registered = False
        f.delivery_link = {**LINK, "rlgym_workspace": "other"}
        self.assertIn("different workspace", f.make().run()["blocker"])
        self.assertFalse(f.writes)
        f.registered = True
        f.qualified = False
        f.live_judge = True
        self.assertIn("requires a live judge", f.make().run()["blocker"])
        self.assertFalse(f.writes)

    def test_candidate_handoff_and_reviewed_admin_decision(self):
        f, spec = Fixture(), manifest()
        f.old_record, f.revision, f.draft = True, 10, {}
        spec["candidate_handoff"] = {"expectedRevision": 10, "notes": "fixture action for candidate"}
        spec["task_setup"] = {"expected_revision": 11, "coverage": COVERAGE}
        pending = f.make(spec).run()
        self.assertEqual(pending["steps"]["candidate"], {"status": "REWORK", "revision": 11})
        self.assertEqual([path for _, path, _ in f.writes], [T + "/send-back", T + "/benchmark-coverage"])
        f.make(spec).run()
        self.assertEqual(len(f.writes), 2)
        f.task_status, f.revision = "SUBMITTED", 13
        spec["admin_approval"] = DECISION
        spec["admin_reviewed_coverage_sha256"] = setup.digest(COVERAGE)
        f.admin = False
        self.assertIn("authenticated Authoring Admin", f.make(spec).run()["blocker"])
        f.admin, f.can_decide = True, False
        self.assertIn("reviewer", f.make(spec).run()["blocker"])
        f.can_decide = True
        pending = f.make(spec).run()
        self.assertIn("replay receipt", pending["blocker"])
        self.assertEqual(pending["steps"]["approval"]["id"], "accepted-v6")
        self.assertFalse(any("/me/" in path for _, path, _ in f.writes))

    def test_lost_approval_response_requires_readback_pins(self):
        f, spec = Fixture(), manifest()
        f.task_status, f.revision, f.drop = "SUBMITTED", 13, T + "/decision"
        spec["admin_approval"] = DECISION
        spec["admin_reviewed_coverage_sha256"] = setup.digest(COVERAGE)
        del spec["approved"]["identity"]["approved_record_id"], spec["approved"]["coverage_sha256"]
        self.assertIn("ambiguous", f.make(spec).run()["blocker"])
        observed = f.make(spec).run()
        self.assertIn("Confirm", observed["blocker"])
        self.assertEqual(observed["steps"]["approval"]["id"], "accepted-v6")
        self.assertFalse(f.exports)
        spec["approved"]["identity"]["approved_record_id"] = observed["steps"]["approval"]["id"]
        spec["approved"]["coverage_sha256"] = observed["steps"]["approval"]["coverage_sha256"]
        self.assertIn("replay receipt", f.make(spec).run()["blocker"])
        self.assertEqual([p for _, p, _ in f.writes].count(T + "/decision"), 1)

    def test_lost_export_or_save_response_readback_prevents_repeat(self):
        f = Fixture()
        f.drop = P + E + "s"
        self.assertIn("ambiguous", f.make().run()["blocker"])
        pending = f.make().run()
        self.assertIn("replay receipt", pending["blocker"])
        f.drop = G + S + "/save"
        evidence = receipt(pending)
        self.assertIn("ambiguous", f.make(receipt=evidence).run()["blocker"])
        self.assertEqual(f.make(receipt=evidence).run()["status"], "ready_for_owner_review")
        self.assertEqual([p for _, p, _ in f.writes], [P + E + "s", G + S + "/save"])

    def test_blocked_export_retry_rotates_only_reviewed_attempt_key(self):
        f, spec = Fixture(), manifest()
        f.block_pilot = True
        pending = f.make(spec).run()
        self.assertNotIn("private platform failure sentinel", json.dumps(pending))
        self.assertEqual(pending["steps"]["export"]["attempt_id"], "attempt-1")
        self.assertIn("authorizing a retry", f.make(spec).run()["blocker"])
        spec["retry_export_after_attempt_id"] = "attempt-1"
        f.block_pilot = False
        self.assertIn("replay receipt", f.make(spec).run()["blocker"])
        self.assertEqual([key for _, _, key in f.writes], ["fixture:re-export", "fixture:re-export-after-attempt-1"])

    def test_extra_export_task_wrong_fixture_and_wrong_binding_are_blocked(self):
        for flag, value, expected in (("add_export_task", True, "single approved revision"),
                                      ("rule_version", 3, "Admin-pinned"),
                                      ("case_refs", [{**REFS[0], "fixture_case_id": "foreign"}, *REFS[1:]], "case references"),
                                      ("activation_state", "blocked", "not active")):
            with self.subTest(flag=flag):
                f = Fixture()
                setattr(f, flag, value)
                self.assertIn(expected, f.make().run()["blocker"])
                self.assertFalse(f.saved)
                if flag in {"add_export_task", "activation_state"}:
                    self.assertFalse(f.writes)

    def test_exact_receipt_rejects_stale_scope_and_fixture_only_evidence(self):
        f = Fixture()
        pending = f.make().run()
        for field, value in (("case_ids", [*CASES[:-1], CASES[0]]), ("source", "synthetic_fixture"),
                             ("suite_input_sha256", "9" * 64), ("restricted_worksheet_sha256", "9" * 64),
                             ("e11_citation_eligibility_verified", False), ("e14_official_reference_pass", False),
                             ("paid_dispatches", False), ("attempts_per_case", 2), ("safety_enabled", True),
                             ("export_id", "old"), ("coverage_sha256", "1" * 64)):
            with self.subTest(field=field):
                evidence = receipt(pending)
                evidence[field] = value
                self.assertIn("replay receipt", f.make(receipt=evidence).run()["blocker"])
                self.assertFalse(f.saved)

    def test_legacy_suite_keeps_native_readback_and_accepts_approved_replay_membership(self):
        f = Fixture()
        baseline = f.make().run()
        self.assertEqual(baseline["steps"]["suite"]["input_sha256"],
                         "2c5381916c7b323c6d9f8f530920571888348b3a961390660b83abe2cb158220")
        f.own_cases = {"case_ids": CASES[1:] + CASES[:1]}
        f.case_refs.reverse()
        pending = f.make().run()
        self.assertEqual(pending["steps"]["suite"]["cases"], CASES[::-1])
        self.assertNotEqual(pending["steps"]["suite"]["input_sha256"], baseline["steps"]["suite"]["input_sha256"])
        result = f.make(receipt=receipt(pending)).run()
        self.assertEqual(result["status"], "ready_for_owner_review")
        self.assertEqual(result["steps"]["suite"]["cases"], CASES[::-1])
        self.assertEqual(f.own_cases, {"case_ids": CASES[1:] + CASES[:1]})
        writes = len(f.writes)
        self.assertEqual(f.make(receipt=receipt(pending)).run()["status"], "ready_for_owner_review")
        self.assertEqual(len(f.writes), writes)

    def test_legacy_suite_rejects_wrong_selector_or_readback_membership(self):
        for selector, refs in ((CASES[:-1], REFS), (CASES, [*REFS[:-1], REFS[0]])):
            with self.subTest(selector=selector, refs=refs):
                f = Fixture()
                f.own_cases = {"case_ids": selector}
                f.case_refs = refs
                self.assertIn("membership differs", f.make().run()["blocker"])
                self.assertFalse(f.saved)

    def test_ordered_suite_verifies_replay_sequence_and_survives_canonical_save(self):
        f = Fixture()
        f.own_cases = {"ordered_case_ids": [f" {case.upper()} " for case in CASES]}
        pending = f.make().run()
        evidence = receipt(pending)
        result = f.make(receipt={**evidence, "case_ids": CASES[::-1]}).run()
        self.assertIn("replay receipt", result["blocker"])
        self.assertFalse(f.saved)
        result = f.make(receipt=evidence).run()
        self.assertEqual(result["status"], "ready_for_owner_review")
        self.assertEqual(result["steps"]["suite"]["cases"], CASES)
        self.assertEqual(f.own_cases, {"ordered_case_ids": CASES})

    def test_ordered_suite_rejects_mixed_or_reordered_selector_and_native_readback(self):
        for selector, refs in (({"ordered_case_ids": CASES[::-1]}, REFS),
                               ({"ordered_case_ids": CASES}, REFS[::-1]),
                               ({"ordered_case_ids": CASES, "case_ids": CASES}, REFS)):
            with self.subTest(selector=selector, refs=refs):
                f = Fixture()
                f.own_cases = selector
                f.case_refs = refs
                self.assertIn("opt-in case sequence differs", f.make().run()["blocker"])
                self.assertFalse(f.saved)

    def test_ordered_suite_rejects_missing_or_wrong_sequence_digest(self):
        for flag in ("omit_order_digest", "wrong_order_digest"):
            with self.subTest(flag=flag):
                f = Fixture()
                f.own_cases = {"ordered_case_ids": CASES}
                setattr(f, flag, True)
                self.assertIn("sequence digest is missing or differs", f.make().run()["blocker"])
                self.assertFalse(f.saved)

    def test_detects_changed_saved_inputs(self):
        f = Fixture()
        pending = f.make().run()
        f.mutate_when_saving = True
        result = f.make(receipt=receipt(pending)).run()
        self.assertIn("Saved Gym inputs differ", result["blocker"])
        self.assertNotIn("replay", result["steps"])

    def test_owner_only_protected_upload_and_idempotent_retry(self):
        f, spec = Fixture(), manifest()
        f.task_status = "REWORK"
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "private.json"
            file.write_text("private fixture input")
            spec["task_setup"] = {"expected_revision": 14, "protected_keys_file": str(file),
                                  "protected_keys_sha256": setup.sha256(file.read_bytes())}
            file.chmod(0o644)
            self.assertIn("owner-only", f.make(spec).run()["blocker"])
            self.assertFalse(f.writes)
            file.chmod(0o600)
            self.assertNotIn("private fixture input", json.dumps(f.make(spec).run()))
            self.assertEqual(f.key_content, file.read_text())
            self.assertIn("Awaiting", f.make(spec).run()["blocker"])
            self.assertEqual(len(f.commits), 1)

    def test_local_runner_has_no_inherited_credentials_and_no_provider_flags(self):
        f, spec = Fixture(), manifest()
        evidence = receipt(f.make(spec).run())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "replay.py"
            path.write_text(f"""import json, os, sys
assert "FIXTURE_PRIVATE_TOKEN" not in os.environ
assert os.environ["ANVIL_LIVE_PROVIDERS_ENABLED"] == "false"
assert os.environ["ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED"] == "false"
assert sys.argv[1:] == ["--suite-version-id", "suite", "--export-id", "export-1",
                        "--suite-input-sha256", {evidence['suite_input_sha256']!r}]
print(json.dumps({evidence!r}))
""")
            spec["replay_runner"] = {"script": str(path), "sha256": setup.sha256(path.read_bytes()),
                                     "python": sys.executable, "cwd": directory}
            with patch.dict(os.environ, {"FIXTURE_PRIVATE_TOKEN": "fixture-only", "ANVIL_LIVE_PROVIDERS_ENABLED": "true"}):
                self.assertEqual(f.make(spec, apply=False).run()["status"], "blocked")
                self.assertEqual(f.make(spec).run()["status"], "ready_for_owner_review")


class StaffSetupTests(unittest.TestCase):
    def test_staff_gates_report_source_and_prevent_mutation(self):
        cases = [
            ("cookie", False, "session", "missing"),
            ("auth_status", 401, "session", "rejected"),
            ("auth_status", 503, "session", "verification_failed"),
            ("role", "REVIEWER", "role", "insufficient"),
            ("temporary_password", True, "session", "password_change_required"),
            ("project_status", 404, "project_access", "unavailable"),
            ("project_status", 403, "project_access", "denied"),
        ]
        for field, value, key, expected in cases:
            with self.subTest(field=field, value=value):
                f = Fixture()
                setattr(f, field, value)
                result = f.make().run()
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(result["steps"]["authoring_access"][key], expected)
                self.assertTrue(all(service == "authoring" for service, *_ in f.calls))
                self.assertFalse(f.writes)
                self.assertNotIn("private-staff-email-fixture", json.dumps(result))

    def test_pm_project_setup_mode_excludes_candidate_and_pilot(self):
        f = Fixture()
        f.admin, f.cached, f.confirmed, f.template = False, False, False, "old"
        f.task_status, f.draft = "REWORK", {}
        spec = manifest()
        for key in ("approved", "workspace", "evaluators", "restricted_worksheet_sha256"):
            del spec[key]
        spec["authoring_staff_role"] = "ADMIN"
        rejected = f.make(spec, project_setup_only=True).run()
        self.assertIn("reviewed role", rejected["blocker"])
        self.assertFalse(f.writes)
        spec["authoring_staff_role"] = "PM"
        spec["task_setup"] = {"expected_revision": 14, "coverage": COVERAGE}
        result = f.make(spec, project_setup_only=True).run()
        self.assertEqual(result["status"], "authoring_setup_verified", result)
        self.assertEqual(result["steps"]["pilot_preparation"], {"state": "not_requested"})
        self.assertEqual(result["steps"]["authoring_coverage"]["state"], "verified")
        self.assertEqual([path for _, path, _ in f.writes], [P + "/setup/move",
            P + "/setup/sections/inputs/versions/4/confirm", P + "/case-scripts/load", T + "/benchmark-coverage"])
        writes = len(f.writes)
        self.assertEqual(f.make(spec, apply=False, project_setup_only=True).run()["status"], "authoring_setup_verified")
        self.assertEqual(len(f.writes), writes)

    def test_lost_setup_write_response_reuses_current_readback(self):
        for path in (P + "/setup/move", P + "/setup/sections/inputs",
                     P + "/setup/sections/inputs/versions/4/confirm", T + "/benchmark-coverage"):
            with self.subTest(path=path):
                f, spec = Fixture(), manifest()
                f.template, f.section, f.draft, f.task_status = "old", {}, {}, "REWORK"
                f.drop = path
                spec["task_setup"] = {"expected_revision": 14, "coverage": COVERAGE}
                self.assertIn("ambiguous", f.make(spec, project_setup_only=True).run()["blocker"])
                result = f.make(spec, project_setup_only=True).run()
                self.assertEqual(result["status"], "authoring_setup_verified", result)
                self.assertEqual([p for _, p, _ in f.writes].count(path), 1)

    def test_async_cache_wait_and_worker_readback(self):
        f = Fixture()
        f.cached, f.cache_load_state = False, "waiting"
        pending = f.make(project_setup_only=True).run()
        self.assertEqual(pending["steps"]["case_scripts"]["state"], "waiting")
        self.assertEqual(pending["steps"]["case_scripts"]["checked_at"], "checked-1")
        self.assertNotIn("private platform cache details fixture", json.dumps(pending))
        self.assertIn("waiting", f.make(project_setup_only=True).run()["blocker"])
        f.cache_readback = {"state": "loaded", "checkedAt": "worker-loaded"}
        result = f.make(apply=False, project_setup_only=True).run()
        self.assertEqual(result["status"], "authoring_setup_verified")
        self.assertEqual(result["steps"]["case_scripts"]["source"], "task_readback")
        self.assertEqual(f.cache_attempts, 1)

    def test_refused_cache_requires_reviewed_attempt_to_retry(self):
        f, spec = Fixture(), manifest()
        f.cached, f.cache_load_state = False, "refused"
        first = f.make(spec, project_setup_only=True).run()
        self.assertEqual(first["steps"]["case_scripts"]["state"], "refused")
        spec["retry_case_scripts_after_checked_at"] = "older-attempt"
        self.assertIn("refused", f.make(spec, project_setup_only=True).run()["blocker"])
        self.assertEqual(f.cache_attempts, 1)
        spec["retry_case_scripts_after_checked_at"] = first["steps"]["case_scripts"]["checked_at"]
        f.cache_load_state = "loaded"
        f.drop = P + "/case-scripts/load"
        self.assertIn("ambiguous", f.make(spec, project_setup_only=True).run()["blocker"])
        self.assertEqual(f.make(spec, project_setup_only=True).run()["status"], "authoring_setup_verified")
        self.assertEqual([key for _, _, key in f.writes],
                         ["fixture:request-case-script-cache", "fixture:request-case-script-cache-after-checked-1"])

    def test_cache_load_receipt_when_task_has_no_dataset_cases_yet(self):
        f, spec = Fixture(), manifest()
        f.cached, f.cache_hidden, f.cache_load_state = False, True, "waiting"
        pending = f.make(spec, project_setup_only=True).run()
        self.assertEqual(pending["steps"]["case_scripts"]["source"], "load_receipt")
        f.cache_load_state = "loaded"
        spec["retry_case_scripts_after_checked_at"] = pending["steps"]["case_scripts"]["checked_at"]
        completed = f.make(spec, project_setup_only=True).run()
        cache = completed["steps"]["case_scripts"]
        self.assertEqual((cache["state"], cache["source"]), ("loaded", "load_receipt"))
        self.assertEqual(f.cache_attempts, 2)

    def test_protected_keys_admin_and_redacted_readback_drift(self):
        f, spec = Fixture(), manifest()
        f.admin, f.task_status = False, "REWORK"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private.json"
            path.write_text("redacted-fixture")
            path.chmod(0o600)
            spec["task_setup"] = {"expected_revision": 14, "protected_keys_file": str(path),
                                  "protected_keys_sha256": setup.sha256(path.read_bytes())}
            denied = f.make(spec, project_setup_only=True).run()
            self.assertEqual(denied["steps"]["authoring_admin_gate"]["state"], "admin_required")
            self.assertFalse(f.writes)
            f.admin = True
            f.drop = T + "/case-keys"
            self.assertIn("ambiguous", f.make(spec, project_setup_only=True).run()["blocker"])
            retried = f.make(spec, project_setup_only=True).run()
            self.assertEqual(retried["status"], "authoring_setup_verified", retried)
            self.assertEqual(retried["steps"]["authoring_case_keys"]["source"], "load_receipt_and_current_readback")
            self.assertEqual(len(f.commits), 1)
            f.key_summary["loadedAt"] = "replaced-timestamp"
            changed = f.make(spec, project_setup_only=True).run()
            self.assertIn("readback differs", changed["blocker"])
            self.assertNotIn("redacted-fixture", json.dumps(changed))


class E14Tests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = f = Fixture()
        self.spec = manifest()
        self.spec["setup_sections"] = {}
        del self.spec["case_scripts"]
        self.fixture.admin = False
        self.fixture.task_status = "REWORK"
        self.fixture.coverage_version = 2
        f.draft = {"schema_id": "praxis.benchmark-coverage.v1", "environment_version": ENV["id"],
                   "diagnostic_checks": [{"id": "diag-demo", "text": "Synthetic check — fixed",
                                          "grader": {"kind": "tool_trace"}}], "steps": [],
                   "cases": [{"case_id": CASES[0], "checks": {"E08": [{"criterion": "diag-demo"}]}},
                             {"case_id": CASES[1], "depth": 5, "first_action": True},
                             {"case_id": CASES[2], "reference_steps": 42}],
                   "gaps": {"E14": "Fixture gap annotation", "E07": "Unrelated gap"}}
        self.before = copy.deepcopy(f.draft)
        self.proof = {"schema": "adi.uc1-e14-authoring-input.v1", "state": "editable_preapproval",
                      "project_id": "project", "task_id": "task", "authoring_revision": 14, "case_id": CASES[1],
                      "template_id": TEMPLATE, "template_version": 4, "environment": ENV["id"],
                      "environment_spec_sha256": ENV["spec_sha256"], "dataset": {"alias": "dataset", "version": 6},
                      "dataset_manifest_sha256": "1" * 64, "fixture_sha256": "2" * 64,
                      "draft_coverage_sha256": setup.coverage_sha256(f.draft), "coverage_version": 2,
                      "profile": {"key": "fixture-profile", "version": 1, "sha256": "3" * 64},
                      "library_revision": {"id": "library-fixture", "revision": 3, "sha256": "4" * 64},
                      "official_case_sha256": "5" * 64, "official_rubric_sha256": "6" * 64,
                      "task_body_sha256": "7" * 64, "criteria": ["C1"], "critical_controls": ["CF1"],
                      "pass_mark": 75, "provider_calls": 0, "paid_dispatches": 0, "providers_enabled": False,
                      "reference_steps": 20, "official_pass": True, "closure_receipt_verified": True}
        self.gym = {key: self.proof[key] for key in (
            "task_id", "case_id", "environment_spec_sha256", "dataset_manifest_sha256", "draft_coverage_sha256",
            "official_case_sha256", "official_rubric_sha256", "task_body_sha256")}
        self.gym.update({
            "editable_revision": 14, "environment_version": ENV["id"], "dataset_case_sha256": "2" * 64,
            "status": "qualified", "official": {"all_official_checks_passed": True, "passed": True, "score": 100.0,
                "criterion_verdicts": {"C1": "pass", "CF1": "pass"}, "rubric_sha256": "6" * 64},
            "terminal_closure_verdict": "pass", "terminal_closure_confirmation": {"kind": "closure-request-recorded"},
            "providers_enabled": False, "paid_dispatches": 0, "dispatches": 0,
            "runner_received_tool_proposals": 20, "eligible_reference_count": 20,
        })
        self.fixture.e14 = copy.deepcopy(self.proof)
        self.fixture.e14_inputs = {field: self.proof[field] for field in (
            "case_id", "task_body_sha256", "official_case_sha256", "official_rubric_sha256",
        )}
        self.write_proofs()

    def write_proofs(self):
        config = self.spec["e14_reference"] = {}
        for name, value in (("proof", self.proof), ("gym_receipt", self.gym)):
            file = self.root / (name + ".json")
            file.write_text(json.dumps(value))
            config[f"{name}_file"] = str(file)
            config[f"{name}_sha256"] = setup.sha256(file.read_bytes())

    def run_e14(self, apply=True):
        result = self.fixture.make(self.spec, apply=apply, project_setup_only=True).run()
        self.assertTrue(all(service == "authoring" for service, *_ in self.fixture.calls))
        self.assertTrue(all(path == T + "/benchmark-coverage" for _, path, _ in self.fixture.writes))
        return result

    def test_inspect_apply_only_target_field_and_matching_noop(self):
        pending = self.run_e14(apply=False)
        self.assertTrue(pending["steps"]["e14_reference"]["ready_to_apply"])
        self.assertFalse(self.fixture.writes)
        result = self.run_e14()
        self.assertEqual(result["status"], "authoring_setup_verified", result)
        self.assertEqual(result["steps"]["e14_reference"], {"disposition": "applied", "case_id": CASES[1],
            "reference_steps": 20, "verified_reference_steps": 20, "coverage_version": 3, "editable": True})
        expected = copy.deepcopy(self.before)
        expected["cases"][1]["reference_steps"] = 20
        self.assertEqual(self.fixture.draft, expected)
        _, body, _ = next(iter(self.fixture.commits.values()))
        self.assertEqual(body, {"expectedVersion": 2, "expectedTaskRevision": 14,
                                "expectedE14Inputs": self.fixture.e14_inputs, "coverage": expected})
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "already_matched")
        self.assertEqual(len(self.fixture.writes), 1)

    def test_existing_different_count_conflicts(self):
        self.fixture.draft["cases"][1]["reference_steps"] = 19
        result = self.run_e14()
        self.assertEqual(result["steps"]["e14_reference"]["disposition"], "conflict")
        self.assertEqual(self.fixture.draft["cases"][1]["reference_steps"], 19)
        self.assertFalse(self.fixture.writes)

    def test_concurrent_unrelated_edit_is_preserved(self):
        def stale(fixture):
            fixture.draft["gaps"]["E07"] = "Concurrent edit"
            fixture.coverage_version += 1

        self.fixture.coverage_before_guard = stale
        result = self.run_e14()
        self.assertEqual(result["steps"]["e14_reference"]["disposition"], "conflict")
        self.assertEqual(result["steps"]["e14_reference"]["coverage_version"], 3)
        self.assertEqual(self.fixture.draft["gaps"]["E07"], "Concurrent edit")
        self.assertNotIn("reference_steps", self.fixture.draft["cases"][1])
        self.assertEqual(len(self.fixture.writes), 1)
        self.run_e14()
        self.assertEqual(len(self.fixture.writes), 1)

    def test_stale_task_revision_and_mismatched_official_input_fail_closed(self):
        self.fixture.revision += 1
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.fixture.revision -= 1
        self.gym["official_case_sha256"] = "8" * 64
        self.write_proofs()
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.assertFalse(self.fixture.writes)

    def test_digest_and_nonzero_dispatch_and_unverified_closure_fail_closed(self):
        self.spec["e14_reference"]["gym_receipt_sha256"] = "9" * 64
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.gym["paid_dispatches"] = 1
        self.write_proofs()
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.gym["paid_dispatches"] = 0
        self.proof["closure_receipt_verified"] = False
        self.write_proofs()
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.assertFalse(self.fixture.writes)

    def test_locked_submitted_task_readback(self):
        self.fixture.coverage_editable = False
        self.fixture.task_status, self.fixture.revision = "SUBMITTED", 15
        self.fixture.draft["cases"][1]["reference_steps"] = 20
        self.fixture.coverage_version = 3
        for deployed in (True, False):
            with self.subTest(deployed=deployed):
                self.fixture.e14_guard_deployed = deployed
                result = self.run_e14()
                self.assertEqual(result["steps"]["e14_reference"]["disposition"], "locked")
                self.assertEqual(result["steps"]["e14_reference"]["reference_steps"], 20)
                self.assertEqual(result["steps"]["e14_reference"]["coverage_version"], 3)
                self.assertNotIn("dependency", result["steps"]["e14_reference"])
        self.assertFalse(self.fixture.writes)

    def test_missing_or_unavailable_projection_stops_editable_e14(self):
        self.fixture.e14_guard_deployed = False
        for apply in (False, True):
            result = self.run_e14(apply=apply)
            e14 = result["steps"]["e14_reference"]
            self.assertEqual(e14["disposition"], "verification_failed")
            self.assertEqual(e14["dependency"], "authoring_e14_guard_deployment")
            self.assertIn("Deploy Authoring", result["blocker"])
        self.fixture.e14_guard_deployed, self.fixture.e14_inputs = True, None
        result = self.run_e14()
        self.assertEqual(result["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.assertNotIn("dependency", result["steps"]["e14_reference"])
        self.assertIn("could not project", result["blocker"])
        self.assertFalse(self.fixture.writes)

    def test_current_server_projection_mismatch_prevents_write(self):
        expected = self.fixture.e14_inputs.copy()
        for field in expected:
            with self.subTest(field=field):
                self.fixture.e14_inputs = {**expected, field: "9" * 64}
                result = self.run_e14()
                self.assertEqual(result["steps"]["e14_reference"]["disposition"], "verification_failed")
                self.assertIn("projection differs", result["blocker"])
        self.assertFalse(self.fixture.writes)

    def test_revision_or_official_input_drift_between_read_and_locked_put(self):
        original_projection = self.fixture.e14_inputs.copy()

        def changed_revision(fixture):
            fixture.revision += 1

        def changed_official_case(fixture):
            fixture.e14_inputs["official_case_sha256"] = "9" * 64

        for update in (changed_revision, changed_official_case):
            with self.subTest(update=update.__name__):
                self.fixture.revision = self.proof["authoring_revision"]
                self.fixture.e14_inputs = original_projection.copy()
                self.fixture.coverage_before_guard = update
                result = self.run_e14()
                self.assertEqual(result["steps"]["e14_reference"]["disposition"], "conflict")
                self.assertEqual(self.fixture.draft, self.before)
        self.assertEqual(len(self.fixture.writes), 2)

    def test_lock_at_guarded_put_preserves_read_only_report(self):
        def submitted(fixture):
            fixture.coverage_editable = False
            fixture.task_status = "SUBMITTED"
            fixture.revision += 1

        self.fixture.coverage_before_guard = submitted
        result = self.run_e14()
        self.assertEqual(result["steps"]["e14_reference"]["disposition"], "locked")
        self.assertEqual(result["steps"]["e14_reference"]["coverage_version"], 2)
        self.assertEqual(self.fixture.draft, self.before)

    def test_post_save_readback_detects_unrelated_drift(self):
        def wrong_readback(fixture, body):
            fixture.draft = copy.deepcopy(body["coverage"])
            fixture.draft["gaps"]["E07"] = "Unexpected unrelated change"
            fixture.coverage_version += 1

        self.fixture.coverage_during_put = wrong_readback
        result = self.run_e14()
        self.assertEqual(result["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.assertIn("post-save readback", result["blocker"])
        self.assertEqual(len(self.fixture.writes), 1)

    def test_lost_response_is_reconciled_as_exact_noop(self):
        self.fixture.drop = T + "/benchmark-coverage"
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "verification_failed")
        self.assertEqual(self.run_e14()["steps"]["e14_reference"]["disposition"], "already_matched")
        self.assertEqual(len(self.fixture.writes), 1)

    def test_unauthorized_staff_cannot_run_e14(self):
        self.fixture.role = "REVIEWER"
        self.assertEqual(self.run_e14()["steps"]["authoring_access"]["role"], "insufficient")
        self.assertFalse(self.fixture.writes)


class ApiTests(unittest.TestCase):
    def test_wire_idempotency_cookie_and_gym_data_envelope(self):
        with patch.dict(os.environ, {"FIXTURE_COOKIE": "sess=fixture-value"}):
            api = setup.Api("gym", {"base": "https://gym.invalid", "session_env": {"Cookie": "FIXTURE_COOKIE"}})
        with patch.object(api.opener, "open", return_value=io.BytesIO(b'{"data":{"id":"ok"}}')) as opener:
            self.assertEqual(api.call("POST", "/path", {}, key="key"), {"id": "ok"})
            request = opener.call_args.args[0]
            self.assertEqual(request.get_header("Cookie"), "sess=fixture-value")
            self.assertEqual(len(request.get_header("Idempotency-key")), 40)
            self.assertEqual(request.full_url, "https://gym.invalid/path")
        with patch.object(api.opener, "open", side_effect=HTTPError("x", 403, "private upstream sentinel", {}, None)):
            with self.assertRaisesRegex(setup.Blocked, "^gym returned HTTP 403"):
                api.call("POST", "/path", {}, key="key")

    def test_cli_rejects_unpinned_receipt_before_service_clients(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            job, replay = root / "job.json", root / "replay.json"
            job.write_text(json.dumps({"services": {x: {} for x in ["authoring", "gym", "studio"]}}))
            replay.write_text('{"secret":"fixture sentinel"}')
            args = [str(entry), str(job), "--replay-receipt", str(replay)]
            for extra, error in (([], "reviewed SHA-256"), (["--replay-receipt-sha256", "a" * 64], "digest differs")):
                with self.subTest(extra=extra), patch.object(sys, "argv", args + extra), patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(setup.main(), 2)
                    self.assertIn(error, json.loads(out.getvalue())["blocker"])
                    self.assertNotIn("fixture sentinel", out.getvalue())

    def test_cli_staff_scope_accepts_only_authoring_and_reports_missing_cookie(self):
        with tempfile.TemporaryDirectory() as directory:
            job = Path(directory) / "job.json"
            spec = manifest()
            spec["services"] = {"authoring": {"base": "https://authoring.invalid", "session_env": {
                "Cookie": "FIXTURE_STAFF_COOKIE", "Authorization": "FIXTURE_SERVICE_TOKEN"}}}
            job.write_text(json.dumps(spec))
            for cookie in ("", "praxis_candidate=fixture-candidate-cookie"):
                with self.subTest(cookie=cookie), patch.dict(os.environ, {
                    "FIXTURE_STAFF_COOKIE": cookie, "FIXTURE_SERVICE_TOKEN": "Bearer fixture-service-token",
                }, clear=True), patch.object(sys, "argv", [str(entry), str(job), "--project-setup-only", "--apply"]), \
                     patch("sys.stdout", new_callable=io.StringIO) as out, patch.object(setup.Api, "call") as call:
                    self.assertEqual(setup.main(), 2)
                    response = json.loads(out.getvalue())
                    self.assertEqual(response["steps"]["authoring_access"]["session"], "missing")
                    self.assertEqual(response["scope"], "authoring_project_setup")
                    self.assertNotIn("fixture-service-token", out.getvalue())
                    call.assert_not_called()

    def test_authoring_wire_staff_preflight_uses_internal_cookie_before_setup(self):
        responses = {
            "/auth/me": {"user": {"roles": ["PM"], "mustChangePassword": False}},
            P + "/setup": {"model": "v2"},
            f"/templates/{TEMPLATE}": {"id": TEMPLATE, "version": 4, "workflowName": "UC1", "status": "PUBLISHED"},
            P: {"id": "project", "templateId": TEMPLATE},
        }
        spec = {"job_key": "fixture", "project_id": "project", "setup_sections": {},
                "release": {"authoring_template_id": TEMPLATE, "version": 4, "workflow_name": "UC1"}}
        with patch.dict(os.environ, {"FIXTURE_COOKIE": "praxis_session=fixture", "OTHER": "Bearer fixture"}):
            api = setup.Api("authoring", {"base": "https://authoring.invalid/api/v1", "session_env": {
                "Cookie": "FIXTURE_COOKIE", "Authorization": "OTHER"}})

        def open_fixture(request, timeout):
            self.assertEqual(request.get_header("Cookie"), "praxis_session=fixture")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(request.method, "GET")
            path = request.full_url.removeprefix("https://authoring.invalid/api/v1")
            return io.BytesIO(json.dumps(responses[path]).encode())

        with patch.object(api.opener, "open", side_effect=open_fixture) as opener:
            result = setup.Setup(spec, {"authoring": api}, project_setup_only=True).run()
        self.assertEqual(result["status"], "authoring_setup_verified", result)
        self.assertEqual([call.args[0].full_url.split("/api/v1")[1] for call in opener.call_args_list], list(responses))


if __name__ == "__main__":
    unittest.main(verbosity=2)
