#!/usr/bin/env python3
"""Configure and run an owner-approved, pinned RL Gym benchmark."""
import argparse
import hashlib
import json
import os
import re
import shlex
import stat
import sys
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class Blocked(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def segment(value):
    require(isinstance(value, str) and bool(value) and value not in {".", ".."}, "Invalid Gym identifier.")
    return quote(value, safe="")


def decimal(value):
    number = Decimal(str(value))
    require(number.is_finite(), "Use a finite numeric value.")
    return number


def reviewed_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


SESSION_FIELDS = {
    "configurer": ("RL_GYM_STAFF_COOKIE", "RL_GYM_CSRF_TOKEN"),
    "starter": ("RL_GYM_ADMIN2_COOKIE", "RL_GYM_ADMIN2_CSRF_TOKEN"),
}


def read_session(path, role, plan):
    cookie_key, csrf_key = SESSION_FIELDS[role]
    needed = {cookie_key, csrf_key, "RL_GYM_API_BASE", "RL_GYM_WEB_ORIGIN"}
    values = {}
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        mode = os.fstat(stream.fileno())
        require(stat.S_ISREG(mode.st_mode) and mode.st_uid == os.getuid() and mode.st_mode & 0o077 == 0
                and mode.st_size <= 65_536, "Use a small, owner-only regular env file.")
        for line in stream:
            match = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*)$", line)
            if match and match[1] in needed:
                key, raw = match.groups()
                parts = shlex.split(raw, comments=True)
                require(key not in values and len(parts) <= 1, "A Gym session assignment is duplicated or malformed.")
                values[key] = parts[0] if parts else ""
    base = values.get("RL_GYM_API_BASE", "").rstrip("/")
    origin = values.get("RL_GYM_WEB_ORIGIN", "").rstrip("/")
    require(base == plan["api_base"] and origin == plan["web_origin"], "Gym session origin or API base differs from the reviewed plan.")
    for endpoint in (base, origin):
        url = urlsplit(endpoint)
        require(url.hostname and not (url.username or url.password or url.path or url.query or url.fragment)
                and (url.scheme == "https" or url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}),
                "Use a reviewed HTTPS or loopback Gym origin.")
    session = values.get(cookie_key, "").removeprefix("anvil_session=")
    csrf = values.get(csrf_key, "")
    require(re.fullmatch(r"[A-Za-z0-9_-]{64}", session) and re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf),
            "Fill the matching Gym session cookie and CSRF token for the selected actor.")
    return base, {"Cookie": "anvil_session=" + session, "Origin": origin, "X-CSRF-Token": csrf}


