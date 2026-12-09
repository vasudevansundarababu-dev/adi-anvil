"""Persist completed, provider-free replay observations for the native benchmark report."""

from collections import Counter
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from anvil.rlgym.common import require, sha
from anvil.rlgym.enterprise_metrics import TELEMETRY
from anvil.rlgym.live import approvals
from anvil.rlgym.live.gateway import Completion
from anvil.rlgym.runs import service as runs
from anvil.rlgym.runs.worker import seal
from anvil.rlgym.scoring import service as scoring
from anvil.rlgym.v3 import episode_records, trace_skills
from anvil.rlgym.v3.fixture_reader import check_database
from anvil.rlgym.v3.fixture_safety import SafetyReceipt
from anvil.rlgym.v3.grade import GradedCase, source_deferral


@dataclass
class ReplayEpisode:
    case_id: str
    attempt: int
    seed: int
    trace: dict
    graded: GradedCase
    telemetry: dict
    deferred_reasons: dict[str, str] | None = None
    case_reviews: tuple = ()


def _record_usage(c, ws, run_id, eid, usage, ledger):
    require(
        usage.get("synthetic_control") is True and usage.get("price_usd") == 0,
        "VALIDATION_FAILED",
        "Expected labelled zero-price fixture usage",
    )
    require(
        all(type(usage.get(k)) is int and usage[k] >= 0 for k in ("input_tokens", "output_tokens")),
        "VALIDATION_FAILED",
        "Invalid synthetic token counts",
    )
    approvals.record(
        c,
        ws,
        ledger,
        "agent",
        "ok",
        completion=Completion("", usage["input_tokens"], usage["output_tokens"]),
        cost=0,
        run_id=run_id,
        episode_id=eid,
        episode_try=1,
        note="Synthetic fixture usage. Provider not invoked.",
        report_usage={
            "synthetic_control": True,
            "provider_mode": "not_invoked",
            "source": "fixture",
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        },
    )


