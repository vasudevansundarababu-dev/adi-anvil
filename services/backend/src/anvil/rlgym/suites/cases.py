"""E-005 §3.1: the cases behind a suite's data plan, from Studio's registry.

- `case_set`: the exact cases the plan picks (the same selection admission makes: plan, cells, the environment's case
  rows, only cases a suite task takes), with which task takes each.
- `browse`: every case of the bound environment version, filtered (application type, completeness, edge case,
  family), paged by Studio.
- `case_detail`: one case's records and its expected outcome (reference answers). Owner decision: the RL Engineer may
  see expected outcomes (to debug graders) but never edit them; only RL Engineers and Admins, every read audited.
  This is a person's read in the RL Gym's UI; it never goes near an agent (hidden-reference isolation holds).
"""

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError, audit, require, sha
from anvil.rlgym.suites import header

VIEWERS = ("rl_engineer", "admin")


def _sv_env(c, ws, sv_id):
    sv = c.execute(
        "SELECT * FROM suites.suite_versions WHERE workspace_id=%s AND id=%s", (ws, sv_id)
    ).fetchone()
    if not sv:
        raise GymError("NOT_FOUND", "Suite version not found")
    env = c.execute(
        "SELECT id, registry, case_catalog FROM catalog.environment_versions WHERE id=%s",
        (sv["planned_on_env_version"],),
    ).fetchone()
    require(env, "CONFLICT", "The suite version is not planned on an environment version yet")
    return sv, env


def _suite_tasks(c, sv_id):
    return c.execute(
        """SELECT t.id, t.task_id, t.revision, t.case_selector FROM suites.suite_tasks s
           JOIN projects.task_imports t ON t.id=s.task_import_id WHERE s.suite_version_id=%s ORDER BY t.task_id""",
        (sv_id,),
    ).fetchall()


def _rows(env):
    from anvil.rlgym.suites import service as suites

    suites.edge_counts(env)  # reads and caches the version's case rows (immutable per version)
    rows = suites._ROWS.get(env["id"])
    if rows is None:
        rows = integrations.registry_get(f"/versions/{env['id']}/cases", base=env.get("registry"))[
            "cases"
        ]
        suites._ROWS[env["id"]] = rows
    return rows


def reference_checker(c, ws, env_id, registry=None):
    """D-059: ids -> the ones with a reference answer from Studio's scorer whose hash matches (already stored ones
    count). Only presence is checked here; nothing is stored and nothing reaches an agent."""
    from anvil.rlgym.common import sha

    def check(ids):
        ids = list(ids)
        stored = {
            r["case_id"]
            for r in c.execute(
                "SELECT case_id FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id = ANY(%s)",
                (ws, env_id, ids),
            ).fetchall()
        }
        need = [i for i in ids if i not in stored]
        got = {}
        for i in range(0, len(need), 50):
            got.update(
                integrations.registry_get(
                    f"/versions/{env_id}/references",
                    params={"ids": ",".join(need[i : i + 50])},
                    audience="scorer",
                    timeout=30,
                    base=registry,
                ).get("references")
                or {}
            )
        return stored | {
            i
            for i in need
            if isinstance(got.get(i), dict)
            and got[i].get("reference") is not None
            and sha(got[i]["reference"]) == got[i].get("reference_sha256")
        }

    return check


def gradable_ids(references, placeholder_ok=False):
    """The ids of {case_id: reference} whose reference can be graded now (reference.v2: not awaiting; golden KYC
    references have no status and always can)."""
    from anvil.rlgym.scoring import judgment

    return {
        cid
        for cid, ref in (references or {}).items()
        if isinstance(ref, dict) and not judgment.awaiting(ref, placeholder_ok)
    }


