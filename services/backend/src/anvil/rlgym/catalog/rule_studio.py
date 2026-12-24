"""Rule Studio reads the confirmed Setup from the arrived export and versions decisions by exact text."""

import logging
import os
import re
import threading
import time
from types import SimpleNamespace
from uuid import UUID

import httpx
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.catalog import (
    datasets,
    environment_readiness,
    eval_readiness,
    registry,
    rule_bank,
    rule_bank_check,
    rule_chain,
    rule_studio_zen,
)
from anvil.rlgym.common import GymError, all_workspaces, audit, require, set_scope, system_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects.arrivals import require_authoring_link
from anvil.rlgym.v3.archive import require_writable_project

log = logging.getLogger(__name__)
_started = False


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=240)
    input: dict
    expected: dict


class JudgePoint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    step: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=1000)
    quote: str = Field(min_length=1, max_length=2000)


class MissingFact(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    fact: str = Field(min_length=1, max_length=500)
    rule: str | None = None


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jdm: dict | None
    assumptions: list[str] = Field(max_length=30)
    highlights: list[str] = Field(max_length=30)
    examples: list[Example] = Field(max_length=30)
    missing: str | None = Field(max_length=1000)
    judge_points: list[JudgePoint] | None = Field(default=None, max_length=30)
    missing_facts: list[MissingFact] | None = Field(default=None, min_length=1, max_length=30)


def sources(ctx, project):
    pin = datasets.project_pin(ctx, project)
    return source_rows(ctx, project, pin["export_sha256"])


def source_rows(ctx, project, export):
    compiled, entries = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, export)
    return export, _source_rows(compiled["template"], entries)


def _source_rows(template, entries):
    grouped = {}
    for step in template["steps"]:
        for kind in step.get("rule_refs", []):
            rule = grouped.setdefault(kind, {
                "reference": kind, "evaluator_id": 1, "steps": [], "case_kinds": set(),
            })
            rule["steps"].append(step["name"])
            rule["case_kinds"].update(step.get("applies_to") or (
                case["name"] for case in template["case_kinds"]
            ))
    rows = list(grouped.values())
    for rule in rows:
        rule["case_kinds"] = sorted(rule["case_kinds"])
    eval_readiness.resolve_rules(rows, template["setup_needs"], entries, include_text=True)
    uses = {}
    for row in rows:
        if source := row.get("source"):
            uses.setdefault(source["text_sha256"], set()).update(row["steps"])
    for row in rows:
        if source := row.get("source"):
            row["judgment_steps"] = [
                {"name": step["name"], **({"result_kind": step["result_kind"]} if "result_kind" in step else {})}
                for step in template["steps"] if step["name"] in uses[source["text_sha256"]]
            ]
    return rows


def _latest(c, ws, digest, project, export):
    return c.execute(
        """SELECT d.*, j.actor_name, j.export_id,
                  approved.actor_name AS approved_by, approved.created_at AS approved_at,
                  reviewer.actor_id AS reviewer_id, reviewer.actor_name AS reviewed_by
           FROM catalog.rule_studio_drafts d
           JOIN catalog.rule_studio_jobs j ON j.id=d.id
           LEFT JOIN catalog.rule_studio_reviews approved ON approved.draft_id=d.id
             AND approved.action='approved'
           LEFT JOIN catalog.rule_studio_reviews reviewer ON reviewer.draft_id=d.id
             AND reviewer.action='code_review'
           WHERE d.workspace_id=%s AND d.rule_sha256=%s
             AND (NOT (d.draft ? 'judge_points' OR j.source ? 'fixed_only')
                  OR (j.project_id=%s AND j.export_id=%s))
           ORDER BY (d.draft ? 'judge_points' OR j.source ? 'fixed_only') DESC,
                    d.created_at DESC,d.id DESC LIMIT 1""",
        (ws, digest, project, export),
    ).fetchone()


def _active(c, ws, digest):
    return c.execute(
        """SELECT id,progress FROM catalog.rule_studio_jobs
           WHERE workspace_id=%s AND rule_sha256=%s AND state IN ('queued','running')""",
        (ws, digest),
    ).fetchone()


def latest_approval(
    c, ws, digest, project=None, export=None, *, project_only=False, judgment=False, fixed=False, converted=False,
):
    """Find the newest registered decision for this exact confirmed rule text."""
    return c.execute(
        """SELECT d.id,d.decision_sha256,d.draft,d.receipt
           FROM catalog.rule_studio_drafts d
           JOIN catalog.rule_studio_jobs j ON j.id=d.id
           JOIN catalog.rule_studio_reviews r ON r.draft_id=d.id
               AND r.workspace_id=d.workspace_id AND r.action='approved'
           WHERE d.workspace_id=%s AND d.rule_sha256=%s
             AND (NOT %s OR r.project_id=%s)
             AND (NOT (%s OR d.draft ? 'judge_points' OR j.source ? 'fixed_only')
                  OR (j.project_id=%s AND j.export_id=%s))
             AND (NOT %s OR d.draft ? 'judge_points')
             AND (NOT %s OR d.draft->>'jdm' IS NOT NULL)
             AND (NOT %s OR j.source ? 'fixed_only')
           ORDER BY (d.draft ? 'judge_points' OR j.source ? 'fixed_only') DESC,
                    r.created_at DESC,d.id DESC LIMIT 1""",
        (ws, digest, project_only, project, project_only, project, export, judgment, fixed or converted, converted),
    ).fetchone()