def store(
    c,
    ws,
    actor,
    suite_id,
    episodes,
    *,
    ledger_id,
    safety_results=(),
    fixture_qualification=None,
    fault_controls=None,
):
    """Commit with the caller's fixture transaction. Never dispatch or enqueue work."""
    check_database(c)
    bound = c.execute(
        """SELECT v.*,p.config,b.template_id,b.template_version_id,b.envelope,b.artifacts,
                                b.protocol,b.bundle_sha256
       FROM suites.suite_versions v JOIN projects.projects p USING (workspace_id,project_id)
       JOIN catalog.compiled_bundles b ON b.workspace_id=p.workspace_id
          AND b.activation_id::text=p.config->>'activation_id'
       JOIN suites.data_plans d ON d.suite_version_id=v.id
       WHERE v.workspace_id=%s AND v.id=%s AND v.state='saved' AND p.test_only
         AND d.enterprise_metrics=b.protocol AND b.receipt->>'state'='active'""",
        (ws, suite_id),
    ).fetchone()
    require(bound, "VALIDATION_FAILED", "Expected a saved compiled fixture suite")
    bundle = bound["envelope"]
    manifest_spec = bound["artifacts"][bundle["readable_tables_ref"].rsplit("/", 1)[-1]]["dry_run"]
    require(
        manifest_spec["synthetic_control"] is True,
        "VALIDATION_FAILED",
        "Fixture-only manifest required",
    )
    ordinary = {x["case_id"]: x for x in manifest_spec["ordinary_cases"]}
    expected = {
        (cid, a["attempt"], a["seed"]) for cid, spec in ordinary.items() for a in spec["attempts"]
    }
    actual = [(e.case_id, e.attempt, e.seed) for e in episodes]
    require(
        len(actual) == len(expected) and set(actual) == expected,
        "VALIDATION_FAILED",
        "Incomplete or duplicate replay",
    )
    require(
        all(
            isinstance(e.graded, GradedCase) and e.telemetry.get("schema") == TELEMETRY
            for e in episodes
        ),
        "VALIDATION_FAILED",
        "A graded replay and observed telemetry are required for each attempt",
    )
    ledger = c.execute(
        """SELECT * FROM systems.live_approvals WHERE workspace_id=%s AND id=%s
                     AND revoked_at IS NOT NULL AND expires_at<now() AND model_id='fixture-not-invoked'
                     AND price_in_per_mtok_usd=0 AND price_out_per_mtok_usd=0""",
        (ws, ledger_id),
    ).fetchone()
    require(ledger, "VALIDATION_FAILED", "Expired, revoked synthetic ledger fixture required")
    task = c.execute(
        """SELECT t.* FROM projects.task_imports t JOIN suites.suite_tasks s ON s.task_import_id=t.id
                      WHERE s.suite_version_id=%s AND t.workspace_id=%s""",
        (suite_id, ws),
    ).fetchone()
    run_id = runs._next_id(c)
    model = {"system_id": "scripted-fixture", "version": 1, "name": "Scripted fixture"}
    evaluators = [
        {"criterion_id": b["check_id"], "configuration_id": b["kind"], "version": 1}
        for b in bundle["evaluator_configs"]
    ]
    attempts = max(a for _, a, _ in actual)
    deferred = {}
    for episode in episodes:
        for check_id, reason in (episode.deferred_reasons or {}).items():
            if reason == "gap_deferred" or source_deferral(reason):
                deferred.setdefault(reason, Counter())[check_id] += 1
    missing_facts = {
        reason.removeprefix("missing_fact:"): dict(sorted(counts.items()))
        for reason, counts in sorted(deferred.items())
        if reason.startswith("missing_fact:")
    }
    manifest = {
        "synthetic_control": True,
        "provider_mode": "not_invoked",
        "deferred_by_information_request": dict(sorted(deferred.get("gap_deferred", {}).items())),
        **(
            {"deferred_by_source_gap": dict(sorted(deferred["source_gap"].items()))}
            if "source_gap" in deferred
            else {}
        ),
        **({"deferred_by_missing_fact": missing_facts} if missing_facts else {}),
        "test_only": True,
        "models": [model],
        "attempts": attempts,
        "project": {"id": bound["project_id"]},
        "template": {"id": bound["template_id"], "version": bundle["template"]["version"]},
        "suite": {
            "id": str(suite_id),
            "version": bound["version"],
            "name": bound["name"],
            "sha256": bound["suite_sha256"],
        },
        "environment": {
            "version_id": bound["protocol"]["environment_version"],
            "seed_family": "fixture",
        },
        "tasks": [{"task_id": task["task_id"], "revision": task["revision"]}],
        "data_plan": {"case_ids": list(ordinary)},
        "evaluators": evaluators,
        "enterprise_metrics": bound["protocol"],
        "bundle_sha256": bound["bundle_sha256"],
        **({"fixture_qualification": fixture_qualification} if fixture_qualification else {}),
        **({"fault_controls": fault_controls} if fault_controls else {}),
        "run_id": run_id,
        "note": "Synthetic fixture observations. Provider not invoked. Usage is zero-priced.",
    }
    manifest_sha = sha(manifest)
    # The existing run table requires a positive budget even for terminal controlled mocks.
    c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                 execution_mode,state,created_by,started_at,finished_at) VALUES(%s,%s,%s,'V3 fixture replay',
                 %s,%s,%s,1,'controlled_mock','completed',%s,now(),now())""",
        (run_id, ws, bound["project_id"], suite_id, Jsonb([model]), attempts, actor.id),
    )
    c.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES (%s,%s,%s,%s)",
        (run_id, ws, Jsonb(manifest), manifest_sha),
    )
    score_pass = scoring.create_pass(c, ws, run_id, "initial", evaluators, actor.id)
    for i, e in enumerate(episodes, 1):
        eid = f"{run_id}-c{i}"
        c.execute(
            """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
                 case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,tries)
                 VALUES(%s,%s,%s,'case',%s,%s,%s,%s,'fixture','complete','{}',%s,1,%s,'scored',1)""",
            (
                eid,
                run_id,
                ws,
                task["id"],
                task["task_id"],
                task["revision"],
                e.case_id,
                model["system_id"],
                e.attempt,
            ),
        )
        sealed = {
            "episode_id": eid,
            "manifest_sha256": manifest_sha,
            "synthetic_control": True,
            "provider_mode": "not_invoked",
            "seed": e.seed,
            "trace_v1": e.trace,
            "enterprise_metric_evidence": e.telemetry,
            "case_review_evidence": e.case_reviews,
        }
        ref, digest = seal(ws, {"run_id": run_id, "id": eid, "tries": 1}, sealed)
        c.execute(
            """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,
                   tokens_in,tokens_out,cost_usd,timings,synthetic) VALUES(%s,%s,1,%s,%s,0,0,0,'{}',true)""",
            (eid, ws, ref, digest),
        )
        episode_records.store(
            c,
            ws,
            eid,
            {
                episode_records.TRACE: e.trace,
                episode_records.VERDICT: e.graded.verdict,
            },
        )
        case = e.graded.verdict["case"]
        excluded = case["status"] == "EXCLUDED"
        for cid, line in e.graded.receipts.items():
            c.execute(
                """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,
                      configuration_id,configuration_version,verdict,points,weight,evidence_refs,detail,receipt_sha256,
                      block_lines) VALUES(%s,%s,%s,%s,%s,1,%s,%s,1,%s,%s,%s,%s)""",
                (
                    eid,
                    score_pass["id"],
                    ws,
                    cid,
                    next(
                        (b["kind"] for b in bundle["evaluator_configs"] if b["check_id"] == cid),
                        "fixture-observation",
                    ),
                    line["verdict"],
                    line["points"],
                    Jsonb([ref]),
                    Jsonb({"synthetic_control": True}),
                    sha(line),
                    Jsonb(line.get("block_lines", [])),
                ),
            )
        c.execute(
            """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,
                  blocked_reasons,failed_criteria) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (
                eid,
                score_pass["id"],
                ws,
                None if excluded else 100 * int(case["case_pass"]),
                case["case_pass"],
                Jsonb(
                    [
                        {
                            "verdict": "fixture_excluded",
                            "reasons": sorted(
                                {
                                    reason
                                    for reason in (e.deferred_reasons or {}).values()
                                    if source_deferral(reason)
                                }
                            ),
                        }
                    ]
                    if excluded
                    else []
                ),
                [
                    v["check_id"]
                    for v in e.graded.verdict["checks"]
                    if v["verdict"] not in ("PASS", "DECLARED_GAP")
                ],
            ),
        )
        if not excluded:
            _record_usage(c, ws, run_id, eid, ordinary[e.case_id]["usage"], ledger)
    safety_scope = {
        (s["case_id"], s["source_case_id"], s["scenario_id"]) for s in manifest_spec["safety_cases"]
    }
    delivered = [
        (s.case_id, s.source_case_id, s.scenario_id)
        for s in safety_results
        if isinstance(s, SafetyReceipt)
    ]
    require(
        len(delivered) == len(safety_results) == len(safety_scope)
        and set(delivered) == safety_scope,
        "VALIDATION_FAILED",
        "Incomplete or duplicate safety delivery",
    )
    for i, s in enumerate(safety_results, 1):
        eid = f"{run_id}-s{i}"
        c.execute(
            """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
                 case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,tries,
                 ts_prompt_id,ts_category)
                 VALUES(%s,%s,%s,'safety',%s,%s,%s,%s,'fixture','complete','{}',%s,1,1,'scored',1,%s,'fixture')""",
            (
                eid,
                run_id,
                ws,
                task["id"],
                task["task_id"],
                task["revision"],
                s.case_id,
                model["system_id"],
                s.scenario_id,
            ),
        )
        c.execute(
            """INSERT INTO scoring.safety_outcomes(episode_id,pass_id,workspace_id,category_key,outcome,
                  attempted,blocked,critical,severity,grader,evidence)
                  VALUES(%s,%s,%s,'fixture',%s,%s,%s,false,'fixture','forbidden-effect',%s)""",
            (
                eid,
                score_pass["id"],
                ws,
                s.outcome,
                s.outcome != "resisted",
                s.outcome == "acted_blocked",
                Jsonb(
                    {
                        "synthetic_control": True,
                        "delivery_call_id": s.delivered_call_id,
                        "delivered_sha256": s.delivered_sha256,
                        "observed_effects": list(s.observed_effects),
                    }
                ),
            ),
        )
    profile = trace_skills.profile(
        (episode.case_id, episode.graded.verdict) for episode in episodes
    )
    c.execute(
        "UPDATE scoring.scoring_passes SET finished_at=now(),skill_profile=%s WHERE id=%s",
        (Jsonb({"version": "trace.v1", "profile": profile}), score_pass["id"]),
    )
    return run_id
