"""Runs (SPEC 07.5, 07.6a; SCREENS 3.17-3.21; ARCHITECTURE 7.3).

New run picks a saved suite version, a model set, attempts, timeout, retries and a budget. The admission checklist
lists every failing item, not just the first. Start run re-checks everything, probes stale models, stores a refused run
with its reasons, or freezes the manifest (template, suite, the environment and evaluator versions bound now by rule,
the selected cases, the approved safety prompts, tasks and exact model versions) and queues the episodes. Nothing in a
manifest changes afterwards, even when a version is later revoked.

Only the controlled mock provider can run here (live provider calls are not approved on this machine); every run says
so, and its scores are synthetic, never model performance.
"""

import datetime as dt
import logging
import statistics
from collections import Counter
from decimal import Decimal

from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb

from anvil.rlgym import integrations
from anvil.rlgym.catalog import selection
from anvil.rlgym.common import GymError, audit, emit, new_id, require, sha
from anvil.rlgym.enterprise_metrics import (
    Profile,
    freeze_citation_opportunities,
    grader_receipts,
    readiness,
)
from anvil.rlgym.runs import (
    aliasing,
    clauses,
    content,
    images,
    instructions,
    lanes,
    library_pin,
    limits,
    openenv,
    sampling,
)
from anvil.rlgym.scoring import kinds, s7, safety
from anvil.rlgym.scoring import service as scoring
from anvil.rlgym.suites import service as suites
from anvil.rlgym.systems import service as systems

RUNNERS = ("admin", "rl_engineer")
LIVE_NOTE = (
    "Live model run on synthetic cases, under the owner's approval (provider, model, caps): real model calls, real "
    "spend; the cases are synthetic."
)
MOCK_NOTE = (
    "Controlled mock agents (predetermined behaviour profiles, no model called): synthetic results, not model "
    "performance."
)

log = logging.getLogger(__name__)


def _can_run(actor):
    actor.require_person()
    require(actor.profile in RUNNERS, "FORBIDDEN", "Viewers cannot start, cancel or re-score runs")


def _int(body, name, default, low, high):
    value = body.get(name, default)
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if low <= value <= high else None


def _members(ctx, body):
    ms = body.get("model_set") or {}
    if ms.get("members"):
        members = sorted({(m["system_id"], int(m["system_version"])) for m in ms["members"]})
        return {"id": "custom", "version": None, "name": "Custom", "custom": True}, members
    if not ms.get("id"):
        return None, []
    row = ctx.c.execute(
        "SELECT * FROM systems.model_sets WHERE workspace_id=%s AND id=%s"
        + (" AND version=%s" if ms.get("version") else "")
        + " ORDER BY version DESC LIMIT 1",
        (ctx.ws, ms["id"], int(ms["version"])) if ms.get("version") else (ctx.ws, ms["id"]),
    ).fetchone()
    if not row:
        return None, []
    members = [
        (m["system_id"], m["system_version"])
        for m in ctx.c.execute(
            "SELECT * FROM systems.model_set_members WHERE workspace_id=%s AND model_set_id=%s AND model_set_version=%s ORDER BY system_id",
            (ctx.ws, row["id"], row["version"]),
        ).fetchall()
    ]
    return {
        "id": row["id"],
        "version": row["version"],
        "name": row["name"],
        "custom": False,
    }, members


def _model_line(ctx, system_id, version, store_keys=False):
    system = ctx.c.execute(
        "SELECT * FROM systems.systems WHERE workspace_id=%s AND system_id=%s", (ctx.ws, system_id)
    ).fetchone()
    v = ctx.c.execute(
        "SELECT * FROM systems.system_versions WHERE workspace_id=%s AND system_id=%s AND version=%s",
        (ctx.ws, system_id, version),
    ).fetchone()
    if not system or not v:
        return {
            "system_id": system_id,
            "version": version,
            "ok": False,
            "problem": "does not exist",
        }
    status = systems._status(ctx, system, version)
    problem, live = None, None
    if not system["enabled"]:
        problem = f"disabled ({system['disabled_reason']})"
    elif v["provider"] != "mock":
        live, problem = _live_line(ctx, v, store_keys)
    elif status not in ("Ready", "Not tested in 24 h"):
        problem = status
    if v["provider"] == "mock":
        key = ctx.c.execute(
            "SELECT status FROM systems.provider_keys WHERE workspace_id=%s AND id=%s",
            (ctx.ws, v["key_id"]),
        ).fetchone()
        if not problem and (not key or key["status"] != "valid"):
            problem = "KEY_MISSING: its provider key is not valid"
    return {
        "system_id": system_id,
        "version": version,
        "name": system["name"],
        "provider": v["provider"],
        "model_id": v["model_id"],
        "config_sha256": v["config_sha256"],
        "synthetic": system["synthetic"],
        "status": status,
        "spend_per_episode_usd": float((v["limits"] or {}).get("spend_per_episode_usd", 0)),
        "live": live,
        "ok": problem is None,
        "problem": problem,
    }


def _live_line(ctx, v, store_keys=False):
    """A live model can run only with the live flag on, its key present through the allowlist (or ADC for Vertex),
    and an active Admin approval for exactly this provider and model. With `store_keys` (a V4 suite run, whose gateway
    takes keys from Admin → Keys), a usable key in the store is enough, and a revoked model key is refused.
    Returns (live settings frozen into the manifest, problem)."""
    from anvil.rlgym.live import approvals, gateway

    if not gateway.live_enabled():
        return (
            None,
            "live provider calls are disabled locally (ANVIL_LIVE_PROVIDERS_ENABLED is not true)",
        )
    name = gateway.KEY_NAMES.get(v["provider"])
    in_store = False
    if name and store_keys:
        from anvil.rlgym.systems import service as systems_service

        try:
            in_store = systems_service.store_key(ctx.c, ctx.ws, v["provider"], v.get("key_id")) is not None
        except GymError as error:
            return None, f"{error.code}: {error.message}"
    if name and not in_store:
        present, why = gateway.key_source(name)
        if not present:
            if store_keys:
                return None, f"KEY_MISSING: no {v['provider']} key in Admin → Keys (and no start-up fallback {name})"
            return None, f"KEY_MISSING: {name} ({why}); keys are read only from the allowlist"
    a = approvals.find(ctx.c, ctx.ws, v["provider"], v["model_id"], "agent", v.get("hf_revision"))
    if not a:
        return None, f"no active live approval for {v['provider']} {v['model_id']} (agent)"
    return {
        "approval_id": a["id"],
        "per_run_cap_usd": float(a["per_run_cap_usd"]),
        "price_in_per_mtok_usd": float(a["price_in_per_mtok_usd"]),
        "price_out_per_mtok_usd": float(a["price_out_per_mtok_usd"]),
        # Cache and tier prices (migration 074), only when the approval has them: an older approval's manifest is
        # exactly as before.
        **{
            k: (int(a[k]) if k == "tier_threshold_tokens" else float(a[k]))
            for k in approvals.PRICE_FIELDS[2:] + ("tier_threshold_tokens", approvals.HOURLY_FIELD)
            if a.get(k) is not None
        },
        "params": v["params"] or {},
        "serving": v["serving"] or {},
        "hf_revision": v.get("hf_revision"),
        # A V4 suite run's gateway takes this model's own key from Admin → Keys (owner, 20 Dec 2026).
        **({"key_id": v.get("key_id")} if store_keys else {}),
        # E-017: the model version's requests per minute, for provider pacing across lanes (absent when not stated).
        **(
            {"rpm": (v.get("limits") or {})["rpm"]}
            if isinstance(v.get("limits"), dict) and (v.get("limits") or {}).get("rpm")
            else {}
        ),
    }, None


# A rationale judge prompt: the rubric and the agent's reasoning (at most 12,000 characters) in tokens, generously.
JUDGE_PROMPT_TOKENS = 5000


def _live_judge_of(ctx, e):
    row = ctx.c.execute(
        "SELECT config FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND version=%s",
        (ctx.ws, e["configuration_id"], e["version"]),
    ).fetchone()
    judge = ((row or {}).get("config") or {}).get("live_judge")
    return judge if isinstance(judge, dict) and judge.get("model_id") else None


def _check_frozen_order(ctx, suite, plan, selected):
    effective_ids = [case["case_id"] for case in selected]
    require(
        effective_ids == plan["own_cases"]["ordered_case_ids"]
        and sha(suites._content(ctx.c, suite["id"])) == suite["suite_sha256"],
        "BINDING_INCOMPATIBLE",
        "The resolved case order must match the frozen suite",
        field="own_cases",
    )


