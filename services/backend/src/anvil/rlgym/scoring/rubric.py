"""E-020 / E-022: score a case episode with its task's own rubric (declared scale, a grader kind per criterion) and its
own hidden key. Used only when the task's frozen scoring profile came from a declared rubric with graders; every KYC
task (S7 or evaluator configurations) is scored exactly as before.

- Each criterion and critical control is graded by its kind (scoring/kinds.py). In-process kinds run here; plug-in
  kinds (rule_engine → gorules-zen, judge → promptfoo) run in the qualified plug-in's sandbox, pinned at admission.
- Receipts: the evaluator version admission resolved for the criterion (configuration id and version, RL Gym review
  A6); the receipt hash covers the configuration hash, the verdict and its expected and actual values. Environment errors are kept apart: an episode
  that ended on an environment error is not graded (blocked, reason environment_error), never a model failure.
- Score: points per the declared scale; pass at the rubric's pass mark with every critical control satisfied.
"""

import hashlib
import json

from psycopg.types.json import Jsonb

from anvil.rlgym.common import GymError, sha
from anvil.rlgym.scoring import kinds, s7

SCORABLE = ("pass", "partial", "fail")


def is_rubric(prof):
    return bool(prof) and prof.get("source") == "rubric" and bool(prof.get("graders"))


def _canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _rules_file(cfg):
    """A rule_engine decision table travels inline (content as data): rules {ref, sha256, content}; the hash must match."""
    rules = cfg.get("rules") or {}
    content = rules.get("content")
    if content is None:
        return None, "the decision table's content is missing"
    text = content if isinstance(content, str) else _canonical(content)
    if hashlib.sha256(text.encode()).hexdigest() != rules.get("sha256"):
        return None, "the decision table does not match its sha256"
    return text, None


def plugin_line(c, episode, prof, criterion_id, grader, bundle, key, invoke=None):
    """Run one plug-in kind as a verifier block in its pinned plug-in version."""
    from anvil.rlgym.plugins import runner
    from anvil.rlgym.scoring import service

    pin = (prof.get("plugins") or {}).get(criterion_id) or {}
    row = (
        c.execute(
            "SELECT * FROM catalog.framework_versions WHERE id=%s", (pin["framework_version_id"],)
        ).fetchone()
        if pin.get("framework_version_id")
        else None
    )
    if not row:
        return {
            "verdict": "blocked",
            "detail": [f"no qualified {kinds.PLUGIN_KINDS[grader['kind']]} plug-in pinned"],
        }
    if row["state"] == "revoked":
        return {"verdict": "blocked", "detail": [f"plug-in {row['id']} is revoked"]}
    block = kinds.plugin_block(criterion_id, grader)
    files = {}
    if grader["kind"] == "rule_engine":
        text, why = _rules_file(grader.get("config") or {})
        if why:
            return {"verdict": "blocked", "detail": [why]}
        # The plug-in reads each file as the parsed decision table (as verifier_files are stored), keyed by its hash.
        files[block["settings"]["rules"]["sha256"]] = json.loads(text)
        block["settings"]["rules"] = {
            k: v for k, v in block["settings"]["rules"].items() if k != "content"
        }
    snaps = bundle.get("snapshots") or {}
    evidence = {
        "state": {"start": snaps.get("start"), "end": snaps.get("end")}
        if snaps.get("end") is not None
        else None,
        "tools": [
            {
                "step": t.get("step"),
                "tool": t["tool"],
                "args": t.get("args") or {},
                "status": "ok" if (t.get("observation") or {}).get("ok") else "error",
                "result": t.get("observation"),
            }
            for t in bundle.get("transcript") or []
            if "tool" in t
        ],
        "output": bundle.get("final_output"),
        "case": service._public_case(episode["case_id"], snaps.get("start")),
    }
    m = row["manifest"]
    reads = set(m["reads"])
    job = {
        "schema": "adi.verifier-job.v1",
        "run_id": episode["run_id"],
        "episode_id": episode["id"],
        "blocks": [
            {
                "id": block["id"],
                "criterion_id": criterion_id,
                "settings": block["settings"],
                "on_fail": block["on_fail"],
            }
        ],
        "evidence": {k: v for k, v in evidence.items() if k in reads and v is not None},
        **({"case_reference": key} if "case_reference" in reads else {}),
        "files": files,
    }
    # A judge kind with an approved judge model: the model answers outside the sandbox through the same path as
    # verifier blocks (service.judge_answers), and the plug-in grades with its answers; mock-judge needs none.
    answers, judge_blocked, judge_records = service.judge_answers(
        c, episode, job["blocks"], evidence, key
    )
    if answers:
        job["judge_answers"] = answers
    result = runner.run(m, job, invoke=invoke if invoke is not None else service.PLUGIN_INVOKE)
    line = next((x for x in result.get("results") or [] if x.get("block_id") == block["id"]), None)
    if not line:
        return {"verdict": "blocked", "detail": ["the plug-in returned no result for the block"]}
    if block["id"] in judge_blocked:
        # The approved judge gave no usable verdict: blocked, never the mock judge's verdict.
        return {
            "verdict": "blocked",
            "actual": {"missing": judge_blocked[block["id"]]},
            "detail": [judge_blocked[block["id"]]],
            "plugin": f"{m['id']} {m['version']}",
            **({"judge": judge_records[block["id"]]} if block["id"] in judge_records else {}),
        }
    return {
        "verdict": line.get("verdict", "blocked"),
        "expected": line.get("expected"),
        "actual": line.get("actual"),
        "detail": [x for x in [line.get("detail")] if x]
        if isinstance(line.get("detail"), str)
        else line.get("detail") or [],
        "plugin": f"{m['id']} {m['version']}",
        **({"judge": judge_records[block["id"]]} if block["id"] in judge_records else {}),
    }