def bank_shape(ctx, project, pin, *, spec=None, environment=None):
    compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, pin["export_sha256"])
    model = compiled["template"].get("canonical_model")
    require(model, "CONTENT_BLOCKED", "The release does not declare a Synthetic Bank model.")
    if spec is None:
        from anvil.rlgym.catalog.dataset_proof import environment_spec

        if environment is None:
            environment, _ = environment_readiness.dataset_environment(
                ctx, pin["template"]["release_id"], allow_registered=True,
            )
        require(environment, "CONTENT_BLOCKED", "The release has no fitted environment with bank fields.")
        spec = environment_spec(ctx.c, environment)
    service = registry.environment_service(environment or {}) or {}
    return rule_bank.fact_shape(f"{model['pack']}@{model['version']}", spec, registered_model=service.get("catalog_id"))


def binding_gap(draft, shape):
    jdm = draft.get("jdm")
    if not jdm:
        return None
    fields, missing = rule_bank.bindings(jdm, shape)
    if missing:
        return rule_bank.missing_reason(missing)
    root = next((name for name, fields in shape.items() if isinstance(fields, dict)), None)
    for example in draft.get("examples", []):
        values = example["input"]
        if issue := rule_bank.invalid_example(values, shape):
            return f"Use bank fields in boundary examples: {issue}"
        if root in values and any(
            name in values and values[name] != value for name, value in values[root].items()
        ):
            return f"Boundary examples need matching subject values under {root} and at the top level."
        if absent := rule_bank.missing_fields(values, fields):
            return f"Boundary examples need these bank facts: {', '.join(absent)}"
    return None


def bank_checks(ctx, pin, shape, *, spec=None, project=None, environment=None):
    """Share reads across rules with the same case kinds during one readiness check."""
    banks = {}
    spec_sha = jcs_sha256(spec) if spec is not None else None

    def check(revision, kinds):
        kinds = tuple(sorted(set(kinds)))
        scope = {"export_sha256": pin["export_sha256"], "case_kinds": list(kinds)}
        saved = revision["receipt"].get("real_bank")
        if saved and saved["scope"] == scope and (spec_sha is None or saved["environment_spec_sha256"] == spec_sha):
            return saved
        try:
            if kinds not in banks:
                try:
                    banks[kinds] = rule_bank_check.read(ctx, pin, kinds, spec=spec, project=project,
                                                       environment=environment)
                except GymError as error:
                    banks[kinds] = error
            bank = banks[kinds]
            if isinstance(bank, GymError):
                raise bank
            inputs = revision["receipt"].get("rule_inputs", {})
            if inputs:
                bank = (bank[0], rule_chain.attach_facts(ctx.c, ctx.ws, inputs, bank[1]), bank[2])
            return {
                **rule_bank_check.check(
                    rule_studio_zen.engine(), revision["draft"]["jdm"], rule_chain.input_shape(shape, inputs), bank,
                ),
                "scope": scope,
            }
        except GymError as error:
            return {"run": 0, "outputs": [], "passed": False, "reason": error.message, "scope": scope}

    return check


def status(ctx, project):
    pin = datasets.project_pin(ctx, project)
    export, rows = source_rows(ctx, project, pin["export_sha256"])
    shape, shape_error, check_bank = None, None, None
    judgments = {}
    from anvil.rlgym.judge.readiness import approved_points, rule_calibration

    points = approved_points(ctx.c, ctx.ws, project, export, rows)
    for row in rows:
        source = row.get("source")
        if not source:
            continue
        digest = source["text_sha256"]
        job = _active(ctx.c, ctx.ws, digest)
        latest = _latest(ctx.c, ctx.ws, digest, project, export)
        row.update(job=job, revision=latest, status="Needs converting")
        row["fixed_outcome"] = bool(latest_approval(ctx.c, ctx.ws, digest, project, export, converted=True))
        row["judge_points"] = [
            {**point, "step": step, "quote": origin["quote"], "calibration": "Waiting for labels"}
            for step, criteria in points.items() for point in criteria for origin in point["sources"]
            if origin["rule_ref"] == row["reference"]
        ]
        if row["judge_points"]:
            judgments[row["reference"]] = row["judge_points"]
            row["judged_reasoning"] = True
        if job:
            row["status"] = "Converting"
        elif latest:
            receipt = latest["receipt"]
            if "judge_points" in latest["draft"] and receipt["passed"]:
                row.update(status="Judged by the LLM judge")
                row["judge_points"] = [
                    {**point, "calibration": "Waiting for labels"}
                    for point in latest["draft"]["judge_points"] if point["step"] in row["steps"]
                ]
                if latest["approved_by"]:
                    judgments[row["reference"]] = row["judge_points"]
                continue
            if latest["draft"].get("jdm"):
                if shape is None and shape_error is None:
                    try:
                        shape = bank_shape(ctx, project, pin)
                        check_bank = bank_checks(ctx, pin, shape, project=project)
                    except GymError as error:
                        shape_error = error.message
                inputs = receipt.get("rule_inputs", {})
                row["rule_inputs"] = {alias: bound["reference"] for alias, bound in inputs.items()}
                gap = shape_error or binding_gap(latest["draft"], rule_chain.input_shape(shape, inputs))
                if gap:
                    row.update(status="Blocked", gap=gap)
                    continue
                real = receipt.get("real_bank")
                if receipt["passed"]:
                    real = check_bank(latest, row["case_kinds"])
                if real:
                    row["real_bank"] = real
                    if not real["passed"]:
                        row.update(status="Blocked", gap=real["reason"])
                        if "rule_inputs" in receipt and real.get("missing_fields"):
                            row["missing_facts"] = [{"fact": fact, "rule": None} for fact in real["missing_fields"]]
                        continue
            proof = ctx.c.execute(
                """SELECT receipt,receipt_sha256 FROM catalog.rule_studio_suite_receipts
                   WHERE workspace_id=%s AND project_id=%s AND export_id=%s AND draft_id=%s
                   ORDER BY (receipt->>'passed')::boolean, created_at DESC, dataset_sha256 LIMIT 1""",
                (ctx.ws, project, export, latest["id"]),
            ).fetchone()
            if proof:
                suite = proof["receipt"]
                latest["suite"] = {
                    "summary": f"{suite['matched']} of {suite['total']} suite cases match",
                    "receipt_sha256": proof["receipt_sha256"],
                }
            if not receipt["passed"]:
                row.update(status="Blocked", gap=receipt["reason"])
            elif proof and not proof["receipt"]["passed"]:
                row.update(
                    status="Awaiting approval",
                    gap="Suite cases disagreed. Edit and check a new draft.",
                )
            elif latest["approved_by"]:
                row["status"] = "Ready, reused"
                row["fixed_outcome"] = True
            else:
                row["status"] = "Awaiting approval"
    if judgments:
        rule_calibration(ctx, project, export, rows, judgments, pin=pin)
    return {"export_sha256": export, "rules": rows}