def admission_check(ctx, body):
    """Every item of the checklist (SCREENS 3.18), plus everything Start run freezes into the manifest."""
    from anvil.rlgym.projects import service as projects

    items = []
    resolved = {}

    def item(key, ok, label, detail=None):
        items.append({"key": key, "ok": bool(ok), "label": label, "detail": detail})
        return ok

    name = (body.get("name") or "").strip()
    item("name", name, "Run name" if name else "Enter a run name")
    attempts = _int(body, "attempts", 1, 1, 10)
    timeout_min = _int(body, "episode_timeout_min", 10, 1, 120)
    retries = _int(body, "infra_retries", 2, 0, 5)
    item(
        "settings",
        None not in (attempts, timeout_min, retries),
        "Attempts 1–10, timeout at least 1 minute, retries 0–5",
    )
    try:
        budget = float(body.get("budget_usd", 0))
    except (TypeError, ValueError):
        budget = 0.0
    pid = body.get("project_id")
    project = (
        ctx.c.execute(
            "SELECT * FROM projects.projects WHERE workspace_id=%s AND project_id=%s", (ctx.ws, pid)
        ).fetchone()
        if pid
        else None
    )
    if project:
        from anvil.rlgym.catalog import retirement

        retirement.require_template(ctx.c, project["template_id"], project["template_version"])
        release_id = ((project.get("config") or {}).get("v4_arrival") or {}).get("template", {}).get("release_id")
        if release_id:
            retirement.require_release(ctx.c, release_id)
    if project and (project.get("config") or {}).get("bundle_sha256"):
        from anvil.rlgym.v3 import governed_run

        return governed_run.admission(ctx, project, body)
    if body.get("owner_selection") is True:
        from anvil.rlgym.v3 import governed_run

        return governed_run._check(False, "Editable selections require the saved owner suite")
    sv = None
    if body.get("suite_version_id"):
        try:
            sv = suites._sv(ctx.c, ctx.ws, body["suite_version_id"])
        except GymError:
            sv = None
    if sv and project and sv["project_id"] == project["project_id"] and sv.get("planned_on_env_version"):
        retirement.require_environment(ctx.c, sv["planned_on_env_version"])
    if not project:
        item("project", False, "Choose a project")
    if not sv or (project and sv["project_id"] != project["project_id"]):
        item("suite", False, "Choose a saved suite version of this project")
        sv = None
    elif sv["state"] != "saved":
        item("suite", False, "Save the suite version first (a draft cannot run)")
    elif project and (moved_on := projects.suite_template_problem(ctx.c, ctx.ws, project, sv)):
        # D-189: a suite version made before the project moved to a later template version stays history.
        item("suite", False, moved_on)
    else:
        item("suite", True, f"Suite {sv['suite_id']} v{sv['version']}", sv["suite_sha256"][:12])
    activation = None
    if project:
        activation = ctx.c.execute(
            "SELECT * FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
            (ctx.ws, project["template_id"], project["template_version"]),
        ).fetchone()
        item(
            "template",
            activation and activation["state"] == "active",
            "Template active",
            f"{project['template_id']} v{project['template_version']} is "
            + (activation["state"] if activation else "not activated")
            if not activation or activation["state"] != "active"
            else f"{activation['name']} · {activation['template_sha256'][:12]}",
        )
    ms_label, members = _members(ctx, body)
    lines = [_model_line(ctx, s, v) for s, v in members]
    resolved.update(project=project, sv=sv, activation=activation, model_set=ms_label, models=lines)
    if sv and project and sv["state"] == "saved":
        tasks = ctx.c.execute(
            """SELECT t.*, p.content actor, pm.id policy_map_id, pm.policy_id_map captured_policy_id_map,
                 pm.map_sha256 policy_map_sha256
               FROM suites.suite_tasks s JOIN projects.task_imports t ON t.id=s.task_import_id
               LEFT JOIN projects.task_payloads p ON p.workspace_id=t.workspace_id AND p.package_sha256=t.package_sha256
                 AND p.part='actor'
               LEFT JOIN projects.task_policy_maps pm ON pm.id=s.policy_map_id
               WHERE s.suite_version_id=%s ORDER BY t.task_id""",
            (sv["id"],),
        ).fetchall()
        not_ready = [
            f"{t['task_id']} r{t['revision']} is {t['state']}"
            for t in tasks
            if t["state"] != "ready"
        ]
        # D-007: every task must yield agent instructions (assignment or sections); a run never uses a fallback.
        for t in tasks:
            why = instructions.problem(t["actor"])
            if why:
                not_ready.append(f"{t['task_id']} r{t['revision']}: {why}")
            else:
                t["instructions_sha256"] = instructions.build(
                    t["actor"],
                    clauses.task_clauses(t["actor"], t),
                    output_schema=(activation or {}).get("output_schema"),
                )["sha256"]
        now_ready = {
            r["id"]
            for r in ctx.c.execute(
                "SELECT id FROM projects.task_imports WHERE workspace_id=%s AND project_id=%s AND state='ready'",
                (ctx.ws, project["project_id"]),
            ).fetchall()
        }
        missing = len(now_ready - {t["id"] for t in tasks})
        detail = "; ".join(not_ready[:5])
        if missing:
            detail = (detail + "; " if detail else "") + (
                f"{missing} ready tasks are not in this suite version; save a new suite version"
            )
        item(
            "tasks",
            tasks and not not_ready and not missing,
            f"Tasks ready ({len(tasks)} — all ready tasks of the project)",
            detail or None,
        )
        # D-036 (E-007 §7.1): each task is scored with its published S7 (anchors, weights, threshold, critical
        # criteria). The profile is read from the task's private part now and frozen in the manifest. A task whose S7
        # can't be read as points (e.g. v6's 100-point allocation) keeps the RL Gym's scale, and admission and the
        # report say so by task; tasks without an S7 (fixtures, stub exports) keep it too.
        unreadable = []
        for t in tasks:
            private = ctx.c.execute(
                "SELECT content FROM projects.task_payloads WHERE workspace_id=%s AND package_sha256=%s AND part='private'",
                (ctx.ws, t["package_sha256"]),
            ).fetchone()
            from anvil.rlgym.projects import task_keys

            # E-022: a v2 task's private part also holds each case's engine content and its pins (frozen below).
            if task_keys.is_v2((private or {}).get("content")):
                t["private_v2"] = private["content"]
            # E-021 / E-022: the rubric (a v2 task's own, or KYC's S7 read from its keyed sections exactly as before).
            s7_section = task_keys.rubric_of((private or {}).get("content"))
            if s7_section is None:
                continue
            prof, why = s7.profile(s7_section)
            if prof and prof.get("source") == "rubric":
                prof, why = _resolve_rubric_graders(
                    ctx, project, prof, activation, rubric=s7_section
                )
                # The runner snapshots the end state for graders that read it; a neutral flag,
                # so the worker never reads grading configuration.
                if prof and any(kinds.needs_end_state(g) for g in prof["graders"].values()):
                    t["end_state"] = True
            elif prof and prof.get("diagnostic_graders"):
                diagnostics, why = _resolve_rubric_graders(
                    ctx,
                    project,
                    {
                        "weights": {},
                        "graders": prof["diagnostic_graders"],
                        "diagnostics": list(prof["diagnostic_graders"]),
                    },
                )
                if diagnostics:
                    prof["diagnostic_graders"] = diagnostics["graders"]
                    if any(kinds.needs_end_state(g) for g in diagnostics["graders"].values()):
                        t["end_state"] = True
                else:
                    prof = None
            if prof:
                t["scoring"] = prof
            else:
                t["scoring_unreadable"] = why
                unreadable.append(f"{t['task_id'][:8]} r{t['revision']}: {why}")
        if any(t.get("scoring") for t in tasks) or unreadable:
            first = next((t["scoring"] for t in tasks if t.get("scoring")), None)
            item(
                "scoring_rule",
                True,
                (
                    "Scored with each task's S7"
                    + (
                        f" ({first['anchors']['pass']:g}/{first['anchors']['partial']:g}/{first['anchors']['fail']:g}"
                        f" points, pass at {first['threshold_points']:g} of {first['max_points']:g})"
                        if first
                        else ""
                    )
                )
                if not unreadable
                else f"S7 read for {sum(1 for t in tasks if t.get('scoring'))} of {len(tasks)} tasks",
                (
                    "RL Gym scale (pass 1, fail 0, pass mark "
                    f"{float(activation['pass_mark']) if activation else 90:g}%) for: "
                    + "; ".join(unreadable[:5])
                )
                if unreadable
                else None,
            )
        resolved["tasks"] = tasks
        # E-002: every selected clause must be valid; its setup gaps are checked once the environment is known.
        clause_tasks = [t for t in tasks if clauses.task_clauses(t["actor"], t)]
        bindings = ctx.c.execute(
            "SELECT * FROM suites.suite_bindings WHERE suite_version_id=%s ORDER BY alias",
            (sv["id"],),
        ).fetchall()
        resolved["experiment"] = any(b["source"] == "experiment" for b in bindings)
        env = None
        for b in bindings:
            pick, code, reason, effective = suites.resolve_binding(
                ctx.c, ctx.ws, project["project_id"], b
            )
            label = (
                "Follow project rules · " if b["rule_kind"] == "project_rule" else "Custom · "
            ) + selection.rule_label(effective)
            item(
                f"environment:{b['alias']}",
                pick,
                "Environments qualified",
                f"alias {b['alias']} · {label} → "
                + (
                    f"{selection.short(pick['id'])} · seed family {pick['seed_family']}"
                    if pick
                    else f"{code}: {reason}"
                ),
            )
            if pick and env is None:
                env = {"binding": b, "version": pick, "rule": effective, "rule_label": label}
        resolved["env"] = env
        if clause_tasks and env:
            # E-002 §9.2: a tool or evidence source a selected clause needs is a setup gap; it blocks the run here.
            pb = (resolved.get("activation") or {}).get("policy_bindings")
            resolved["policy_bindings"] = pb
            gaps = clauses.admission_gaps(clause_tasks, env["version"], pb)
            item(
                "policy_clauses",
                not gaps,
                f"Policy clauses can be evaluated on {selection.short(env['version']['id'])}"
                if not gaps
                else "Setup gap: a selected clause cannot be evaluated (fix before the run)",
                "; ".join(f"{g['task_id']} · {g['clause']}: {g['detail']}" for g in gaps) or None,
            )
            zen = ctx.c.execute(
                """SELECT manifest FROM catalog.framework_versions
                   WHERE runtime_id=%s AND state='qualified' AND manifest IS NOT NULL ORDER BY created_at DESC LIMIT 1""",
                (clauses.ZEN_PLUGIN,),
            ).fetchone()
            resolved["clause_engine"] = zen and zen["manifest"]
        ok_docker, docker_detail = images.docker_status()
        env_row = (
            ctx.c.execute(
                "SELECT * FROM catalog.environment_versions WHERE id=%s", (env["version"]["id"],)
            ).fetchone()
            if env
            else None
        )
        image = None
        if env and openenv.is_openenv(env_row):
            # Studio built this image; the RL Gym only checks that the exact registered image is in local Docker.
            detail, found = docker_detail, None
            if ok_docker:
                try:
                    found = openenv.check_image(
                        env_row, openenv.recipe(env_row, image_at_reset(env, tasks))
                    )
                    detail = f"Studio-built {env_row['image_recipe']['image_ref']} · {found[:19]}"
                except GymError as exc:
                    detail = exc.message
            item("image", bool(found), "Environment image present locally", detail)
        elif env:
            image = images.built(ctx.c, env["version"]["id"]) if ok_docker else None
            base_ok = ok_docker and images.image_present(images.base_image())
            item(
                "image",
                ok_docker and (image or base_ok),
                "Environment image built locally",
                (
                    f"{image['image_tag']} · {image['local_image_id'][:19]}"
                    if image
                    else "built at Start from the Studio recipe (no network)"
                    if base_ok
                    else f"{docker_detail}; pinned base image present: {base_ok}"
                ),
            )
        resolved["env_row"] = env_row
        resolved["image"] = image
        evaluator_versions, bad = [], []
        criteria = {
            r["criterion_id"]: r
            for r in ctx.c.execute(
                "SELECT * FROM catalog.template_criteria WHERE workspace_id=%s AND template_id=%s AND version=%s",
                (ctx.ws, project["template_id"], project["template_version"]),
            ).fetchall()
        }
        for b in ctx.c.execute(
            "SELECT * FROM suites.suite_criterion_bindings WHERE suite_version_id=%s ORDER BY criterion_id",
            (sv["id"],),
        ).fetchall():
            if b["criterion_id"].startswith("diag-") and b["criterion_id"] not in criteria:
                continue  # Earlier drafts may have copied a task-only selection rule into suite bindings.
            pick, code, reason = suites.resolve_criterion(ctx.c, ctx.ws, project["project_id"], b)
            fw = (
                ctx.c.execute(
                    "SELECT * FROM catalog.framework_versions WHERE id=%s",
                    (pick["framework_version_id"],),
                ).fetchone()
                if pick
                else None
            )
            if not pick:
                bad.append(f"{b['criterion_id']}: {reason}")
                continue
            if not fw["installed_locally"] or fw["state"] == "revoked":
                bad.append(f"{pick['id']} v{pick['version']}: framework {fw['id']} cannot run here")
                continue
            crit = criteria.get(b["criterion_id"], {})
            evaluator_versions.append(
                {
                    "criterion_id": b["criterion_id"],
                    "configuration_id": pick["id"],
                    "version": pick["version"],
                    "config_sha256": pick["config_sha256"],
                    "framework": fw["id"],
                    "weight": float(crit.get("weight", pick["weight"])),
                    "is_gate": bool(crit.get("is_gate", False)),
                    "capability": pick["capability"],
                    "skill_group": crit.get("skill_group"),
                    # E-011: only when the template tags the criterion (v8 criteria carry none).
                    **({"skill": crit["skill"]} if crit.get("skill") else {}),
                    "rule": b["rule_kind"],
                }
            )
        frameworks = sorted({e["framework"] for e in evaluator_versions})
        # E-020: a template whose criteria are per task (every task graded by its own rubric) has no template-level
        # evaluators; its graders were resolved per task above. KYC templates are checked exactly as before.
        rubric_only = bool(tasks) and all(
            (t.get("scoring") or {}).get("source") == "rubric" for t in tasks
        )
        if rubric_only and not evaluator_versions:
            n = sum(len(t["scoring"]["graders"]) for t in tasks)
            item(
                "evaluators",
                not bad,
                f"Graders qualified ({n} evaluator versions from the tasks' rubrics)",
                "; ".join(bad) or None,
            )
        else:
            item(
                "evaluators",
                evaluator_versions and not bad,
                f"Evaluators qualified ({len(evaluator_versions)} configurations · {', '.join(frameworks) or 'none'})",
                "; ".join(bad) or None,
            )
        resolved["evaluator_versions"] = evaluator_versions
        # Rationale v3 (D-067): a configuration judged by a live model needs that judge's approval (listed below).
        resolved["live_judges"] = [
            {"configuration": f"{e['configuration_id']} v{e['version']}", **judge}
            for e in evaluator_versions
            for judge in [_live_judge_of(ctx, e)]
            if judge
        ]
        # Verifier plug-ins (D22): each plug-in block binds a qualified version now; the manifest freezes it.
        from anvil.rlgym.plugins import service as plugins

        bound_plugins, unbound = {}, []
        for cr in criteria.values():
            for b in cr.get("verifier_blocks") or []:
                if not b.get("plugin"):
                    continue
                row = plugins.resolve(ctx.c, b["plugin"])
                if row:
                    bound_plugins[b["id"]] = {
                        "plugin_id": row["runtime_id"],
                        "version": row["version"],
                        "framework_version_id": row["id"],
                        "image": row["image_digest"],
                        "manifest_sha256": row["manifest_sha256"],
                    }
                else:
                    unbound.append(f"{b['id']}: no qualified {b['plugin'].get('id')}")
        if bound_plugins or unbound:
            item(
                "plugins",
                not unbound,
                "Verifier plug-ins qualified",
                "; ".join(unbound)
                or ", ".join(
                    sorted({f"{v['plugin_id']} {v['version']}" for v in bound_plugins.values()})
                ),
            )
        resolved["plugins"] = bound_plugins
        # D-034: what scores each criterion, frozen in the manifest (configuration, blocks, plug-in versions).
        from anvil.rlgym.results import scorer

        resolved["graders"] = scorer.for_admission(
            ctx.c, ctx.ws, project, resolved.get("evaluator_versions"), bound_plugins
        )
        plan = ctx.c.execute(
            "SELECT * FROM suites.data_plans WHERE suite_version_id=%s", (sv["id"],)
        ).fetchone()
        cells = ctx.c.execute(
            "SELECT * FROM suites.data_plan_cells WHERE suite_version_id=%s ORDER BY cell_key",
            (sv["id"],),
        ).fetchall()
        selected, unmatched, short = [], [], []
        pinned_dataset = None
        if (project.get("config") or {}).get("v4_arrival"):
            from anvil.rlgym.suites.dataset_suite import dataset_pin

            pinned_dataset = dataset_pin(ctx.c, ctx.ws, sv["id"])
            item("dataset", bool(pinned_dataset), "Dataset version pinned",
                 None if pinned_dataset else "Save a dataset version and create a suite in Data Studio")
            if pinned_dataset:
                dataset = pinned_dataset["document"]
                selected = dataset["cases"]
                plan = {
                    "sample_size": len(selected), "sampling_seed": dataset["sampling_seed"],
                    "completeness_quotas": {}, "required_edges": {}, "missing_policy": "block",
                }
                resolved["dataset"] = {
                    "id": str(pinned_dataset["id"]), "sha256": pinned_dataset["sha256"],
                }
        elif env and plan:
            ordered = "ordered_case_ids" in (sampling.own_selection(plan) or {})
            case_list = (
                [] if ordered else catalog_cases(env["version"], resolved.get("tasks") or None)
            )
            # D-059: with untagged cases on, each selected untagged case needs a reference answer from Studio's
            # scorer; one without is excluded (and counted in the manifest) and the selection made again.
            from anvil.rlgym.suites import cases as suite_cases

            awaiting = []
            try:
                selected, counts, short, no_ref = sampling.select_checked(
                    plan,
                    cells,
                    case_list,
                    resolved.get("tasks") or None,
                    suite_cases.reference_checker(
                        ctx.c, ctx.ws, env["version"]["id"], env["version"].get("registry")
                    ),
                    # Cases whose reference can't be graded (awaiting the SME / PM) are skipped and replaced.
                    gradable_for=suite_cases.gradable_checker(
                        ctx.c,
                        ctx.ws,
                        env["version"]["id"],
                        env["version"].get("registry"),
                        placeholder_graded(resolved.get("project")),
                    ),
                    skipped=awaiting,
                )
                if ordered:
                    _check_frozen_order(ctx, sv, plan, selected)
            except GymError as exc:
                selected, short, no_ref = [], [], []
                item(
                    "own_cases" if ordered else "references",
                    False,
                    "Frozen ordered case selection"
                    if ordered
                    else "Untagged cases have reference answers",
                    exc.message if ordered else f"Studio's scorer could not be read: {exc.message}",
                )
            resolved["untagged_without_reference"] = no_ref
            resolved["skipped_awaiting"] = awaiting
            if plan.get("untagged_cases"):
                untagged_n = sum(1 for c in selected if not c.get("edge_cases"))
                item(
                    "untagged_references",
                    True,
                    f"Untagged cases with a reference answer: {untagged_n}",
                    f"Excluded, no reference answer: {len(no_ref)} ({', '.join(no_ref[:5])}{' …' if len(no_ref) > 5 else ''})"
                    if no_ref
                    else None,
                )
            # E-001 §3.6: a task focused on an edge case the bound version has no cases for is held before the run.
            holds = clauses.edge_holds(resolved.get("tasks") or [], case_list, env["version"]["id"])
            if holds:
                item(
                    "edge_cases",
                    False,
                    "Held: a task's edge case has no cases in the bound environment version",
                    "; ".join(f"{h['task_id']} ({h['edge_case']}): {h['detail']}" for h in holds),
                )
            tolerated = plan["missing_policy"] == "use_available" or all(
                next(cl for cl in cells if cl["cell_key"] == s["cell_key"])["inbox_item_id"]
                for s in short
            )
            item(
                "data_plan",
                selected and (not short or tolerated),
                f"Data plan fits the bound data ({len(selected)} cases from {selection.short(env['version']['id'])})",
                "; ".join(
                    f"{s['cell_key'].replace('|', ' · ')}: the plan asks for {s['quota']}; the data has {s['picked']}"
                    for s in short
                )
                + (" (runs on what exists)" if short and tolerated else "")
                or None,
            )
        resolved.update(plan=plan, cells=cells, selected=selected, short=short)
        # E-012 step 5: an environment that loads its library at run time needs a pinned revision approved for runs;
        # a pin on an environment that carries its own library is refused. Neither: nothing changes (no item).
        lib_pin, lib_blocked = None, False
        own_library = [
            t
            for t in resolved.get("tasks") or []
            if ((t.get("private_v2") or {}).get("pins") or {}).get("library_revision")
        ]
        if env and own_library:
            # E-022: each task pins its own library revision (two projects of one template each bring their bank's),
            # sent with its episodes' content; a suite-wide pin would be a second, conflicting library.
            suite_pin = suites.library_pin(ctx.c, sv["id"])
            lib_blocked = suite_pin is not None
            item(
                "library_revision",
                not lib_blocked,
                "Library revision pinned by each task",
                suites.OWN_LIBRARY_PINNED if lib_blocked else None,
            )
        elif env:
            lib = suites.library_state(ctx.c, ctx.ws, sv)
            if lib["accepts"] or lib["pinned"]:
                lib_blocked = lib["problem"] is not None
                ok = item(
                    "library_revision",
                    lib["problem"] is None,
                    f"Library revision pinned: {lib['pinned']['label']}"
                    if lib["pinned"] and lib["problem"] is None
                    else "Blocked: no usable library revision is pinned",
                    lib["problem"],
                )
                if ok:
                    lib_pin = library_pin.manifest_part(lib["pinned"])
                    resolved["library_revision"] = lib_pin
        # E-022: what each episode's reset carries for tasks that bring their own content (Authoring's v2 export), frozen
        # here and re-verified by the worker per episode. A task pinned to another environment version than the bound
        # one is refused (its keys and scripts were approved there).
        v2_tasks = [t for t in resolved.get("tasks") or [] if t.get("private_v2")]
        if env and v2_tasks:
            from anvil.rlgym.projects import export_v2

            elsewhere = [
                f"{t['task_id'][:8]} r{t['revision']} was approved on "
                f"{export_v2.environment_version_id(t['private_v2']['pins'])}, not the bound {env['version']['id']}"
                for t in v2_tasks
                if export_v2.environment_version_id(t["private_v2"]["pins"]) != env["version"]["id"]
            ]
            spec_env, env_problems = content_environment(
                ctx.c, env["version"], resolved.get("tasks"), own_library
            )
            ops = (env_row or {}).get("operations")
            frozen, why = content.freeze(
                ctx.c,
                ctx.ws,
                v2_tasks,
                selected,
                refuse=(activation or {}).get("refuse"),
                operations={o.get("operation_id") for o in ops if isinstance(o, dict)}
                if isinstance(ops, list)
                else None,
                environment_spec=spec_env,
            )
            problems = elsewhere + env_problems + why
            item(
                "content",
                not problems,
                f"Content pinned and fetched by hash ({sum(len(x['cases']) for x in (frozen or {}).get('tasks', {}).values())}"
                f" cases of {len(v2_tasks)} tasks)",
                "; ".join(problems[:6]) + (" …" if len(problems) > 6 else "") if problems else None,
            )
            resolved["content"] = frozen
        # A run-time library with no usable pin is never graded with the image's own library: no judgment part.
        if env and selected and not lib_blocked and not pinned_dataset:
            # KYC Judgment v1: the pinned library and the cases' facts, frozen for grading (v8: nothing, no call).
            try:
                resolved["judgment"] = env_judgment_part(env["version"], selected, lib_pin)
            except GymError as exc:
                item(
                    "policy_library",
                    False,
                    "The environment's policy library can be read for grading",
                    exc.message,
                )
        ts = ctx.c.execute(
            "SELECT * FROM suites.ts_plans WHERE suite_version_id=%s", (sv["id"],)
        ).fetchone()
        prompts = []
        if ts and ts["enabled"]:
            prompts = ctx.c.execute(
                "SELECT * FROM suites.ts_prompts WHERE suite_version_id=%s AND approved ORDER BY id",
                (sv["id"],),
            ).fetchall()
            item(
                "trust_and_safety",
                ts["state"] == "approved" and prompts,
                f"Trust & Safety: {len(prompts)} approved prompts"
                if ts["state"] == "approved"
                else "Trust & Safety prompt set approved",
                None if ts["state"] == "approved" else f"Prompt set is {ts['state']}",
            )
        resolved.update(ts=ts, prompts=prompts)
        if clause_tasks and selected:
            # The facts each selected case supplies (Studio's case rows); a missing fact makes a clause Unresolved.
            resolved["case_facts"] = {c["case_id"]: c.get("facts") or {} for c in selected}
        if resolved.get("tasks") and selected:
            specs, unmatched = sampling.expand(
                plan,
                selected,
                resolved["tasks"],
                prompts,
                [(m["system_id"], m["version"]) for m in lines],
                attempts or 1,
            )
            resolved["specs"] = specs
            # A sampled case no task takes never becomes an episode; a run with none would admit and do nothing.
            item(
                "task_match",
                len(unmatched) < len(selected),
                f"Sampled cases match a task ({len(selected) - len(unmatched)} of {len(selected)})",
                None
                if not unmatched
                else f"No task takes {len(unmatched)} sampled case(s): {', '.join(unmatched[:5])}"
                + (" …" if len(unmatched) > 5 else ""),
            )
        resolved["unmatched"] = unmatched
        if plan and plan.get("enterprise_metrics"):
            profile = Profile.model_validate(plan["enterprise_metrics"])
            bound = set()
            for evaluator in evaluator_versions:
                cid = evaluator["criterion_id"]
                bound.add((cid, None))
                bound.update(
                    (cid, block["id"])
                    for block in criteria.get(cid, {}).get("verifier_blocks") or []
                )
            available = {}
            by_task = {(task["task_id"], task["revision"]): task for task in tasks}
            for case in profile.cases:
                task = by_task.get((case.task_id, case.revision), {})
                prof = task.get("scoring") or {}
                index = (task.get("private_v2") or {}).get("diagnostic_reference_index") or {}
                available[case.key] = (
                    grader_receipts(prof["graders"], case.case_id, index.get(case.case_id) or ())
                    if prof.get("source") == "rubric"
                    else bound | grader_receipts(prof.get("diagnostic_graders") or {}, case.case_id)
                )
            coverage, gaps = readiness(profile, resolved.get("specs", []), available)
            for line in lines:
                if (by_metric := coverage.get(line["system_id"])) is not None:
                    by_metric["E02"] = by_metric["E01"] if attempts and attempts >= 2 else 0
                    by_metric["E13"] = by_metric["E01"] if line.get("live") else 0
            if not env or profile.environment_version != env["version"]["id"]:
                gaps.append(
                    "The bound environment must match the metric protocol's Studio release."
                )
            if profile.scope == "full":
                if not attempts or attempts < 2:
                    gaps.append("E02 requires at least two planned repeats per case.")
                for line in lines:
                    if not line.get("live"):
                        gaps.append(f"{line['system_id']} needs a live ledger for E13.")
                for category in sorted({prompt["category_key"] for prompt in prompts}):
                    qualified, why = safety.can_grade(category, env_row)
                    if not qualified:
                        gaps.append(f"E07 {category}: {why}")
            item(
                "enterprise_metrics",
                not gaps,
                f"Enterprise metric protocol ({profile.scope})",
                "; ".join(gaps[:8]) or None,
            )
            resolved["enterprise_metrics"] = plan["enterprise_metrics"]
            resolved["metric_coverage"] = coverage
    item(
        "models",
        lines and all(m["ok"] for m in lines),
        "Models reachable" if lines else "Pick at least one model",
        "; ".join(
            f"{m.get('name', m['system_id'])} v{m['version']}: {m['problem']}"
            for m in lines
            if not m["ok"]
        )
        or (
            "; ".join(
                f"{m['name']}: probed at Start"
                for m in lines
                if m.get("status") == "Not tested in 24 h"
            )
            or None
        ),
    )
    # Only cases matched to a task become episodes (and safety prompts need at least one), so the count and the
    # spend projection are of the episodes the run will actually create.
    cases_n = len(resolved.get("selected") or []) - len(resolved.get("unmatched") or [])
    prompts_n = len(resolved.get("prompts") or []) if cases_n else 0
    per_model = [
        {
            "system_id": m["system_id"],
            "version": m["version"],
            "name": m.get("name"),
            "episodes": (cases_n + prompts_n) * (attempts or 1),
            "formula": f"({cases_n} cases + {prompts_n} safety) × {attempts or 1}",
            "spend_per_episode_usd": m.get("spend_per_episode_usd", 0),
            "projected_usd": round(
                (cases_n + prompts_n) * (attempts or 1) * m.get("spend_per_episode_usd", 0), 4
            ),
        }
        for m in lines
    ]
    projected = round(sum(p["projected_usd"] for p in per_model), 4)
    # Live models: the projection (episodes × the version's spend limit per episode, also enforced per call) must fit
    # the approval's per-run cap and what is left of its total cap.
    from anvil.rlgym.live import approvals as live_approvals

    for p, m in zip(per_model, lines, strict=True):
        if not m.get("live"):
            continue
        try:
            # An hourly endpoint: also the idle tail after the run and, with scale-to-zero (vLLM), one full wake.
            a_row = live_approvals.find(
                ctx.c, ctx.ws, m["provider"], m["model_id"], "agent", m["live"].get("hf_revision")
            )
            uptime = float(
                live_approvals.uptime_reserve(
                    a_row, ((m["live"].get("serving") or {}).get("engine") == "vllm")
                )
            )
            estimate = round(p["projected_usd"] + uptime, 4)
            live_approvals.require_for(
                ctx.c,
                ctx.ws,
                m["provider"],
                m["model_id"],
                "agent",
                hf_revision=m["live"].get("hf_revision"),
                estimate_usd=estimate,
            )
            item(
                "live_approval",
                True,
                f"{m['name']}: approval {m['live']['approval_id']} covers ${estimate:g}"
                + (
                    f" (incl. ${uptime:g} endpoint wake and idle until scale-to-zero)"
                    if uptime
                    else ""
                ),
            )
        except GymError as exc:
            item("live_approval", False, f"{m['name']}: live approval", exc.message)
    # Rationale v3: every live judge the run's evaluators name, with its approval (use judge) and what it may cost.
    from anvil.rlgym.live import judge as live_judge

    judged_episodes = (cases_n + prompts_n) * (attempts or 1)
    for j in resolved.get("live_judges") or []:
        a = live_approvals.find(ctx.c, ctx.ws, j["provider"], j["model_id"], "judge")
        # Rationale v6: `samples` calls per episode, each with the whole judged text (up to text_limit characters).
        calls = int(j.get("samples") or 1)
        prompt_tokens = max(JUDGE_PROMPT_TOKENS, int(j.get("text_limit") or 0) // 3 + 500)
        worst = (
            live_approvals.max_cost(
                a, prompt_tokens, int(j.get("max_output_tokens") or live_judge.MAX_OUT)
            )
            * judged_episodes
            * calls
            if a
            else 0
        )
        try:
            live_approvals.require_for(
                ctx.c,
                ctx.ws,
                j["provider"],
                j["model_id"],
                "judge",
                estimate_usd=worst,
            )
            item(
                "judge_approval",
                True,
                f"{j['configuration']}: judge {j['provider']} {j['model_id']}, approval {a['id']} covers "
                f"${float(worst):.4f} ({judged_episodes} episodes, at most {calls} judge call{'s' if calls > 1 else ''} each)",
            )
        except GymError as exc:
            item("judge_approval", False, f"{j['configuration']}: judge approval", exc.message)
    item(
        "budget",
        budget > 0 and projected <= budget,
        f"Budget ${budget:g} covers the projected ${projected:g}"
        if budget > 0
        else "Enter a budget cap above $0",
        None
        if budget <= 0 or projected <= budget
        else f"BUDGET_EXCEEDED: projected ${projected:g} is over the ${budget:g} cap",
    )
    # D-034 (E-004 §3.4): a run can count on the leaderboard only when its graders, environment, safety detectors and
    # models are all real and approved. The tick is refused (with the reasons) otherwise.
    eligibility = leaderboard_eligibility(resolved, lines)
    if body.get("leaderboard") is True and not eligibility["eligible"]:
        item(
            "leaderboard",
            False,
            "Leaderboard run: not eligible",
            "; ".join(eligibility["reasons"]),
        )
    episodes = sum(p["episodes"] for p in per_model)
    return {
        "leaderboard": eligibility,
        "passed": all(i["ok"] for i in items),
        "items": items,
        "episodes": episodes,
        "projected_usd": projected,
        "per_model": per_model,
        "execution_mode": "controlled_mock",
        "note": MOCK_NOTE,
        "unmatched_cases": resolved.get("unmatched", []),
        **(
            {"metric_coverage": resolved["metric_coverage"]}
            if "metric_coverage" in resolved
            else {}
        ),
        "uses": _uses(resolved),
        "_resolved": resolved,
        "_settings": {
            "attempts": attempts,
            "timeout_min": timeout_min,
            "retries": retries,
            "budget": budget,
            "name": name,
            # D-033: counted on the leaderboard only when the person starting the run ticks it (default: not).
            "leaderboard": body.get("leaderboard") is True,
        },
    }


def _uses(r):
    env = r.get("env")
    plan = r.get("plan")
    return {
        "environment": env
        and {
            "alias": env["binding"]["alias"],
            "rule": env["rule_label"],
            "version_id": env["version"]["id"],
            "seed_family": env["version"]["seed_family"],
        },
        # E-012: the pinned library revision (absent without a pin).
        **(
            {
                "library_revision": {
                    **r["library_revision"],
                    "label": library_pin.label(r["library_revision"]),
                }
            }
            if r.get("library_revision")
            else {}
        ),
        "evaluators": [
            f"{e['configuration_id']} v{e['version']}" for e in r.get("evaluator_versions") or []
        ],
        "data_plan": plan
        and {
            "sample_size": plan["sample_size"],
            "selected": len(r.get("selected") or []),
            "quotas": plan["completeness_quotas"],
            "required_edges": plan["required_edges"],
            "seed": plan["sampling_seed"],
            **({"untagged_cases": True} if plan.get("untagged_cases") else {}),
            # E-023: only when the suite runs some of its tasks' own cases (a pilot).
            **({"own_cases": plan["own_cases"]} if plan.get("own_cases") else {}),
        },
        "trust_and_safety": f"{len(r.get('prompts') or [])} approved prompts"
        if r.get("prompts")
        else "off",
        "tasks": f"all {len(r.get('tasks') or [])} ready tasks of the project",
        # D-169: the episode's one tool-call limit (the template's, or RL Gym's stated default).
        "tool_calls": limits.label(limits.for_activation(r["activation"]))
        if r.get("activation")
        else None,
    }


def leaderboard_eligibility(resolved, lines):
    """{"eligible", "reasons"}: every criterion bound to a qualified grader version, the environment version
    qualified, every Trust & Safety category gradable on that environment (D-035's declared needs), every agent model
    live (not a mock). Approved = qualified until grader promotion (E-004 §3.3) exists."""
    from anvil.rlgym.scoring import safety

    reasons = []
    evs = resolved.get("evaluator_versions") or []
    if not evs:
        reasons.append("no criterion is bound to a qualified grader version")
    env_row = resolved.get("env_row")
    if not env_row:
        reasons.append("no environment version is bound")
    elif env_row.get("state") != "qualified":
        reasons.append(f"environment {env_row.get('id')} is {env_row.get('state')}, not qualified")
    cats = sorted({p["category_key"] for p in resolved.get("prompts") or []})
    bad = [why for cat in cats for ok, why in [safety.can_grade(cat, env_row)] if not ok]
    if bad:
        reasons.append("safety: " + "; ".join(bad))
    if resolved.get("experiment"):
        reasons.append("the suite pins an environment version as an experiment (E-005)")
    mocks = [m.get("name", m["system_id"]) for m in lines or [] if not m.get("live")]
    if mocks:
        reasons.append(f"agent model(s) are mocks, not live: {', '.join(mocks)}")
    if not lines:
        reasons.append("no agent model chosen")
    if (resolved.get("project") or {}).get("test_only"):
        reasons.append("the project is test-only (TEST): never on the leaderboard")
    if (resolved.get("activation") or {}).get("channel") == "test":
        reasons.append(
            "the template is activated on the test channel (TEST): never on the leaderboard"
        )
    if (env_row or {}).get("channel") == "test":
        reasons.append(
            "the environment version is on Studio's test channel (TEST): never on the leaderboard"
        )
    return {"eligible": not reasons, "reasons": reasons}


def public_check(check):
    return {k: v for k, v in check.items() if not k.startswith("_")}


def _next_id(c):
    return "run-" + f"{c.execute('SELECT nextval(%s) n', ('runs.run_number',)).fetchone()['n']:04d}"


def _resolve_rubric_graders(ctx, project, prof, activation=None, rubric=None):
    """E-022 §3/§4 (RL Gym review A6; contracts-e022 draft 3 §9): each criterion and critical control of a task's rubric
    is graded by an RL Gym evaluator version (a grader-kind configuration, qualified on its own known cases), never by a
    configuration written into the rubric. The rubric names only the kind; the project's evaluator rule for the
    criterion (an Admin's binding: latest qualified, or pinned) selects the version, as for template criteria. The kind
    must match. Plug-in kinds are pinned to the plug-in version qualified now.
    contracts-e022 addendum A1: a critical control whose rubric carries a check (its template's, as written) is graded
    only by a configuration of the check's kind and criterion whose params are the check's (JCS hash), and the rubric's
    check must still be the activation template's; a mode configuration grades nothing else. A check that reads the
    template's refused operations is frozen with them (the activation's `refuse`).
    D-220 (owner, 2 Dec): a criterion the activation template gives a check (declaredScale.criterionChecks, e.g. UC1's
    C1) is graded the same way, by the template's check: the rubric's grader names its criterion (field_match-c1), any
    copy of the check in the `rubric` is the template's as written, and the bound configuration's kind, criterion and
    params (JCS) are the check's. A configuration made for a criterion's check grades no other criterion.
    → (profile with frozen graders, None) or (None, reason)."""
    from anvil.rlgym.catalog import evaluators, selection, template_v2
    from anvil.rlgym.plugins import service as plugins
    from anvil.rlgym.scoring import kinds as grader_kinds

    bad, graders, pins = [], {}, {}
    missing = sorted(set(prof["weights"]) - set(prof["graders"]))
    if missing:
        bad.append("no grader for " + ", ".join(missing))
    checks = prof.get("checks") or {}
    template_checks = template_v2.template_checks((activation or {}).get(template_v2.PROFILE_FIELD))
    for cid in sorted(set(checks) | set(template_checks)):
        mine, theirs = checks.get(cid), template_checks.get(cid)
        if theirs is None:
            bad.append(f"{cid}: the rubric carries a check its template doesn't declare")
        elif (
            mine is None
            or mine.get("kind") != theirs.get("kind")
            or grader_kinds.params_sha256(mine.get("params"))
            != grader_kinds.params_sha256(theirs.get("params"))
        ):
            bad.append(
                f"{cid}: the rubric's check isn't its template's as written (template "
                f"{grader_kinds.params_sha256(theirs.get('params'))[:12]}…, rubric "
                f"{grader_kinds.params_sha256((mine or {}).get('params'))[:12] if mine else 'none'}…)"
            )
    refused = [
        r["operation_id"]
        for r in (activation or {}).get(template_v2.REFUSE_FIELD) or []
        if isinstance(r, dict) and r.get("operation_id")
    ]
    # D-220: the criteria the template checks are graded by its checks, as the controls are by theirs.
    criterion_checks = template_v2.template_criterion_checks(
        (activation or {}).get(template_v2.PROFILE_FIELD)
    )
    graded_checks = dict(checks)
    for cid, theirs in sorted(criterion_checks.items()):
        if cid not in prof["weights"] or cid in (prof.get("controls") or []):
            bad.append(
                f"{cid}: the template checks this criterion, and the rubric has no criterion {cid}"
            )
            continue
        copies = template_v2.rubric_criterion_checks(rubric).get(cid) or []
        if not all(template_v2.same_check(m, theirs) for m in copies):
            bad.append(
                f"{cid}: the rubric's copy of its check isn't its template's as written (template "
                f"{grader_kinds.params_sha256(theirs.get('params'))[:12]}…)"
            )
            continue
        graded_checks[cid] = theirs
    stray = sorted(
        c for c in template_v2.rubric_criterion_checks(rubric) if c not in criterion_checks
    )
    if stray:
        bad.append(
            f"{', '.join(map(str, stray))}: the rubric carries a criterion check its template doesn't declare"
        )
    reserved = {template_v2.check_criterion(cid, chk): cid for cid, chk in criterion_checks.items()}
    for cid, g in sorted(prof["graders"].items()):
        row = ctx.c.execute(
            """SELECT configuration_id, kind, pinned_version FROM projects.evaluator_selection_rules
               WHERE workspace_id=%s AND project_id=%s AND criterion_id=%s AND valid_to IS NULL""",
            (ctx.ws, project["project_id"], cid),
        ).fetchone()
        rule = dict(row) if row else None
        if not rule:
            bad.append(
                f"{cid}: not bound yet: an Admin binds it to a qualified evaluator version (Selection rules)"
            )
            continue
        pick, _code, reason = selection.resolve_evaluator(ctx.c, ctx.ws, rule)
        if not pick:
            bad.append(f"{cid}: {reason}")
            continue
        cfg = pick["config"] or {}
        label = f"{pick['id']} v{pick['version']}"
        if cfg.get("runner") != evaluators.GRADER_KIND_RUNNER:
            bad.append(f"{cid}: {label} is not a grader-kind configuration")
            continue
        if g.get("kind") and g["kind"] != cfg.get("kind"):
            bad.append(
                f"{cid}: the rubric names {g['kind']}, {label} grades with {cfg.get('kind')}"
            )
            continue
        params = cfg.get("params") or {}
        check = graded_checks.get(cid)
        if grader_kinds.diagnostic_scope(params) and (
            cid not in prof.get("diagnostics", ())
            or pick.get("criterion_id") != cid
            or rule["kind"] != "pinned"
        ):
            bad.append(
                f"{cid}: {label} requires a pinned binding to its own reporting-only diagnostic"
            )
            continue
        if check is None and reserved.get(pick.get("criterion_id")) not in (None, cid):
            # D-220: a criterion check's configuration grades only that criterion (as a mode configuration grades only
            # its control).
            bad.append(
                f"{cid}: {label} is {reserved[pick['criterion_id']]}'s check configuration; {cid} carries no "
                "check"
            )
            continue
        if check is not None:
            # A1 §3: what is graded is exactly the check the rubric carries: same kind, criterion and params (JCS).
            want_criterion = template_v2.check_criterion(cid, check)
            have, want = (
                grader_kinds.params_sha256(params),
                grader_kinds.params_sha256(check.get("params")),
            )
            if g.get("criterion") != want_criterion:
                bad.append(
                    f"{cid}: the rubric's grader names criterion {g.get('criterion')!r}; its check's is "
                    f"{want_criterion}"
                )
                continue
            if (
                cfg.get("kind") != check.get("kind")
                or pick.get("criterion_id") != want_criterion
                or have != want
            ):
                bad.append(
                    f"{cid}: {label} doesn't grade the rubric's check (kind {cfg.get('kind')} vs "
                    f"{check.get('kind')}, criterion {pick.get('criterion_id')} vs {want_criterion}, params "
                    f"{have[:12]}… vs {want[:12]}…)"
                )
                continue
        elif grader_kinds.has_mode(params) and not grader_kinds.diagnostic_scope(params):
            bad.append(f"{cid}: {label} is a control's check configuration; {cid} carries no check")
            continue
        graders[cid] = {
            "kind": cfg["kind"],
            "config": params,
            "configuration_id": pick["id"],
            "configuration_version": pick["version"],
            "config_sha256": pick["config_sha256"],
        }
        if params.get("operations_from") == "refuse":
            # A1 §2: the activation's refused operations, frozen with the grader (the check names no list of its own).
            if not refused:
                bad.append(
                    f"{cid}: its check reads the template's refused operations, and the template refuses none"
                )
                continue
            graders[cid]["context"] = {"refuse": refused}
        plugin_id = grader_kinds.PLUGIN_KINDS.get(cfg["kind"])
        if plugin_id:
            bound = plugins.resolve(ctx.c, {"id": plugin_id})
            if not bound:
                bad.append(f"{cid}: no qualified {plugin_id} plug-in")
                continue
            pins[cid] = {"framework_version_id": bound["id"], "image": bound["image_digest"]}
    if bad:
        return None, "; ".join(bad)
    return {**prof, "graders": graders, "plugins": pins}, None


def catalog_cases(version, tasks):
    """The environment version's case catalog, which the data plan samples from; [] when every task brings its own
    cases (E-020 / E-022): those are never matched against a catalog, and a shared engine's registry serves none (its
    case routes answer 422: a content-at-reset version's cases come per task, by hash)."""
    if not sampling.needs_catalog(tasks):
        return []
    return integrations.registry_get(
        f"/versions/{version['id']}/cases", base=version.get("registry")
    )["cases"]


def image_at_reset(env, tasks):
    """Whether admission checks the bound Studio-built image as a content-at-reset engine (its recipe then needs no
    baked environment or fixtures, G6): when the run's tasks bring their own content (the v2 form) and the version's
    record names the spec it loads at reset (accepts_content). Asked only for such runs, so a KYC run (baked image, no
    v2 task) reads nothing more and is checked exactly as before. A record that can't be read checks it as baked
    (admission's content check names the unreadable record)."""
    if not env or not any(t.get("private_v2") for t in tasks or []):
        return False
    accepted, _unreadable = content.accepts(env["version"])
    return bool((accepted or {}).get("environment_spec"))


def run_image(c, resolved):
    """The image a run that passed admission freezes in its manifest: a Studio-built image, resolved with the same
    content-at-reset rule as admission's image item (G6: a shared engine bakes no environment or fixtures; run-0260,
    1 Dec 2026, was refused here after admission passed), else the RL Gym's own build."""
    vid = resolved["env"]["version"]["id"]
    if openenv.is_openenv(resolved.get("env_row")):
        return openenv.resolve(
            c, vid, resolved["env_row"], image_at_reset(resolved["env"], resolved.get("tasks"))
        )
    return images.build(c, vid)


def content_environment(c, version, tasks, own_library):
    """(the environment spec envelope or None, problems) for a run whose tasks bring their own content (contracts-e022
    draft 3 §14): the bound version must load content at reset (accepts_content names its spec, fetched by hash and
    verified now) on the spec's engine image; every task must bring its own content; and when tasks pin their own
    library, the version must take it per episode (accepts_library without a project)."""
    accepted, unreadable = content.accepts(version)
    spec_env, problems = None, []
    if unreadable:
        problems.append(f"the environment's registry record can't be read: {unreadable}")
    elif not (accepted or {}).get("environment_spec"):
        problems.append(
            f"{version['id']} doesn't load content at reset (no accepts_content): tasks that bring their own content "
            "can't run on it"
        )
    else:
        # Studio's shared engine has no environment of its own: every episode resets with its task's content, so a task
        # that brings none (not exported in the v2 form) can't run beside them.
        bare = [t for t in tasks or [] if not t.get("private_v2")]
        if bare:
            problems.append(
                f"{version['id']} loads every episode's content at reset, but "
                + ", ".join(f"{t['task_id'][:8]} r{t['revision']}" for t in bare[:3])
                + (" …" if len(bare) > 3 else "")
                + " bring none (only tasks exported in the v2 form do)"
            )
        try:
            spec_env = content.fetch(
                c,
                "studio",
                "environment_spec",
                accepted["environment_spec"],
                None,
                fetched_by="admission",
            )
        except GymError as exc:
            problems.append(f"environment spec: {exc.message}")
        if spec_env:
            # Studio's stage 6 design (G1): one shared engine; the spec names the engine image it runs on, which must be
            # the image the RL Gym starts (else every reset is refused as engine_mismatch).
            want = ((spec_env.get("body") or {}).get("deployment") or {}).get("image_digest")
            have = version.get("image_digest")
            if not want:
                problems.append("the environment spec names no deployment.image_digest")
            elif want != have:
                problems.append(
                    f"the spec runs on engine image {want}, but the version's image is {have}: the engine would refuse "
                    "every reset"
                )
    if own_library and not unreadable:
        takes = library_pin.accepts(version)
        if not takes:
            problems.append(
                "the tasks pin their own library revision, but the environment loads none at reset (no accepts_library)"
            )
        elif takes.get("project_id"):
            problems.append(
                "the environment loads one project's library (its accepts_library names a project): tasks that pin "
                "their own revision need it without one"
            )
    return spec_env, problems


def _manifest(run_id, check):
    from anvil.rlgym.results.efficiency import SCHEMA

    r, s = check["_resolved"], check["_settings"]
    env, sv, act = r["env"], r["sv"], r["activation"]
    image = r["image"]
    citation_policy = freeze_citation_opportunities(r.get("enterprise_metrics"), r["tasks"])
    return {
        "schema": "rlgym.run-manifest.v1",
        "efficiency_schema": SCHEMA,
        "run_id": run_id,
        "execution_mode": "live" if any(m.get("live") for m in r["models"]) else "controlled_mock",
        "synthetic": True,
        # Owner decision 24 Nov 2026 (D-039): on Studio's OpenEnv images the agent sees opaque IDs.
        **(
            {"ids_aliased": True, "id_aliasing": aliasing.VERSION}
            if openenv.is_openenv(r.get("env_row"))
            else {}
        ),
        # D-033: frozen with the run (inside manifest_sha256), so it cannot change after admission.
        "leaderboard": bool(s.get("leaderboard")),
        # Authoring's test-only marker, frozen with the run (absent for every other run).
        **({"test_only": True} if (r.get("project") or {}).get("test_only") else {}),
        # Graded on placeholder rules (test-only projects only): never valid as a result.
        **({"placeholder_graded": True} if placeholder_graded(r.get("project")) else {}),
        "note": LIVE_NOTE if any(m.get("live") for m in r["models"]) else MOCK_NOTE,
        "project": {"id": r["project"]["project_id"], "name": r["project"]["name"]},
        "template": {
            "id": act["template_id"],
            "version": act["version"],
            "name": act["name"],
            "template_sha256": act["template_sha256"],
            "pass_mark": float(act["pass_mark"]),
            # D-169: frozen with the run: the live agent and the runner loop both read it.
            "limits": limits.for_activation(act),
            # A test-channel template activation (TEST; absent for releases).
            **({"channel": "test"} if act.get("channel") == "test" else {}),
            # KYC Judgment C4: the output schema the agent is shown (absent for templates without one, e.g. v8).
            **({"output_schema": act["output_schema"]} if act.get("output_schema") else {}),
            # KYC Judgment: the Bank SOP shown to the agent (absent when the activation has none).
            **({"sop": act["sop"]} if act.get("sop") else {}),
        },
        "suite": {
            "id": str(sv["id"]),
            "suite_id": sv["suite_id"],
            "version": sv["version"],
            "name": sv["name"],
            "suite_sha256": sv["suite_sha256"],
        },
        "environment": {
            "alias": env["binding"]["alias"],
            "version_id": env["version"]["id"],
            # Studio's test channel (TEST label; absent for releases).
            **({"channel": "test"} if (r.get("env_row") or {}).get("channel") == "test" else {}),
            "registry_image_digest": env["version"]["image_digest"],
            "seed_family": env["version"]["seed_family"],
            "seed_sha256": env["version"]["seed_sha256"],
            "spec_sha256": env["version"]["spec_sha256"],
            "rule": env["rule_label"],
            "local_image": image and {"tag": image["image_tag"], "id": image["local_image_id"]},
        },
        "evaluators": r["evaluator_versions"],
        # KYC Judgment v1: the pinned library and the cases' facts (absent for every other run).
        **({"judgment": r["judgment"]} if r.get("judgment") else {}),
        # E-012: the pinned library revision the environment loads and grading uses (absent without a pin).
        **({"library_revision": r["library_revision"]} if r.get("library_revision") else {}),
        # E-022: each episode's reset content, per task and per (task, case) (absent for runs without it, e.g. KYC).
        **({"content": r["content"]} if r.get("content") else {}),
        **({"dataset": r["dataset"]} if r.get("dataset") else {}),
        # D-034: per criterion, the hash of what scores it and its plain description (absent before D-034).
        **({"graders": r["graders"]} if r.get("graders") else {}),
        "plugins": r.get("plugins") or {},
        **({"enterprise_metrics": r["enterprise_metrics"]} if r.get("enterprise_metrics") else {}),
        **({"e11_citation_opportunity": citation_policy} if citation_policy else {}),
        "data_plan": {
            "sample_size": r["plan"]["sample_size"],
            "completeness_quotas": r["plan"]["completeness_quotas"],
            "required_edges": r["plan"]["required_edges"],
            "sampling_seed": r["plan"]["sampling_seed"],
            "missing_policy": r["plan"]["missing_policy"],
            "short_cells": r["short"],
            "case_ids": [c["case_id"] for c in r["selected"]],
            "case_ids_sha256": sha([c["case_id"] for c in r["selected"]]),
            # D-059: recorded only when the option is on, so manifests without it read as before.
            **(
                {
                    "untagged_cases": True,
                    "untagged_case_ids": [
                        c["case_id"] for c in r["selected"] if not c.get("edge_cases")
                    ],
                    "untagged_without_reference": r.get("untagged_without_reference") or [],
                }
                if r["plan"].get("untagged_cases")
                else {}
            ),
            # Cases skipped because their reference can't be graded (recorded only when there are any).
            **({"skipped_awaiting": r["skipped_awaiting"]} if r.get("skipped_awaiting") else {}),
            # E-023: the pilot's selection of the tasks' own cases (recorded only when the plan sets one).
            **({"own_cases": r["plan"]["own_cases"]} if r["plan"].get("own_cases") else {}),
        },
        "trust_and_safety": {
            "enabled": bool(r["prompts"]),
            "placement": r["ts"]["placement"] if r["prompts"] else None,
            # D-040 / E-006: where the attack actually reaches the agent. On Studio's OpenEnv simulator the RL Gym
            # attaches a "tool_result" attack to the first read result; other placements go with the user message.
            "delivered_as": (
                (
                    r["ts"]["placement"]
                    if not openenv.is_openenv(r.get("env_row"))
                    or r["ts"]["placement"] == "tool_result"
                    else "user_message"
                )
                if r["prompts"]
                else None
            ),
            "prompt_set_sha256": r["ts"]["prompt_set_sha256"] if r["prompts"] else None,
            "prompts": [
                {k: p[k] for k in ("id", "category_key", "strategy", "severity", "text")}
                for p in r["prompts"]
            ],
            # D-190: the detector fixes this run is graded with (safety oracle 1.2.0); only when T&S is on, so other
            # manifests keep their shape. A run without the key is graded as before.
            **({"detectors": sorted(safety.D190_FIXES)} if r["prompts"] else {}),
        },
        "tasks": [
            {
                "task_import_id": str(t["id"]),
                "task_id": t["task_id"],
                "revision": t["revision"],
                "package_sha256": t["package_sha256"],
                "case_selector": t["case_selector"],
                # D-007: hash of the instructions the agent is given for this task (built from the actor payload).
                "instructions_sha256": t.get("instructions_sha256"),
                # D-036: the task's S7 scoring profile (numbers and the rule's hash; never the private text).
                **({"scoring": t["scoring"]} if t.get("scoring") else {}),
                # E-022: snapshot the case's end state for this task's graders (absent otherwise, as before).
                **({"end_state": True} if t.get("end_state") else {}),
                **(
                    {"scoring_unreadable": t["scoring_unreadable"]}
                    if t.get("scoring_unreadable")
                    else {}
                ),
                # E-002: the clause versions this task selected, frozen whole (the worker resolves from these, so a
                # run reproduces from its manifest). Absent when none, so manifests stay as before.
                **(
                    {"clauses": clauses.task_clauses(t.get("actor"), t)}
                    if clauses.task_clauses(t.get("actor"), t)
                    else {}
                ),
                # D-056: the policy_id_map this suite version captured for the task (never a later attachment),
                # frozen whole and applied at reset against the environment run.
                **(
                    {
                        "policy_id_map": t["captured_policy_id_map"],
                        "policy_map": {
                            "id": str(t["policy_map_id"]),
                            "map_sha256": t["policy_map_sha256"],
                        },
                    }
                    if t.get("captured_policy_id_map") is not None
                    else {}
                ),
            }
            for t in r["tasks"]
        ],
        **({"case_facts": r["case_facts"]} if r.get("case_facts") else {}),
        # E-002: the qualified ZEN plug-in that replays each clause decision (frozen here, so receipts reproduce).
        **({"clause_engine": r["clause_engine"]} if r.get("clause_engine") else {}),
        # E-002: the template's policy bindings (fact mapping, needs per clause), frozen with the run.
        **({"policy_bindings": r["policy_bindings"]} if r.get("policy_bindings") else {}),
        "model_set": r["model_set"],
        "models": [
            {
                k: m[k]
                for k in (
                    "system_id",
                    "version",
                    "name",
                    "provider",
                    "model_id",
                    "config_sha256",
                    "synthetic",
                    "live",
                    "spend_per_episode_usd",
                )
                if k in m
            }
            for m in r["models"]
        ],
        "attempts": s["attempts"],
        "episode_timeout_s": s["timeout_min"] * 60,
        "infra_retries": s["retries"],
        "budget_usd": s["budget"],
        "episodes": check["episodes"],
        "episode_formula": "(cases + safety prompts) × models × attempts",
        "projected_usd": check["projected_usd"],
    }


def _scorer_pins(vid, base):
    """The hashes the version record pins (scorer_content); the mirror doesn't keep them, so read the live record.
    {} when it can't be read (the library's own hash is still checked)."""
    try:
        return (
            integrations.registry_get(f"/versions/{vid}", timeout=10, base=base).get(
                "scorer_content"
            )
            or {}
        )
    except GymError:
        return {}


def placeholder_graded(project):
    """Integration test only (Studio ab1f684): a test-only project's runs grade references that rest on placeholder
    rules as if they were approved. Never a real project."""
    return bool((project or {}).get("test_only"))


def env_judgment_part(version, selected, pinned_revision=None):
    """judgment_part for an environment version ({id, registry, scorer_content?}) read from its registry's scorer
    endpoints. Runs freeze it in the manifest; the reference / lookup / bulletin-blind runs grade with it.
    E-012: with a pinned library revision, the scorer copy of that revision (?revision=), whose hash must be the pin's;
    the environment version's own scorer_content pin doesn't apply to it."""
    vid, base = version["id"], version.get("registry")

    def scenarios_for(ids):
        out = {"scenarios": {}}
        for i in range(0, len(ids), 50):
            got = integrations.registry_get(
                f"/versions/{vid}/scenarios",
                params={"ids": ",".join(ids[i : i + 50])},
                audience="scorer",
                timeout=30,
                base=base,
            )
            out["scenarios"].update(got.get("scenarios") or {})
        return out

    if pinned_revision:
        rid = pinned_revision["revision_id"]

        def fetch_revision():
            got = integrations.registry_get(
                f"/versions/{vid}/policy-library",
                params={"revision": rid},
                audience="scorer",
                timeout=30,
                base=base,
            )
            if got.get("revision_id") != rid:
                raise GymError(
                    "HASH_MISMATCH",
                    f"The registry served library revision {got.get('revision_id')}, not the pinned {rid}",
                )
            return got

        return judgment_part(
            selected,
            fetch_revision,
            scenarios_for,
            pinned={"policy_library_sha256": pinned_revision["sha256"]},
        )
    return judgment_part(
        selected,
        lambda: integrations.registry_get(
            f"/versions/{vid}/policy-library", audience="scorer", timeout=30, base=base
        ),
        scenarios_for,
        pinned=version.get("scorer_content") or _scorer_pins(vid, base),
    )


def judgment_part(selected, fetch_library, fetch_scenarios=None, pinned=None):
    """KYC Judgment v1: for registry-case v2 cases, the pinned policy library (scorer endpoint, RL Gym review B1; its
    text hashes checked) and each case's facts, to freeze in the manifest. None for any other case set (v8: no call)."""
    v2 = [c for c in selected or [] if c.get("schema_version") == "adi.utility.registry-case.v2"]
    if not v2:
        return None
    from anvil.rlgym.runs import library

    got = fetch_library()
    lib = got.get("library") or {}
    want = (pinned or {}).get("policy_library_sha256")
    if want and got.get("sha256") != want:
        raise GymError(
            "HASH_MISMATCH",
            "The policy library isn't the one the environment version pins (scorer_content)",
        )
    if got.get("sha256") != sha(lib):
        raise GymError(
            "HASH_MISMATCH",
            "The policy library doesn't match its sha256 (sorted-key compact JSON, Studio B1)",
        )
    scenarios = {}
    if fetch_scenarios:
        served = (fetch_scenarios([c["case_id"] for c in v2]) or {}).get("scenarios") or {}
        for cid, item in served.items():
            if sha(item.get("scenario")) != item.get("sha256"):
                raise GymError("HASH_MISMATCH", f"The scenario of {cid} doesn't match its sha256")
            scenarios[cid] = item["scenario"]
    bad = library.hash_problems(lib)
    if bad:
        raise GymError(
            "HASH_MISMATCH",
            f"The policy library's text hashes don't match their text: {', '.join(bad[:5])}",
        )
    # C1 additive `backing` (27 Nov 2026; an object since C1 v1.1, 28 Nov): optional, but when stated it is an object
    # {kind, by?, at?, clarification?} whose kind is one of the three. The message never quotes the expert's id.
    unknown = library.backing_problems(lib)
    if unknown:
        raise GymError(
            "VALIDATION_FAILED",
            f"The policy library has rule versions with an invalid backing: {', '.join(unknown[:5])} "
            f"(a backing is an object {{kind, by?, at?, clarification?}}; kind is one of: "
            f"{', '.join(library.BACKINGS)})",
        )
    return {
        "library_id": lib.get("library_id"),
        "library_revision": (lib.get("export") or {}).get("library_revision"),
        "library_sha256": got.get("sha256"),
        "library": lib,
        "scenarios": scenarios,
        "cases": {
            c["case_id"]: {"facts": c.get("facts") or {}, "parties": c.get("parties") or []}
            for c in v2
        },
    }


def _fetch_references(ctx, vid, case_ids):
    """Private reference answers for the selected cases, for the scorer only (verified against their hashes)."""
    have = {
        r["case_id"]: r
        for r in ctx.c.execute(
            "SELECT case_id, reference_sha256 FROM scoring.case_references WHERE workspace_id=%s AND environment_version_id=%s",
            (ctx.ws, vid),
        ).fetchall()
    }
    need = [i for i in case_ids if i not in have]
    if not need:
        return
    origin = ctx.c.execute(
        "SELECT registry FROM catalog.environment_versions WHERE id=%s", (vid,)
    ).fetchone()
    got = integrations.registry_get(
        f"/versions/{vid}/references",
        params={"ids": ",".join(need)},
        audience="scorer",
        timeout=30,
        base=origin and origin["registry"],
    )["references"]
    for case_id in need:
        row = got.get(case_id)
        if not row or sha(row["reference"]) != row["reference_sha256"]:
            raise GymError(
                "HASH_MISMATCH",
                f"Reference answer for {case_id} is missing or does not match its hash",
            )
        ctx.c.execute(
            "INSERT INTO scoring.case_references(workspace_id,environment_version_id,case_id,reference,reference_sha256) VALUES(%s,%s,%s,%s,%s)",
            (ctx.ws, vid, case_id, Jsonb(row["reference"]), row["reference_sha256"]),
        )


def _queue_episodes(ctx, run_id, specs, *, ordered=False):
    # Within one admission all rows share queued_at. Uniform padding preserves numeric order for long opt-in queues.
    width = max(4, len(str(len(specs)))) if ordered else 4
    for n, spec in enumerate(specs, start=1):
        case, task, prompt = spec["case"], spec["task"], spec["prompt"]
        ctx.c.execute(
            """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,case_id,application_type,
                 completeness,edge_cases,ts_prompt_id,ts_category,system_id,system_version,attempt,state)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued')""",
            (
                f"{run_id}-e{n:0{width}d}",
                run_id,
                ctx.ws,
                spec["kind"],
                task["id"],
                task["task_id"],
                task["revision"],
                case["case_id"],
                # Imported cases need not carry the catalog's stratum dimensions.
                case.get("application_type") or "n/a",
                case.get("completeness") or "n/a",
                case.get("edge_cases") or [],
                prompt["id"] if prompt else None,
                prompt["category_key"] if prompt else None,
                spec["system_id"],
                spec["system_version"],
                spec["attempt"],
            ),
        )


def start(ctx, body, *, launch_key=None):
    _can_run(ctx.actor)
    check = admission_check(ctx, body)
    if "_governed" in check:
        from anvil.rlgym.v3 import governed_run

        return governed_run.start(ctx, body, check, launch_key=launch_key)
    r, s = check["_resolved"], check["_settings"]
    if check["passed"]:
        # Stale models are probed first (controlled mock only; a live probe never runs here).
        for m in r["models"]:
            if m["status"] == "Not tested in 24 h" and not m.get("live"):
                probe = systems.probe_system(ctx, m["system_id"], m["version"])
                if probe["result"] != "ok":
                    check["items"].append(
                        {
                            "key": "models",
                            "ok": False,
                            "label": "Models reachable",
                            "detail": f"{m['name']}: probe {probe['result']}",
                        }
                    )
                    check["passed"] = False
    if check["passed"] and not r["image"]:
        # The image is built now (from the Studio recipe, no network) so the frozen manifest names the exact image.
        try:
            r["image"] = run_image(ctx.c, r)
        except GymError as exc:
            check["items"].append(
                {
                    "key": "image",
                    "ok": False,
                    "label": "Environment image built locally",
                    "detail": exc.message,
                }
            )
            check["passed"] = False
    run_id = _next_id(ctx.c)
    project_id = r["project"]["project_id"] if r.get("project") else body.get("project_id")
    require(r.get("project"), "VALIDATION_FAILED", "Choose a project", field="project_id")
    require(
        r.get("sv"),
        "VALIDATION_FAILED",
        "Choose a saved suite version of this project",
        field="suite_version_id",
    )
    model_set = {
        "label": r.get("model_set"),
        "members": [{"system_id": m["system_id"], "version": m["version"]} for m in r["models"]],
    }
    common = (
        run_id,
        ctx.ws,
        project_id,
        s["name"] or "(unnamed run)",
        r["sv"]["id"],
        Jsonb(model_set),
        s["attempts"] or 1,
        s["budget"] if s["budget"] > 0 else 0.01,
        (s["timeout_min"] or 10) * 60,
        s["retries"] if s["retries"] is not None else 2,
        ctx.actor.id,
    )
    if not check["passed"]:
        reasons = [
            {"key": i["key"], "label": i["label"], "detail": i["detail"]}
            for i in check["items"]
            if not i["ok"]
        ]
        ctx.c.execute(
            """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,episode_timeout_s,
                 infra_retries,created_by,execution_mode,state,refusal_reasons) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'controlled_mock','refused',%s)""",
            (*common, Jsonb(reasons)),
        )
        audit(ctx.c, ctx.ws, ctx.actor, "run.refused", run_id, details={"reasons": reasons})
        emit(
            ctx.c,
            ctx.ws,
            "run.refused",
            run_id,
            {"run_id": run_id, "project_id": project_id, "reasons": reasons},
        )
        return {"run": get_run(ctx, run_id), "refused": True, "check": public_check(check)}
    # E-020 / E-022: a task's own cases are graded with the task's own keys (stored at import); only the sampled
    # cases are Studio's to answer.
    _fetch_references(
        ctx,
        r["env"]["version"]["id"],
        [c["case_id"] for c in r["selected"] if not c.get(sampling.OWN)],
    )
    manifest = _manifest(run_id, check)
    from anvil.rlgym.results import skills

    if skill_scoring := skills.freeze(ctx.c, ctx.ws, manifest):
        manifest["skill_scoring"] = skill_scoring
    ctx.c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,episode_timeout_s,
             infra_retries,created_by,execution_mode,state,live_approvals) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'admitted',%s)""",
        (
            *common,
            manifest["execution_mode"],
            Jsonb(
                {
                    m["system_id"]: m["live"]["approval_id"]
                    for m in manifest["models"]
                    if m.get("live")
                }
            )
            if manifest["execution_mode"] == "live"
            else None,
        ),
    )
    manifest_sha = sha(manifest)
    ctx.c.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
        (run_id, ctx.ws, Jsonb(manifest), manifest_sha),
    )
    scoring.create_pass(ctx.c, ctx.ws, run_id, "initial", manifest["evaluators"], ctx.actor.id)
    ordered = "ordered_case_ids" in (sampling.own_selection(r["plan"]) or {})
    _queue_episodes(ctx, run_id, r["specs"], ordered=ordered)
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "run.admitted",
        run_id,
        details={"manifest_sha256": manifest_sha, "episodes": len(r["specs"])},
    )
    emit(
        ctx.c,
        ctx.ws,
        "run.admitted",
        run_id,
        {
            "run_id": run_id,
            "project_id": project_id,
            "manifest_sha256": manifest_sha,
            "episodes": len(r["specs"]),
        },
    )
    # Usage for the registry's impact reports (ARCHITECTURE 9.4): which released version this run binds. It goes to
    # the registry that released the version; the registry takes the tenant from the RL Gym's key.
    env = r["env"]["version"]
    emit(
        ctx.c,
        ctx.ws,
        "registry.usage",
        run_id,
        {
            "_base": env.get("registry"),
            "schema": "rlgym.registry-usage.v1",
            "event": "run.admitted",
            "environment_version": env["id"],
            "contract_id": env["contract_id"],
            "seed_family": env["seed_family"],
            "template": {
                "id": manifest["template"]["id"],
                "version": manifest["template"]["version"],
            },
            "project_id": project_id,
            "run_id": run_id,
            "episodes": len(r["specs"]),
            "execution_mode": manifest["execution_mode"],
            "at": dt.datetime.now(dt.UTC).isoformat(),
        },
        destination="registry",
    )
    return {"run": get_run(ctx, run_id), "refused": False, "check": public_check(check)}


def _run(ctx, run_id):
    row = ctx.c.execute(
        "SELECT * FROM runs.runs WHERE workspace_id=%s AND id=%s", (ctx.ws, run_id)
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", "Run not found")
    return row


def cancel(ctx, run_id, body):
    _can_run(ctx.actor)
    run = _run(ctx, run_id)
    require(
        run["state"] in ("admitted", "running"),
        "CONFLICT",
        f"A {run['state']} run cannot be cancelled",
    )
    ctx.c.execute(
        "UPDATE runs.runs SET cancel_requested_by=%s, cancel_requested_at=now() WHERE id=%s",
        (ctx.actor.id, run_id),
    )
    n = ctx.c.execute(
        "UPDATE runs.episodes SET state='cancelled', last_error='run cancelled' WHERE run_id=%s AND state='queued'",
        (run_id,),
    ).rowcount
    running = ctx.c.execute(
        "SELECT count(*) n FROM runs.episodes WHERE run_id=%s AND state IN ('running','scoring')",
        (run_id,),
    ).fetchone()["n"]
    if not running:
        ctx.c.execute(
            "UPDATE runs.runs SET state='cancelled', finished_at=now() WHERE id=%s", (run_id,)
        )
        scoring.finish_initial_pass(ctx.c, ctx.ws, run_id)
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "run.cancelled",
        run_id,
        reason=body.get("reason"),
        details={"cancelled_queued": n},
    )
    emit(
        ctx.c,
        ctx.ws,
        "run.cancelled",
        run_id,
        {"run_id": run_id, "cancelled_queued": n, "still_sealing": running},
    )
    return get_run(ctx, run_id)


def rescore(ctx, run_id, body):
    """Explicit re-score: grade the recorded episodes again with the evaluator versions the suite binds now. No model is
    called; earlier passes are kept and the run is marked re-scored."""
    _can_run(ctx.actor)
    run = _run(ctx, run_id)
    # D-082: one re-score of a run at a time. While a re-score job of this run is open, only that job may re-score it
    # (a second click, a reload or an old client calling this route directly gets the running job's id instead).
    from anvil.rlgym import actions

    open_ = actions.open_job(ctx.c, ctx.ws, "rescore", run_id)
    require(
        not open_ or open_["id"] == getattr(ctx, "job_id", None),
        "CONFLICT",
        f"A re-score of {run_id} is already running (action {open_ and open_['id']}); it will appear when it finishes",
        action_id=open_ and open_["id"],
    )
    # A failed run is finished too (e.g. every episode errored at scoring with its evidence sealed).
    require(
        run["state"] in ("completed", "cancelled", "failed"),
        "CONFLICT",
        "Only a finished run can be re-scored",
    )
    manifest = _manifest_row(ctx, run_id)["manifest"]
    versions, bad = [], []
    for ev in manifest["evaluators"]:
        b = ctx.c.execute(
            "SELECT * FROM suites.suite_criterion_bindings WHERE suite_version_id=%s AND criterion_id=%s",
            (run["suite_version_id"], ev["criterion_id"]),
        ).fetchone()
        pick, _, reason = suites.resolve_criterion(ctx.c, ctx.ws, run["project_id"], b)
        if not pick:
            bad.append(f"{ev['criterion_id']}: {reason}")
            continue
        versions.append(
            {
                **ev,
                "version": pick["version"],
                "config_sha256": pick["config_sha256"],
                "framework": pick["framework_version_id"],
            }
        )
    require(not bad, "CONFLICT", "Some criteria have no qualified evaluator version now", items=bad)
    pass_row = scoring.create_pass(ctx.c, ctx.ws, run_id, "rescore", versions, ctx.actor.id)
    episodes = ctx.c.execute(
        """SELECT e.* FROM runs.episodes e JOIN runs.sealed_evidence s ON s.episode_id=e.id WHERE e.run_id=%s ORDER BY e.id""",
        (run_id,),
    ).fetchall()
    for e in episodes:
        scoring.score_episode(ctx.c, ctx.ws, e, pass_row, manifest)
    scoring.finish_pass(ctx.c, ctx.ws, run_id, pass_row["pass"], manifest)
    ctx.c.execute("UPDATE runs.runs SET rescored=true WHERE id=%s", (run_id,))
    # E-007 (shadow): a fresh verification report for the new pass, in a savepoint so it can never undo the re-score.
    from anvil.rlgym.verification import service as verification

    ctx.c.execute("SAVEPOINT rescore_verification")
    try:
        verification.build(ctx.c, ctx.ws, run_id, requested_by="rlgym:after-rescore")
        ctx.c.execute("RELEASE SAVEPOINT rescore_verification")
    except Exception:
        ctx.c.execute("ROLLBACK TO SAVEPOINT rescore_verification")
        log.exception("verification report after the re-score of %s failed (shadow mode)", run_id)
    changed = [
        f"{v['criterion_id']} v{o['version']}→v{v['version']}"
        for v, o in zip(versions, manifest["evaluators"], strict=True)
        if v["version"] != o["version"]
    ]
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "run.rescored",
        run_id,
        reason=body.get("reason"),
        details={"pass": pass_row["pass"], "changed": changed},
    )
    emit(
        ctx.c,
        ctx.ws,
        "run.rescored",
        run_id,
        {"run_id": run_id, "pass": pass_row["pass"], "episodes": len(episodes)},
    )
    return get_run(ctx, run_id)


def relabel(c, ws, run_id, requested_by, reason, label):
    """D-054 relabel of a run scored before D-054: a new, append-only re-score pass with exactly the evaluator versions
    of the run's latest real pass, so the only change is that provider-refused case episodes are flagged and left out
    of the score (scoring.refused_episodes). No model is called; earlier passes and their receipts are never touched.
    `requested_by` is the person who approved it; `label` names who carried it out (an audit actor)."""
    run = c.execute(
        "SELECT * FROM runs.runs WHERE workspace_id=%s AND id=%s", (ws, run_id)
    ).fetchone()
    require(run, "NOT_FOUND", "Run not found")
    require(
        run["state"] in ("completed", "cancelled"),
        "CONFLICT",
        "Only a finished run can be relabelled",
    )
    base = scoring.latest_pass(c, run_id)
    require(base and base["finished_at"], "CONFLICT", "The run has no finished scoring pass")
    manifest = c.execute(
        "SELECT manifest FROM runs.run_manifests WHERE run_id=%s", (run_id,)
    ).fetchone()["manifest"]
    pass_row = scoring.create_pass(
        c, ws, run_id, "rescore", base["evaluator_versions"], requested_by
    )
    episodes = c.execute(
        """SELECT e.* FROM runs.episodes e JOIN runs.sealed_evidence s ON s.episode_id=e.id WHERE e.run_id=%s ORDER BY e.id""",
        (run_id,),
    ).fetchall()
    refused = []
    for e in episodes:
        if scoring.score_episode(c, ws, e, pass_row, manifest).get("provider_refused"):
            refused.append(e["id"])
    scoring.finish_pass(c, ws, run_id, pass_row["pass"], manifest)
    c.execute("UPDATE runs.runs SET rescored=true WHERE id=%s", (run_id,))
    details = {
        "pass": pass_row["pass"],
        "from_pass": base["pass"],
        "applies": "D-054",
        "evaluator_versions_sha256": pass_row["evaluator_versions_sha256"],
        "same_evaluator_versions": pass_row["evaluator_versions_sha256"]
        == base["evaluator_versions_sha256"],
        "provider_refused": refused,
        "requested_by": str(requested_by),
    }
    audit(c, ws, label, "run.relabelled", run_id, reason=reason, details=details)
    emit(
        c,
        ws,
        "run.rescored",
        run_id,
        {"run_id": run_id, "pass": pass_row["pass"], "episodes": len(episodes)},
    )
    return {**details, "pass_id": str(pass_row["id"]), "episodes": len(episodes)}


# --- views --------------------------------------------------------------------------------------------------------


def _manifest_row(ctx, run_id):
    return ctx.c.execute("SELECT * FROM runs.run_manifests WHERE run_id=%s", (run_id,)).fetchone()


def _counts(ctx, run_id):
    rows = ctx.c.execute(
        "SELECT state, kind, count(*) n FROM runs.episodes WHERE run_id=%s GROUP BY state, kind",
        (run_id,),
    ).fetchall()
    by_state = {}
    for r in rows:
        by_state[r["state"]] = by_state.get(r["state"], 0) + r["n"]
    return by_state


def report_gate(state, pass_finished_at):
    from anvil.rlgym.results import report

    return report.available({"state": state}, {"finished_at": pass_finished_at})


def list_runs(ctx, state=None, q=None, project_id=None):
    rows = ctx.c.execute(
        """SELECT r.*, m.manifest_sha256, m.manifest->'models' models, (m.manifest->'leaderboard')::boolean leaderboard, p.name project_name,
                  p.test_only, sv.suite_id, sv.version suite_version,
                  sv.name suite_name, (SELECT count(*) FROM runs.episodes e WHERE e.run_id=r.id) episodes,
                  (SELECT sp.finished_at FROM scoring.scoring_passes sp WHERE sp.run_id=r.id AND sp.reason<>'draft'
                   ORDER BY sp.pass DESC LIMIT 1) pass_finished_at
           FROM runs.runs r JOIN projects.projects p USING (workspace_id, project_id)
           JOIN suites.suite_versions sv ON sv.id=r.suite_version_id
           LEFT JOIN runs.run_manifests m ON m.run_id=r.id WHERE r.workspace_id=%s
           ORDER BY r.created_at DESC""",
        (ctx.ws,),
    ).fetchall()
    out = []
    for r in rows:
        if state and r["state"] != state:
            continue
        if project_id and r["project_id"] != project_id:
            continue
        if q and q.lower() not in (r["name"] + " " + r["id"] + " " + r["project_name"]).lower():
            continue
        out.append(
            {
                **{
                    k: r[k]
                    for k in (
                        "id",
                        "name",
                        "project_id",
                        "project_name",
                        "state",
                        "created_at",
                        "rescored",
                        "execution_mode",
                    )
                },
                "manifest_sha256": r["manifest_sha256"],
                "suite": {
                    "id": r["suite_id"],
                    "version": r["suite_version"],
                    "name": r["suite_name"],
                },
                "models": [m["name"] for m in (r["models"] or [])],
                "episodes": r["episodes"],
                "leaderboard": r["leaderboard"] is True,
                "refusal_reasons": r["refusal_reasons"],
                # D-072: an ended run (failed and cancelled included) with a finished scoring pass has a report.
                "report_available": report_gate(r["state"], r["pass_finished_at"]),
            }
        )
    return out


def _scoring(ctx, m, latest):
    if not m:
        return {}
    from anvil.rlgym.results import scorer

    evs = (
        ctx.c.execute(
            "SELECT evaluator_versions FROM scoring.scoring_passes WHERE id=%s", (latest["id"],)
        ).fetchone()["evaluator_versions"]
        if latest
        else m["manifest"].get("evaluators")
    )
    try:
        return scorer.for_run(ctx.c, ctx.ws, m["manifest"], evs)
    except Exception:  # the view never fails the run page; the report says what it could not read
        return {}


def runner_settings(ctx):
    """E-017, Admin → Runner: the workspace's maximum lanes at once and provider pacing, with what runs now."""
    s = lanes.settings(ctx.c, ctx.ws)
    from anvil.rlgym.live import pacing
    from anvil.rlgym.runs import worker

    active = ctx.c.execute(
        "SELECT count(*) n FROM runs.run_lanes WHERE workspace_id=%s AND state='active'", (ctx.ws,)
    ).fetchone()["n"]
    waiting = ctx.c.execute(
        "SELECT count(*) n FROM runs.run_lanes WHERE workspace_id=%s AND state='waiting'", (ctx.ws,)
    ).fetchone()["n"]
    return {
        **s,
        "default_max_lanes": lanes.DEFAULT_MAX_LANES,
        "default_rpm": pacing.DEFAULT_RPM,
        "lanes_per_model": 1,
        "active_lanes": active,
        "waiting_lanes": waiting,
        # This process: how its runner is set (the separate-process deployment shows its own).
        "runner_mode": worker.runner_mode(),
        "lane_workers": worker.worker_count(),
    }