def gradable_checker(c, ws, env_id, registry=None, placeholder_ok=False):
    """ids -> the ones whose reference can be graded (stored references first, else Studio's scorer). Only presence
    and status are read; nothing is stored and nothing reaches an agent."""

    def check(ids):
        ids = list(ids)
        refs = {
            r["case_id"]: r["reference"]
            for r in c.execute(
                "SELECT case_id, reference FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s AND case_id = ANY(%s)",
                (ws, env_id, ids),
            ).fetchall()
        }
        need = [i for i in ids if i not in refs]
        for i in range(0, len(need), 50):
            got = (
                integrations.registry_get(
                    f"/versions/{env_id}/references",
                    params={"ids": ",".join(need[i : i + 50])},
                    audience="scorer",
                    timeout=30,
                    base=registry,
                ).get("references")
                or {}
            )
            refs.update({k: (v or {}).get("reference") for k, v in got.items()})
        return gradable_ids(refs, placeholder_ok)

    return check


def case_set(c, ws, sv_id):
    from anvil.rlgym.runs import sampling
    from anvil.rlgym.suites.dataset_suite import dataset_pin
    from anvil.rlgym.suites.service import _sv

    sv = _sv(c, ws, sv_id)
    pinned = dataset_pin(c, ws, sv_id)
    if pinned:
        dataset = pinned["document"]
        return {
            "environment": sv["planned_on_env_version"],
            "case_set": dataset["case_set_name"],
            "sampling_seed": dataset["sampling_seed"],
            "cases": dataset["cases"],
            "case_ids_sha256": sha([case["case_id"] for case in dataset["cases"]]),
            "short": [],
        }
    plan = c.execute(
        "SELECT * FROM suites.data_plans WHERE workspace_id=%s AND suite_version_id=%s", (ws, sv_id)
    ).fetchone()
    require(plan, "CONFLICT", "The suite version has no data plan")
    if scope := plan.get("governed_scope"):
        return {
            "environment": scope["environment_version"],
            "cases": scope["cases"],
            "case_ids_sha256": scope["case_ids_sha256"],
            "variant_mix": scope["variant_mix"],
            "uncovered_original_cells": scope["uncovered_original_cells"],
            "uncovered_required_rows": scope.get("uncovered_required_rows", []),
            "short": [],
            "every_case_matches_a_task": True,
        }
    _, env = _sv_env(c, ws, sv_id)
    cells = c.execute(
        "SELECT * FROM suites.data_plan_cells WHERE suite_version_id=%s ORDER BY cell_key", (sv_id,)
    ).fetchall()
    tasks = _suite_tasks(c, sv_id)
    ordered = "ordered_case_ids" in (sampling.own_selection(plan) or {})
    # The same checked selection admission makes (D-059: untagged cases need a reference answer).
    project = c.execute(
        "SELECT test_only FROM projects.projects WHERE workspace_id=%s AND project_id=%s",
        (ws, sv["project_id"]),
    ).fetchone()
    awaiting = []
    selected, counts, short, excluded = sampling.select_checked(
        plan,
        cells,
        # E-020 / E-022: tasks that bring their own cases never touch the catalog (a shared engine has none).
        _rows(env) if not ordered and sampling.needs_catalog(tasks or None) else [],
        tasks or None,
        reference_checker(c, ws, env["id"], env.get("registry")),
        gradable_for=gradable_checker(
            c, ws, env["id"], env.get("registry"), bool(project and project["test_only"])
        ),
        skipped=awaiting,
    )
    untagged = bool(plan.get("untagged_cases"))
    out = []
    for case in selected:
        task = sampling.match_task(case, tasks, plan["sampling_seed"], untagged) if tasks else None
        out.append(
            {
                "case_id": case["case_id"],
                "application_type": case.get("application_type"),
                "completeness": case.get("completeness"),
                "edge_cases": case.get("edge_cases") or [],
                "edge_families": case.get("edge_families") or [],
                "task": task and {"task_id": task["task_id"], "revision": task["revision"]},
                # E-022: the Studio dataset case a task's own case loads (absent for sampled cases).
                **({"case_ref": case["case_ref"]} if case.get("case_ref") else {}),
            }
        )
    return {
        "environment": env["id"],
        # D-047: an unnamed set gets "Set A", "Set B"... per seed, in the order this suite first used it.
        "case_set": plan.get("case_set_name")
        or header.default_case_set_name(c, ws, sv, plan["sampling_seed"]),
        "sampling_seed": plan["sampling_seed"],
        "cases": out,
        **({"case_ids_sha256": sha([case["case_id"] for case in out])} if ordered else {}),
        "short": short,
        **({"untagged_cases": True, "untagged_without_reference": excluded} if untagged else {}),
        # Cases skipped because their reference can't be graded yet (awaiting the SME / PM), replaced in their cell.
        **({"skipped_awaiting": awaiting} if awaiting else {}),
        "every_case_matches_a_task": bool(out) and all(x["task"] for x in out),
    }


