"""Release-scoped case selection and immutable dataset versions."""

import os
import re
from collections import defaultdict
from urllib.parse import quote
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from anvil.rlgym import integrations
from anvil.rlgym.catalog import eval_readiness, inbox
from anvil.rlgym.common import audit, emit, require
from anvil.rlgym.plugins.contract import jcs_sha256

PERSONAL_IDENTIFIER = re.compile(
    r"\b\d{3}[- ]\d{2}[- ]\d{4}\b|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b|\b\d{9,}\b"
)
SNAPSHOT_REFERENCE = "snapshot_artifact_ref"
SNAPSHOT_DIGEST = "snapshot_manifest_sha256"
SHA256 = re.compile(r"[0-9a-f]{64}")


def snapshot_pin(document):
    """Accept a Studio publication's snapshot identity as a pair, or neither for older publications."""
    if SNAPSHOT_REFERENCE not in document and SNAPSHOT_DIGEST not in document:
        return {}
    reference = document.get(SNAPSHOT_REFERENCE)
    digest = document.get(SNAPSHOT_DIGEST)
    require(
        isinstance(reference, str) and bool(reference.strip())
        and isinstance(digest, str) and SHA256.fullmatch(digest),
        "HASH_MISMATCH",
        "The bank returned an invalid snapshot reference or manifest digest",
    )
    return {SNAPSHOT_REFERENCE: reference, SNAPSHOT_DIGEST: digest}


def request_limit():
    return min(100, max(1, int(os.environ.get("RLGYM_DATA_REQUEST_LIMIT", "100"))))


def latest_bank(ctx, project):
    row = ctx.c.execute(
        """SELECT document->'bank' AS bank FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC LIMIT 1""",
        (ctx.ws, project),
    ).fetchone()
    return (row or {}).get("bank") or {}


def require_legacy_situation_bank(ctx, project):
    bank = latest_bank(ctx, project)
    require(bank.get("model_ref") != "synthetic-bank@1", "CONFLICT",
            "This situation cannot use the legacy generator because the saved dataset uses the snapshot bank.")


def project_pin(ctx, project_id):
    ctx.actor.require_person()
    require(
        ctx.actor.profile in ("admin", "rl_engineer"), "FORBIDDEN", "RL Admin or RL Engineer only"
    )
    row = ctx.c.execute(
        """SELECT config->'v4_arrival' AS pin FROM projects.projects
           WHERE workspace_id=%s AND project_id=%s AND config ? 'v4_arrival'""",
        (ctx.ws, project_id),
    ).fetchone()
    require(row, "NOT_FOUND", "No arrived project")
    return row["pin"]


def project_scope(ctx, project_id):
    pin = project_pin(ctx, project_id)
    compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project_id, pin["export_sha256"])
    return str(UUID(pin["template"]["release_id"])), [
        kind["name"] for kind in compiled["template"]["case_kinds"]
    ]


def bank_catalog(ctx, project_id, *, include_withdrawn=False):
    release, kinds = project_scope(ctx, project_id)
    return release_catalog(release, kinds, include_withdrawn=include_withdrawn)


def publication_snapshot(release, kind, revision):
    """Read the artifact pin at the revision that added a set of cases."""
    page = integrations.registry_get(
        f"/v4/publications/{UUID(release)}/cases",
        params={"case_kind": kind, "revision": revision, "limit": 1},
    )
    require(
        page["revision"] == revision and page["case_kind"] == kind,
        "HASH_MISMATCH",
        "The bank returned a different case revision",
    )
    return snapshot_pin(page)


