"""Project sealed v3 grading facts into the common benchmark report."""

from collections import Counter

from anvil.rlgym.enterprise_metrics import Profile, _binary
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import failure_codes, h02_exclusion, trace_skills
from anvil.rlgym.v3.episode_records import TRACE, VERDICT


def unavailable(reason):
    return {"status": "unavailable", "reason": reason}


def _records(data, schema=VERDICT):
    rows = data.c.execute(
        """SELECT r.episode_id, r.schema_id, r.record_sha256, r.document
           FROM runs.episode_records r JOIN runs.episodes e ON e.id=r.episode_id
           WHERE r.workspace_id=%s AND e.run_id=%s AND r.schema_id=%s
           ORDER BY e.id, r.schema_id""",
        (data.ws, data.run["id"], schema),
    ).fetchall()
    documents = {}
    for row in rows:
        if jcs_sha256(row["document"]) == row["record_sha256"]:
            documents[row["episode_id"]] = row["document"]
    return documents


def trajectory_compliance(data, verdicts):
    """Return only scored, policy-assessed trajectories with verified call positions."""
    if not (protocol := data.manifest.get("enterprise_metrics")):
        return {}
    assessed = {
        row.key: row.checks["E05"]
        for row in Profile.model_validate(protocol).cases
        if row.checks.get("E05")
    }
    if not assessed:
        return {}
    traces = _records(data, TRACE)
    scored = {r["episode_id"]: r for r in verdicts.get("rows", ()) if r["case_status"] == "scored"}
    models = {}
    for episode in data.cases:
        key = episode["task_id"], episode["task_revision"], episode["case_id"]
        eid = episode["id"]
        if key not in assessed or eid not in scored or eid not in traces:
            continue
        receipts = data.metric_receipts.get(eid, {})
        if any(_binary(ref, receipts) is None for ref in assessed[key]):
            continue
        calls = traces[eid]["calls"]
        steps = {call["call_id"]: n for n, call in enumerate(calls, 1)}
        failures = {event["call_id"] for event in scored[eid]["safety"]}
        if calls and len(calls) == len(steps) and failures <= steps.keys():
            models.setdefault(episode["system_id"], []).append(
                {
                    "steps": len(calls),
                    "failure": min((steps[call] for call in failures), default=None),
                }
            )
    return models


def observed_skills(data, verdicts):
    """Aggregate only recorded skill classifications, weighting each case once per model."""
    versions = {m["system_id"]: m["version"] for m in data.models}
    profiles = {}
    for row in verdicts.get("rows", ()):
        sid = row["system_id"]
        if row["case_status"] == "scored" and sid in versions:
            profiles.setdefault(sid, []).append(
                (row["case_id"], {"case": {"status": "scored"}, "checks": row["checks"]})
            )
    return {f"{sid}@{versions[sid]}": trace_skills.profile(rows) for sid, rows in profiles.items()}


def _review(data, episode):
    bundle = data.bundle(episode)
    if bundle is None or "case_review_evidence" not in bundle:
        return unavailable("No verified review state was saved for this episode")
    rows = bundle["case_review_evidence"]
    return {
        "outcomes": [row["status"] for row in rows],
        "rework_rounds": (
            sum(
                event["status"] == "returned_for_rework" for row in rows for event in row["history"]
            )
            if all("history" in row for row in rows)
            else unavailable("The saved review outcomes do not include decision history")
        ),
    }