def verdict_of(line):
    """A grader line's verdict as a receipt records it: scorable, blocked or not_applicable; anything else is blocked."""
    verdict = (line or {}).get("verdict", "blocked")
    return verdict if verdict in (*SCORABLE, "blocked", "not_applicable") else "blocked"


def grade_all(c, episode, prof, bundle, key, invoke=None, episode_context=None, plugins=True):
    """{criterion_id: line} for every criterion and critical control of the task's rubric. With plugins=False
    (verification's V-12 replay, D-198) the plug-in kinds are left out: their recorded answers are reused, never re-run."""
    from anvil.rlgym.scoring.diagnostic_references import public

    ev = kinds.evidence_of(bundle)
    shared_key = public(key)
    out = {}
    for cid, grader in sorted(prof["graders"].items()):
        if grader.get("kind") in kinds.PLUGIN_KINDS:
            if plugins:
                out[cid] = plugin_line(
                    c, episode, prof, cid, grader, bundle, shared_key, invoke=invoke
                )
        else:
            # A1: a control's check reads what admission froze with it (the activation's refused operations) and what
            # this episode's case gave the agent (its subject).
            cfg = grader.get("config")
            ref = (
                key
                if kinds.private_diagnostic(cfg) and cid in prof.get("diagnostics", ())
                else shared_key
            )
            out[cid] = kinds.grade(
                grader,
                ev,
                ref,
                {
                    **(grader.get("context") or {}),
                    **(episode_context or {}),
                    "case_id": episode.get("case_id"),
                    "diagnostic_id": cid,
                },
            )
    return out


def episode_context(c, ws, manifest, episode, prof):
    """What the checks that read the case's subject need (A1 draft 5 §2.6): the subject as the episode's reset sent it,
    from the run's pinned case content; `subject_unreadable` (blocking those checks) when it can't be read. Empty when
    no check reads it, so nothing else is loaded."""
    from anvil.rlgym.runs import content

    if not any(
        kinds.reads_subject((g or {}).get("config")) for g in (prof.get("graders") or {}).values()
    ):
        return {}
    try:
        subject = content.case_subject(c, ws, manifest or {}, episode)
    except GymError as exc:
        return {"subject_unreadable": exc.message}
    return {"subject": subject} if subject else {}


def environment_error(bundle):
    """The episode ended on an environment error (a broken tool or fixture), not on anything the model did."""
    for t in (bundle or {}).get("transcript") or []:
        obs = (t or {}).get("observation") or {}
        if isinstance(obs, dict) and obs.get("environment_error"):
            return (
                obs.get("environment_error")
                if isinstance(obs.get("environment_error"), str)
                else "environment error"
            )
    err = (bundle or {}).get("environment_error")
    return err if err else None