def release_catalog(release, kinds, *, include_withdrawn=False, revision=None):
    """Read one pinned Studio bank snapshot for the selected release case kinds."""
    bank, snapshot, rows = None, {}, []
    for kind in kinds:
        after = ""
        while after is not None:
            params = {
                "case_kind": kind,
                "after": after,
                "include_withdrawn": str(include_withdrawn).lower(),
            }
            if revision is not None:
                params["revision"] = revision
            page = integrations.registry_get(f"/v4/publications/{release}/cases", params=params)
            page_snapshot = snapshot_pin(page)
            if bank is None:
                require(revision is None or page["revision"] == revision, "HASH_MISMATCH",
                        "The bank returned a different snapshot revision")
                bank, revision = page["model_ref"], page["revision"]
                snapshot = page_snapshot
            require(
                page["model_ref"] == bank and page["revision"] == revision and page_snapshot == snapshot,
                "HASH_MISMATCH",
                "The bank returned a different snapshot",
            )
            rows.extend(
                {**case, "case_kind": kind, "application_type": kind} for case in page["cases"]
            )
            cursor = page["next_after"]
            require(
                cursor is None or cursor > after,
                "VALIDATION_FAILED",
                "The bank cursor did not advance",
            )
            after = cursor
    return {"release_id": release, "model_ref": bank, "revision": revision,
            "case_kinds": kinds, "cases": rows, **snapshot}


def customer_split(cases, seed, check_share, test_share):
    """Allocate each subject customer to exactly one split, independent of case properties."""
    groups = defaultdict(list)
    for row in cases:
        customer = row.get("subject_party_id")
        require(customer, "VALIDATION_FAILED", f"Case {row['case_id']} has no subject customer")
        groups[customer].append(row)
    shares = {"check": check_share, "locked_test": test_share}
    shares["teach"] = 100 - check_share - test_share
    targets = {split: share * len(cases) / 100 for split, share in shares.items()}
    counts = dict.fromkeys(shares, 0)
    split_cases = []
    for customer in sorted(groups, key=lambda value: jcs_sha256([seed, value])):
        split = max(
            (name for name in shares if shares[name]), key=lambda name: targets[name] - counts[name]
        )
        counts[split] += len(groups[customer])
        split_cases.extend(
            {
                "case_id": row["case_id"],
                "case_kind": row["case_kind"],
                "variation": customer,
                "split": split,
            }
            for row in sorted(groups[customer], key=lambda row: row["case_id"])
        )
    return split_cases


def sample(catalog, size, seed, by):
    from anvil.rlgym.suites.service import case_value

    groups = defaultdict(list)
    for row in catalog:
        values = tuple(case_value(row, prop) for prop in by)
        groups[values].append(row["case_id"])
    ranked = []
    for group in groups.values():
        ranked.extend(
            (index, jcs_sha256([seed, case_id]), case_id)
            for index, case_id in enumerate(
                sorted(group, key=lambda value: jcs_sha256([seed, value]))
            )
        )
    return [row[-1] for row in sorted(ranked)[:size]]


def versions(ctx, project_id):
    project_scope(ctx, project_id)
    return ctx.c.execute(
        """SELECT d.id,d.version,d.document,d.sha256,d.saved_by,d.actor_name,d.saved_at,
                  ARRAY(SELECT s.version FROM suites.dataset_pins p JOIN suites.suite_versions s
                        ON s.id=p.suite_version_id AND s.workspace_id=p.workspace_id
                        WHERE p.workspace_id=d.workspace_id AND p.dataset_version_id=d.id
                        ORDER BY s.version) AS suite_versions,
                  ARRAY(SELECT s.id FROM suites.dataset_pins p JOIN suites.suite_versions s
                        ON s.id=p.suite_version_id AND s.workspace_id=p.workspace_id
                        WHERE p.workspace_id=d.workspace_id AND p.dataset_version_id=d.id AND s.state='saved'
                        ORDER BY s.version) AS saved_suite_ids
           FROM catalog.dataset_versions d WHERE d.workspace_id=%s AND d.project_id=%s
           ORDER BY d.version DESC""",
        (ctx.ws, project_id),
    ).fetchall()


