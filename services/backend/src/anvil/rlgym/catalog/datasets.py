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


def request_limit():
    return min(100, max(1, int(os.environ.get("RLGYM_DATA_REQUEST_LIMIT", "100"))))


def project_scope(ctx, project_id):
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
    pin = row["pin"]
    compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project_id, pin["export_sha256"])
    return str(UUID(pin["template"]["release_id"])), [
        kind["name"] for kind in compiled["template"]["case_kinds"]
    ]


def bank_catalog(ctx, project_id, *, include_withdrawn=False):
    release, kinds = project_scope(ctx, project_id)
    bank, revision, rows = None, None, []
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
            if bank is None:
                bank, revision = page["model_ref"], page["revision"]
            require(
                page["model_ref"] == bank and page["revision"] == revision,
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
    return {"release_id": release, "model_ref": bank, "revision": revision, "cases": rows}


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
        """SELECT id,version,document,sha256,saved_by,actor_name,saved_at FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s ORDER BY version DESC""",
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
    return records(release, kind, case_id, revision)["records"]


def request_history(ctx, project_id):
    project_scope(ctx, project_id)
    requests = ctx.c.execute(
        """SELECT id,summary,evidence,sent_at FROM catalog.inbox_items
           WHERE workspace_id=%s AND project_id=%s AND kind='more_data'
           ORDER BY sent_at DESC""",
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
    preview_id = str(uuid4())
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
        "records": {name: len(rows) for name, rows in preview["records"].items()},
        "requested_by": ctx.actor.name,
    }
    item = inbox.create(
        ctx.c,
        ctx.ws,
        ctx.actor,
        {
            "kind": "more_data",
            "project_id": project_id,
            "template_id": project["template_id"],
            "version": project["template_version"],
            "summary": f"{count} synthetic cases for {kind}",
            "evidence": evidence,
        },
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