def browse(c, ws, sv_id, filters, offset=0, limit=50, include=None, headers=None):
    _, env = _sv_env(c, ws, sv_id)
    params = {
        k: v
        for k, v in (filters or {}).items()
        if k in ("application_type", "completeness", "edge_case", "family") and v
    }
    params.update(offset=max(int(offset or 0), 0), limit=min(max(int(limit or 50), 1), 200))
    if include:
        params["include"] = include
    got = integrations.registry_get(
        f"/versions/{env['id']}/cases", params=params, base=env.get("registry"), headers=headers
    )
    return {"environment": env["id"], **got}


def browse_for(ctx, sv_id, filters, offset=0, limit=50):
    """`browse` for a person. E-005 §3.1 (Studio contract A, 26 Nov): an RL Engineer or Admin also gets each row's
    expected outcome (SME-owned, read-only), audited once per page; anyone else gets the rows without it. If Studio
    refuses or doesn't serve it, the rows come without it and the page says so (never as empty)."""
    if getattr(ctx.actor, "profile", None) not in VIEWERS:
        return {
            **browse(ctx.c, ctx.ws, sv_id, filters, offset, limit),
            "expected_outcome": {
                "shown": False,
                "note": "expected outcomes are shown to RL Engineers and Admins only",
            },
        }
    ctx.actor.require_person()
    _, env = _sv_env(ctx.c, ctx.ws, sv_id)
    headers = {
        "X-ADI-Audience": "engineer",
        "X-ADI-Viewer-Id": str(ctx.actor.id),
        "X-ADI-Viewer-Role": ctx.actor.profile,
    }
    try:
        got = browse(
            ctx.c,
            ctx.ws,
            sv_id,
            filters,
            offset,
            limit,
            include="expected_outcome",
            headers=headers,
        )
    except GymError as exc:
        got = browse(ctx.c, ctx.ws, sv_id, filters, offset, limit)
        return {
            **got,
            "expected_outcome": {
                "shown": False,
                "note": f"not available from Studio ({exc.message})",
            },
        }
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "case.expected_outcomes_viewed",
        f"{env['id']}:page:{offset}",
        details={"suite_version_id": str(sv_id), "rows": len(got.get("items") or [])},
    )
    return {**got, "expected_outcome": {"shown": True, "note": "SME-owned; read-only here"}}


# E-005 §3: what a sample can be split by. Studio's contract B serves the environment's own properties with counts;
# without it, this fixed list. A split never groups on a reference field (sampling must not see the answer).
DEFAULT_SPLITS = (
    {"id": "application_type", "label": "Application type", "source": "field"},
    {"id": "completeness", "label": "Complete or incomplete", "source": "field"},
    {"id": "edge_family", "label": "Edge-case family", "source": "field"},
)
REFERENCE_WORDS = ("recommendation", "expected", "reference", "outcome", "answer", "verdict")