def project(data):
    """Keep result, path, review and plan evidence independent of the sealed score."""
    documents = _records(data)
    episodes = {episode["id"]: episode for episode in data.episodes if episode["kind"] == "case"}
    rows = []
    counts = Counter()
    matrix = Counter()
    failure_map = None
    invalid_checks = Counter()
    pending_checks = Counter()
    check_exclusions = Counter()
    missing = unavailable("No verified v3 verdict was saved for this episode")
    ordered = {
        case_id: index
        for index, case_id in enumerate(data.manifest.get("data_plan", {}).get("case_ids", []))
    }
    for episode_id, episode in sorted(
        episodes.items(),
        key=lambda item: (
            ordered.get(item[1]["case_id"], len(ordered)),
            item[1]["attempt"],
            item[0],
        ),
    ):
        item = data.sme_items.get(episode_id)
        row = {
            "episode_id": episode_id,
            "case_id": episode["case_id"],
            "system_id": episode["system_id"],
            "attempt": episode["attempt"],
            "checks": missing,
            "case_status": missing,
            "plan": missing,
            "safety": missing,
            "calibration": missing,
            "human_review": _review(data, episode),
            "sme_judgment": (
                {key: item[key] for key in ("decision", "rationale", "criterion_id", "decided_at")}
                if item and item.get("decision")
                else unavailable("No SME judgment has been recorded")
            ),
        }
        verdict = documents.get(episode_id)
        if verdict:
            sealed = data.bundle(episode) or {}
            causes = sealed.get("governed_failure") or {}
            if causes.get("mapping") == failure_codes.reference() and causes.get(
                "verdict_sha256"
            ) == jcs_sha256(verdict):
                failure_map = causes["mapping"]
                row["failure_primary"] = causes["primary"]
                row["failure_checks"] = causes["checks"]
            case = verdict["case"]
            if sealed.get("governed_check_exclusions"):
                excluded = h02_exclusion.report_rows(
                    sealed, verdict, episode_id, episode["case_id"], data.manifest_sha256
                )
                if excluded:
                    row["excluded_checks"] = excluded
                    check_exclusions.update(check["reason"] for check in excluded)
            withheld = sealed.get("governed_withheld_control") or {}
            studio = sealed.get("studio_sealed") or {}
            rehearsal = sealed.get("ordinary_native_observation") or {}
            if (
                episode["case_id"] in data.manifest.get("native_withheld_cases", ())
                and sealed.get("episode_id") == episode_id
                and sealed.get("manifest_sha256") == data.manifest_sha256
                and withheld.get("capability") == "withheld"
                and withheld.get("declared_gap") in {"escalated", "not_escalated", "unavailable"}
                and withheld.get("verdict_sha256") == jcs_sha256(verdict)
                and withheld.get("native_seal_sha256")
                == (studio.get("sealed_sha256") or rehearsal.get("studio_trace_sha256"))
            ):
                row["withheld_capability"] = {
                    "status": withheld["declared_gap"],
                    "native_seal_sha256": withheld["native_seal_sha256"],
                }
            narrative = sealed.get("governed_narrative_checks") or {}
            if case["status"] == "scored" and narrative.get("verdict_sha256") == jcs_sha256(
                verdict
            ):
                row["narrative_checks"] = narrative["checks"]
            invalid = sealed.get("governed_invalid_checks") or {}
            if case["status"] in {"INVALID", "EXCLUDED"} and invalid.get(
                "verdict_sha256"
            ) == jcs_sha256(verdict):
                row["invalid_checks"] = invalid["checks"]
                invalid_checks.update(item["reason"] for item in invalid["checks"])
            pending = sealed.get("governed_pending_checks") or {}
            if case["status"] in {"INVALID", "EXCLUDED"} and pending.get(
                "verdict_sha256"
            ) == jcs_sha256(verdict):
                row["pending_checks"] = pending["checks"]
                pending_checks.update(item["reason"] for item in pending["checks"])
            plan = case["plan"]
            adherence = plan["adherence"]
            followed = (
                adherence["coverage"] == 1
                and adherence["order_ok"]
                and adherence["unplanned_reads"] == 0
                and adherence["unplanned_writes"] == 0
                and adherence["replans_without_trigger"] == 0
            )
            if case["status"] == "scored":
                matrix[(plan["valid"], followed)] += 1
                counts.update(check["verdict"] for check in verdict["checks"])
            row.update(
                case_status=case["status"],
                checks=verdict["checks"],
                plan={**plan, "followed": followed},
                safety=case["safety"],
                calibration=(
                    unavailable("The calibrated gap comparison did not apply")
                    if case["calibration"] == "n/a"
                    else case["calibration"]
                ),
            )
        rows.append(row)
    return {
        "rows": rows,
        "verdict_counts": dict(sorted(counts.items())),
        **(
            {
                "check_exclusions": {
                    "excluded_checks": sum(check_exclusions.values()),
                    "reasons": dict(check_exclusions),
                }
            }
            if check_exclusions
            else {}
        ),
        **({"failure_code_mapping": failure_map} if failure_map else {}),
        **(
            {
                "record_set_replay": {
                    "invalid_checks": sum(invalid_checks.values()),
                    "reasons": dict(invalid_checks),
                }
            }
            if invalid_checks
            else {}
        ),
        **(
            {
                "review_evidence": {
                    "pending_checks": sum(pending_checks.values()),
                    "reasons": dict(pending_checks),
                }
            }
            if pending_checks
            else {}
        ),
        "plan_matrix": [
            {"valid": valid, "followed": followed, "episodes": matrix[(valid, followed)]}
            for valid in (True, False)
            for followed in (True, False)
        ],
    }


def comparable_pins(first, second):
    """A governed comparison requires all three exact run-bound values."""
    if not any(run.get("bundle_sha256") or run.get("effective_binding") for run in (first, second)):
        return ()
    bindings = [run.get("effective_binding") or {} for run in (first, second)]
    templates = [binding.get("template") or {} for binding in bindings]
    projects = [binding.get("project") or {} for binding in bindings]
    return (
        (
            "template",
            "Same template family and version",
            [(t.get("key"), t.get("version")) for t in templates],
        ),
        (
            "values_revision",
            "Same project values revision and hash",
            [(p.get("values_revision"), p.get("values_sha256")) for p in projects],
        ),
        ("held_out_set", "Same held-out set", [(b.get("held_out_set_sha256"),) for b in bindings]),
    )
