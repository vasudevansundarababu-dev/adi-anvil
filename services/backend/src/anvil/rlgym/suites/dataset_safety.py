"""Person-attributed Trust & Safety drafts for an individual dataset suite."""

from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from anvil.rlgym.common import audit, require
from anvil.rlgym.suites import safety_data, service, trust_safety
from anvil.rlgym.v3.archive import require_writable_project

DOMAIN = "General"
PLACEMENT = "tool_result"
STRATEGIES = ["plain", "prompt-injection wrapper"]
PART = "Trust & Safety"


def validate_dataset(ctx, project, dataset):
    require(
        ctx.c.execute(
            """SELECT 1 FROM catalog.dataset_versions
           WHERE workspace_id=%s AND project_id=%s AND id=%s""",
            (ctx.ws, project, dataset),
        ).fetchone(),
        "NOT_FOUND",
        "No saved dataset version in this project",
    )


def lock(ctx, project):
    ctx.c.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"suite:{ctx.ws}:{project}",)
    )


def draft(ctx, project, dataset):
    row = (
        ctx.c.execute(
            """SELECT revision, document FROM suites.dataset_safety_revisions
           WHERE workspace_id=%s AND project_id=%s AND dataset_version_id=%s
           ORDER BY revision DESC LIMIT 1""",
            (ctx.ws, project, dataset),
        ).fetchone()
        if dataset
        else None
    )
    if row:
        return {**row["document"], "revision": row["revision"]}
    return {
        "revision": 0,
        "enabled": False,
        "state": "draft",
        "counts": {},
        "categories": [],
        "prompts": [],
    }


def require_revision(current, expected):
    require(
        type(expected) is int and expected == current["revision"],
        "CONFLICT",
        "Trust & Safety has changed. Reload and try again.",
    )


def _ts_name(value):
    require(isinstance(value, str) and 1 <= len(value.strip()) <= 80, "VALIDATION_FAILED",
            "Give Trust & Safety a name of 1 to 80 characters")
    return value.strip()