def _selected(ctx, project, body):
    export, rows = sources(ctx, project)
    require(
        body.get("export_sha256") == export,
        "CONFLICT",
        "The arrived Setup changed. Reload Rule Studio.",
    )
    row = next((row for row in rows if row["reference"] == body.get("kind")), None)
    require(row, "NOT_FOUND", "This arrived procedure does not cite that rule kind.")
    source = row.get("source")
    digest = source["text_sha256"] if source else None
    # Serialize revision checks across projects that share the same text.
    ctx.c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"rule-studio:{ctx.ws}:{digest or project}",),
    )
    latest = _latest(ctx.c, ctx.ws, digest, project, export) if digest else None
    require(
        body.get("revision") == (str(latest["id"]) if latest else None),
        "CONFLICT",
        "The rule revision changed. Reload Rule Studio.",
    )
    return export, row, latest


def _authoring_post(path, body, key, timeout):
    require_authoring_link()
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            reply = client.post(
                integrations.forge_url() + "/api/v1/integrations/rl-gym/" + path,
                headers=integrations._headers({"Idempotency-Key": key}, authoring=True),
                json=body,
            )
        if not reply.is_success:
            try:
                error = reply.json()
                reason = error.get("message") if isinstance(error, dict) else None
            except ValueError:
                reason = None
            raise GymError("CONTENT_BLOCKED", (
                f"Authoring: {reason.strip()[:1000]}" if isinstance(reason, str) and reason.strip()
                else f"Authoring refused the Rule Studio request ({reply.status_code})."
            ))
        return reply.json()
    except (httpx.HTTPError, ValueError) as error:
        raise GymError(
            "CONTENT_BLOCKED", "Authoring did not return a Rule Studio receipt."
        ) from error


def contains_code(jdm):
    return any(node.get("type") == "functionNode" for node in jdm["nodes"])


def _validated_draft(raw):
    try:
        proposal = Proposal.model_validate(raw)
    except ValidationError as error:
        raise GymError(
            "VALIDATION_FAILED", "The rule draft has invalid examples or assumptions."
        ) from error
    jdm = proposal.jdm
    if jdm is not None:
        require(
            isinstance(jdm.get("nodes"), list)
            and bool(jdm["nodes"])
            and all(
                isinstance(node, dict)
                and node.get("type")
                in (
                    "inputNode",
                    "outputNode",
                    "decisionTableNode",
                    "expressionNode",
                    "switchNode",
                    "functionNode",
                )
                for node in jdm["nodes"]
            )
            and isinstance(jdm.get("edges"), list),
            "VALIDATION_FAILED",
            "The JDM must contain nodes and edges and use only self-contained node types.",
        )
    draft = proposal.model_dump()
    if draft["missing_facts"] is None:
        del draft["missing_facts"]
    if draft["judge_points"] is None or (not draft["judge_points"] and (
        jdm or draft["missing"] or draft.get("missing_facts")
    )):
        del draft["judge_points"]
    elif draft["jdm"] is not None or draft["missing"] is not None or draft["examples"]:
        raise GymError("VALIDATION_FAILED", "A judgment draft must contain only judge points and policy notes.")
    if draft["jdm"] is not None:
        draft["jdm"] = any_value_cells(draft["jdm"])
    return draft


def _normalize_policy_quote(text):
    # Keep this in step with Authoring's quote check. The policy text digest remains exact.
    text = re.sub(r"^[\t ]{0,3}(?:[-+*]|[0-9]+[.)])[\t ]+", "", text, flags=re.MULTILINE)
    text = re.sub(r"(\*{1,3}|\b_{1,3})(?=\S)([^\n]*?\S)\1(?!\w)", r"\2", text, flags=re.ASCII)
    text = text.replace("`", "").translate(str.maketrans("‘’“”", "''\"\""))
    return " ".join(text.split())


def _validate_judgment(draft, text, steps):
    points = draft.get("judge_points") or []
    keys = {(point["step"], point["text"]) for point in points}
    require(
        points and len(keys) == len(points)
        and {point["step"] for point in points} == {step["name"] for step in steps},
        "CONTENT_BLOCKED",
        "List distinct judge points for each cited step and quote the policy for every point.",
    )
    policy = _normalize_policy_quote(text)
    for index, point in enumerate(points, start=1):
        quote = _normalize_policy_quote(point["quote"])
        require(quote and quote in policy, "CONTENT_BLOCKED",
                f"Judge point {index}: quote not found in the policy.")


