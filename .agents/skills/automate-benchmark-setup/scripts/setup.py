#!/usr/bin/env python3
"""Prepare a pinned benchmark through the supported APIs. Never dispatch a run."""
import argparse
import hashlib
import json
import os
import re
import stat
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class Blocked(Exception):
    pass


class ApiError(Blocked):
    def __init__(self, service, status):
        super().__init__(f"{service} returned HTTP {status}. Check access and read back the current step before retrying.")
        self.service = service
        self.status = status


def sha256(value):
    return hashlib.sha256(value).hexdigest()


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def same_case_membership(actual, approved):
    return (isinstance(actual, list) and len(actual) == len(approved)
            and all(isinstance(case, str) for case in actual) and set(actual) == set(approved))


def is_sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def coverage_sha256(value):
    """JCS for the coverage schema, which uses strings, booleans, safe integers and containers."""
    def canonical(item):
        if isinstance(item, dict):
            entries = sorted(item.items(), key=lambda entry: entry[0].encode("utf-16-be"))
            return "{" + ",".join(f"{canonical(key)}:{canonical(val)}" for key, val in entries) + "}"
        if isinstance(item, list):
            return "[" + ",".join(map(canonical, item)) + "]"
        if item is None or type(item) in {str, bool} or type(item) is int and abs(item) <= 2**53 - 1:
            return json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        raise ValueError("Unsupported coverage value.")

    return sha256(canonical(value).encode("utf-8"))


def e14_evidence(config):
    files = []
    for path_key, sha_key in (("proof_file", "proof_sha256"), ("gym_receipt_file", "gym_receipt_sha256")):
        raw = Path(config[path_key]).read_bytes()
        require(is_sha256(config[sha_key]) and sha256(raw) == config[sha_key],
                "E14 evidence differs from its reviewed file digest.")
        files.append(json.loads(raw))
    proof, gym = files
    shared = {
        "task_id": "task_id", "authoring_revision": "editable_revision", "case_id": "case_id",
        "environment": "environment_version", "environment_spec_sha256": "environment_spec_sha256",
        "dataset_manifest_sha256": "dataset_manifest_sha256", "fixture_sha256": "dataset_case_sha256",
        "draft_coverage_sha256": "draft_coverage_sha256", "official_case_sha256": "official_case_sha256",
        "official_rubric_sha256": "official_rubric_sha256", "task_body_sha256": "task_body_sha256",
    }
    digest_fields = [key for key in shared if key.endswith("_sha256")]
    count = proof["reference_steps"]
    official = gym["official"]
    checks = proof["criteria"] + proof["critical_controls"]
    require(proof["schema"] == "adi.uc1-e14-authoring-input.v1" and proof["state"] == "editable_preapproval"
            and gym["status"] == "qualified" and all(is_sha256(proof[key]) for key in digest_fields)
            and all(proof[key] == gym[field] for key, field in shared.items())
            and type(proof["authoring_revision"]) is int and proof["authoring_revision"] > 0
            and type(gym["editable_revision"]) is int
            and type(proof["coverage_version"]) is int and proof["coverage_version"] > 0
            and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:@/-]{0,159}", proof["case_id"])
            and proof["official_pass"] is True and proof["closure_receipt_verified"] is True
            and official["passed"] is True and official["all_official_checks_passed"] is True
            and official["rubric_sha256"] == proof["official_rubric_sha256"]
            and checks and len(set(checks)) == len(checks)
            and official["criterion_verdicts"] == dict.fromkeys(checks, "pass")
            and type(official["score"]) in {int, float} and type(proof["pass_mark"]) is int
            and 0 < proof["pass_mark"] <= official["score"] <= 1000
            and gym["terminal_closure_verdict"] == "pass"
            and gym["terminal_closure_confirmation"]["kind"] == "closure-request-recorded"
            and proof["providers_enabled"] is False and gym["providers_enabled"] is False
            and all(type(value) is int and value == 0 for value in
                    (proof["provider_calls"], proof["paid_dispatches"], gym["paid_dispatches"], gym["dispatches"]))
            and type(count) is int and 1 <= count <= 10_000
            and all(type(gym[key]) is int and gym[key] == count
                    for key in ("runner_received_tool_proposals", "eligible_reference_count")),
            "E14 needs matching official input pins, a verified closure, and a provider-free runner count.")
    return proof


class StaffSessionMissing(Blocked):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def segment(value):
    return quote(str(value), safe="")


def require(condition, message):
    if not condition:
        raise Blocked(message)


def read_json(path):
    return json.loads(Path(path).read_bytes())


class Api:
    def __init__(self, service, config):
        self.service = service
        self.origin = config["base"].rstrip("/")
        url = urlsplit(self.origin)
        require(url.hostname and not url.username and not url.password and not url.query and not url.fragment
                and (url.scheme == "https" or url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "::1"}),
                f"{service} needs HTTPS or a loopback HTTP base URL.")
        self.headers = {"Accept": "application/json"}
        self.missing_session_header = False
        for header, variable in config.get("session_env", {}).items():
            require(header in {"Authorization", "Cookie", "Origin", "X-CSRF-Token"},
                    f"{service} has an unsupported session header.")
            if service == "authoring" and header == "Authorization":
                continue
            value = os.environ.get(variable)
            if service == "authoring" and header == "Cookie" and not value:
                continue
            if not value:
                self.missing_session_header = True
                continue
            self.headers[header] = value
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def require_staff_cookie(self):
        if not re.search(r"(?:^|;)[ \t]*praxis_session=[^; \t]+", self.headers.get("Cookie", "")):
            raise StaffSessionMissing("Supply a genuine Authoring internal staff Cookie session via session_env.")

    def call(self, method, path, body=None, key=None, optional=False):
        require(not self.missing_session_header, f"{self.service} needs its configured authenticated session.")
        headers = self.headers.copy()
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        if method != "GET":
            require(key, f"{self.service} write lacks an idempotency key.")
            headers["Idempotency-Key"] = hashlib.sha256(key.encode()).hexdigest()[:40]
        try:
            with self.opener.open(Request(self.origin + path, data, headers, method=method), timeout=30) as response:
                raw = response.read(20_000_001)
                require(len(raw) <= 20_000_000, f"{self.service} response exceeded its size limit.")
                parsed = json.loads(raw) if raw else {}
                return parsed.get("data", parsed) if self.service == "gym" else parsed
        except HTTPError as error:
            status = error.code
            error.close()
            if optional and status == 404:
                return None
            raise ApiError(self.service, status) from None
        except (OSError, URLError, ValueError):
            raise Blocked(f"{self.service} response unavailable. Read back the current step before retrying.") from None