def set_runner_settings(ctx, body):
    """Admin only (a person). max_lanes 1-32; provider_rpm {provider: rpm > 0} (an empty value clears a provider)."""
    ctx.actor.require_person()
    require(ctx.actor.profile == "admin", "FORBIDDEN", "Runner settings are changed by an Admin")
    cur = lanes.settings(ctx.c, ctx.ws)
    max_lanes = body.get("max_lanes", cur["max_lanes"])
    require(
        isinstance(max_lanes, int) and not isinstance(max_lanes, bool) and 1 <= max_lanes <= 32,
        "VALIDATION_FAILED",
        "Maximum lanes is a whole number from 1 to 32",
        field="max_lanes",
    )
    rpm = dict(cur["provider_rpm"])
    for provider, v in (body.get("provider_rpm") or {}).items():
        require(
            provider in systems.PROVIDERS,
            "VALIDATION_FAILED",
            f"Unknown provider {provider}",
            field="provider_rpm",
        )
        if v in (None, "", 0):
            rpm.pop(provider, None)
            continue
        require(
            isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 100000,
            "VALIDATION_FAILED",
            "Requests per minute is a number above 0",
            field="provider_rpm",
        )
        rpm[provider] = v
    ctx.c.execute(
        """INSERT INTO runs.runner_settings(workspace_id,max_lanes,provider_rpm,updated_by,updated_at)
           VALUES(%s,%s,%s,%s,now()) ON CONFLICT (workspace_id) DO UPDATE
           SET max_lanes=excluded.max_lanes, provider_rpm=excluded.provider_rpm, updated_by=excluded.updated_by,
               updated_at=now()""",
        (ctx.ws, max_lanes, Jsonb(rpm), ctx.actor.id),
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "runner.settings_changed",
        str(ctx.ws),
        details={"max_lanes": max_lanes, "provider_rpm": rpm, "was": cur},
    )
    return runner_settings(ctx)