ANY_VALUE = {"-", "*"}


def any_value_cells(jdm):
    """D-83 (owner, 14 Dec): in ZEN an empty input cell means "any value". DMN-style "-" (or "*")
    is a test that never passes, so rows written that way can never fire. Clear them to empty.
    Output cells are left as written."""
    for node in jdm["nodes"]:
        content = node.get("content")
        if node.get("type") != "decisionTableNode" or not isinstance(content, dict):
            continue
        inputs = {column.get("id") for column in content.get("inputs") or [] if isinstance(column, dict)}
        for row in content.get("rules") or []:
            if not isinstance(row, dict):
                continue
            for key, cell in row.items():
                if key in inputs and isinstance(cell, str) and cell.strip() in ANY_VALUE:
                    row[key] = ""
    return jdm


def act(ctx, project, action, body, key):
    if action == "convert-project":
        return _convert_project(ctx, project, body)
    export, row, latest = _selected(ctx, project, body)
    require_writable_project(ctx.c, ctx.ws, project)
    source = row.get("source")
    if action == "send-back":
        reason = body.get("reason")
        require(
            isinstance(reason, str) and 0 < len(reason.strip()) <= 2000,
            "VALIDATION_FAILED",
            "Enter what needs fixing in Setup.",
        )
        request = {
            "export_sha256": export,
            "workspace": ctx.workspace["slug"],
            "kind": row["reference"],
            "field": source and source["setup_field"],
            "reason": reason.strip(),
            "requested_by": ctx.actor.name,
        }
        peer_key = jcs_sha256([str(ctx.ws), project, ctx.actor.id, key])
        reply = _authoring_post("setup-fix-requests", request, peer_key, 15)
        audit(ctx.c, ctx.ws, ctx.actor, "rule.setup_fix_requested", project, details=reply)
        return reply
    require(source, "CONFLICT", row.get("gap") or "The confirmed Setup text is unavailable.")
    digest = source["text_sha256"]
    require(not _active(ctx.c, ctx.ws, digest), "CONFLICT", "This rule is being checked.")
    pin = datasets.project_pin(ctx, project) if action == "convert-fixed" else eval_readiness._project(ctx, project)
    require(pin["export_sha256"] == export, "CONFLICT", "The arrived Setup changed. Reload Rule Studio.")
    if action in ("code-review", "approve"):
        if latest and latest["receipt"]["passed"]:
            if "judge_points" in latest["draft"]:
                _validate_judgment(latest["draft"], source["text"], row["judgment_steps"])
                require(jcs_sha256(latest["draft"]["judge_points"]) == latest["decision_sha256"],
                        "HASH_MISMATCH", "The current judge points failed verification.")
            elif latest["draft"].get("jdm"):
                shape = bank_shape(ctx, project, pin)
                inputs = latest["receipt"].get("rule_inputs", {})
                gap = binding_gap(latest["draft"], rule_chain.input_shape(shape, inputs))
                require(not gap, "CONFLICT", gap)
                real = bank_checks(ctx, pin, shape, project=project)(latest, row["case_kinds"])
                require(real["passed"], "CONFLICT", real["reason"])
        return _review(ctx, project, export, action, latest)
    shape = bank_shape(ctx, project, pin)
    draft = None
    if action == "save":
        require(latest and latest["draft"].get("jdm"), "CONFLICT", "Convert this rule first.")
        saved = latest["draft"]
        draft = _validated_draft({
            **saved, "jdm": body.get("jdm"), "examples": body.get("examples", saved["examples"]),
        })
        require(draft["jdm"], "VALIDATION_FAILED", "An edited JDM is required.")
    elif action == "convert-fixed":
        _, rows = source_rows(ctx, project, export)
        inputs, unavailable = rule_chain.candidates(ctx, project, export, rows, row, shape)
        return _enqueue(ctx, project, export, row, None, action, shape, inputs=inputs, unavailable=unavailable)
    elif action == "convert":
        gap = None
        if latest and latest["draft"].get("jdm"):
            gap = binding_gap(latest["draft"], rule_chain.input_shape(
                shape, latest["receipt"].get("rule_inputs", {}),
            ))
            if not gap and (latest["receipt"]["passed"] or latest.get("approved_by")):
                gap = bank_checks(ctx, pin, shape, project=project)(latest, row["case_kinds"])["reason"]
        require(
            latest is None
            or not (latest["draft"].get("jdm") or latest["draft"].get("missing") or "judge_points" in latest["draft"])
            or retry_allowed(latest, gap),
            "CONFLICT",
            "This text already has a draft.",
        )
    else:
        raise GymError("NOT_FOUND", "Unknown Rule Studio action.")
    inputs = latest["receipt"].get("rule_inputs") if action == "save" else None
    return _enqueue(ctx, project, export, row, draft, action, shape, inputs=inputs)


def retry_allowed(latest, gap=None):
    """Allow a fresh conversion for a blocked draft, including one approved before binding checks."""
    return bool(gap) or (not latest.get("approved_by") and (
        "judge_points" in latest.get("draft", {}) or not (latest.get("receipt") or {}).get("passed")
    ))