def case_properties(c, ws, sv_id, by):
    by = [b for b in (by or []) if b]
    require(len(by) <= 2, "VALIDATION_FAILED", "Split by one or two properties", field="by")
    for b in by:
        require(
            not any(w in b.lower() for w in REFERENCE_WORDS),
            "VALIDATION_FAILED",
            f"{b} reads the reference answer; a sample is never split on it",
            field="by",
        )
    _, env = _sv_env(c, ws, sv_id)
    try:
        got = integrations.registry_get(
            f"/versions/{env['id']}/case-properties",
            params={"by": ",".join(by)} if by else None,
            base=env.get("registry"),
        )
    except GymError as exc:
        return {
            "environment": env["id"],
            "available": False,
            "reason": f"not available from Studio ({exc.message})",
            "properties": [dict(p) for p in DEFAULT_SPLITS],
        }
    props = [
        p
        for p in got.get("properties") or []
        if isinstance(p, dict)
        and not any(w in str(p.get("id", "")).lower() for w in REFERENCE_WORDS)
    ]
    return {
        "environment": env["id"],
        "available": True,
        "properties": props,
        "split": got.get("split"),
    }


def case_detail(ctx, sv_id, case_id):
    """Records and the expected outcome of one case, read-only, for an RL Engineer or Admin; audited."""
    ctx.actor.require_person()
    require(
        ctx.actor.profile in VIEWERS,
        "FORBIDDEN",
        "Only an RL Engineer or Admin can see a case's expected outcome",
    )
    _, env = _sv_env(ctx.c, ctx.ws, sv_id)
    got = integrations.registry_get(
        f"/versions/{env['id']}/cases/{case_id}",
        base=env.get("registry"),
        headers={
            "X-ADI-Audience": "engineer",
            "X-ADI-Viewer-Id": str(ctx.actor.id),
            "X-ADI-Viewer-Role": ctx.actor.profile,
        },
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "case.expected_outcome_viewed",
        f"{env['id']}:{case_id}",
        details={"suite_version_id": str(sv_id)},
    )
    return {"environment": env["id"], "read_only": True, **got}


# --- E-005 §3.2 / E-001 §6b: edge-case families ------------------------------------------------------------------


def _env_key(c, env_id):
    row = c.execute(
        "SELECT contract_id FROM catalog.environment_versions WHERE id=%s", (env_id,)
    ).fetchone()
    return (row or {}).get("contract_id") or env_id.split("@")[0]


def edge_catalog(c, ws, sv_id, actor=None):
    """Studio's edge-case catalog for the bound environment, grouped by family, with how many cases of each variant the
    bound version has (counted from its cases, D-038)."""
    from anvil.rlgym.runs import sampling
    from anvil.rlgym.suites import service as suites

    _, env = _sv_env(c, ws, sv_id)
    key = _env_key(c, env["id"])
    if not sampling.needs_catalog(_suite_tasks(c, sv_id) or None):
        # E-020 / E-022: every task brings its own cases, so nothing is sampled and no edge-case minimum applies (a
        # shared engine's registry has no case catalog to read).
        return {
            "environment": env["id"],
            "environment_key": key,
            "revision": None,
            "families": [],
            "per_task": True,
        }
    cat = integrations.registry_get(f"/environments/{key}/edge-case-catalog")
    counts = suites.edge_counts(env) or {}
    families = []
    for f in cat.get("families") or []:
        variants = [
            {
                **{
                    k: v.get(k)
                    for k in (
                        "tag",
                        "kind",
                        "name",
                        "state",
                        "products",
                        "outcome_status",
                        "available_in",
                        "minimum_per_product",
                        "context",
                        "twist",
                    )
                },
                "available": (counts.get(v.get("tag")) or {}).get("available", 0),
                "in_this_version": v.get("tag") in counts,
                # E-001 §6b catalog v2: the variant's status (e.g. waiting_for_sme) and revision.
                "status": v.get("status"),
                "variant_revision": v.get("revision"),
                # The generator's proposed outcome is a reference answer: RL Engineers and Admins only, labelled.
                **(
                    {
                        "proposed_outcome": v.get("proposed_outcome"),
                        "proposed_outcome_note": "proposed by the generator; not truth until an SME decides",
                    }
                    if v.get("proposed_outcome") is not None
                    and getattr(actor, "profile", None) in VIEWERS
                    else {}
                ),
            }
            for v in cat.get("variants") or []
            if v.get("family_id") == f.get("family_id")
        ]
        families.append(
            {
                **{k: f.get(k) for k in ("family_id", "name", "description", "state", "products")},
                "variants": variants,
            }
        )
    return {
        "environment": env["id"],
        "environment_key": key,
        "revision": cat.get("revision"),
        "families": families,
    }