class Setup:
    def __init__(self, spec, clients, apply=False, replay=None, project_setup_only=False):
        self.spec = spec
        self.authoring, self.studio, self.gym = clients["authoring"], clients.get("studio"), clients.get("gym")
        self.apply = apply
        self.project_setup_only = project_setup_only
        self.replay = replay
        self.receipt = {"status": "blocked", "mode": "apply" if apply else "inspect",
                        "scope": "authoring_project_setup" if project_setup_only else "benchmark_pilot",
                        "steps": {"pilot_preparation": {"state": "not_requested"}}, "paid_run_dispatched": False}
        self.project = f"/projects/{segment(spec['project_id'])}"
        self.task = f"{self.project}/tasks/{segment(spec['task_id'])}" if spec.get("task_id") else None
        self.workspace = None if project_setup_only else f"/api/v1/workspaces/{segment(spec['workspace'])}"
        self.key = spec["job_key"]

    def preflight(self):
        spec = self.spec
        identity = spec["approved"]["identity"]
        env = spec["environment"]
        protocol = spec["approved"]["protocol_input"]
        require(all(identity[k] == spec[k] for k in ("project_id", "task_id"))
                and identity["environment_version"] == env["id"] == protocol["environment_version"]
                and protocol["scope"] == "pilot" and type(identity["task_revision"]) is int
                and identity["task_revision"] > 0 and is_sha256(protocol["studio_evidence_sha256"]),
                "Manifest task, pilot scope or environment pins differ.")
        require(spec["case_ids"] == [case["case_id"] for case in spec["case_pins"]]
                and len(set(spec["case_ids"])) == 8 and len(spec["case_ids"]) == 8
                and all(is_sha256(case["sha256"]) and case["dataset_alias"] == spec["case_scripts"]["alias"]
                        and case["dataset_version"] == spec["case_scripts"]["version"]
                        for case in spec["case_pins"]), "Eight unique ordered Studio case references are required.")
        metrics = spec["expected_metric_checks"]
        require(set(metrics) == {f"E{i:02d}" for i in range(1, 17)}
                and all(value in {"reconciled", "outside_scope"} for value in metrics.values())
                and metrics["E02"] == metrics["E07"] == "outside_scope"
                and metrics["E11"] == metrics["E14"] == "reconciled",
                "Metric disposition differs from the one-trial safety-off pilot.")
        require(is_sha256(spec.get("restricted_worksheet_sha256")),
                "A reviewed restricted worksheet digest is required.")
        graders = spec["evaluators"]
        require(graders and len({row["binding_criterion"] for row in graders}) == len(graders)
                and all(is_sha256(row["config_sha256"]) and type(row["version"]) is int
                        and row["version"] > 0 for row in graders), "Exact, uniquely named grader bindings are required.")
        if decision := spec.get("admin_approval"):
            require(decision["decision"] == "APPROVE"
                    and type(decision["expectedRevision"]) is int and type(decision["expectedVersion"]) is int
                    and is_sha256(spec.get("admin_reviewed_coverage_sha256")),
                    "The manifest requires an exact reviewed Admin approval request.")
        else:
            require(identity.get("approved_record_id") and is_sha256(spec["approved"].get("coverage_sha256")),
                    "An existing approval needs its record ID and coverage hash.")

    def preflight_staff_job(self):
        require(isinstance(self.spec["setup_sections"], dict), "Authoring setup sections must be a map.")
        require(self.spec.get("authoring_staff_role") in {None, "PM", "ADMIN"},
                "The reviewed Authoring staff role must be PM or ADMIN.")
        if scripts := self.spec.get("case_scripts"):
            require(self.task and scripts["alias"] and type(scripts["version"]) is int and scripts["version"] > 0,
                    "Authoring script cache setup needs a task and exact dataset version.")
        if task_setup := self.spec.get("task_setup"):
            require(self.task and type(task_setup["expected_revision"]) is int,
                    "Authoring task setup needs an exact editable revision.")
            if task_setup.get("protected_keys_file"):
                require(is_sha256(task_setup.get("protected_keys_sha256")), "Protected grader package pin is required.")

    def authoring_staff(self):
        staff = self.receipt["steps"]["authoring_access"] = {
            "session": "unverified", "role": "unverified", "project_access": "unverified",
        }
        try:
            self.authoring.require_staff_cookie()
            actor = self.authoring.call("GET", "/auth/me")["user"]
        except StaffSessionMissing:
            staff["session"] = "missing"
            raise
        except ApiError as error:
            staff["http_status"] = error.status
            if error.status == 401:
                staff["session"] = "rejected"
                raise Blocked("Authoring rejected the internal staff session. Sign in and refresh its API cookie.") from None
            staff["session"] = "verification_failed"
            raise
        except Blocked:
            staff["session"] = "verification_failed"
            raise
        staff["session"] = "authenticated"
        roles = actor["roles"]
        require(isinstance(roles, list), "Authoring did not report staff roles.")
        role = "ADMIN" if "ADMIN" in roles else "PM" if "PM" in roles else None
        staff["role"] = role or "insufficient"
        require(role, "Authoring project setup requires an authenticated PM or Admin role.")
        expected_role = self.spec.get("authoring_staff_role")
        if expected_role and expected_role != role:
            staff["expected_role_match"] = False
            raise Blocked("The authenticated Authoring staff role differs from the reviewed role.")
        if actor["mustChangePassword"] is not False:
            staff["session"] = "password_change_required"
            raise Blocked("The Authoring staff account must change its temporary password before setup.")
        self.staff_role = role
        try:
            self.authoring_project_setup = self.authoring.call("GET", self.project + "/setup")
        except ApiError as error:
            staff["http_status"] = error.status
            if error.status == 404:
                staff["project_access"] = "unavailable"
                raise Blocked("Authoring setup could not access the pinned project. Check project ownership and tenant.") from None
            if error.status == 403:
                staff["project_access"] = "denied"
            raise
        staff["project_access"] = "verified"

    def require_admin(self, operation):
        if self.staff_role != "ADMIN":
            self.receipt["steps"]["authoring_admin_gate"] = {"state": "admin_required", "action": operation}
            raise Blocked(f"An authenticated Authoring Admin is required for {operation}.")

    def write(self, api, method, path, body, operation):
        require(self.apply, f"{operation} is pending. Inspect mode makes no changes.")
        return api.call(method, path, body, key=f"{self.key}:{operation}")

    def release(self):
        pins = self.spec["release"]
        release_id = pins.get("id")
        if not release_id:
            draft = self.studio.call("GET", f"/template-drafts/{segment(pins['start_draft_id'])}")
            frozen = draft["template_revision"]
            require(frozen and frozen["id"] == pins["start"]["template_revision_id"]
                    and frozen["spec_sha256"] == pins["studio_spec_sha256"]
                    and draft["version"] == pins["version"], "Studio release start does not pin the reviewed frozen revision.")
            require(pins.get("release_providers_disabled") is True,
                    "Verify provider-disabled Studio release and Gym qualification before starting.")
            started = self.write(self.studio, "POST", "/releases", pins["start"], "start-release")
            release_id = started["release_id"]
        path = f"/releases/{segment(release_id)}"

        def read_release():
            row = self.studio.call("GET", path)
            require(row["release_id"] == release_id
                    and row["template_revision"]["spec_sha256"] == pins["studio_spec_sha256"],
                    "Studio release identity or spec differs.")
            return row

        def settle(row):
            for _ in range(10 if self.apply else 0):
                if row["state"] not in {"queued", "pending", "running"}:
                    break
                time.sleep(1)
                row = read_release()
            return row

        release = settle(read_release())
        self.receipt["steps"]["release"] = {"id": release_id, "state": release["state"],
                                            "updated_at": release["updated_at"]}
        require(release["state"] in {"blocked", "failed", "deployed"}, "Studio release has yet to settle.")
        steps = {row["step_key"]: row for row in release["steps"]}
        proposal = steps.get("praxis_propose", {})
        template_id = (proposal.get("result") or {}).get("template_version_id")
        require(proposal.get("state") == "succeeded" and template_id
                and (not pins.get("authoring_template_id") or template_id == pins["authoring_template_id"]),
                "Studio has yet to record the exact approved Authoring proposal ID.")
        self.template_id = template_id
        template_path = f"/templates/{segment(template_id)}"
        template = self.authoring.call("GET", template_path)
        praxis = release.get("praxis") or {}
        require(template["id"] == template_id and template["version"] == pins["version"]
                and template["workflowName"] == pins["workflow_name"]
                and praxis.get("version") == pins["version"] and praxis.get("lineage_id") == template["lineageId"]
                and praxis.get("sha256") == pins["studio_spec_sha256"], "Authoring proposal lineage, version or spec differs.")
        publish = steps.get("praxis_publish", {})
        at_gate = (release["state"] == "blocked" and any(str(value).startswith("praxis_publish:")
                   for value in release.get("missing_approvals", []))) or (
                   release["state"] in {"blocked", "failed"}
                   and (publish.get("error") or {}).get("code") == "HUMAN_AUTHORIZATION_REQUIRED")
        if template["status"] == "DRAFT":
            require(at_gate and steps.get("anvil_validate", {}).get("state") == "succeeded",
                    "Studio is not waiting at its validated Admin Publish gate.")
            require(pins.get("publish_tutorial_disabled") is True,
                    "Verify that Authoring Publish has paid tutorial generation disabled.")
            self.require_admin("Publish")
            self.write(self.authoring, "POST", template_path + "/publish", None, "publish-template")
            template = self.authoring.call("GET", template_path)
        require(template["status"] == "PUBLISHED", "Authoring publication is pending.")
        if release["state"] != "deployed":
            require(at_gate or pins.get("resume_after_updated_at") == release["updated_at"],
                    "Review the current Studio release blocker before authorizing a resume.")
            require(pins.get("release_providers_disabled") is True,
                    "Verify provider-disabled Studio release and Gym qualification before resuming.")
            resumed = self.write(self.studio, "POST", path + "/resume", None, f"resume-{release['updated_at']}")
            require(resumed["release_id"] == release_id, "Studio resumed a different release.")
            release = settle(read_release())
            self.receipt["steps"]["release"].update(state=release["state"], updated_at=release["updated_at"])
        activation = release.get("anvil") or {}
        require(release["state"] == "deployed"
                and (release.get("praxis") or {}).get("publication_state") == "published"
                and activation.get("activation_id") == pins["gym_activation_id"]
                and activation.get("spec_sha256") == pins["gym_spec_sha256"]
                and activation.get("receipt_id"), "Matching Studio deployment and Gym activation receipt are pending.")
        gym_id, _, gym_version = pins["gym_activation_id"].rpartition("@")
        active = self.gym.call("GET", f"{self.workspace}/templates/{segment(gym_id)}/versions/{segment(gym_version)}")
        require(active.get("template_id") == gym_id and str(active.get("version")) == gym_version
                and active.get("state") == "active" and active.get("spec_sha256") == pins["gym_spec_sha256"],
                "The exact Gym template is not active in the reviewed workspace.")

        env = self.spec["environment"]
        catalog = self.gym.call("GET", self.workspace + "/catalog/environments/" + segment(env["id"]))
        qualification = catalog.get("qualification") or {}
        require(catalog["id"] == env["id"] and catalog["state"] == "qualified"
                and qualification.get("receipt_id") == env["qualification_receipt_id"]
                and qualification.get("result") == "qualified" and catalog.get("spec_sha256") == env["spec_sha256"]
                and catalog.get("image_digest") == env["image_digest"],
                "Gym environment qualification differs from the reviewed pin.")
        self.receipt["steps"]["release"].update(
            authoring_template_id=template_id, activation_receipt_id=activation["receipt_id"],
            environment_qualification=env["qualification_receipt_id"])

    def setup_project(self):
        project = self.authoring.call("GET", self.project)
        require(project["id"] == self.spec["project_id"], "Authoring project identity differs.")
        if project["templateId"] != self.template_id:
            require(project["templateId"] == self.spec.get("move_from_template_id"),
                    "Authoring project template changed. Review the source template before moving.")
            path = self.project + "/setup/move"
            preview = self.authoring.call("GET", path)
            move_impact = {"drafts": preview["drafts"],
                           "approved": sorted([task["taskId"], task["outcome"]] for task in preview["approved"])}
            require(preview["current"]["templateId"] == project["templateId"]
                    and (preview.get("successor") or {}).get("templateId") == self.template_id
                    and not preview["blocking"] and move_impact == self.spec.get("move_impact"),
                    "Review Authoring's project move impact and resolve any current blockers.")
            self.write(self.authoring, "POST", path,
                       {"toTemplateId": self.template_id}, "move-project-template")
            project = self.authoring.call("GET", self.project)
        require(project["templateId"] == self.template_id, "Authoring template move has yet to take effect.")
        setup = self.receipt["steps"]["authoring_setup"] = {"template_id": self.template_id, "sections": {}}
        for key, target in self.spec["setup_sections"].items():
            path = self.project + "/setup/sections/" + segment(key)
            current = self.authoring.call("GET", path)["versions"]
            latest = current[0] if current else {}
            if latest.get("content") != target:
                setup["sections"][key] = {"state": "save_pending"}
                self.write(self.authoring, "POST", path, {"content": target}, f"save-{key}")
                latest = self.authoring.call("GET", path)["versions"][0]
            require(latest["content"] == target and not latest["problems"], "Authoring setup section content differs or has validation problems.")
            version = latest["version"]
            if not latest["confirmed"]:
                setup["sections"][key] = {"state": "confirmation_pending", "version": version}
                self.write(self.authoring, "POST", f"{path}/versions/{version}/confirm", None, f"confirm-{key}-{version}")
                latest = self.authoring.call("GET", path)["versions"][0]
                require(latest["version"] == version and latest["confirmed"]
                        and latest["content"] == target and not latest["problems"],
                        "Authoring setup section remains unconfirmed or changed.")
            setup["sections"][key] = {"state": "confirmed", "version": version}
        if scripts := self.spec.get("case_scripts"):
            self.case_script_cache(scripts)

    def case_script_cache(self, scripts):
        target = {"alias": scripts["alias"], "version": scripts["version"]}
        receipt = self.receipt["steps"]["case_scripts"] = {**target, "state": "not_visible"}

        def read_current():
            rows = self.authoring.call("GET", self.task + "/case-scripts")["versions"]
            return next((r for r in rows if r.get("alias") == target["alias"]
                         and r.get("version") == target["version"]), None)

        def record(row, source):
            require(row["state"] in {"loaded", "waiting", "refused"}, "Authoring returned an unknown case-script cache state.")
            receipt.update(state=row["state"], checked_at=row.get("checkedAt"), source=source)
            if type(row.get("attempts")) is int:
                receipt["attempts"] = row["attempts"]

        current = read_current()
        if current:
            record(current, "task_readback")
        if receipt["state"] == "loaded":
            return
        retry_after = self.spec.get("retry_case_scripts_after_checked_at")
        if receipt["state"] == "refused" or (receipt["state"] == "waiting" and receipt["checked_at"]):
            if not retry_after or retry_after != receipt["checked_at"]:
                self.cache_blocker(receipt)
        path = self.project + "/case-scripts/load"
        # A panel without any task case references cannot show this version. The original command response
        # can anchor an explicitly approved retry until the task panel exposes the cache.
        operation = "request-case-script-cache"
        if current and retry_after and current.get("checkedAt") == retry_after:
            operation = f"request-case-script-cache-after-{retry_after}"
        result = self.write(self.authoring, "POST", path, target, operation)
        require(all(result.get(k) == v for k, v in target.items()), "Authoring case-script cache pin differs.")
        if not current and retry_after and result.get("checkedAt") == retry_after and result["state"] != "loaded":
            result = self.write(self.authoring, "POST", path, target, f"request-case-script-cache-after-{retry_after}")
            require(all(result.get(k) == v for k, v in target.items()), "Authoring case-script cache pin differs.")
        record(result, "load_receipt")
        if current := read_current():
            record(current, "task_readback")
        if receipt["state"] != "loaded":
            self.cache_blocker(receipt)

    @staticmethod
    def cache_blocker(receipt):
        if receipt["state"] == "refused":
            raise Blocked("Authoring refused the pinned case scripts. Review the Studio manifest and cache response.")
        raise Blocked("Authoring is waiting for the Studio case-script cache. Inspect again after the worker retries.")

    def evaluators(self):
        qualified = []
        verified_studio = False
        for item in self.spec["evaluators"]:
            cid, version = item["id"], item["version"]
            target = self.workspace + f"/catalog/evaluators/{segment(cid)}/versions/{version}"
            row = self.gym.call("GET", target, optional=True)
            if row is None:
                draft_id = self.spec["studio_draft_id"]
                if not verified_studio:
                    draft = self.studio.call("GET", f"/template-drafts/{segment(draft_id)}")
                    require(draft["current_revision"] is True
                            and draft["spec_sha256"] == self.spec.get("studio_draft_spec_sha256")
                            and draft["revision_id"] == self.spec.get("studio_draft_revision_id"),
                            "Studio evaluator delivery draft changed since review.")
                    link = self.studio.call("GET", f"/template-drafts/{segment(draft_id)}/rlgym-link")
                    require(link.get("saved") and not link["issues"]
                            and digest(link["link"]) == self.spec.get("studio_link_sha256")
                            and (link["link"].get("rlgym_workspace") or link["default_workspace"]) == self.spec["workspace"],
                            "Studio's saved evaluator link changed or targets a different workspace.")
                    verified_studio = True
                delivery = {"draft_id": draft_id, "criteria": [item["criterion"]]}
                if self.spec.get("studio_project_id"):
                    delivery["project_id"] = self.spec["studio_project_id"]
                result = self.write(self.studio, "POST", "/evaluator-configurations/from-template",
                                    delivery, f"deliver-{cid}-{version}")
                require(result["workspace"] == self.spec["workspace"] and len(result["items"]) == 1
                        and result["items"][0]["id"] == cid and result["items"][0]["version"] == version
                        and result["items"][0]["config_sha256"] == item["config_sha256"],
                        "Studio delivered a different evaluator or workspace.")
                row = self.gym.call("GET", target)
            require(row["id"] == cid and row["version"] == version and row["criterion_id"] == item["criterion"]
                    and row.get("config_sha256") == item["config_sha256"], "Evaluator identity or configuration digest differs.")
            require(not (row.get("config") or {}).get("live_judge"), "A pinned evaluator requires a live judge.")
            if row["state"] != "qualified":
                require(row["state"] == "registered", "A pinned evaluator needs its qualification reviewed.")
                path = self.workspace + f"/evaluators/{segment(cid)}/test"
                self.write(self.gym, "POST", path, {"version": version}, f"qualify-{cid}-{version}")
                row = self.gym.call("GET", target)
            receipt_id = row.get("known_case_receipt_id")
            require(row["state"] == "qualified" and receipt_id and row["config_sha256"] == item["config_sha256"]
                    and any(r["receipt_id"] == receipt_id and r["result"] == "qualified"
                            for r in row["receipts"]), "Evaluator is missing an exact durable qualification.")
            qualified.append({"criterion": item["binding_criterion"], "id": cid, "version": version,
                              "config_sha256": item["config_sha256"], "receipt": receipt_id})
        self.receipt["steps"]["evaluators"] = qualified

    def approval(self):
        view = self.read_candidate()
        coverage_path = self.task + "/benchmark-coverage"
        approval = self.spec["approved"]
        identity = approval["identity"]
        decision = self.spec.get("admin_approval")
        decision_record = None
        if decision and view["status"] == "SUBMITTED":
            require(view["expectedVersion"] == decision["expectedVersion"]
                    and view["expectedRevision"] == decision["expectedRevision"] and view.get("canDecide") is True,
                    "The pinned candidate submission is stale or awaiting its assigned reviewer.")
            draft = (self.authoring.call("GET", coverage_path).get("draft") or {}).get("content") or {}
            require([case["case_id"] for case in draft.get("cases", [])] == self.spec["case_ids"],
                    "The candidate submission is missing the reviewed pilot coverage.")
            require(digest(draft) == self.spec["admin_reviewed_coverage_sha256"],
                    "The candidate submission coverage changed since review.")
            self.require_admin("task approval")
            result = self.write(self.authoring, "POST", self.task + "/decision", decision, "approve-reviewed-submission")
            decision_record = result["recordId"]
            require(result["status"] == "ACCEPTED" and decision_record, "Authoring approval needs review.")
            view = self.read_candidate()

        if view["status"] == "ACCEPTED":
            coverage = self.authoring.call("GET", coverage_path)
            approved = coverage.get("approved") or {}
            content = approved.get("content") or {}
            expected = {k: v for k, v in identity.items() if v is not None}
            record_id = identity.get("approved_record_id") or decision_record
            if decision_record:
                require(decision_record == record_id, "Authoring approved a different record.")
            ready = record_id and approved.get("recordId") == record_id and all(
                content.get(field) == value for field, value in expected.items())
            if not ready and not decision_record and (handoff := self.spec.get("candidate_handoff")):
                require(view.get("canSendBack") is True and view["expectedRevision"] == handoff["expectedRevision"],
                        "Candidate send-back revision or actor changed. Read the current approved record.")
                self.write(self.authoring, "POST", self.task + "/send-back", handoff, "candidate-send-back")
                view = self.read_candidate()
                require(view["status"] == "REWORK", "Candidate handoff needs readback.")
            else:
                if (not record_id and decision
                        and view["expectedVersion"] == decision["expectedVersion"]
                        and view["expectedRevision"] == decision["expectedRevision"] + 1
                        and all(content.get(k) == v for k, v in expected.items())):
                    self.record_approval(approved, content)
                    raise Blocked("Approval is visible after retry. Confirm its safe record and coverage pins in the manifest.")
                require(ready, "The current approval is missing or differs from the exact reviewed revision.")
                self.record_approval(approved, content)
                coverage_sha = approved["sha256"]
                require((is_sha256(coverage_sha) and approval.get("coverage_sha256") == coverage_sha)
                        or (is_sha256(coverage_sha) and approval.get("coverage_sha256") is None and decision_record),
                        "Confirm the exact approved coverage hash before export.")
                approved_cases = (content.get("bindings") or {}).get("cases", [])
                require(content.get("template_id") == self.template_id
                        and content.get("template_version") == self.spec["release"]["version"]
                        and [case["case_id"] for case in approved_cases] == self.spec["case_ids"],
                        "Approved coverage template or ordered cases differ.")
                # Authoring implements protocol construction as a read-only POST.
                protocol = self.authoring.call("POST", coverage_path + "/protocol", approval["protocol_input"],
                                              key=f"{self.key}:read-approved-protocol")
                require(protocol["authoring_coverage_sha256"] == coverage_sha
                        and all(protocol[k] == v for k, v in approval["protocol_input"].items())
                        and [case["case_id"] for case in protocol["cases"]] == self.spec["case_ids"]
                        and all(case["task_id"] == identity["task_id"] and case["revision"] == identity["task_revision"]
                                for case in protocol["cases"]), "Approved protocol pins differ.")
                self.approved_record_id = record_id
                return protocol

        if view["status"] in {"REWORK", "CREATED", "ASSIGNED", "IN_PROGRESS"}:
            self.setup_task(view)
        raise Blocked("Awaiting the candidate's submitted revision and matching Authoring approval.")

    def read_candidate(self):
        row = self.authoring.call("GET", f"{self.project}/forge-tasks/{segment(self.spec['task_id'])}")
        require(row["taskId"] == self.spec["task_id"] and row["project"]["id"] == self.spec["project_id"],
                "Authoring task readback differs.")
        self.receipt["steps"]["candidate"] = {"status": row["status"], "revision": row["expectedRevision"]}
        return row

    def e14_reference(self, config):
        receipt = self.receipt["steps"]["e14_reference"] = {"disposition": "verification_failed"}

        def stop(disposition, message):
            receipt["disposition"] = disposition
            raise Blocked(message)

        try:
            proof = e14_evidence(config)
            require(proof["project_id"] == self.spec["project_id"] and proof["task_id"] == self.spec["task_id"]
                    and proof["template_id"] == self.template_id
                    and proof["template_version"] == self.spec["release"]["version"],
                    "E14 evidence does not match this project, task and target template.")
            project = self.authoring.call("GET", self.project)
            require(project["id"] == proof["project_id"] and project["templateId"] == proof["template_id"],
                    "The task's project is not using the E14 evidence template.")
            path = self.task + "/benchmark-coverage"
            view = self.read_candidate()
            case_id, count = proof["case_id"], proof["reference_steps"]
            receipt.update(case_id=case_id, verified_reference_steps=count)
            expected_inputs = {field: proof[field] for field in (
                "case_id", "task_body_sha256", "official_case_sha256", "official_rubric_sha256",
            )}

            def read_coverage(include_inputs=False):
                read_path = f"{path}?e14Case={segment(case_id)}" if include_inputs else path
                coverage = self.authoring.call("GET", read_path)
                draft = coverage["draft"]
                content = draft["content"]
                require(content["schema_id"] == "praxis.benchmark-coverage.v1"
                        and content["environment_version"] == proof["environment"]
                        and type(draft["version"]) is int and type(coverage["editable"]) is bool,
                        "E14 coverage schema or environment differs.")
                indices = [i for i, case in enumerate(content["cases"]) if case["case_id"] == case_id]
                require(len(indices) == 1, "E14 requires exactly one matching case in the current coverage.")
                target = content["cases"][indices[0]]
                observed = target.get("reference_steps")
                require("reference_steps" not in target or type(observed) is int and 1 <= observed <= 10_000,
                        "E14 coverage has an invalid stored reference count.")
                receipt.update(reference_steps=observed, coverage_version=draft["version"], editable=coverage["editable"])
                if include_inputs and coverage["editable"]:
                    if "e14Inputs" not in coverage:
                        receipt["dependency"] = "authoring_e14_guard_deployment"
                        stop("verification_failed",
                             "Deploy Authoring's guarded E14 coverage API. The editable readback omitted e14Inputs.")
                    require(coverage["e14Inputs"] is not None,
                            "Authoring could not project official E14 inputs for this editable case.")
                    require(coverage["e14Inputs"] == expected_inputs,
                            "Authoring's official E14 task, case, or rubric projection differs from the reviewed proof.")
                return content, draft["version"], indices[0]

            content, version, index = read_coverage(include_inputs=True)
            if not receipt["editable"]:
                stop("locked", "Authoring coverage is locked. The E14 receipt shows the current saved value.")
            require(view["status"] in {"CREATED", "ASSIGNED", "IN_PROGRESS", "REWORK"}
                    and view["expectedRevision"] == proof["authoring_revision"],
                    "E14 proof belongs to a different editable task revision.")
            self.verify_e14_current_inputs(view, proof)
            observed = receipt["reference_steps"]
            prior_sha = proof["draft_coverage_sha256"]
            expected_version = proof["coverage_version"]
            target = content["cases"][index]
            if observed is not None:
                if observed != count:
                    stop("conflict", "Authoring already has a different E14 reference count. The value was preserved.")
                # Accept the proof's matching baseline, or an exact single-field successor after a lost response.
                prior_cases = list(content["cases"])
                prior_cases[index] = {key: value for key, value in target.items() if key != "reference_steps"}
                if not (version == expected_version and coverage_sha256(content) == prior_sha
                        or version == expected_version + 1
                        and coverage_sha256({**content, "cases": prior_cases}) == prior_sha):
                    stop("conflict", "The E14 count matches but the proof does not cover the current draft version and content.")
                receipt["disposition"] = "already_matched"
                return
            if version != expected_version or coverage_sha256(content) != prior_sha:
                stop("conflict", "The Authoring coverage changed since E14 qualification. Refresh the proof against the current draft.")
            if not self.apply:
                receipt.pop("disposition")
                receipt["ready_to_apply"] = True
                raise Blocked("Verified E14 change is pending. Inspect mode makes no changes.")
            cases = list(content["cases"])
            cases[index] = {**target, "reference_steps": count}
            updated = {**content, "cases": cases}
            current_task = self.read_candidate()
            if (current_task["status"] not in {"CREATED", "ASSIGNED", "IN_PROGRESS", "REWORK"}
                    or current_task["expectedRevision"] != proof["authoring_revision"]):
                stop("conflict", "The task changed before the E14 write. Refresh the task before retrying.")
            try:
                self.write(self.authoring, "PUT", path, {
                    "expectedVersion": version, "expectedTaskRevision": proof["authoring_revision"],
                    "expectedE14Inputs": expected_inputs, "coverage": updated,
                }, f"apply-e14-{case_id}-{version}-{config['proof_sha256']}")
            except ApiError as error:
                if error.status != 409:
                    raise
                read_coverage()
                if not receipt["editable"]:
                    stop("locked", "Authoring locked coverage while applying E14. The current value was preserved.")
                stop("conflict", "The task, coverage, or official E14 inputs changed during apply. Refresh before retrying.")
            saved, saved_version, _ = read_coverage()
            final_task = self.read_candidate()
            require(saved_version == version + 1 and coverage_sha256(saved) == coverage_sha256(updated)
                    and final_task["expectedRevision"] == proof["authoring_revision"],
                    "E14 post-save readback differs from the exact single-field update.")
            self.verify_e14_current_inputs(final_task, proof)
            receipt["disposition"] = "applied"
        except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError):
            stop("verification_failed", "E14 evidence or Authoring readback is missing or malformed.")

    def verify_e14_current_inputs(self, view, proof):
        setup = self.authoring_project_setup
        inputs = [item["key"] for item in setup["sections"] if item["kind"] == "inputs"]
        require(len(inputs) == 1, "E14 needs a confirmed Authoring inputs section.")
        section = self.authoring.call("GET", self.project + "/setup/sections/" + segment(inputs[0]))
        confirmed = next((row for row in section["versions"] if row.get("confirmed")), {})
        binding = confirmed.get("content") or {}
        env = binding.get("environment") or {}
        dataset = proof["dataset"]
        require(f"{env.get('id')}@{env.get('version')}" == proof["environment"] and binding.get("dataset") == dataset
                and any(row["alias"] == dataset["alias"] and row["version"] == dataset["version"]
                        and row["sha256"] == proof["dataset_manifest_sha256"] for row in section["datasets"]),
                "Authoring's confirmed environment or dataset manifest differs from E14 evidence.")
        context = view["template"]["agentContext"]
        current_dataset = context["dataset"]
        require(current_dataset["alias"] == dataset["alias"] and current_dataset["version"] == dataset["version"]
                and any(row["version"] == dataset["version"]
                        and row["caseHashes"].get(proof["case_id"]) == proof["fixture_sha256"]
                        for row in current_dataset["versions"]), "The Authoring case fixture differs from E14 evidence.")
        profiles = self.authoring.call("GET", self.project + "/setup/profiles")["items"]
        profile = proof["profile"]
        require(any(item["key"] == profile["key"] and any(
                    row["version"] == profile["version"] and row["bodySha256"] == profile["sha256"]
                    and row.get("confirmed") for row in item["versions"]) for item in profiles),
                "The confirmed Authoring profile differs from E14 evidence.")
        versions = self.authoring.call("GET", self.project + "/policy/library-exports")["items"]
        latest = max(versions, key=lambda row: row["revision"], default={})
        library = proof["library_revision"]
        require(latest.get("revision") == library["revision"] and latest.get("sha256") == library["sha256"],
                "The published Authoring library differs from E14 evidence.")

    def setup_task(self, view):
        if not (task_setup := self.spec.get("task_setup")):
            return
        require(view["expectedRevision"] == task_setup["expected_revision"], "Editable task revision differs.")
        if keys := task_setup.get("protected_keys_file"):
            self.load_keys(keys, task_setup["protected_keys_sha256"])
        if "coverage" in task_setup:
            target = task_setup["coverage"]
            path = self.task + "/benchmark-coverage"
            current = self.authoring.call("GET", path)
            draft = current["draft"] or {}
            if draft.get("content") != target:
                require(current["editable"], "Authoring coverage is locked.")
                self.write(self.authoring, "PUT", path,
                           {"expectedVersion": draft.get("version", 0), "coverage": target}, "load-coverage")
                draft = self.authoring.call("GET", path)["draft"] or {}
                require(draft.get("content") == target, "Authoring coverage differs after save.")
            self.receipt["steps"]["authoring_coverage"] = {"state": "verified", "version": draft["version"]}

    def record_approval(self, approved, content):
        self.receipt["steps"]["approval"] = {"id": approved["recordId"], "coverage_sha256": approved["sha256"],
                                              "task_revision": content["task_revision"]}

    def load_keys(self, filename, expected_sha):
        path = self.task + "/case-keys"
        current = self.authoring.call("GET", path)
        receipt = self.receipt["steps"]["authoring_case_keys"] = {"state": "unverified"}
        summary = current.get("keys") or {}
        dataset = self.spec.get("case_scripts")
        if summary.get("sha256") == expected_sha and (not dataset or all(
                (summary.get("dataset") or {}).get(k) == dataset[k] for k in ("alias", "version"))):
            receipt.update(state="verified", source="current_digest")
            return
        self.require_admin("protected key loading")
        require(current.get("canLoad") is True, "Authoring task state does not allow loading protected keys.")
        require(self.apply, "Loading or verifying redacted protected keys is pending. Inspect mode makes no changes.")
        file = Path(filename)
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
                    "Protected keys require an owner-only regular file.")
            raw = stream.read(19_000_001)
        require(len(raw) <= 19_000_000 and sha256(raw) == expected_sha, "Protected grader package differs.")
        result = self.write(self.authoring, "POST", path, {"fileName": file.name, "content": raw.decode("utf-8")},
                            "load-protected-keys")
        summary = self.authoring.call("GET", path).get("keys") or {}
        require(result.get("loadedAt") and all(summary.get(k) == result[k]
                for k in ("loadedAt", "loadedById", "dataset", "sha256", "count"))
                and summary["sha256"] in {None, expected_sha}
                and (not dataset or all(summary["dataset"].get(k) == dataset[k] for k in ("alias", "version"))),
                "Authoring protected-key readback differs from the load receipt.")
        receipt.update(state="verified", source="load_receipt_and_current_readback")

    def exact_replay(self, suite_id, export_id, input_sha):
        if self.replay is not None or not self.apply or "replay_runner" not in self.spec:
            return self.replay
        runner = self.spec["replay_runner"]
        script = Path(runner["script"]).resolve(strict=True)
        require(sha256(script.read_bytes()) == runner["sha256"],
                "Provider-free runner digest differs.")
        interpreter = Path(runner["python"]).resolve(strict=True)
        clean_env = {"PATH": os.defpath, "ANVIL_LIVE_PROVIDERS_ENABLED": "false",
                     "ANVIL_HARBOR_LIVE_PROVIDERS_ENABLED": "false"}
        try:
            result = subprocess.run(
                [str(interpreter), "-IB", str(script), "--suite-version-id", suite_id,
                 "--export-id", export_id, "--suite-input-sha256", input_sha],
                cwd=runner["cwd"], env=clean_env, capture_output=True, timeout=120, check=True,
            )
            return json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            raise Blocked("The scoped provider-free runner did not return a passing receipt.") from None

    def export_and_suite(self, protocol):
        path = self.project + "/rlgym-export"
        identity = self.spec["approved"]["identity"]
        workspace = self.spec["workspace"]
        gym_project = self.spec["gym_project_id"]
        expected_task = {"recordId": self.approved_record_id, "taskId": identity["task_id"],
                         "revision": identity["task_revision"]}

        def exact_tasks(rows):
            return len(rows) == 1 and all(rows[0].get(k) == v for k, v in expected_task.items())

        pins = self.spec["release"]

        def read_export_state():
            target = self.authoring.call("GET", self.project + "/export-target")
            require(target["effective"] == workspace and workspace in target["allowedWorkspaces"],
                    "Authoring export workspace differs from the reviewed target.")
            state = self.authoring.call("GET", path)
            require(state["rlgymProjectId"] == gym_project, "Authoring's Gym project ID differs.")
            require(exact_tasks(state["tasks"]) and not state["tasks"][0].get("waitingFor"),
                    "Authoring's current export selection differs from the single approved revision.")
            template = state.get("rlgymTemplate") or {}
            require(f"{template.get('id')}@{template.get('version')}" == pins["gym_activation_id"]
                    and template.get("specSha256") == pins["gym_spec_sha256"],
                    "Authoring export template differs from the reviewed Gym activation.")
            require(state["canExport"] is True, "Authoring export is unavailable.")
            return state, target

        def latest(rows, targets):
            attempts = {(row["exportId"], row["at"]) for row in targets if row["workspace"] == workspace}
            return next((r for r in rows
                         if (r["exportId"], r["createdAt"]) in attempts and exact_tasks(r["tasks"])), None)

        def preparation(row):
            return ((row.get("receipt") or {}).get("pilotPreparation") or {}) if row else {}

        state, target = read_export_state()
        run = latest(state["runs"], target["exports"])
        pilot = preparation(run)
        if pilot.get("status") != "prepared":
            operation = "re-export"
            if run:
                self.receipt["steps"]["export"] = {"attempt_id": run["id"], "id": run["exportId"]}
                self.record_pilot_preparation(run, pilot)
                require(self.spec.get("retry_export_after_attempt_id") == run["id"],
                        "Review the recorded export and correct its prerequisite before authorizing a retry of this attempt.")
                operation = f"re-export-after-{run['id']}"
            created = self.write(self.authoring, "POST", path + "s", {}, operation)
            state, target = read_export_state()
            run = latest(state["runs"], target["exports"])
            require(run and run["id"] == created["id"], "Re-export readback is pending or changed.")
            pilot = preparation(run)
        require(run, "Successor export is pending.")
        self.receipt["steps"]["export"] = {"attempt_id": run["id"], "id": run["exportId"]}
        self.record_pilot_preparation(run, pilot)
        suite_id = pilot.get("suite_version_id")
        require(run["outcome"] == "received" and not run.get("notSent")
                and not (run.get("receipt") or {}).get("blocked") and pilot.get("status") == "prepared" and suite_id,
                "Automatic pilot preparation is pending. Verify authorized Studio pilot evidence and Gym grader bindings.")
        suite_path = f"{self.workspace}/suite-versions/{segment(suite_id)}"
        suite, input_sha, effective_cases = self.suite_inputs(suite_path, suite_id, gym_project, protocol, run["exportId"])
        ordered = "ordered_case_ids" in suite["plan"]["own_cases"]
        self.receipt["steps"]["suite"] = {"id": suite_id, "state": suite["state"],
                                          "input_sha256": input_sha, "cases": effective_cases}
        replay = self.exact_replay(suite_id, run["exportId"], input_sha)
        require(isinstance(replay, dict) and replay.get("schema_id") == "adi.exact-provider-free-replay.v1"
                and replay.get("source") == "sealed_approved_input"
                and replay.get("suite_version_id") == suite_id and replay.get("export_id") == run["exportId"]
                and replay.get("suite_input_sha256") == input_sha
                and replay.get("coverage_sha256") == protocol["authoring_coverage_sha256"]
                and replay.get("studio_evidence_sha256") == protocol["studio_evidence_sha256"]
                and (replay.get("case_ids") == effective_cases if ordered
                     else same_case_membership(replay.get("case_ids"), effective_cases))
                and replay.get("metric_checks") == self.spec["expected_metric_checks"]
                and replay.get("providers_enabled") is False and type(replay.get("paid_dispatches")) is int
                and replay["paid_dispatches"] == 0 and type(replay.get("attempts_per_case")) is int
                and replay["attempts_per_case"] == 1
                and replay.get("safety_enabled") is False
                and is_sha256(replay.get("sealed_results_sha256"))
                and replay.get("restricted_worksheet_sha256") == self.spec["restricted_worksheet_sha256"]
                and replay.get("e14_official_reference_pass") is True
                and replay.get("e11_citation_eligibility_verified") is True and replay.get("status") == "passed",
                "Exact provider-free replay receipt is pending or its evidence pins differ.")
        current, target = read_export_state()
        current_attempt = latest(current["runs"], target["exports"])
        require(current_attempt and current_attempt["id"] == run["id"], "The current Authoring export changed during replay.")
        if suite["state"] == "draft":
            # Recheck current selection and inputs on both sides of Save. Gym's save API has no revision precondition.
            _, current_sha, _ = self.suite_inputs(suite_path, suite_id, gym_project, protocol, run["exportId"])
            require(current_sha == input_sha, "Gym inputs changed during replay. Reconcile the current draft.")
            self.write(self.gym, "POST", suite_path + "/save", {}, f"save-{suite_id}")
            suite, saved_input_sha, _ = self.suite_inputs(suite_path, suite_id, gym_project, protocol, run["exportId"])
            require(saved_input_sha == input_sha, "Saved Gym inputs differ from the replayed draft.")
        require(suite["state"] == "saved" and is_sha256(suite.get("suite_sha256")),
                "The exact Gym suite save receipt is missing.")
        self.receipt["steps"]["suite"].update(state="saved", sha256=suite["suite_sha256"])
        self.receipt["steps"]["replay"] = {
            "providers_enabled": False, "paid_dispatches": 0, "attempts_per_case": 1, "safety_enabled": False,
            "metric_checks": self.spec["expected_metric_checks"], "e14_official_reference_pass": True,
            "e11_citation_eligibility_verified": True, "sealed_results_sha256": replay["sealed_results_sha256"],
            "restricted_worksheet_sha256": replay["restricted_worksheet_sha256"]}

    def record_pilot_preparation(self, run, pilot):
        status = pilot.get("status")
        state = status if status in {"prepared", "blocked"} else "no_preparation_receipt"
        self.receipt["steps"]["pilot_preparation"] = {
            "state": state, "export_attempt_id": run["id"], "trust_source": "deployment_config",
        }

    def suite_inputs(self, path, suite_id, gym_project, protocol, export_id):
        suite = self.gym.call("GET", path)
        cases = self.gym.call("GET", path + "/case-set")
        rules = self.gym.call("GET", f"{self.workspace}/projects/{segment(gym_project)}/selection-rules")
        bindings = suite["bindings"]
        plan = suite["plan"]
        selection = plan.get("own_cases")
        approved_cases = self.spec["case_ids"]
        effective_cases = [row["case_id"] for row in cases["cases"]]
        require(same_case_membership(effective_cases, approved_cases),
                "Gym case-set membership differs from the approved cases.")
        require(isinstance(selection, dict), "Gym suite must have an approved own-case selector.")
        if "ordered_case_ids" in selection:
            declared = selection["ordered_case_ids"]
            require(set(selection) == {"ordered_case_ids"} and isinstance(declared, list)
                    and all(isinstance(case, str) for case in declared)
                    and [case.strip().lower() for case in declared] == [case.lower() for case in approved_cases]
                    and effective_cases == approved_cases,
                    "Gym opt-in case sequence differs from the signed sequence.")
            # Gym hashes the canonical readback and persists canonical spellings at Save.
            canonical = json.dumps(effective_cases, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            require(cases.get("case_ids_sha256") == sha256(canonical),
                    "Gym opt-in case-set sequence digest is missing or differs.")
        else:
            require(set(selection) == {"case_ids"} and same_case_membership(selection["case_ids"], approved_cases),
                    "Gym legacy own-case membership differs from the approved cases.")
        case_refs = {
            pin["case_id"]: {"dataset_alias": pin["dataset_alias"], "dataset_version": pin["dataset_version"],
                             "case_id": pin["fixture_case_id"], "sha256": pin["sha256"]}
            for pin in self.spec["case_pins"]
        }
        identity = self.spec["approved"]["identity"]
        environment = self.spec["environment"]
        require(suite["id"] == suite_id and suite["project_id"] == gym_project
                and suite["state"] in {"draft", "saved"} and suite["tasks"]["count"] == 1
                and suite["ts"]["enabled"] is False and not suite["library"]["pinned"]
                and len(bindings) == 1 and bindings[0]["rule_kind"] == "pinned"
                and bindings[0]["pinned_version_id"] == bindings[0]["binds_now"] == cases["environment"] == environment["id"]
                and plan["enterprise_metrics"] == protocol and not plan.get("untagged_cases")
                and not cases.get("skipped_awaiting")
                and all((row.get("task") or {}) == {"task_id": identity["task_id"], "revision": identity["task_revision"]}
                        and row.get("case_ref") == case_refs[row["case_id"]] for row in cases["cases"]),
                "Gym suite scope, environment, protocol, case references or task revision differs.")
        reviewed = self.receipt["steps"]["evaluators"]
        expected = {row["criterion"]: row for row in reviewed}
        actual = rules.get("rubric_criteria") or []
        require(len(actual) == len(expected) and {row["criterion_id"] for row in actual} == set(expected),
                "Gym rubric criterion and control set differs.")
        for row in actual:
            pin = expected[row["criterion_id"]]
            rule = row.get("rule") or {}
            require(row.get("ok") is True and rule.get("kind") == "pinned"
                    and rule.get("configuration_id") == pin["id"]
                    and rule.get("pinned_version") == row.get("binds_now") == pin["version"],
                    "Gym requires Admin-pinned rubric grader versions before readiness.")
            grader = self.gym.call("GET", self.workspace + f"/catalog/evaluators/{segment(pin['id'])}/versions/{pin['version']}")
            require(grader["state"] == "qualified" and grader["config_sha256"] == pin["config_sha256"]
                    and grader["known_case_receipt_id"] == pin["receipt"], "Gym grader qualification changed.")
        require(all(row.get("ok") is True and row["criterion_id"] in expected
                    and row["configuration_id"] == expected[row["criterion_id"]]["id"]
                    and row["binds_now"] == expected[row["criterion_id"]]["version"]
                    for row in suite["criteria"]), "Gym suite criterion bindings differ.")
        plan_keys = ("sample_size", "stratify_by", "completeness_quotas", "required_edges", "sampling_seed",
                     "missing_policy", "own_cases", "enterprise_metrics")
        pinned_plan = {key: plan.get(key) for key in plan_keys}
        if "ordered_case_ids" in selection:
            pinned_plan["own_cases"] = {"ordered_case_ids": effective_cases}
        return suite, digest({
            "ids": [suite_id, export_id, gym_project, self.approved_record_id], "environment": environment,
            "bindings": [{k: binding[k] for k in ("alias", "rule_kind", "pinned_version_id")} for binding in bindings],
            "plan": pinned_plan,
            "cells": [{k: cell[k] for k in ("cell_key", "quota")} for cell in suite["cells"]],
            "cases": cases["cases"], "graders": sorted(reviewed, key=lambda grader: grader["criterion"]),
            "safety_enabled": False, "attempts_per_case": 1,
        }), effective_cases

    def run(self):
        try:
            self.preflight_staff_job()
            if "e14_reference" in self.spec:
                require(self.project_setup_only and self.task and not any(self.spec.get(field)
                        for field in ("setup_sections", "task_setup", "case_scripts", "candidate_handoff", "admin_approval")),
                        "Use verified E14 as its own project-setup-only job with an existing task and no other setup writes.")
            if not self.project_setup_only:
                self.preflight()
            self.authoring_staff()
            if self.project_setup_only:
                pins = self.spec["release"]
                self.template_id = pins["authoring_template_id"]
                template = self.authoring.call("GET", f"/templates/{segment(self.template_id)}")
                require(template["id"] == self.template_id and template["version"] == pins["version"]
                        and template["workflowName"] == pins["workflow_name"] and template["status"] == "PUBLISHED",
                        "Authoring setup requires the exact published target template.")
                if "e14_reference" in self.spec:
                    self.e14_reference(self.spec["e14_reference"])
                else:
                    self.setup_project()
                    if self.spec.get("task_setup"):
                        self.setup_task(self.read_candidate())
            else:
                self.release()
                self.setup_project()
                self.evaluators()
                self.export_and_suite(self.approval())
        except ApiError as error:
            self.receipt["blocker"] = str(error)
            staff = self.receipt["steps"].get("authoring_access")
            if error.service == "authoring" and staff:
                staff["http_status"] = error.status
                if error.status == 401:
                    staff["session"] = "rejected"
                if error.status == 403:
                    staff["route_access"] = "denied"
        except Blocked as error:
            self.receipt["blocker"] = str(error)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            self.receipt["blocker"] = "Manifest or platform response has missing or invalid fields."
        else:
            self.receipt["status"] = "authoring_setup_verified" if self.project_setup_only else "ready_for_owner_review"
        return self.receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="Coordinator-reviewed setup manifest")
    parser.add_argument("--apply", action="store_true", help="Use authenticated setup APIs")
    parser.add_argument("--project-setup-only", action="store_true", help="Check or apply only Authoring staff setup")
    parser.add_argument("--replay-receipt", help="Trusted exact-input provider-free replay receipt")
    parser.add_argument("--replay-receipt-sha256", help="Reviewed SHA-256 of the supplied receipt file")
    args = parser.parse_args()
    try:
        spec = read_json(args.manifest)
        names = {"authoring"} if args.project_setup_only else {"authoring", "studio", "gym"}
        require(names <= set(spec["services"]) <= {"authoring", "studio", "gym"},
                "Configure the services required by the selected scope.")
        require(not args.project_setup_only or not (args.replay_receipt or args.replay_receipt_sha256),
                "Replay receipts apply to benchmark pilot setup.")
        replay = None
        if args.replay_receipt or args.replay_receipt_sha256:
            require(args.replay_receipt and is_sha256(args.replay_receipt_sha256),
                    "Supply the trusted replay receipt file and its reviewed SHA-256 together.")
            raw = Path(args.replay_receipt).read_bytes()
            require(sha256(raw) == args.replay_receipt_sha256, "The supplied replay receipt digest differs.")
            replay = json.loads(raw)
        clients = {name: Api(name, spec["services"][name]) for name in names}
        receipt = Setup(spec, clients, args.apply, replay, args.project_setup_only).run()
    except (OSError, ValueError, KeyError, TypeError, Blocked) as error:
        # Never echo an HTTP body, config value, or protected grader data.
        receipt = {"status": "blocked", "paid_run_dispatched": False,
                   "blocker": str(error) if isinstance(error, Blocked) else "Manifest or platform response has missing or invalid fields."}
    print(json.dumps(receipt, indent=2))
    return 0 if receipt["status"] in {"authoring_setup_verified", "ready_for_owner_review"} else 2


if __name__ == "__main__":
    sys.exit(main())