def records(release, case_kind, case_id, revision):
    result = integrations.registry_get(
        f"/v4/publications/{UUID(release)}/cases/{quote(case_id, safe='')}",
        params={"case_kind": case_kind, "revision": revision},
    )
    document = {key: result[key] for key in ("records", "profile")}
    require(
        result["revision"] == revision
        and result["case_id"] == case_id
        and jcs_sha256(document) == result["sha256"],
        "HASH_MISMATCH",
        "The bank returned different case content",
    )
    return document


def browse_case(ctx, project_id, case_id, kind, revision):
    release, kinds = project_scope(ctx, project_id)
    require(kind in kinds, "NOT_FOUND", "The case kind is outside the published procedure")
    checks = case_checks(ctx, project_id, revision)
    return {"records": records(release, kind, case_id, revision)["records"],
            "check": checks.get(case_id)}


def case_checks(ctx, project_id, revision):
    rows = ctx.c.execute(
        """SELECT r.receipt,r.sha256 FROM catalog.eval_readiness_receipts r
           JOIN catalog.eval_readiness_jobs j ON j.id=r.job_id AND j.workspace_id=r.workspace_id
           WHERE j.workspace_id=%s AND j.project_id=%s
             AND COALESCE(r.receipt->'dataset_readiness',r.receipt->'case_checks') IS NOT NULL
           ORDER BY j.created_at DESC,j.id DESC""",
        (ctx.ws, project_id),
    ).fetchall()
    checks = {}
    for row in rows:
        body = row["receipt"]
        proof = body.get("dataset_readiness") or body.get("case_checks")
        if (not proof or proof["receipt"]["bank_revision"] != revision
                or jcs_sha256(body) != row["sha256"]
                or jcs_sha256(proof["receipt"]) != proof["sha256"]):
            continue
        for case in proof["receipt"]["cases"]:
            checks.setdefault(case["case_id"], case)
    additions = ctx.c.execute(
        """SELECT r.receipt,r.sha256 FROM catalog.dataset_request_receipts r
           JOIN catalog.dataset_request_jobs j ON j.request_id=r.request_id AND j.workspace_id=r.workspace_id
           WHERE j.workspace_id=%s AND j.project_id=%s AND r.receipt->'added'->>'revision'=%s
           ORDER BY j.created_at DESC""",
        (ctx.ws, project_id, str(revision)),
    ).fetchall()
    for row in additions:
        if jcs_sha256(row["receipt"]) != row["sha256"]:
            continue
        for case in row["receipt"]["cases"]:
            checks.setdefault(case["case_id"], case)
    return checks


def request_history(ctx, project_id):
    project_scope(ctx, project_id)
    requests = ctx.c.execute(
        """SELECT i.id,i.summary,i.evidence - 'situation_request' - 'snapshot_situation' AS evidence,i.sent_at,j.state,
                  j.progress - 'append' - 'cases' AS progress,r.receipt
           FROM catalog.inbox_items i LEFT JOIN catalog.dataset_request_jobs j ON j.request_id=i.id
           LEFT JOIN catalog.dataset_request_receipts r ON r.request_id=i.id
           WHERE i.workspace_id=%s AND i.project_id=%s AND i.kind='more_data'
           ORDER BY i.sent_at DESC""",
        (ctx.ws, project_id),
    ).fetchall()
    withdrawals = ctx.c.execute(
        """SELECT subject AS case_id,reason,details,at FROM admin.audit_events
           WHERE workspace_id=%s AND action='dataset.case_withdrawn' AND details->>'project_id'=%s
           ORDER BY at DESC""",
        (ctx.ws, project_id),
    ).fetchall()
    return {"requests": requests, "withdrawals": withdrawals, "limit": request_limit()}