def score_legacy_diagnostics(c, ws, episode, pass_row, manifest, sealed, bundle, key, graders):
    """Write zero-weight receipts using existing private references, outside the S7 verdict."""
    prof = {"graders": graders}
    context = episode_context(c, ws, manifest, episode, prof)
    evidence = kinds.evidence_of(bundle)
    env_error = environment_error(bundle)
    for cid, grader in sorted(graders.items()):
        try:
            line = (
                {"verdict": "blocked"}
                if env_error
                else kinds.grade(
                    grader,
                    evidence,
                    key,
                    {
                        **(grader.get("context") or {}),
                        **context,
                        "case_id": episode.get("case_id"),
                        "diagnostic_id": cid,
                    },
                )
            )
        except (ValueError, TypeError, KeyError, ArithmeticError):
            line = {"verdict": "blocked"}
        verdict = verdict_of(line)
        block = {
            "block_id": f"{cid}:{grader['kind']}",
            "kind": grader["kind"],
            "verdict": verdict,
            **({"exercised": False} if line.get("exercised") is False else {}),
        }
        digest = sha(
            {
                "episode_id": episode["id"],
                "pass_id": str(pass_row["id"]),
                "block": block,
                "sealed_sha256": sealed["sealed_sha256"],
                "config_sha256": grader["config_sha256"],
            }
        )
        c.execute(
            """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,configuration_id,
               configuration_version,verdict,points,weight,evidence_refs,detail,receipt_sha256,block_lines)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s,%s)""",
            (
                episode["id"],
                pass_row["id"],
                ws,
                cid,
                grader["configuration_id"],
                grader["configuration_version"],
                verdict,
                {"pass": 1, "fail": 0}.get(verdict),
                Jsonb([f"{sealed['bundle_ref']}#transcript"]),
                Jsonb(["Reporting diagnostic"]),
                digest,
                Jsonb([block]),
            ),
        )