def _convert_project(ctx, project, body):
    pin = eval_readiness._project(ctx, project)
    export, rows = source_rows(ctx, project, pin["export_sha256"])
    require_writable_project(ctx.c, ctx.ws, project)
    require(
        body.get("export_sha256") == export,
        "CONFLICT",
        "The arrived Setup changed. Reload Rule Studio.",
    )
    by_digest = {}
    for row in rows:
        if source := row.get("source"):
            draft = by_digest.setdefault(source["text_sha256"], {**row, "case_kinds": []})
            draft["case_kinds"] = sorted(set(draft["case_kinds"]) | set(row["case_kinds"]))
    jobs = []
    shape = None
    for digest, row in sorted(by_digest.items()):
        ctx.c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            (f"rule-studio:{ctx.ws}:{digest}",),
        )
        if not _active(ctx.c, ctx.ws, digest) and _latest(ctx.c, ctx.ws, digest, project, export) is None:
            if shape is None:
                shape = bank_shape(ctx, project, pin)
            jobs.append(_enqueue(ctx, project, export, row, None, "convert", shape))
    return {"queued": len(jobs)}


def _enqueue(ctx, project, export, row, draft, action, shape, *, inputs=None, unavailable=None):
    source = row["source"]
    job = ctx.c.execute(
        """INSERT INTO catalog.rule_studio_jobs
           (workspace_id,project_id,export_id,rule_sha256,actor_id,actor_name,source,draft)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            ctx.ws,
            project,
            export,
            source["text_sha256"],
            ctx.actor.id,
            ctx.actor.name,
            Jsonb({**source, "kind": row["reference"], "workspace": ctx.workspace["slug"],
                   "fact_shape": shape, "case_kinds": row["case_kinds"],
                   "steps": row.get("judgment_steps", []),
                   **({"fixed_only": True, "rule_inputs": inputs, "rules_to_fix": unavailable or []}
                      if inputs is not None else {})}),
            Jsonb(draft) if draft is not None else None,
        ),
    ).fetchone()
    audit(ctx.c, ctx.ws, ctx.actor, "rule." + action, project, details={"job": str(job["id"])})
    return job


def _review(ctx, project, export, action, latest):
    require(
        latest and latest["receipt"]["passed"],
        "CONFLICT",
        "The current draft must pass its checks.",
    )
    require(latest["approved_by"] is None, "CONFLICT", "This draft is already registered.")
    if action == "approve":
        failed = ctx.c.execute(
            """SELECT 1 FROM catalog.rule_studio_suite_receipts
               WHERE workspace_id=%s AND project_id=%s AND export_id=%s AND draft_id=%s
                 AND receipt->>'passed'='false' LIMIT 1""",
            (ctx.ws, project, export, latest["id"]),
        ).fetchone()
        require(not failed, "CONFLICT", "A new draft is required after a suite mismatch.")
    draft = latest["draft"]
    require(draft.get("jdm") or draft.get("judge_points"), "CONFLICT", "The draft has no decision or judge points.")
    code = bool(draft.get("jdm") and contains_code(draft["jdm"]))
    if action == "code-review":
        require(
            code and not latest["reviewer_id"], "CONFLICT", "There is no outstanding code review."
        )
        require(
            ctx.actor.id != _draft_author(ctx.c, latest["id"]),
            "FORBIDDEN",
            "Another person must review the code.",
        )
    elif code:
        require(
            latest["reviewer_id"] and latest["reviewer_id"] != ctx.actor.id,
            "FORBIDDEN",
            "A different person must review the code before approval.",
        )
    ctx.c.execute(
        """INSERT INTO catalog.rule_studio_reviews
           (workspace_id,draft_id,action,actor_id,actor_name,project_id,decision_sha256)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (
            ctx.ws,
            latest["id"],
            "code_review" if action == "code-review" else "approved",
            ctx.actor.id,
            ctx.actor.name,
            project,
            latest["decision_sha256"],
        ),
    )
    audit(ctx.c, ctx.ws, ctx.actor, "rule." + action, project, details={"draft": str(latest["id"])})
    return {"id": latest["id"]}


def _draft_author(c, draft_id):
    return c.execute(
        "SELECT actor_id FROM catalog.rule_studio_jobs WHERE id=%s", (draft_id,)
    ).fetchone()["actor_id"]


def _progress(job, completed, stage):
    with system_scope(job["workspace_id"]) as c:
        c.execute(
            "UPDATE catalog.rule_studio_jobs SET state='running',progress=%s WHERE id=%s",
            (Jsonb({"stage": stage, "completed": completed, "total": 3}), job["id"]),
        )


# Authoring can spend 120 seconds on each of two attempts. Leave room for
# authentication and receipt handling before the Gym gives up on the response.
AUTHORING_DRAFT_TIMEOUT_SECONDS = 270


