"""Judge calibration evidence for a V4 run report, read from saved pins, exams and verdicts."""

from collections import defaultdict
from datetime import UTC

from anvil.rlgym.judge.calibration_set import first_set_version
from anvil.rlgym.judge.families import JUDGE_FAMILIES, LABEL
from anvil.rlgym.suite_runs.grading import JUDGE
from anvil.rlgym.zen_grading.readiness import is_derived

# judge_document / ensure_version bind the points, prompt, models and threshold to the project and step.
VALIDITY = (
    "Calibrate again when a judged point's wording, the judge model, the pass mark, the judge prompt, "
    "the project or the step changes. Reuse the calibration across runs, evaluated models and data sets."
)


def _when(value):
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")


def _percent(value):
    return "Not recorded" if value is None else f"{value:.2%}".replace(".00%", "%")


def _model(record):
    return (
        f"{record['provider']} · {record['model']}"
        if record.get("provider") and record.get("model")
        else "Not recorded"
    )


def _activity(c, ws, run, step_rows, trace_entries, gradings, derived):
    """One judged part per episode, step and point ID, even when the rule applies to several parties."""
    decided, waiting, deferred = set(), set(), set()
    reviewers = {}
    judges = defaultdict(set)
    judge = run["judge"] or {}
    if derived:
        versions = judge.get("library_versions") or {}
        episode_ids = {(g["case_id"], g["attempt"]): str(g["episode_id"]) for g in gradings}
        for entry in trace_entries:
            episode = episode_ids[entry["case_id"], entry["attempt"]]
            deferred.update(
                (episode, gap["step"], gap["rule"]) for gap in entry.get("rules_not_scored", [])
            )
            for step in (entry.get("grade") or {}).get("steps", []):
                for result in step.get("guidance", []):
                    scorer = result.get("scored_by") or {}
                    verdicts = result.get("verdicts") or {}
                    settled = set(scorer.get("sme_settled", []))
                    if scorer.get("model"):
                        pin = versions.get(step["step"], {})
                        judges[scorer.get("judge_version_id") or pin.get("id")].add(_model(scorer))
                    for point in result["points"]:
                        rule = point["rule"]
                        key = (episode, step["step"], rule)
                        if rule not in settled:
                            target = decided if verdicts.get(rule) is not None else waiting
                            target.add(key)
        if trace_entries:
            reviewers = {
                row["id"]: row["decision"]
                for row in c.execute(
                    """SELECT i.id, i.decision FROM results.sme_review_items i
                       JOIN results.sme_review_batches b ON b.id=i.batch_id AND b.workspace_id=i.workspace_id
                       WHERE b.workspace_id=%s AND b.v4_run_id=%s AND b.sent_at IS NOT NULL
                         AND i.kind='judged_point'""",
                    (ws, run["id"]),
                ).fetchall()
            }
    else:
        versions = judge.get("versions") or {}
        for step in step_rows:
            scorer = step.get("scored_by") or {}
            if JUDGE not in step["evaluators"] or not scorer.get("model") or not step.get("actual"):
                continue
            pin = versions.get(step["step"], {})
            judges[pin.get("id")].add(_model(scorer))
            for point, verdict in (step["actual"][-1] or {}).items():
                target = waiting if verdict["met"] is None else decided
                target.add((str(step["episode_id"]), step["step"], point))
    # A sent review remains part of the run's history. Open reviews are also still waiting.
    decided = {part for part in decided if ":".join(part) not in reviewers}
    unresolved = {":".join(part) for part in (waiting | deferred) - decided}
    unresolved.update(item for item, decision in reviewers.items() if decision is None)
    unresolved.difference_update(
        item for item, decision in reviewers.items() if decision is not None
    )
    return (len(decided), len(reviewers), len(unresolved)), judges, bool(deferred)