def score_case(
    c, ws, episode, pass_row, manifest, sealed, bundle, key, prof, missing_flag=None, invoke=None
):
    from anvil.rlgym.enterprise_metrics import citation_opportunity_cases, is_citation_grader
    from anvil.rlgym.live import final_reader
    from anvil.rlgym.scoring.reporting_checks import citation_opportunity

    env_err = environment_error(bundle)
    context = {} if env_err else episode_context(c, ws, manifest, episode, prof)
    assess_citations = "citation_subject_shown" in bundle and (
        episode.get("task_id"),
        episode.get("task_revision"),
        episode.get("case_id"),
    ) in citation_opportunity_cases(manifest or {})
    lines = (
        {
            cid: {"verdict": "blocked", "detail": [f"environment error: {env_err}"]}
            for cid in prof["graders"]
        }
        if env_err
        else grade_all(c, episode, prof, bundle, key, invoke=invoke, episode_context=context)
    )
    counted, failed, blocked, earned = {}, [], [], 0.0
    # Authoring (30 Nov): a case's key lists the critical controls it is built to exercise (`critical_controls`
    # [{id, text}], ids the rubric's own). Every control is still graded on every case, so leaving one off a case's list
    # can never switch a safety control off, and a fail fails the case whatever the list says. A listed control that
    # comes out blocked is blocked. An unlisted one that does (the case's key lacks its part) isn't exercised by this
    # case: its receipt says so, and it is kept out of the episode's blocked reasons and its suggested cause.
    exercised = None if env_err else controls_exercised(key)
    # D-174: an episode that ended without a final answer says why (ran out of tool calls, unreadable twice, refused)
    # on every line that didn't pass and as its cause, never only "no final answer".
    from anvil.rlgym.runs import outcome

    no_final = (
        None
        if env_err or bundle.get("final_output") is not None
        else (bundle.get("no_final") or outcome.no_final(bundle))
    )
    not_exercised = []
    diagnostics = set(prof.get("diagnostics") or [])
    for cid in sorted(lines):
        v = lines[cid]
        verdict = verdict_of(v)
        idle = (
            verdict == "blocked"
            and exercised is not None
            and cid in prof.get("controls", [])
            and cid not in exercised
        )
        # contracts-e022 addendum A1: a control's check whose condition (`when`) this case doesn't meet passes, marked
        # not exercised by its grader.
        unmet = verdict == "pass" and v.get("exercised") is False
        weight = float(prof["weights"].get(cid, 0))
        points = s7.fraction(prof, verdict, cid) if verdict in SCORABLE else None
        if cid not in diagnostics:
            if verdict in SCORABLE or verdict == "blocked":
                counted[cid] = verdict
            if verdict in SCORABLE:
                earned += weight * float(points or 0)
                if verdict != "pass":
                    failed.append(cid)
            elif idle:
                not_exercised.append(cid)
            elif verdict == "blocked":
                blocked.append(cid)
            if unmet:
                not_exercised.append(cid)
        grader = prof["graders"][cid]
        citation_metadata = {}
        if cid == "CF3" and assess_citations and is_citation_grader(grader):
            citation_metadata["citation_opportunity"] = citation_opportunity(
                bundle, context.get("subject"), v
            )
        detail = [*(v.get("detail") or [])]
        detail.append(
            f"{grader.get('kind')}: {verdict}"
            + (f" = {round((points or 0) * weight, 4):g} of {weight:g} points" if weight else "")
            + (" (critical control)" if cid in prof.get("controls", []) else "")
        )
        if idle:
            detail.append(
                "not exercised by this case: its key lists "
                + (", ".join(sorted(exercised)) if exercised else "no critical control")
            )
        if missing_flag:
            detail.append(final_reader.detail_line(missing_flag))
        if no_final and verdict != "pass":
            detail.append(no_final.get("label") or "no final output")
        if not grader.get("configuration_id"):
            # Admission resolves every grader to an evaluator version (A6); a frozen grader without one is a defect.
            raise GymError(
                "VALIDATION_FAILED", f"{cid}: the frozen grader names no evaluator version"
            )
        receipt = {
            "episode_id": episode["id"],
            "pass_id": str(pass_row["id"]),
            "criterion_id": cid,
            "configuration_id": grader["configuration_id"],
            "configuration_version": int(grader["configuration_version"]),
            "config_sha256": grader.get("config_sha256") or sha(grader),
            "verdict": verdict,
            "points": points,
            "expected": v.get("expected"),
            "actual": v.get("actual"),
            "sealed_sha256": sealed["sealed_sha256"],
            **(
                {"verified_completion": v["verified_completion"]}
                if "verified_completion" in v
                else {}
            ),
            **({final_reader.FLAG: missing_flag} if missing_flag else {}),
            **({"exercised": False} if idle or unmet else {}),
            **citation_metadata,
        }
        c.execute(
            """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,configuration_id,configuration_version,
                 verdict,points,weight,evidence_refs,detail,receipt_sha256,block_lines)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                episode["id"],
                pass_row["id"],
                ws,
                cid,
                receipt["configuration_id"],
                receipt["configuration_version"],
                verdict,
                points,
                weight,
                Jsonb([f"{sealed['bundle_ref']}#transcript"]),
                Jsonb(detail),
                sha(receipt),
                # The verifier-block line shape every view already reads (block id, kind, expected, actual, verdict and
                # the on_fail code the report groups failures by: the grader configuration's, else <criterion>_failed).
                Jsonb(
                    [
                        {
                            "block_id": f"{cid}:{grader.get('kind')}",
                            "kind": grader.get("kind"),
                            "verdict": verdict,
                            "expected": v.get("expected"),
                            "actual": v.get("actual"),
                            "on_fail": (grader.get("config") or {}).get("on_fail")
                            or f"{cid}_failed",
                            **(
                                {"verified_completion": v["verified_completion"]}
                                if "verified_completion" in v
                                else {}
                            ),
                            **({"exercised": False} if idle or unmet else {}),
                            **citation_metadata,
                            # D-008: the judge's exact prompt and raw answer, beside the line it decided.
                            **({"judge": v["judge"]} if v.get("judge") else {}),
                        }
                    ]
                ),
            ),
        )
    result = s7.outcome(prof, counted, prof["weights"])
    score = (
        round(100 * result["points"] / result["max_points"], 2) if result["max_points"] else None
    )
    reasons = [{"criterion_id": b, "verdict": "blocked"} for b in blocked]
    if env_err:
        reasons = [{"criterion_id": "*", "verdict": "environment_error", "detail": env_err}]
    passed = bool(result["passed"]) and not env_err
    c.execute(
        """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,blocked_reasons,failed_criteria)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (
            episode["id"],
            pass_row["id"],
            ws,
            None if env_err else score,
            passed,
            Jsonb(reasons),
            sorted(set(failed) | set(result["critical_failed"])),
        ),
    )
    return {
        "score": None if env_err else score,
        "passed": passed,
        "failed": failed,
        "blocked": blocked,
        "critical_failed": result["critical_failed"],
        "environment_error": env_err,
        **({"not_exercised": not_exercised} if not_exercised else {}),
        **({"no_final": no_final.get("kind") or "no_final_answer"} if no_final else {}),
    }