def _advance(job, load_bank):
    source = job["source"]
    draft = {}
    decision_sha = None
    receipt = {"passed": False, "suite": "waits for dataset (M5)"}
    try:
        require(
            job["state"] == "queued" or job["draft"] is not None,
            "CONTENT_BLOCKED",
            "Drafting was interrupted. Retry to request a new model draft.",
        )
        _progress(job, 0, "Drafting decision" if job["draft"] is None else "Saving edited decision")
        inputs = source.get("rule_inputs", {})
        fixed = source.get("fixed_only", False)
        shape = rule_chain.input_shape(source.get("fact_shape") or {}, inputs)
        raw = job["draft"]
        if not shape and raw is not None:
            draft = _validated_draft(raw)
        require(shape, "CONTENT_BLOCKED", "Retry conversion to check this draft against the bank fields.")
        if raw is None:
            bank = load_bank()
            raw = _authoring_post(
                "rule-drafts",
                {
                    "export_sha256": job["export_id"],
                    "workspace": source["workspace"],
                    "kind": source["kind"],
                    "field": source["setup_field"],
                    "text": source["text"],
                    "text_sha256": job["rule_sha256"],
                    "fact_shape": shape,
                    "bank_values": rule_bank_check.value_sets(shape, bank[1]),
                    "case_kinds": source["case_kinds"],
                    **({"steps": source["steps"]} if "steps" in source else {}),
                    **({"fixed_only": True,
                        "rule_inputs": {alias: pin["reference"] for alias, pin in inputs.items()},
                        "rules_to_fix": source["rules_to_fix"]} if fixed else {}),
                },
                str(job["id"]),
                AUTHORING_DRAFT_TIMEOUT_SECONDS,
            )["draft"]
        draft = _validated_draft(raw)
        if fixed:
            receipt["rule_inputs"] = {}
            require("judge_points" not in draft, "CONTENT_BLOCKED", "Fixed conversion cannot return judge points.")
            if missing := draft.get("missing_facts"):
                require(
                    not draft["jdm"] and not draft["examples"] and not draft["missing"]
                    and all(item["rule"] is None or item["rule"] in source["rules_to_fix"] for item in missing),
                    "CONTENT_BLOCKED", "The missing facts must name bank gaps or rules that need fixing first.",
                )
                receipt["missing_facts"] = missing
                require(False, "CONTENT_BLOCKED", "The fixed rule needs more facts.")
            jdm = draft["jdm"]
            require(
                jdm and any(node["type"] == "decisionTableNode" for node in jdm["nodes"])
                and all(node["type"] in ("inputNode", "expressionNode", "decisionTableNode", "outputNode")
                        for node in jdm["nodes"]),
                "CONTENT_BLOCKED", "Fixed conversion must return a self-contained decision table.",
            )
            referenced = set()
            fields, missing = rule_bank.bindings(jdm, shape, uses=(referenced, set()))
            if absent := [fact for fact in sorted(missing) if rule_bank.PATH.fullmatch(fact)]:
                receipt["missing_facts"] = [{"fact": fact, "rule": None} for fact in absent]
            used = {path[0] for path in fields | referenced}
            used.update(key for example in draft["examples"] for key in example["input"] if key in inputs)
            receipt["rule_inputs"] = {alias: pin for alias, pin in inputs.items() if alias in used}
        if "judge_points" in draft:
            points = draft["judge_points"]
            _validate_judgment(draft, source["text"], source.get("steps", []))
            return draft, jcs_sha256(points), {**receipt, "passed": True, "reason": None}
        gap = binding_gap(draft, shape)
        require(not gap, "CONTENT_BLOCKED", gap)
        require(not draft["missing"], "CONTENT_BLOCKED", draft["missing"])
        jdm = draft["jdm"]
        require(
            jdm and len(draft["examples"]) >= 3,
            "CONTENT_BLOCKED",
            "The draft needs a decision and three boundary examples.",
        )
        decision_sha = jcs_sha256(jdm)
        _progress(job, 1, "Compiling and checking boundary examples")
        manifest = rule_studio_zen.engine()
        receipt.update(rule_studio_zen.check_vectors(manifest, jdm, draft["examples"]))
        receipt["engine"] = manifest["image"]
        receipt["reason"] = receipt["compile_error"] or (
            None
            if receipt["passed"]
            else "One or more boundary examples differed from the expected decision."
        )
        _progress(job, 2, "Checking real bank cases")
        if not receipt["compile_error"]:
            if job["draft"] is not None:
                bank = load_bank()
            real = rule_bank_check.check(manifest, jdm, shape, bank)
            receipt["real_bank"] = {**real, "scope": {
                "export_sha256": job["export_id"], "case_kinds": sorted(set(source["case_kinds"])),
            }}
            receipt.update(passed=receipt["passed"] and real["passed"], reason=receipt["reason"] or real["reason"])
    except (GymError, KeyError, TypeError, ValueError) as error:
        receipt.update(
            passed=False,
            reason=error.message
            if isinstance(error, GymError)
            else "The decision draft could not be checked.",
        )
    return draft, decision_sha, receipt