def request_variant(ctx, sv_id, body, idempotency_key):
    """An RL Engineer proposes a variant or boundary case inside an existing family (E-001 §6b). Studio checks
    feasibility and opens the inbox item; the RL Engineer never sets the expected outcome (SMEs do)."""
    ctx.actor.require_person()
    require(
        ctx.actor.profile in VIEWERS,
        "FORBIDDEN",
        "Only an RL Engineer or Admin can request an edge-case variant",
    )
    require(body.get("family_id"), "VALIDATION_FAILED", "Choose a family", field="family_id")
    require(
        body.get("kind") in ("variant", "boundary"),
        "VALIDATION_FAILED",
        "Kind is variant or boundary",
        field="kind",
    )
    require(
        (body.get("name") or "").strip(),
        "VALIDATION_FAILED",
        "Give the variant a name",
        field="name",
    )
    require(
        (body.get("reason") or "").strip(), "VALIDATION_FAILED", "Give a reason", field="reason"
    )
    require(
        "outcome" not in body,
        "FORBIDDEN",
        "Expected outcomes are written by SMEs, not in the RL Gym",
    )
    _, env = _sv_env(ctx.c, ctx.ws, sv_id)
    key = _env_key(ctx.c, env["id"])
    payload = {
        k: body.get(k)
        for k in (
            "family_id",
            "tag",
            "kind",
            "name",
            "context",
            "twist",
            "products",
            "recipe",
            "minimum_per_product",
            "expected_revision",
            "reason",
        )
        if body.get(k) is not None
    }
    payload["proposed_by"] = {
        "actor_id": str(ctx.actor.id),
        "name": getattr(ctx.actor, "name", None) or str(ctx.actor.id),
        "role": ctx.actor.profile,
        "request_id": idempotency_key,
    }
    got = integrations.registry_post(
        f"/environments/{key}/edge-case-variants",
        payload,
        headers={"Idempotency-Key": idempotency_key},
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "edge_variant.requested",
        f"{key}:{body.get('family_id')}",
        body.get("reason"),
        {"name": body.get("name"), "kind": body.get("kind"), "studio": got},
    )
    return got


def write_recipe(ctx, sv_id, tag, body, idempotency_key):
    """Studio b5e925e: an SME variant waiting for a recipe gets one from the RL Engineer (the SME's outcome is not
    touched; Studio runs feasibility at once)."""
    ctx.actor.require_person()
    require(
        ctx.actor.profile in VIEWERS, "FORBIDDEN", "Only an RL Engineer or Admin writes a recipe"
    )
    recipe = body.get("recipe")
    require(
        isinstance(recipe, list) and recipe,
        "VALIDATION_FAILED",
        "A recipe is a list of conditions",
        field="recipe",
    )
    require(
        "outcome" not in body,
        "FORBIDDEN",
        "Expected outcomes are written by SMEs, not in the RL Gym",
    )
    _, env = _sv_env(ctx.c, ctx.ws, sv_id)
    key = _env_key(ctx.c, env["id"])
    payload = {
        k: body[k]
        for k in ("expected_revision", "recipe", "products", "minimum_per_product")
        if body.get(k) is not None
    }
    payload["written_by"] = {
        "actor_id": str(ctx.actor.id),
        "name": getattr(ctx.actor, "name", None) or str(ctx.actor.id),
        "role": ctx.actor.profile,
        "request_id": idempotency_key,
    }
    got = integrations.registry_post(
        f"/environments/{key}/edge-case-variants/{tag}/recipe",
        payload,
        headers={"Idempotency-Key": idempotency_key},
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "edge_variant.recipe_written",
        f"{key}:{tag}",
        None,
        {"studio": got},
    )
    return got