def _labellers(c, ws, version, family, set_row, cutoff, *, include_cross_checks):
    """Attribute SME labels on retained items, as of the exam or run."""
    labels = c.execute(
        """SELECT DISTINCT ON (b.kind,l.item_id) l.labeller_name,l.labelled_at
           FROM catalog.judge_labels l
           JOIN catalog.judge_batches b ON b.id=l.batch_id AND b.workspace_id=l.workspace_id
           JOIN catalog.judge_sets s ON s.id=b.set_id AND s.workspace_id=b.workspace_id
           WHERE l.workspace_id=%s AND s.judge_version_id=%s AND s.judge_family=%s AND s.set_version BETWEEN %s AND %s
             AND l.item_id=ANY(%s) AND l.read_at<=%s
             AND (b.kind IN ('label','spot_check') OR (%s AND b.kind='cross_check'))
           ORDER BY b.kind,l.item_id,l.labelled_at,l.labeller_id""",
        (
            ws,
            version["id"],
            family,
            first_set_version(set_row),
            set_row["set_version"],
            [item["item_id"] for item in set_row["document"]["items"]],
            cutoff,
            include_cross_checks,
        ),
    ).fetchall()
    by_name = defaultdict(list)
    for row in labels:
        by_name[row["labeller_name"]].append(row["labelled_at"])
    return (
        ", ".join(
            f"{name} · {_when(min(times))}"
            + (f" to {_when(max(times))}" if min(times) != max(times) else "")
            for name, times in sorted(by_name.items())
        )
        or "No SME labels recorded"
    )


def _family_rows(c, ws, version, family, approval, cutoff, *, library):
    name = f"{version['step']} · {LABEL[family]}"
    approved_id = ((approval or {}).get("receipt", {}).get(family) or {}).get("calibration_id")
    if approved_id and not library:
        condition, value = "cal.id = %s", approved_id
    else:
        # The library gate checks the latest exam on the latest set when it pins a judge version.
        condition, value = "s.created_at <= %s", cutoff
    row = c.execute(
        f"""SELECT s.set_version,s.document,cal.id AS calibration_id,cal.passed,cal.receipt,cal.created_at
            FROM catalog.judge_sets s
            LEFT JOIN catalog.judge_calibrations cal
              ON cal.workspace_id=s.workspace_id AND cal.set_id=s.id AND cal.judge_version_id=s.judge_version_id
             AND cal.judge_family=s.judge_family AND cal.created_at<=%s
            WHERE s.workspace_id=%s AND s.judge_version_id=%s AND s.judge_family=%s AND {condition}
            ORDER BY s.set_version DESC,cal.created_at DESC,cal.id DESC LIMIT 1""",
        (cutoff, ws, version["id"], family, value),
    ).fetchone()
    if not row:
        return [[f"{name} calibration", "No calibration set recorded when the run started."]]
    items = row["document"]["items"]
    tuning = sum(item["split"] == "tuning" for item in items)
    exam = sum(item["split"] == "exam" for item in items)
    receipt = row["receipt"]
    rows = [
        [
            f"{name} set",
            f"Version {row['set_version']} · writer {_model(row['document']['writer'])} · "
            f"{len(items)} write-ups ({tuning} tuning, {exam} exam)",
        ],
        [
            f"{name} SME labels",
            _labellers(c, ws, version, family, row, row["created_at"] or cutoff,
                       include_cross_checks=bool(receipt and "labels_differ_from_design" not in receipt)),
        ],
    ]
    if not receipt:
        return [*rows, [f"{name} calibration", "Exam result pending."]]
    if (differ := receipt.get("labels_differ_from_design")):
        rows.append([f"{name} design comparison", f"{differ} labels differ from the design; the SME's label is used"])
    rows.append(
        [
            f"{name} exam",
            f"{'Passed' if row['passed'] else 'Failed'} · {_model(receipt['judge'])} · {_when(row['created_at'])} · "
            f"{_percent(receipt.get('agreement_required'))} SME agreement required on each point · "
            f"{_percent(receipt.get('match_threshold'))} meaning-match threshold used",
        ]
    )
    for point, result in sorted(receipt["points"].items()):
        rows.append(
            [
                f"{name} agreement · {point}",
                f"{result['agree']} of {result['total']} ({_percent(result['rate'])}) · "
                f"{'Passed' if result['ok'] else 'Below the agreement requirement'}",
            ]
        )
    approved = approval and approved_id == str(row["calibration_id"])
    rows.append(
        [
            f"{name} approval",
            f"{approval['actor_name']} · {_when(approval['created_at'])}"
            if approved
            else "No approval recorded for this exam.",
        ]
    )
    return rows