def _save_draft(c, job, draft, decision_sha, receipt):
    c.execute(
        """INSERT INTO catalog.rule_studio_drafts
           (id,workspace_id,rule_sha256,project_id,draft,decision_sha256,receipt,receipt_sha256)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            job["id"],
            job["workspace_id"],
            job["rule_sha256"],
            job["project_id"],
            Jsonb(draft),
            decision_sha,
            Jsonb(receipt),
            jcs_sha256(receipt),
        ),
    )


def tick():
    with system_scope() as c:
        for ws in all_workspaces(c):
            set_scope(c, ws["id"])
            job = c.execute(
                """SELECT * FROM catalog.rule_studio_jobs WHERE workspace_id=%s
                   AND state IN ('queued','running') ORDER BY created_at
                   LIMIT 1""",
                (ws["id"],),
            ).fetchone()
            if not job:
                continue
            lock = c.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS locked",
                (f"rule-job:{job['id']}",),
            ).fetchone()
            if not lock["locked"]:
                continue
            job = c.execute(
                "SELECT * FROM catalog.rule_studio_jobs WHERE id=%s", (job["id"],)
            ).fetchone()
            if job["state"] not in ("queued", "running"):
                continue
            def load_bank():
                project = c.execute(
                    """SELECT config->'v4_arrival' AS pin FROM projects.projects
                       WHERE workspace_id=%s AND project_id=%s""",
                    (ws["id"], job["project_id"]),
                ).fetchone()
                pin = (project or {}).get("pin") or {}
                require(pin.get("export_sha256") == job["export_id"], "CONFLICT", "The arrived Setup changed.")
                ctx = SimpleNamespace(c=c, ws=ws["id"])
                require(bank_shape(ctx, job["project_id"], pin) == job["source"].get("fact_shape"),
                        "CONFLICT", "The fitted bank fields changed. Retry conversion.")
                bank = rule_bank_check.read(ctx, pin, job["source"]["case_kinds"], project=job["project_id"])
                inputs = job["source"].get("rule_inputs", {})
                if inputs:
                    bank = (bank[0], rule_chain.attach_facts(c, ws["id"], inputs, bank[1]), bank[2])
                return bank

            draft, decision_sha, receipt = _advance(job, load_bank)
            try:
                with c.transaction():
                    _save_draft(c, job, draft, decision_sha, receipt)
                    if receipt["passed"] and draft.get("jdm"):
                        _repeat_suite_checks(c, job, draft, decision_sha, receipt)
            except GymError as error:
                receipt.update(passed=False, reason=error.message)
                _save_draft(c, job, draft, decision_sha, receipt)
            c.execute(
                "UPDATE catalog.rule_studio_jobs SET state='succeeded',progress=%s WHERE id=%s",
                (Jsonb({"stage": "Receipt saved", "completed": 3, "total": 3}), job["id"]),
            )
            return


def start():
    global _started
    if _started or os.environ.get("RLGYM_V2") != "1":
        return
    _started = True

    def loop():
        while True:
            try:
                tick()
            except Exception as error:
                log.warning("Rule Studio worker failed: %s", type(error).__name__)
            time.sleep(2)

    threading.Thread(target=loop, name="rlgym-rule-studio", daemon=True).start()


def _registered(c, ws, draft_id, text_sha256, decision_sha256):
    pin = c.execute(
        """SELECT d.draft,d.receipt,d.receipt_sha256,d.decision_sha256,r.decision_sha256 AS registered_sha256
           FROM catalog.rule_studio_drafts d JOIN catalog.rule_studio_reviews r
           ON r.draft_id=d.id AND r.workspace_id=d.workspace_id AND r.action='approved'
           WHERE d.id=%s AND d.workspace_id=%s AND d.rule_sha256=%s""",
        (UUID(str(draft_id)), ws, text_sha256),
    ).fetchone()
    require(
        pin
        and pin["registered_sha256"] == pin["decision_sha256"] == decision_sha256
        and jcs_sha256(pin["draft"]["jdm"]) == decision_sha256,
        "HASH_MISMATCH",
        "The registered decision does not match the suite pin.",
    )
    manifest = rule_studio_zen.engine()
    require(
        pin["receipt"]["engine"] == manifest["image"],
        "HASH_MISMATCH",
        "The current ZEN image differs from the qualified engine.",
    )
    if pin["receipt"].get("rule_inputs"):
        require(jcs_sha256(pin["receipt"]) == pin["receipt_sha256"], "HASH_MISMATCH",
                "The approved rule inputs failed verification.")
    return pin["draft"], pin["receipt"], manifest


def registered(c, ws, draft_id, text_sha256, decision_sha256):
    """Resolve an immutable approval pin for suite proof or grading."""
    draft, _, manifest = _registered(c, ws, draft_id, text_sha256, decision_sha256)
    return draft["jdm"], manifest


def qualify_suite(ctx, project, kind, dataset_sha256, cases, *, invoke=None):
    """Check a suite's complete, pinned vector set before it can use a candidate or reused rule.

    The suite supplies the already selected cases and the independently established facts and
    expected results. Only counts and identifiers leave the suite's private check receipt.
    """
    pin = eval_readiness._project(ctx, project)
    export, rows = source_rows(ctx, project, pin["export_sha256"])
    source = next((row.get("source") for row in rows if row["reference"] == kind), None)
    require(source, "CONFLICT", "The suite has no confirmed text for this rule.")
    digest = source["text_sha256"]
    ctx.c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"rule-studio:{ctx.ws}:{digest}",),
    )
    latest = _latest(ctx.c, ctx.ws, digest, project, export)
    require(not _active(ctx.c, ctx.ws, digest), "CONFLICT", "Wait for the ongoing rule checks.")
    require(
        latest and latest["receipt"]["passed"], "CONFLICT", "Convert the rule before suite checks."
    )
    shape = bank_shape(ctx, project, pin)
    inputs = latest["receipt"].get("rule_inputs", {})
    gap = binding_gap(latest["draft"], rule_chain.input_shape(shape, inputs))
    require(not gap, "CONFLICT", gap)
    rule = next(row for row in rows if row["reference"] == kind)
    real = bank_checks(ctx, pin, shape, project=project)(latest, rule["case_kinds"])
    require(real["passed"], "CONFLICT", real["reason"])
    require(
        cases and len({row["name"] for row in cases}) == len(cases),
        "VALIDATION_FAILED",
        "Suite verification requires one vector per selected case.",
    )
    case_sha = jcs_sha256(cases)
    keys = (ctx.ws, project, export, dataset_sha256)
    existing = ctx.c.execute(
        """SELECT r.draft_id,r.cases_sha256,r.receipt,r.receipt_sha256
           FROM catalog.rule_studio_suite_receipts r JOIN catalog.rule_studio_drafts d ON d.id=r.draft_id
           WHERE r.workspace_id=%s AND r.project_id=%s AND r.export_id=%s AND r.dataset_sha256=%s
             AND d.rule_sha256=%s
           ORDER BY r.created_at DESC,r.draft_id DESC LIMIT 1""",
        (*keys, digest),
    ).fetchone()
    if existing:
        require(
            existing["cases_sha256"] == case_sha,
            "HASH_MISMATCH",
            "The suite cases changed under the same pin.",
        )
        if existing["draft_id"] == latest["id"]:
            return existing
    jdm = latest["draft"]["jdm"]
    manifest = rule_studio_zen.engine()
    require(
        jcs_sha256(jdm) == latest["decision_sha256"]
        and latest["receipt"]["engine"] == manifest["image"],
        "HASH_MISMATCH",
        "The decision or ZEN image differs from the qualified draft.",
    )
    return _save_suite_proof(
        ctx.c,
        (*keys[:3], latest["id"], dataset_sha256),
        _suite_inputs(ctx.c, ctx.ws, inputs, cases, invoke=invoke),
        case_sha,
        latest["decision_sha256"],
        manifest,
        jdm,
        invoke=invoke,
        vectors=cases,
    )


def _save_suite_proof(c, keys, cases, case_sha, decision_sha, manifest, jdm, *, invoke=None, vectors=None):
    lines = []
    # Keep each verifier call bounded when a suite has many cases.
    for start in range(0, len(cases), 50):
        checks = rule_studio_zen.check_vectors(
            manifest, jdm, cases[start : start + 50], invoke=invoke
        )
        lines.extend({"case": row["name"], "passed": row["passed"]} for row in checks["examples"])
    receipt = {
        "matched": sum(row["passed"] for row in lines),
        "total": len(cases),
        "passed": len(lines) == len(cases) and all(row["passed"] for row in lines),
        "cases_sha256": case_sha,
        "dataset_sha256": keys[-1],
        "cases": lines,
        "decision_sha256": decision_sha,
    }
    return c.execute(
        """INSERT INTO catalog.rule_studio_suite_receipts
           (workspace_id,project_id,export_id,draft_id,dataset_sha256,cases_sha256,vectors,receipt,receipt_sha256)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING cases_sha256,receipt,receipt_sha256""",
        (*keys, case_sha, Jsonb(cases if vectors is None else vectors), Jsonb(receipt), jcs_sha256(receipt)),
    ).fetchone()


def _repeat_suite_checks(c, job, draft, decision_sha, receipt):
    sets = c.execute(
        """SELECT DISTINCT ON (r.project_id,r.export_id,r.dataset_sha256)
                  r.project_id,r.export_id,r.dataset_sha256,r.cases_sha256,r.vectors
           FROM catalog.rule_studio_suite_receipts r
           JOIN catalog.rule_studio_drafts d ON d.id=r.draft_id
           JOIN projects.projects p ON p.workspace_id=r.workspace_id AND p.project_id=r.project_id
           WHERE r.workspace_id=%s AND d.rule_sha256=%s
             AND (NOT %s OR (r.project_id=%s AND r.export_id=%s))
             AND p.config->'v4_arrival'->>'export_sha256'=r.export_id
           ORDER BY r.project_id,r.export_id,r.dataset_sha256,r.created_at DESC,r.draft_id DESC""",
        (job["workspace_id"], job["rule_sha256"], job["source"].get("fixed_only", False),
         job["project_id"], job["export_id"]),
    ).fetchall()
    if not sets:
        return
    manifest = rule_studio_zen.engine()
    require(
        receipt["engine"] == manifest["image"],
        "HASH_MISMATCH",
        "The ZEN image changed during the rule checks.",
    )
    for item in sets:
        require(
            jcs_sha256(item["vectors"]) == item["cases_sha256"],
            "HASH_MISMATCH",
            "The pinned suite vectors failed verification.",
        )
        keys = (
            job["workspace_id"],
            item["project_id"],
            item["export_id"],
            job["id"],
            item["dataset_sha256"],
        )
        _save_suite_proof(
            c, keys, _suite_inputs(c, job["workspace_id"], receipt.get("rule_inputs", {}), item["vectors"]),
            item["cases_sha256"], decision_sha, manifest, draft["jdm"], vectors=item["vectors"],
        )


def _suite_inputs(c, ws, inputs, cases, *, invoke=None):
    if not inputs:
        return cases
    facts = rule_chain.attach_facts(c, ws, inputs, [case["input"] for case in cases], invoke=invoke)
    return [{**case, "input": enriched} for case, enriched in zip(cases, facts, strict=True)]


def grade_registered(c, ws, pin, facts, actual, *, invoke=None):
    """Compare the step result to ZEN using sealed case facts supplied by the grader."""
    from anvil.rlgym.scoring.basic_evaluators import result

    draft, receipt, manifest = _registered(c, ws, pin["id"], pin["text_sha256"], pin["decision_sha256"])
    enriched = rule_chain.attach_facts(c, ws, receipt.get("rule_inputs", {}), [facts], invoke=invoke)
    reply = rule_studio_zen.run(manifest, draft["jdm"], enriched, invoke=invoke)
    line = (reply.get("results") or [{}])[0]
    require("result" in line, "CONTENT_BLOCKED", "The pinned rule could not grade this case.")
    expected = line["result"]
    if isinstance(expected, dict) and len(expected) == 1 and not isinstance(actual, dict):
        expected = next(iter(expected.values()))
    passed = jcs_sha256(expected) == jcs_sha256(actual)
    return {
        **result(
            passed,
            expected,
            actual,
            "Compared with the registered ZEN decision.",
            {"rule": int(passed)},
        ),
        "trace": line["trace"],
    }