def preview_request(ctx, project_id, body):
    from anvil.rlgym.catalog import dataset_proof, environment_readiness
    from anvil.rlgym.zen_grading import readiness
    from anvil.rlgym.zen_grading import service as zen

    release, kinds = project_scope(ctx, project_id)
    kind, count, reason = body.get("case_kind"), body.get("count"), body.get("description")
    require(kind in kinds, "VALIDATION_FAILED", "Choose a case kind in the published procedure")
    maximum = request_limit()
    require(
        type(count) is int and 1 <= count <= maximum,
        "VALIDATION_FAILED",
        f"Ask for between 1 and {maximum} cases per request",
    )
    require(
        isinstance(reason, str) and 0 < len(reason.strip()) <= 2000,
        "VALIDATION_FAILED",
        "Describe the missing synthetic cases",
    )
    require(
        not PERSONAL_IDENTIFIER.search(reason),
        "VALIDATION_FAILED",
        "Remove personal identifiers from the request. Data Studio makes synthetic cases only.",
    )
    environment, missing = environment_readiness.dataset_environment(ctx, release)
    require(environment, "CONTENT_BLOCKED", f"Missing environment tools: {', '.join(missing)}"
            if missing else "Make a fitted environment ready before requesting data")
    library = readiness.applies(ctx.c, ctx.ws, project_id)
    if library:
        state = zen._state(ctx.c, ctx.ws, project_id)
        require(state and "plan" in state["approvals"], "CONFLICT",
                "Approve the project's eval plan before requesting data.")
    spec = dataset_proof.environment_spec(ctx.c, environment)
    records = body.get("required_records", [])
    tools = body.get("required_tools", [])
    require(isinstance(records, list) and all(isinstance(name, str) for name in records)
            and isinstance(tools, list) and all(isinstance(name, str) for name in tools),
            "VALIDATION_FAILED", "Provide the required records and tools as lists")
    collections = {entry["name"]: {field["name"] for field in entry["fields"]}
                   for entry in spec["schema"]["collections"]}
    for item in records:
        name, dot, field = item.partition(".")
        require(name in collections and (not dot or field in collections[name]),
                "VALIDATION_FAILED", f"The canonical model does not provide {item}")
    available = {item["operation_id"] for item in spec["operations"]}
    require(not set(tools) - available, "VALIDATION_FAILED",
            f"The fitted environment is missing tools: {', '.join(sorted(set(tools) - available))}")
    requested_rule = body.get("rule")
    expected = body.get("expected")
    require(
        (requested_rule is None and expected is None)
        or (isinstance(requested_rule, str) and isinstance(expected, dict) and bool(expected)
            and not PERSONAL_IDENTIFIER.search(str(expected))),
        "VALIDATION_FAILED", "Supply an approved rule and a synthetic expected outcome together",
    )
    if requested_rule and library:
        require(requested_rule in zen.plan_keys(state["plan"]["plan"]), "CONTENT_BLOCKED",
                "The approved eval plan does not use this rule.")
    elif requested_rule:
        _, approved, gaps, scopes = dataset_proof.rules(ctx, project_id, spec=spec, environment=environment)
        require(requested_rule in approved and kind in scopes[requested_rule], "CONTENT_BLOCKED",
                gaps.get(requested_rule) or "The project does not cite this rule")
    preview_id = str(uuid4())
    situation = body.get("situation")
    append = None
    if "case_design" in body:
        from anvil.rlgym.catalog import request_versions

        require(situation is None, "VALIDATION_FAILED", "Choose one case design per request")
        append = request_versions.preview(ctx, project_id, body, release, kind, count)
        preview = {"sha256": jcs_sha256(append), "records": None}
    elif situation is not None:
        # A situation (facts with values): Studio's fact-driven generator makes these cases on "Make the cases".
        # Nothing is asked of Studio here; the exact request is checked and kept for the person to confirm.
        from anvil.rlgym.catalog import situation_cases

        require(requested_rule is None, "VALIDATION_FAILED",
                "A situation names facts only; the rules work out each case's answer")
        situation_cases.check_situation(situation, count)
        fact_map, fact_catalog = situation_cases.project_map(ctx, project_id)
        bank = latest_bank(ctx, project_id)
        if bank.get("model_ref") == "synthetic-bank@1":
            append, studio_body = situation_cases.snapshot_preview(bank, release, kind, fact_map, fact_catalog, situation)
            studio_sha = jcs_sha256(append["snapshot_situation"])
        else:
            studio_body, studio_sha = situation_cases.preview(fact_map, fact_catalog, situation)
        preview = {"sha256": studio_sha, "records": None}
    else:
        preview = integrations.registry_get(
            f"/v4/publications/{release}/case-previews/{preview_id}",
            params={"case_kind": kind, "count": count},
        )
        require(
            jcs_sha256(preview["records"]) == preview["sha256"],
            "HASH_MISMATCH",
            "The bank preview failed verification",
        )
    project = ctx.c.execute(
        "SELECT template_id,template_version FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
        (ctx.ws, project_id),
    ).fetchone()
    evidence = {
        "description": reason.strip(),
        "case_kind": kind,
        "count": count,
        "preview_id": preview_id,
        "preview_sha256": preview["sha256"],
        "records": ({name: len(rows) for name, rows in preview["records"].items()}
                    if preview["records"] is not None else None),
        "requested_by": ctx.actor.name,
        "requested_role": ctx.actor.profile,
        "environment_id": environment["id"],
        "environment_digest": environment["image_digest"],
        "release_id": release,
        "export_sha256": project_pin(ctx, project_id)["export_sha256"],
        "rule": requested_rule,
        "expected": expected,
        "required_records": records,
        "required_tools": tools,
        "refinement": (
            body["refinement"] if requested_rule and isinstance(body.get("refinement"), str)
            and re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", body["refinement"]) else None
        ),
        "estimated_seconds": 10 + 5 * count,
    }
    if situation is not None:
        if not append:
            evidence.update(situation_request=studio_body, situation_request_sha256=studio_sha)
        evidence.update(situation=situation_cases.summary(studio_body),
                        source="authoring" if body.get("source") == "authoring" else "rl_gym")
    if append:
        evidence.update(append, requested_by_id=ctx.actor.id)
    item = inbox.create(
        ctx.c,
        ctx.ws,
        ctx.actor,
        {
            "kind": "more_data",
            "project_id": project_id,
            **({"suite_version_id": append["suite_version_id"]} if append and "suite_version_id" in append else {}),
            "template_id": project["template_id"],
            "version": project["template_version"],
            "summary": f"{count} synthetic cases for {kind}",
            "evidence": evidence,
        },
        **({"deliver": False} if append else {}),
    )
    return {"id": item["id"], "evidence": evidence}