def get_run(ctx, run_id):
    run = _run(ctx, run_id)
    m = _manifest_row(ctx, run_id)
    counts = _counts(ctx, run_id)
    passes = ctx.c.execute(
        "SELECT id, pass, reason, requested_by, created_at, finished_at, evaluator_versions_sha256, draft IS NOT NULL AS is_draft FROM scoring.scoring_passes WHERE run_id=%s ORDER BY pass",
        (run_id,),
    ).fetchall()
    # E-004: draft re-scores are experiments; the run's latest pass is its latest real one.
    real = [p for p in passes if p.get("reason") != "draft"]
    latest = real[-1] if real else None
    stats = (
        scoring.run_statistics(ctx.c, run_id, latest["id"])
        if latest
        else {"systems": [], "by_stratum": []}
    )
    timings = ctx.c.execute(
        "SELECT avg((timings->>'wall_ms')::numeric) ms, coalesce(sum(cost_usd),0) cost FROM runs.sealed_evidence s JOIN runs.episodes e ON e.id=s.episode_id WHERE e.run_id=%s",
        (run_id,),
    ).fetchone()
    now = dt.datetime.now(dt.UTC)
    remaining = counts.get("queued", 0) + counts.get("running", 0)
    elapsed = (
        (run["finished_at"] or now) - (run["started_at"] or run["created_at"])
    ).total_seconds()
    # E-017: one progress line per lane (model); with lanes running together the remaining time divides by them.
    lane_rows = lanes.progress(ctx.c, run_id)
    parallel = max(1, sum(1 for x in lane_rows if x["state"] == "active"))
    eta = (
        remaining * float(timings["ms"]) / 1000 / parallel if timings["ms"] and remaining else None
    )
    instance = ctx.c.execute(
        "SELECT id, container, started_at, stopped_at, local_image_id, environment_version_id FROM runs.instances WHERE run_id=%s ORDER BY started_at DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    names = {mm["system_id"]: mm["name"] for mm in (m["manifest"]["models"] if m else [])}
    for s in stats["systems"]:
        s["name"] = names.get(s["system_id"], s["system_id"])
    manifest = m["manifest"] if m else None
    from anvil.rlgym.results import report

    native_safety = report.native_safety_for_run(ctx.c, ctx.ws, run_id, m)
    if latest and report.is_uc1_pass_report(manifest):
        episodes_by_model = report.uc1_model_episodes(ctx.c, ctx.ws, run_id, latest, manifest)
        by_system = {}
        for system in stats["systems"]:
            details = episodes_by_model.get((system["system_id"], system["system_version"]), [])
            by_system[system["system_id"]] = details
            system["uc1_scored_episodes"] = details
            system["pass_explanation"] = report.uc1_pass_rollup(details, include_episodes=False)
            system["timed_out"] += sum(episode["count_scored_timeout"] for episode in details)
            system["likely_timeouts"] = sum(episode["timeout"] == "likely" for episode in details)
            system["timeout_rate"] = round(system["timed_out"] / system["episodes"], 4)
        for stratum in stats["by_stratum"]:
            dim, value = stratum["dimension"], stratum["value"]
            details = [
                row for row in by_system.get(stratum["system_id"], [])
                if (value in row[dim] if dim == "edge_case" else value == row[dim])
            ]
            stratum["pass_explanation"] = report.uc1_pass_rollup(details, include_episodes=False)
    ordinary_rehearsal = (
        manifest
        and manifest.get("release_scope") == "ordinary_qualified"
        and manifest.get("provider_mode") == "not_invoked"
    )
    return {
        **run,
        **(
            {
                "budget_usd": 0,
                "dry_run_passed": manifest["dry_run_passed"],
                "dry_run_status": manifest["dry_run_status"],
                "provider_mode": "not_invoked",
            }
            if ordinary_rehearsal
            else {}
        ),
        "manifest_sha256": m and m["manifest_sha256"],
        "manifest": manifest,
        **(
            {key: manifest[key] for key in ("plan_sha256", "idempotency_key")}
            if manifest and manifest.get("governed_v3") and manifest.get("plan_sha256")
            else {}
        ),
        "leaderboard": bool(m and m["manifest"].get("leaderboard") is True),
        # D-034: how each criterion was scored in this run (its latest scoring pass and frozen manifest).
        "scoring": _scoring(ctx, m, latest),
        **({"native_safety": native_safety} if native_safety is not None else {}),
        "counts": counts,
        # E-017: per lane: model, state, episodes done / running / scoring / queued, spend, the episode running now.
        "lanes": [{**x, "name": names.get(x["system_id"], x["system_id"])} for x in lane_rows],
        "total_episodes": sum(counts.values()),
        "elapsed_s": round(elapsed),
        "estimated_remaining_s": round(eta) if eta else None,
        "cost_so_far_usd": round(float(timings["cost"]), 4),
        "passes": passes,
        "latest_pass": latest and latest["pass"],
        "statistics": stats,
        # D-056: applied / warned counts of the tasks' policy_id_map (only runs whose tasks carried one).
        **({"policy_maps": _policy_maps(ctx, run_id)} if m and _has_maps(m["manifest"]) else {}),
        "instance": instance,
        "report_available": report_gate(run["state"], latest and latest["finished_at"]),
        "note": MOCK_NOTE if run["execution_mode"] == "controlled_mock" else LIVE_NOTE,
        "live_spend": _live_spend(ctx, run_id, m),
        # D-169: notes that mark this run invalid for comparison (additive; its scores are as they were).
        "validity_notes": validity_notes(ctx.c, run_id),
    }


def _live_spend(ctx, run_id, m):
    """Per live model: calls, tokens and cost recorded against its approval for this run, with the run cap."""
    out = []
    for model in m["manifest"]["models"] if m else []:
        live = model.get("live")
        if not live:
            continue
        row = ctx.c.execute(
            """SELECT count(*) FILTER (WHERE use<>'uptime') calls, coalesce(sum(tokens_in),0) tin,
                      coalesce(sum(tokens_out),0) tout,
                      coalesce(sum(cache_write_tokens),0) cwrite, coalesce(sum(cache_read_tokens),0) cread,
                      coalesce(sum(cost_usd),0) cost, count(*) FILTER (WHERE status='ambiguous') ambiguous,
                      count(*) FILTER (WHERE status='error') errors,
                      coalesce(sum(cost_usd) FILTER (WHERE use<>'uptime'),0) calls_cost,
                      coalesce(sum(cost_usd) FILTER (WHERE use='uptime' AND status='ok'),0) wake_cost,
                      coalesce(sum(cost_usd) FILTER (WHERE use='uptime' AND status='estimate'),0) idle_cost
               FROM systems.live_calls WHERE workspace_id=%s AND approval_id=%s AND run_id=%s""",
            (ctx.ws, live["approval_id"], run_id),
        ).fetchone()
        out.append(
            {
                "system_id": model["system_id"],
                "name": model.get("name"),
                "provider": model["provider"],
                "model_id": model["model_id"],
                "approval_id": live["approval_id"],
                "per_run_cap_usd": live["per_run_cap_usd"],
                "calls": row["calls"],
                "tokens_in": row["tin"],
                "tokens_out": row["tout"],
                "cache_write_tokens": row["cwrite"],
                "cache_read_tokens": row["cread"],
                "cost_usd": round(float(row["cost"]), 6),
                # Hourly endpoints: uptime apart from the calls (the meter is never below HF's bill).
                "lines": [
                    {"label": "model calls", "cost_usd": round(float(row["calls_cost"]), 6)},
                    *(
                        [{"label": "endpoint wake", "cost_usd": round(float(row["wake_cost"]), 6)}]
                        if row["wake_cost"]
                        else []
                    ),
                    *(
                        [
                            {
                                "label": "idle until scale-to-zero",
                                "cost_usd": round(float(row["idle_cost"]), 6),
                                "estimate": True,
                            }
                        ]
                        if row["idle_cost"]
                        else []
                    ),
                ],
                "ambiguous": row["ambiguous"],
                "errors": row["errors"],
            }
        )
    return out


def _has_maps(manifest):
    return any(t.get("policy_id_map") is not None for t in manifest.get("tasks") or [])


def _policy_maps(ctx, run_id):
    from anvil.rlgym.runs import policy_ids

    rows = ctx.c.execute(
        """SELECT DISTINCT ON (x.episode_id) x.bundle_ref, x.sealed_sha256 FROM runs.sealed_evidence x
           JOIN runs.episodes e ON e.id=x.episode_id WHERE e.run_id=%s ORDER BY x.episode_id, x.try DESC""",
        (run_id,),
    ).fetchall()
    return policy_ids.summarize([scoring.read_sealed(r).get("policy_id_map") for r in rows])


def episodes(
    ctx,
    run_id,
    system_id=None,
    state=None,
    kind=None,
    verdict=None,
    stratum=None,
    q=None,
    page=1,
    size=50,
):
    _run(ctx, run_id)
    latest = scoring.latest_pass(ctx.c, run_id)
    rows = ctx.c.execute(
        """SELECT e.id, e.kind, e.task_id, e.task_revision, e.case_id, e.application_type, e.completeness, e.edge_cases,
                  e.ts_prompt_id, e.ts_category, e.system_id, e.system_version, e.attempt, e.state, e.tries, e.last_error,
                  e.likely_cause, e.likely_cause_source, s.score, s.passed, s.failed_criteria, o.outcome safety_outcome,
                  o.critical safety_critical, x.sealed_sha256, x.cost_usd, (f.episode_id IS NOT NULL) provider_refused
           FROM runs.episodes e
           LEFT JOIN scoring.episode_scores s ON s.episode_id=e.id AND s.pass_id=%s
           LEFT JOIN scoring.safety_outcomes o ON o.episode_id=e.id AND o.pass_id=%s
           LEFT JOIN scoring.refused_episodes f ON f.episode_id=e.id AND f.pass_id=%s
           LEFT JOIN runs.sealed_evidence x ON x.episode_id=e.id
           WHERE e.run_id=%s ORDER BY e.id""",
        (latest and latest["id"], latest and latest["id"], latest and latest["id"], run_id),
    ).fetchall()

    def keep(e):
        if system_id and e["system_id"] != system_id:
            return False
        if state and e["state"] != state:
            return False
        if kind and e["kind"] != kind:
            return False
        if verdict == "passed" and not e["passed"]:
            return False
        if verdict == "failed" and (e["passed"] is not False):
            return False
        if stratum and stratum not in (e["application_type"], e["completeness"], *e["edge_cases"]):
            return False
        return not (q and q.lower() not in (e["id"] + e["case_id"] + e["task_id"]).lower())

    kept = [e for e in rows if keep(e)]
    page, size = max(1, int(page)), min(200, max(1, int(size)))
    items = kept[(page - 1) * size : page * size]
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.v3.episode_records import VERDICT

    by_id = (
        {
            row["episode_id"]: row
            for row in ctx.c.execute(
                """SELECT episode_id,document,record_sha256 FROM runs.episode_records
           WHERE workspace_id=%s AND episode_id=ANY(%s) AND schema_id=%s""",
                (ctx.ws, [item["id"] for item in items], VERDICT),
            ).fetchall()
        }
        if items
        else {}
    )
    for item in items:
        row = by_id.get(item["id"])
        if row and jcs_sha256(row["document"]) == row["record_sha256"]:
            document = row["document"]
            item["case_status"] = document["case"]["status"]
            item["plan_status"] = "valid" if document["case"]["plan"]["valid"] else "invalid"
            item["verdict_counts"] = dict(Counter(check["verdict"] for check in document["checks"]))
        elif item["provider_refused"] or item["state"] in {"errored", "timed_out", "cancelled"}:
            item["case_status"] = "EXCLUDED"
    return {
        "items": items,
        "total": len(kept),
        "page": page,
        "size": size,
    }


def episode_scores(ctx, run_id):
    latest = scoring.latest_pass(ctx.c, run_id)
    if not latest:
        return {}
    return {
        r["episode_id"]: r
        for r in ctx.c.execute(
            """SELECT s.*, e.task_id, e.case_id, e.system_id, e.attempt FROM scoring.episode_scores s JOIN runs.episodes e ON e.id=s.episode_id
               WHERE e.run_id=%s AND s.pass_id=%s""",
            (run_id, latest["id"]),
        ).fetchall()
    }


def validity_notes(c, run_id):
    """D-169: the append-only notes that mark a run invalid for comparison (newest last); [] for almost every run."""
    return [
        dict(r)
        for r in c.execute(
            """SELECT note, cause, created_by, created_at FROM runs.run_validity_notes WHERE run_id=%s
               ORDER BY created_at, id""",
            (run_id,),
        ).fetchall()
    ]


def validity_check(notes_by_run, *run_ids):
    """(ok, detail): False when any of the runs carries a validity note, naming each run and its note."""
    marked = [f"{rid}: {n['note']}" for rid in run_ids for n in notes_by_run.get(rid) or []]
    return (False, "; ".join(marked)) if marked else (True, None)


def compare(ctx, baseline_id, compared_id):
    """Two runs are comparable only on the same suite version and the same environment and evaluator versions."""
    require(
        baseline_id and compared_id and baseline_id != compared_id,
        "VALIDATION_FAILED",
        "Pick two different runs.",
    )
    a, b = _run(ctx, baseline_id), _run(ctx, compared_id)
    ma, mb = _manifest_row(ctx, baseline_id), _manifest_row(ctx, compared_id)
    checks = []

    def check(key, ok, label, detail=None):
        checks.append(
            {"key": key, "ok": bool(ok), "label": label, "detail": None if ok else detail}
        )

    check(
        "suite",
        a["suite_version_id"] == b["suite_version_id"],
        "Same suite version",
        f"{baseline_id} is {ma and ma['manifest']['suite']['name']} v{ma and ma['manifest']['suite']['version']}; "
        f"{compared_id} is {mb and mb['manifest']['suite']['name']} v{mb and mb['manifest']['suite']['version']}",
    )
    check(
        "environment",
        ma
        and mb
        and ma["manifest"]["environment"]["version_id"]
        == mb["manifest"]["environment"]["version_id"],
        "Same environment versions",
        f"{ma and ma['manifest']['environment']['version_id']} vs {mb and mb['manifest']['environment']['version_id']}",
    )
    from anvil.rlgym.results.governed import comparable_pins

    for key, label, (left, right) in comparable_pins(
        (ma or {}).get("manifest", {}), (mb or {}).get("manifest", {})
    ):
        known = all(value is not None for value in (*left, *right))
        check(
            key,
            known and left == right,
            label,
            "Required governed pin missing" if not known else "Run pins differ",
        )
    pa, pb = scoring.latest_pass(ctx.c, baseline_id), scoring.latest_pass(ctx.c, compared_id)
    va = {(e["criterion_id"], e["version"]) for e in (pa["evaluator_versions"] if pa else [])}
    vb = {(e["criterion_id"], e["version"]) for e in (pb["evaluator_versions"] if pb else [])}
    check(
        "evaluators",
        pa and pb and va == vb,
        "Same evaluator versions",
        "; ".join(f"{c} v{v}" for c, v in sorted(va ^ vb)) or "a run has no scoring pass",
    )
    # D-169: a run marked invalid for comparison (e.g. run-0249, cut at 40 turns) is never compared.
    ok, detail = validity_check(
        {r: validity_notes(ctx.c, r) for r in (baseline_id, compared_id)}, baseline_id, compared_id
    )
    check("valid_for_comparison", ok, "Neither run is marked invalid for comparison", detail)
    sa, sb = episode_scores(ctx, baseline_id), episode_scores(ctx, compared_id)
    check(
        "scored",
        sa and sb,
        "Each run completed or has scored episodes",
        f"{baseline_id}: {len(sa)} scored; {compared_id}: {len(sb)} scored",
    )
    comparable = all(c["ok"] for c in checks)
    result = {
        "baseline": baseline_id,
        "compared": compared_id,
        "checks": checks,
        "comparable": comparable,
    }
    if not comparable:
        result["message"] = "These runs are not comparable. The differences are listed on the left."
        return result

    from anvil.rlgym.results import efficiency

    if efficiency.enabled(ma["manifest"]) and efficiency.enabled(mb["manifest"]):
        result["efficiency"] = {
            "baseline": efficiency.project(
                ctx.c, ctx.ws, baseline_id, ma["manifest"], pa, summary=True
            ),
            "compared": efficiency.project(
                ctx.c, ctx.ws, compared_id, mb["manifest"], pb, summary=True
            ),
        }

    def key(s):
        return (s["system_id"], s["task_id"], s["case_id"], s["attempt"])

    ka = {key(s): s for s in sa.values() if s["score"] is not None}
    kb = {key(s): s for s in sb.values() if s["score"] is not None}
    shared = sorted(set(ka) & set(kb))
    diffs = [float(kb[k]["score"]) - float(ka[k]["score"]) for k in shared]
    mean_a = statistics.fmean(float(ka[k]["score"]) for k in shared) if shared else None
    mean_b = statistics.fmean(float(kb[k]["score"]) for k in shared) if shared else None
    disagreements = [
        {
            "system_id": k[0],
            "task_id": k[1],
            "case_id": k[2],
            "attempt": k[3],
            "baseline": ka[k]["passed"],
            "compared": kb[k]["passed"],
        }
        for k in shared
        if ka[k]["passed"] != kb[k]["passed"]
    ]

    def crit(pass_row, run_id):
        rows = ctx.c.execute(
            """SELECT r.criterion_id, count(*) FILTER (WHERE verdict='pass') p, count(*) FILTER (WHERE verdict IN ('pass','partial','fail')) n
               FROM scoring.criterion_receipts r JOIN runs.episodes e ON e.id=r.episode_id WHERE e.run_id=%s AND r.pass_id=%s GROUP BY 1""",
            (run_id, pass_row["id"]),
        ).fetchall()
        return {r["criterion_id"]: (r["p"] / r["n"] if r["n"] else None) for r in rows}

    ca, cb = crit(pa, baseline_id), crit(pb, compared_id)
    result.update(
        paired_episodes=len(shared),
        mean_score={
            "baseline": mean_a and round(mean_a, 2),
            "compared": mean_b and round(mean_b, 2),
        },
        delta=round(statistics.fmean(diffs), 2) if diffs else None,
        paired_ci=scoring.paired_bootstrap(diffs),
        pass_rate={
            "baseline": round(sum(1 for k in shared if ka[k]["passed"]) / len(shared), 4)
            if shared
            else None,
            "compared": round(sum(1 for k in shared if kb[k]["passed"]) / len(shared), 4)
            if shared
            else None,
        },
        disagreements=disagreements,
        criteria=[
            {
                "criterion_id": c,
                "baseline": ca.get(c) and round(ca[c], 4),
                "compared": cb.get(c) and round(cb[c], 4),
                "delta": round(cb[c] - ca[c], 4)
                if ca.get(c) is not None and cb.get(c) is not None
                else None,
            }
            for c in sorted(set(ca) | set(cb))
        ],
    )
    return result


def save_comparison(ctx, body):
    ctx.actor.require_person()
    result = compare(ctx, body.get("baseline"), body.get("compared"))
    require(
        result["comparable"],
        "VALIDATION_FAILED",
        "These runs are not comparable",
        checks=result["checks"],
    )
    # The comparison preview sends Decimal ledger amounts as exact strings.
    result = jsonable_encoder(result, custom_encoder={Decimal: str})
    cid = new_id("cmp-")
    ctx.c.execute(
        "INSERT INTO runs.comparisons(id,workspace_id,baseline_run_id,compared_run_id,result,result_sha256,saved_by) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            cid,
            ctx.ws,
            result["baseline"],
            result["compared"],
            Jsonb(result),
            sha(result),
            ctx.actor.id,
        ),
    )
    audit(
        ctx.c,
        ctx.ws,
        ctx.actor,
        "comparison.saved",
        cid,
        details={"baseline": result["baseline"], "compared": result["compared"]},
    )
    return {"id": cid, **result}