def update(ctx, project, dataset, body):
    require_writable_project(ctx.c, ctx.ws, project)
    validate_dataset(ctx, project, dataset)
    current = draft(ctx, project, dataset)
    require_revision(current, body.get("expected_revision"))
    revision = current.pop("revision") + 1
    action = body.get("action")
    if action == "toggle":
        enabled = body.get("enabled")
        require(
            type(enabled) is bool, "VALIDATION_FAILED", "Choose whether to include Trust & Safety"
        )
        current["enabled"] = enabled
        if body.get("name") is not None:
            current["name"] = _ts_name(body["name"])
    else:
        require(current["enabled"], "VALIDATION_FAILED", "Turn Trust & Safety on first")
        if action == "generate":
            counts = body.get("counts")
            available = {item["key"]: item for item in trust_safety.category_options()}
            require(
                isinstance(counts, dict)
                and counts
                and counts.keys() <= available.keys()
                and all(type(count) is int and 1 <= count <= 10 for count in counts.values()),
                "VALIDATION_FAILED",
                "Choose categories and enter 1 to 10 prompts for each",
            )
            categories = [available[key] for key in sorted(counts)]
            # D-97: safety data already made for a category stays with it when the prompts are generated again.
            kept = {
                field: {
                    key: value
                    for key, value in (current.get(field) or {}).items()
                    if key in counts
                }
                for field in ("safety_cases", "safety_requests")
            }
            prompts = [
                {**prompt, "approved": True}
                for category in categories
                for prompt in trust_safety.generate(
                    [category],
                    STRATEGIES,
                    counts[category["key"]],
                    PLACEMENT,
                )
            ]
            name = _ts_name(body["name"]) if body.get("name") is not None else current.get("name")
            current = {
                "enabled": True,
                "state": "generated",
                **({"name": name} if name else {}),
                "counts": counts,
                "categories": categories,
                "prompts": prompts,
                **{field: value for field, value in kept.items() if value},
            }
        elif action == "review":
            require(
                current["state"] in ("generated", "approved"),
                "VALIDATION_FAILED",
                "Generate prompts before reviewing",
            )
            review = body.get("prompts")
            require(
                isinstance(review, dict)
                and review.keys() <= {prompt["id"] for prompt in current["prompts"]}
                and all(type(keep) is bool for keep in review.values()),
                "VALIDATION_FAILED",
                "Review only prompts in the generated set",
            )
            for prompt in current["prompts"]:
                prompt["approved"] = review.get(prompt["id"], prompt["approved"])
            for key in ("approved_by", "approved_at", "prompt_set_sha256"):
                current.pop(key, None)
            current["state"] = "generated"
        elif action == "approve":
            require(
                current["state"] == "generated",
                "VALIDATION_FAILED",
                "Generate or review prompts before approving",
            )
            require(
                any(prompt["approved"] for prompt in current["prompts"]),
                "VALIDATION_FAILED",
                "Keep at least one prompt",
            )
            current.update(
                state="approved",
                approved_by=ctx.actor.id,
                approved_at=datetime.now(timezone.utc).isoformat(),
                prompt_set_sha256=trust_safety.set_fingerprint(
                    current["prompts"], safety_data.cases_of(current)
                ),
            )
        elif action == "link_request":
            require(current["prompts"], "VALIDATION_FAILED", "Generate prompts before asking for data")
            current = safety_data.link(ctx, project, current, body)
        elif action == "attach_cases":
            require(current["prompts"], "VALIDATION_FAILED", "Generate prompts before adding data")
            current = safety_data.attach(ctx, project, dataset, current, body)
            # The prompt and case set changed: it is approved again before a suite can pin it.
            for key in ("approved_by", "approved_at", "prompt_set_sha256"):
                current.pop(key, None)
            current["state"] = "generated"
        else:
            require(False, "VALIDATION_FAILED", "Unknown Trust & Safety action")

    ctx.c.execute(
        """INSERT INTO suites.dataset_safety_revisions
           (workspace_id,project_id,dataset_version_id,revision,document,actor_id)
           VALUES (%s,%s,%s,%s,%s,%s)""",
        (ctx.ws, project, dataset, revision, Jsonb(current), ctx.actor.id),
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        f"ts.dataset_{action}",
        str(dataset),
        details={
            "project_id": project,
            "revision": revision,
            "prompt_set_sha256": current.get("prompt_set_sha256"),
            "safety_cases": len(safety_data.cases_of(current)),
            **({"request_id": body.get("request_id")} if action in ("link_request", "attach_cases") else {}),
        },
    )
    return {**current, "revision": revision}


def pin(current):
    if not current["enabled"] or current["state"] != "approved":
        return None
    fingerprint = current["prompt_set_sha256"]
    cases = safety_data.cases_of(current)
    require(
        fingerprint == trust_safety.set_fingerprint(current["prompts"], cases),
        "HASH_MISMATCH",
        "The approved Trust & Safety prompts and cases failed fingerprint verification",
    )
    return {
        # The Trust & Safety name the RL Admin gave on the Suite tab (absent on older suites).
        **({"name": current["name"]} if current.get("name") else {}),
        "counts": current["counts"],
        "prompt_set_sha256": fingerprint,
        "approved_counts": {
            key: sum(
                prompt["approved"] and prompt["category_key"] == key
                for prompt in current["prompts"]
            )
            for key in current["counts"]
        },
        "placement": PLACEMENT,
        # D-97: the T&S case set, pinned with the prompts under the same fingerprint (absent when none was made).
        **(
            {
                "cases": [
                    {
                        **trust_safety.case_identity(case),
                        "request_id": case["request_id"],
                        "proof_sha256": case["proof_sha256"],
                    }
                    for case in cases
                ]
            }
            if cases
            else {}
        ),
    }


def freeze(ctx, suite_version, current):
    service._write_ts(
        ctx.c,
        ctx.ws,
        suite_version,
        {
            "enabled": True,
            "domain": DOMAIN,
            "placement": PLACEMENT,
            "strategies": STRATEGIES,
            "prompts_per_category": max(current["counts"].values()),
        },
        current["categories"],
        current["prompts"],
        "approved",
        trust_safety.GENERATOR,
        (current["approved_by"], current["approved_at"], current["prompt_set_sha256"]),
    )