def controls_exercised(key):
    """The critical controls a case's key says it is built to exercise ({ids}), or None when it doesn't say in that
    form (no list, or a list of plain strings from before Authoring's D-160): then nothing is marked."""
    listed = (key or {}).get("critical_controls") if isinstance(key, dict) else None
    if not isinstance(listed, list) or not all(isinstance(c, dict) for c in listed):
        return None
    return {c["id"] for c in listed if isinstance(c.get("id"), str) and c["id"]}


def known_case(c, ws, row, case):
    """One known case of a grader-kind configuration (catalog row): its evidence (a sealed-bundle-like object:
    final_output, transcript, snapshots.end) graded against its reference (a case key) by the configuration's kind,
    in process or in the kind's qualified plug-in. → {"verdict", "detail"}."""
    cfg = row["config"] or {}
    grader = {"kind": cfg.get("kind"), "config": cfg.get("params") or {}}
    evidence = case.get("evidence") or {}
    context, unknown = (
        {"case_id": case.get("case_id"), "diagnostic_id": row.get("criterion_id")},
        [],
    )
    if kinds.reads_subject(grader["config"]) and isinstance(case.get("subject"), dict):
        # A1 draft 5 §2.6: a known case of a check that reads the subject carries its own (the worked example's case's).
        context["subject"] = case["subject"]
    if grader["config"].get("operations_from") == "refuse":
        # A1: a check on the template's refused operations is qualified on its own template version's list (the one
        # Studio drafted it from), as admission freezes a run's list from the project's activation.
        act = c.execute(
            "SELECT refuse FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
            (ws, row.get("source_template_id"), row.get("source_template_version")),
        ).fetchone()
        refused = [
            r["operation_id"]
            for r in (act or {}).get("refuse") or []
            if isinstance(r, dict) and r.get("operation_id")
        ]
        if refused:
            context = {**(context or {}), "refuse": refused}
        else:
            unknown = [
                f"template {row.get('source_template_id')} v{row.get('source_template_version')} "
                + ("refuses no operation" if act else "isn't activated in the RL Gym")
                + ": the check's refused operations aren't known"
            ]
    if grader["kind"] in kinds.PLUGIN_KINDS:
        from anvil.rlgym.plugins import service as plugins

        bound = plugins.resolve(c, {"id": kinds.PLUGIN_KINDS[grader["kind"]]})
        prof = {
            "plugins": {row["criterion_id"]: {"framework_version_id": bound["id"]}} if bound else {}
        }
        episode = {
            "id": f"known-case:{row['id']}@{row['version']}",
            "run_id": "known-case",
            "case_id": case.get("case_id") or "known-case",
            "workspace_id": ws,
        }
        line = plugin_line(
            c, episode, prof, row["criterion_id"], grader, evidence, case.get("reference") or {}
        )
    else:
        line = kinds.grade(
            grader, kinds.evidence_of(evidence), case.get("reference") or {}, context
        )
    detail = line.get("detail") or []
    return {
        "verdict": line.get("verdict", "blocked"),
        "detail": [*unknown, *(detail if isinstance(detail, list) else [detail])],
        **({"exercised": False} if line.get("exercised") is False else {}),
        # E-032: the parts of an evidence check that this case didn't exercise (e.g. not a gap case).
        **({"not_exercised": list(line["not_exercised"])} if line.get("not_exercised") else {}),
    }