def build(c, ws, run, scoring, gradings, step_rows, trace_entries):
    pins, judge = run["pins"], run["judge"] or {}
    derived = is_derived(pins)
    mapping = pins["eval_set"]["mapping"]
    planned = any(
        item.get("judge_points") if derived else item.get("evaluator_id") == JUDGE
        for item in mapping
    )
    block = {"id": "judge_calibration", "title": "Judge calibration", "line": "", "rows": []}
    if not planned and not judge.get("used"):
        block["line"] = "No judge was used because the evaluation did not map any part to a judge."
        return block

    (decided, sent, waiting), scorers, deferred = _activity(
        c, ws, run, step_rows, trace_entries, gradings, derived
    )
    rows = block["rows"]
    rows.extend(
        [
            ["Parts decided by the judge", str(decided)],
            ["Parts sent to SME review", str(sent)],
            ["Parts still waiting for a decision", str(waiting)],
        ]
    )
    if not scorers:
        block["line"] = (
            "No judge was used because the judged parts still need calibration."
            if deferred or (derived and planned and not judge.get("used"))
            else "No judge verdict was recorded for this run."
        )
        return block

    family = judge.get("judge_family")
    agent_family = judge.get("agent_family")
    family_rule = "No model judges its own family."
    if family and agent_family:
        family_rule += (
            f" The evaluated model's family is {agent_family}. The judge's family is {family}."
        )
    block["line"] = family_rule
    if deferred:
        rows.append(["Pending calibration", "Some judged parts are waiting for calibration."])
    rows.append(
        [
            "Scoring profile pass mark for meaning match",
            _percent(scoring.get("judge_match_threshold")),
        ]
    )

    if any(model.startswith("mock · ") for models in scorers.values() for model in models):
        rows.append(
            [
                "Mock judging",
                "This run used a mock judge. The exam rows identify the model that took each exam.",
            ]
        )
    cutoff = run["created_at"]
    unidentified = set(scorers.get(None, ()))
    for version_id in sorted(key for key in scorers if key):
        models = scorers[version_id]
        version = c.execute(
            "SELECT id,step,version,document FROM catalog.judge_versions WHERE workspace_id=%s AND project_id=%s AND id=%s",
            (ws, run["project_id"], version_id),
        ).fetchone()
        if not version:
            unidentified.update(models)
            continue
        step = version["step"]
        rows.append([f"{step} judge version {version['version']}", ", ".join(sorted(models))])
        for point in version["document"]["points"]:
            rows.append([f"{step} · {point['id']}", point["text"]])
        approval = c.execute(
            """SELECT actor_name,created_at,receipt FROM catalog.judge_approvals
               WHERE workspace_id=%s AND judge_version_id=%s AND created_at<=%s""",
            (ws, version_id, cutoff),
        ).fetchone()
        for name in JUDGE_FAMILIES:
            rows.extend(_family_rows(c, ws, version, name, approval, cutoff, library=derived))
    if unidentified:
        rows.append(["Judge model", ", ".join(sorted(unidentified))])
        rows.append(["Judge version", "No version record was available for these verdicts."])
    rows.append(["When calibration stops counting", VALIDITY])
    return block