def save(ctx, project_id, body):
    from anvil.rlgym.suites.service import STRATA

    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    choices = body.get("case_ids")
    name = body.get("case_set_name")
    require(
        isinstance(name, str) and 1 <= len(name.strip()) <= 80,
        "VALIDATION_FAILED",
        "A case set name has 1 to 80 characters",
    )
    seed = body.get("sampling_seed", 20261121)
    check = body.get("check_share", 15)
    test = body.get("test_share", 15)
    by = body.get("stratify_by", ["application_type"])
    require(
        isinstance(by, list)
        and 1 <= len(by) <= 2
        and all(prop in STRATA for prop in by)
        and len(by) == len(set(by)),
        "VALIDATION_FAILED",
        "Choose one or two distinct sample properties",
    )
    require(
        type(seed) is int
        and type(check) is int
        and type(test) is int
        and check > 0
        and test > 0
        and check + test < 100,
        "VALIDATION_FAILED",
        "Enter whole percentages leaving a share for each split",
    )
    catalog = bank_catalog(ctx, project_id)
    catalog.pop("case_kinds", None)
    selected = {case["case_id"]: case for case in catalog.pop("cases")}
    if choices is None:
        size = body.get("sample_size")
        require(
            type(size) is int and 10 <= size <= len(selected),
            "VALIDATION_FAILED",
            "Select at least 10 available cases",
        )
        choices = sample(selected.values(), size, seed, by)
    require(
        isinstance(choices, list)
        and all(isinstance(case, str) and case for case in choices)
        and len(set(choices)) == len(choices) >= 10,
        "VALIDATION_FAILED",
        "Choose at least 10 distinct cases",
    )
    missing = sorted(set(choices).difference(selected))
    require(not missing, "VALIDATION_FAILED", f"Cases no longer available: {', '.join(missing)}")
    cases = customer_split([selected[case_id] for case_id in choices], seed, check, test)
    document = {
        "bank": catalog,
        "cases": cases,
        "case_set_name": name.strip(),
        "sampling_seed": seed,
        "stratify_by": by,
        "check_share": check,
        "test_share": test,
    }
    ctx.c.execute(
        "SELECT 1 FROM projects.projects WHERE workspace_id=%s AND project_id=%s FOR UPDATE",
        (ctx.ws, project_id),
    )
    bindings = body.get("case_tasks", {})
    require(isinstance(bindings, dict) and set(bindings) <= set(choices), "VALIDATION_FAILED",
            "Case task bindings must name selected dataset cases")
    if bindings or any("task_id" in case or "task_revision" in case for case in cases):
        from anvil.rlgym.catalog import case_scope

        export = project_pin(ctx, project_id)["export_sha256"]
        approved = case_scope.approved_tasks(ctx.c, ctx.ws, project_id, export)
        for case in cases:
            if case["case_id"] in bindings:
                binding = bindings[case["case_id"]]
                require(isinstance(binding, dict) and set(binding) == {"task_id", "task_revision"},
                        "VALIDATION_FAILED", "Supply the task ID and approved revision for the case")
                require(all(key not in case or case[key] == value for key, value in binding.items()),
                        "VALIDATION_FAILED", "Case task binding differs from the recorded case provenance")
                case.update(binding)
            case_scope.task_binding(case, approved)
    digest = jcs_sha256(document)
    saved = ctx.c.execute(
        """INSERT INTO catalog.dataset_versions
           (workspace_id,project_id,version,document,sha256,saved_by,actor_name)
           SELECT %s,%s,coalesce(max(version),0)+1,%s,%s,%s,%s FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s RETURNING id,version,sha256,saved_at""",
        (
            ctx.ws,
            project_id,
            Jsonb(document),
            digest,
            ctx.actor.id,
            ctx.actor.name,
            ctx.ws,
            project_id,
        ),
    ).fetchone()
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "dataset.saved",
        str(saved["id"]),
        details={"project_id": project_id},
    )
    emit(ctx.c, ctx.ws, "dataset.saved", str(saved["id"]), {"project_id": project_id})
    if snapshot_pin(catalog):
        from anvil.rlgym.zen_grading.service import refresh_private_cases

        refresh_private_cases(ctx, project_id, saved["id"])
    return saved


def withdraw(ctx, project_id, case_id, body, key):
    require(ctx.actor.profile == "admin", "FORBIDDEN", "RL Admin only")
    release, kinds = project_scope(ctx, project_id)
    kind, reason = body.get("case_kind"), body.get("reason")
    require(kind in kinds, "VALIDATION_FAILED", "Choose a case kind in the published procedure")
    require(
        isinstance(reason, str) and reason.strip(), "VALIDATION_FAILED", "Enter a withdrawal reason"
    )
    path = f"/v4/publications/{release}/cases/{quote(case_id, safe='')}/withdraw"
    result = integrations.registry_post(
        path,
        {
            "person": {"id": ctx.actor.id, "name": ctx.actor.name},
            "case_kind": kind,
            "reason": reason.strip(),
        },
        headers={"Idempotency-Key": jcs_sha256([str(ctx.ws), ctx.actor.id, path, key])},
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "dataset.case_withdrawn",
        case_id,
        reason=reason.strip(),
        details={
            "project_id": project_id,
            "bank_revision": result["revision"],
            "actor_name": ctx.actor.name,
        },
    )
    return result