class Gym:
    def __init__(self, base, headers):
        self.base = base
        self.headers = headers
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method, path, body=None, *, key=None, pdf=False, optional=False):
        headers = {**self.headers, "Accept": "application/pdf" if pdf else "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, allow_nan=False, separators=(",", ":")).encode()
            headers["Content-Type"] = "application/json"
        if key:
            headers["Idempotency-Key"] = key
        try:
            with self.opener.open(Request(self.base + path, data, headers, method=method),
                                  timeout=180 if pdf or "/report/pdf" in path else 60) as response:
                raw = response.read(32_000_001)
        except HTTPError as exc:
            if optional and exc.code == 404:
                return None
            if exc.code == 401:
                raise Blocked("Gym rejected the session. Refresh the designated person's normal sign-in.") from None
            if exc.code == 403:
                raise Blocked("Gym denied the action. Check the actor's workspace role, origin and same-session CSRF token.") from None
            raise Blocked(f"Gym returned HTTP {exc.code}. Reconcile current state before retrying.") from None
        except (OSError, URLError):
            raise Blocked("Gym response unavailable. Any attempted write requires readback before retrying.") from None
        require(len(raw) <= 32_000_000, "Gym response exceeded the local size limit.")
        if pdf:
            require(raw.startswith(b"%PDF-"), "Gym did not return a PDF.")
            return raw
        return json.loads(raw)["data"]


class Benchmark:
    def __init__(self, gym, plan, raw_sha):
        self.gym, self.plan, self.raw_sha = gym, plan, raw_sha
        self.ws = "/api/v1/workspaces/" + segment(plan["workspace"])

    def actor(self, role):
        identity = self.gym.call("GET", "/api/v1/rlgym/me")
        actors = self.plan["actors"]
        require(actors["configurer"] and actors["starter"] and actors["configurer"] != actors["starter"],
                "Pin two distinct person identities for configuration and launch.")
        require(identity["id"] == actors[role] and any(
            row["slug"] == self.plan["workspace"] and row["profile"] == "admin" for row in identity["workspaces"]),
            "The session does not match the reviewed workspace Admin for this step.")
        return identity["id"]

    def key(self, operation):
        return sha(f"{self.raw_sha}:{operation}".encode())

    def find_version(self, system, pin):
        if not system:
            return None
        require(system["system_id"] == pin["system_id"], "Gym returned a different model identity.")
        return next((row for row in system["versions"] if row["version"] == pin["system_version"]), None)

    def model_matches(self, row, pin):
        return row is not None and all(row.get(field) == pin.get(field) for field in (
            "provider", "model_id", "hf_revision", "config_sha256",
        ))

    def configure(self):
        actor = self.actor("configurer")
        rows = []
        entries = self.plan["configuration"]
        require(entries and len({entry["system"]["system_id"] for entry in entries}) == len(entries),
                "Review one configuration entry per target model.")
        for entry in entries:
            pin, requested = entry["system"], entry["live_approval"]
            require(pin["provider"] != "mock" and reviewed_hash(pin["config_sha256"])
                    and type(pin["system_version"]) is int and pin["system_version"] > 0,
                    "Configuration needs an exact live model/version and config digest.")
            require(requested["provider"] == pin["provider"] and requested["model_id"] == pin["model_id"]
                    and requested.get("hf_revision") == pin.get("hf_revision") and requested["uses"] == ["agent"],
                    "The Live Approval does not match the exact model and agent use.")
            require(0 < decimal(requested["per_run_cap_usd"]) <= decimal(requested["total_cap_usd"])
                    and all(decimal(requested[key]) >= 0 for key in ("price_in_per_mtok_usd", "price_out_per_mtok_usd"))
                    and requested["prices_note"].strip() and datetime.fromisoformat(requested["expires_at"]).tzinfo,
                    "Confirm caps, pricing provenance and a time-zone-qualified approval expiry.")
        for entry in entries:
            pin, requested = entry["system"], entry["live_approval"]
            path = self.ws + "/systems/" + segment(pin["system_id"])
            system = self.gym.call("GET", path, optional=True)
            current = self.find_version(system, pin)
            if current is None:
                require(pin["system_version"] == (1 if system is None else system["latest"]["version"] + 1),
                        "The requested model version differs from Gym's current version history.")
                body = {**entry["model_body"], "test": False}
                require(body["provider"] == pin["provider"] and body["model_id"] == pin["model_id"]
                        and body.get("hf_revision") == pin.get("hf_revision")
                        and body.get("system_id", pin["system_id"]) == pin["system_id"],
                        "The approved model body targets a different system.")
                target = self.ws + "/systems" if system is None else path + "/versions"
                if system is None:
                    body["system_id"] = pin["system_id"]
                self.gym.call("POST", target, body,
                              key=self.key(f"model:{pin['system_id']}:{pin['system_version']}"))
                system = self.gym.call("GET", path)
                current = self.find_version(system, pin)
            require(system["enabled"] is True and self.model_matches(current, pin),
                    "Saved Gym model or configuration digest differs from the reviewed version.")
            approvals_path = self.ws + "/live/approvals"

            def active():
                return next((row for row in self.gym.call("GET", approvals_path)["items"]
                             if approval_covers(row, pin)), None)

            def matches(row):
                return row is not None and row["approved_by"] == actor and all(
                    same_approval_field(k, row.get(k), v)
                    for k, v in requested.items())

            existing = active()
            if not matches(existing):
                require(existing is None or existing["id"] == entry.get("replace_approval_id"),
                        "A different active Live Approval exists. Review it before recording a successor.")
                result = self.gym.call("POST", approvals_path, requested, key=self.key(f"approve:{pin['system_id']}"))
                existing = active()
                require(existing and existing["id"] == result["id"] and matches(existing),
                        "Live Approval readback differs from its approved parameters.")
            rows.append({"system_id": pin["system_id"], "version": pin["system_version"], "approval_id": existing["id"]})
        return {"status": "configured", "models": rows}

    def run_request(self):
        plan = self.plan
        require(plan["scope"] in {"pilot", "selected", "full"}, "Choose Pilot, Selected cases, or Full eligible dataset.")
        models, cases = plan["models"], plan["case_ids"]
        require(stable_run_name(plan["run_name"]) and cases and len(set(cases)) == len(cases)
                and models and len({m["system_id"] for m in models}) == len(models)
                and all(type(m["system_version"]) is int and m["system_version"] > 0 for m in models),
                "Pin a run name, a unique ordered case list, and distinct exact model versions.")
        require(type(plan["attempts"]) is int and 1 <= plan["attempts"] <= 10
                and type(plan["episode_timeout_min"]) is int and 1 <= plan["episode_timeout_min"] <= 120
                and type(plan["infra_retries"]) is int and 0 <= plan["infra_retries"] <= 5
                and plan["trust_and_safety"] is False and 0 <= decimal(plan["budget_usd"]),
                "Use supported attempts, timeout and retries, Trust & Safety off and a nonnegative finite USD cap.")
        return {
            "name": plan["run_name"], "project_id": plan["project_id"], "suite_version_id": plan["suite_version_id"],
            "model_set": {"members": [
                {key: m[key] for key in ("system_id", "system_version")} for m in models
            ]}, "attempts": plan["attempts"], "budget_usd": plan["budget_usd"], "leaderboard": False,
            "episode_timeout_min": plan["episode_timeout_min"], "infra_retries": plan["infra_retries"],
        }

    def check(self, actor, request):
        plan, models = self.plan, self.plan["models"]
        suite_path = self.ws + "/suite-versions/" + segment(plan["suite_version_id"])
        suite = self.gym.call("GET", suite_path)
        require(suite["id"] == plan["suite_version_id"] and suite["project_id"] == plan["project_id"]
                and suite["state"] == "saved" and reviewed_hash(plan["suite_sha256"])
                and suite["suite_sha256"] == plan["suite_sha256"] and suite["ts"]["enabled"] is False,
                "The saved suite, project, digest or Trust & Safety setting differs from the plan.")
        cases = self.gym.call("GET", suite_path + "/case-set")
        require(cases["environment"] == plan["environment_version"] and not cases.get("skipped_awaiting")
                and [row["case_id"] for row in cases["cases"]] == plan["case_ids"],
                "Gym's effective case order, environment or reference eligibility differs from the plan.")
        for item in cases["cases"]:
            if dataset := plan.get("dataset"):
                ref = item.get("case_ref") or {}
                require(ref.get("dataset_alias") == dataset["alias"] and ref.get("dataset_version") == dataset["version"],
                        "The saved case set includes a different dataset release.")
        approvals = self.gym.call("GET", self.ws + "/live/approvals")
        require(approvals["live_enabled"] is True, "Gym live providers are disabled.")
        model_budgets = {}
        for pin in models:
            system = self.gym.call("GET", self.ws + "/systems/" + segment(pin["system_id"]))
            row = self.find_version(system, pin)
            require(system["enabled"] is True and pin["provider"] != "mock"
                    and reviewed_hash(pin["config_sha256"]) and self.model_matches(row, pin),
                    "A reviewed live model version is disabled or differs from its configuration digest.")
            chosen = next((row for row in approvals["items"] if approval_covers(row, pin)), None)
            require(chosen and chosen["id"] == pin["approval_id"] and chosen["approved_by"] != actor,
                    "Gym's current exact Live Approval differs or was granted by the launch actor.")
            require(decimal(chosen["per_run_cap_usd"]) == decimal(pin["approval_per_run_cap_usd"])
                    and decimal(chosen["total_cap_usd"]) == decimal(pin["approval_total_cap_usd"])
                    and decimal(chosen["remaining_usd"]) > 0, "A Live Approval cap or spend balance differs.")
            # The inspected Gym build reserves 900s idle and, for vLLM, 600s wake.
            seconds = 1500 if (row.get("serving") or {}).get("engine") == "vllm" else 900
            uptime = decimal(chosen.get("price_per_hour_usd") or 0) * seconds / 3600
            model_budgets[pin["system_id"]] = (decimal(chosen["per_run_cap_usd"]), uptime)
        limits = self.gym.call("GET", self.ws + "/runner-settings")
        require(limits["max_lanes"] >= len(models) and limits["lanes_per_model"] == 1,
                "Gym's workspace lane limit cannot run the requested model line-up in parallel.")
        if limits.get("runner_mode") in {"on", "workers"}:
            require(limits["lane_workers"] >= len(models), "The configured Gym process has too few lane workers.")
        check = self.gym.call("POST", self.ws + "/runs/admission-check", request)
        expected = {(m["system_id"], m["system_version"]) for m in models}
        require({(row["system_id"], row["version"]) for row in check["per_model"]} == expected
                and len(check["per_model"]) == len(expected) and not check["unmatched_cases"]
                and check["uses"]["trust_and_safety"] == "off"
                and check["uses"]["environment"]["version_id"] == plan["environment_version"],
                "Gym admission resolved a different model line-up, case match, environment or safety setting.")
        episodes_per_model = len(plan["case_ids"]) * plan["attempts"]
        require(check["episodes"] == episodes_per_model * len(models)
                and all(row["episodes"] == episodes_per_model for row in check["per_model"]),
                "Episode expansion differs from the approved case and repeat counts.")
        require(not any(row["key"] == "judge_approval" for row in check["items"]),
                "Gym uses a live judge with a separate cap. Qualify a total-budget plan before using this launcher.")
        budget = decimal(request["budget_usd"])
        if budget:
            total_approved = sum(cap for cap, _ in model_budgets.values())
            for item in check["per_model"]:
                cap, uptime = model_budgets[item["system_id"]]
                share = cap if total_approved <= budget else (cap * budget / total_approved).quantize(Decimal("0.000001"))
                item["lane_cap_usd"] = str(share)
                item["projected_with_uptime_usd"] = str(decimal(item["projected_usd"]) + uptime)
                if decimal(item["projected_with_uptime_usd"]) > share:
                    check["items"].append({"key": "parallel_lane_budget", "ok": False})
                    check["passed"] = False
        return check, limits

    def inspect(self):
        actor = self.actor("starter")
        request = self.run_request()
        check, limits = self.check(actor, request)
        return self.readiness(check, limits)

    def readiness(self, check, limits):
        return {
            "status": "admission_passed" if check["passed"] else "admission_blocked",
            "plan_sha256": self.raw_sha, "scope": self.plan["scope"], "budget_usd": self.plan["budget_usd"],
            "projected_usd": check["projected_usd"], "episodes": check["episodes"],
            "per_model": [{k: row[k] for k in ("system_id", "version", "episodes", "projected_usd",
                                               "lane_cap_usd", "projected_with_uptime_usd") if k in row}
                          for row in check["per_model"]],
            "failed_checks": sorted({row["key"] for row in check["items"] if not row["ok"]}),
            "max_lanes": limits["max_lanes"], "lane_workers": limits.get("lane_workers"),
            "active_lanes": limits["active_lanes"], "waiting_lanes": limits["waiting_lanes"],
        }

    def existing(self, request):
        query = urlencode({"project": request["project_id"], "q": request["name"]})
        rows = [row for row in self.gym.call("GET", self.ws + "/runs?" + query)["items"]
                if row["name"] == request["name"]]
        require(len(rows) <= 1, "More than one run uses this plan's name. Reconcile the run IDs.")
        return self.gym.call("GET", self.ws + "/runs/" + segment(rows[0]["id"])) if rows else None

    def assert_run(self, run, request, actor):
        require(run["project_id"] == request["project_id"] and run["suite_version_id"] == request["suite_version_id"]
                and run["name"] == request["name"] and run["created_by"] == actor and run["attempts"] == request["attempts"]
                and decimal(run["budget_usd"]) == decimal(request["budget_usd"]),
                "The located Gym run does not belong to this approved plan and actor.")
        require(run["state"] != "refused", "Gym recorded a refused run. Review that run before authorizing a new job.")
        pins = {(m["system_id"], m["system_version"]): m for m in self.plan["models"]}
        manifest = run["manifest"]
        models = manifest["models"]
        require(run["execution_mode"] == "live" and reviewed_hash(run["manifest_sha256"])
                and manifest["suite"]["suite_sha256"] == self.plan["suite_sha256"]
                and manifest["environment"]["version_id"] == self.plan["environment_version"]
                and manifest["trust_and_safety"]["enabled"] is False
                and manifest["data_plan"]["case_ids"] == self.plan["case_ids"]
                and manifest["attempts"] == request["attempts"]
                and manifest["episode_timeout_s"] == request["episode_timeout_min"] * 60
                and manifest["infra_retries"] == request["infra_retries"]
                and {(m["system_id"], m["version"]) for m in models} == set(pins)
                and len(models) == len(pins), "The run manifest differs from the saved suite or exact live line-up.")
        for row in models:
            pin = pins[row["system_id"], row["version"]]
            live = row["live"] or {}
            require(self.model_matches({**row, "hf_revision": live.get("hf_revision")}, pin)
                    and live.get("approval_id") == pin["approval_id"],
                    "A frozen run model or its Live Approval differs from the approved plan.")

    def start(self):
        actor = self.actor("starter")
        request = self.run_request()
        require(decimal(request["budget_usd"]) > 0, "Get the owner's explicit positive USD budget approval before launch.")
        if existing := self.existing(request):
            self.assert_run(existing, request, actor)
            return self.status_of(existing, reused=True)
        check, limits = self.check(actor, request)
        if not check["passed"]:
            return self.readiness(check, limits)
        require(decimal(check["projected_usd"]) <= decimal(request["budget_usd"]),
                "Gym's projection exceeds the approved run budget.")
        require(limits["max_lanes"] - limits["active_lanes"] - limits["waiting_lanes"] >= len(self.plan["models"]),
                "Wait for enough Gym lanes before starting the parallel run.")
        try:
            result = self.gym.call("POST", self.ws + "/runs", request, key=self.key("run"))
        except Blocked:
            existing = self.existing(request)
            if not existing:
                raise
            self.assert_run(existing, request, actor)
            return self.status_of(existing, reused=True)
        run = self.gym.call("GET", self.ws + "/runs/" + segment(result["run"]["id"]))
        self.assert_run(run, request, actor)
        return self.status_of(run, reused=False)

    @staticmethod
    def status_of(run, **extra):
        passes = [item for item in run["passes"] if item.get("reason") != "draft"]
        finished = bool(passes and passes[-1].get("finished_at"))
        return {
            "status": run["state"], "run_id": run["id"], "manifest_sha256": run["manifest_sha256"],
            "counts": run["counts"], "cost_so_far_usd": run["cost_so_far_usd"], "scoring_finalized": finished,
            "scoring_pass": passes[-1]["pass"] if finished else None,
            "lanes": [{k: row.get(k) for k in ("system_id", "state")} for row in run["lanes"]], **extra,
        }

    def status(self, run_id):
        actor = self.actor("starter")
        run = self.gym.call("GET", self.ws + "/runs/" + segment(run_id))
        self.assert_run(run, self.run_request(), actor)
        return self.status_of(run)

    def report(self, run_id, output):
        status = self.status(run_id)
        require(status["status"] == "completed" and status["scoring_finalized"],
                "Wait for completed execution and a finalized non-draft scoring pass before building the full report.")
        path = self.ws + "/runs/" + segment(run_id) + "/report"
        scorecard = self.gym.call("GET", path + "/benchmark")
        require(scorecard["header"]["run_id"] == run_id, "The Gym scorecard names a different run.")
        scope = self.plan.get("report_scope", "summary")
        require(scope in {"summary", "all", "failed"}, "Unsupported Gym report scope.")
        rendered = self.gym.call("POST", path + "/pdf", {"scope": scope},
                                 key=self.key(f"pdf:{run_id}:{status['scoring_pass']}:{scope}"))
        require(rendered["run_id"] == run_id and rendered["pages"] >= 11
                and (scope != "summary" or rendered["pages"] == 11),
                "Gym PDF revision or report length differs from the selected scope.")
        pdf = self.gym.call("GET", path + "/pdf/" + str(rendered["revision"]), pdf=True)
        require(sha(pdf) == rendered["pdf_sha256"], "The downloaded Gym PDF digest does not match its render receipt.")
        final = self.status(run_id)
        require(final["scoring_pass"] == status["scoring_pass"], "The scoring pass changed during report export.")
        output.mkdir(parents=True, exist_ok=True)
        pdf_path = output / f"{run_id}-full-report.pdf"
        data_path = output / f"{run_id}-benchmark-scorecard.json"
        save_artifact(pdf_path, pdf)
        save_artifact(data_path, json.dumps(scorecard, indent=2).encode("utf-8") + b"\n")
        return {**status, "report_pdf": str(pdf_path.resolve()), "report_sha256": sha(pdf),
                "scorecard": str(data_path.resolve()), "report_revision": rendered["revision"]}


def approval_covers(row, pin):
    return (row["state"] == "active" and row["provider"] == pin["provider"] and row["model_id"] == pin["model_id"]
            and "agent" in row["uses"] and (pin["provider"] != "huggingface" or row.get("hf_revision") == pin.get("hf_revision")))


def same_approval_field(key, left, right):
    if left is None or right is None:
        return left is right
    if key == "expires_at":
        return datetime.fromisoformat(left) == datetime.fromisoformat(right)
    if key.endswith("_usd"):
        return decimal(left) == decimal(right)
    return left == right


def stable_run_name(name):
    return isinstance(name, str) and 0 < len(name) <= 180 and name == name.strip()


def save_artifact(path, data):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
    except FileExistsError:
        require(path.is_file() and not path.is_symlink() and path.read_bytes() == data,
                "An output file already exists with different bytes. Use a separate report directory.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("configure", "inspect", "start", "status", "report"))
    parser.add_argument("plan", type=Path)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--approved-sha256")
    parser.add_argument("--run-id")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        raw = args.plan.read_bytes()
        plan = json.loads(raw)
        plan_hash = sha(raw)
        if args.command in {"start", "configure"}:
            require(args.approved_sha256 == plan_hash, "The action requires explicit approval for the exact reviewed plan SHA-256.")
        if args.command in {"status", "report"}:
            require(args.run_id and re.fullmatch(r"run-[0-9]+", args.run_id), "Supply the exact Gym run ID.")
        if args.command == "report":
            require(args.output, "Supply a local report output directory.")
        role = "configurer" if args.command == "configure" else "starter"
        base, headers = read_session(args.env_file, role, plan)
        benchmark = Benchmark(Gym(base, headers), plan, plan_hash)
        if args.command == "status":
            result = benchmark.status(args.run_id)
        elif args.command == "report":
            result = benchmark.report(args.run_id, args.output)
        else:
            result = getattr(benchmark, args.command)()
    except Blocked as error:
        result = {"status": "blocked", "reason": str(error)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        result = {"status": "blocked", "reason": "The plan, credentials, platform response or local output is malformed."}
    print(json.dumps(result, indent=2))
    return 2 if result["status"] in {"blocked", "admission_blocked", "refused"} else 0


if __name__ == "__main__":
    sys.exit(main())
