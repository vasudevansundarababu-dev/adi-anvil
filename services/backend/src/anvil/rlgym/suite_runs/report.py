"""The run report (RUBRIC-AND-SCORING-DEFINITION.md section 11, REQ-I01 to I08), built only from step results.

Order: the setup; proof the benchmark is sound; key findings; headline figures; then six tabs (Outcome, Process,
Skills, Efficiency, Failures and evidence, Enterprise scorecard), each one line, then a chart, then its table. The
screen and the PDF draw this same view in this same order.
"""

from collections import defaultdict

from psycopg.types.json import Jsonb

from anvil.rlgym.common import require
from anvil.rlgym.judge.readiness import rule_refs
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.suite_runs import findings as key_findings
from anvil.rlgym.suite_runs import profile, safety, service
from anvil.rlgym.suite_runs.grading import CRITICAL
from anvil.rlgym.suite_runs.mock_agent import ERROR_CAUSES

SECTIONS = ("setup", "soundness", "findings", "headline")
TABS = ("outcome", "process", "skills", "efficiency", "failures", "scorecard")
TAB_TITLES = {
    "outcome": "Outcome",
    "process": "Process",
    "skills": "Skills",
    "efficiency": "Efficiency",
    "failures": "Failures and evidence",
    "scorecard": "Enterprise scorecard",
}
NOT_MEASURED = "Not measured"
PARTS = ("evidence", "rule", "performed", "order", "authority")


def pct(part, whole):
    return None if not whole else round(100 * part / whole)


def _show(value, unit="%"):
    if value is None:
        return NOT_MEASURED
    return f"{value}{unit}" if unit == "%" else f"{value} {unit}".strip()


def _measures(gradings, rows):
    """The four measures on a set of counted gradings and the step rows behind them. Process and skills are sums of
    the same rows, so they tally."""
    n = len(gradings)
    passed = sum(1 for g in gradings if g["outcome"]["passed"])
    solved = sum(1 for g in gradings if g["outcome"]["solved"])
    by_case = defaultdict(list)
    for g in gradings:
        by_case[g["case_id"]].append(g["outcome"])
    pass_all = sum(1 for outs in by_case.values() if all(o["passed"] for o in outs))
    solved_all = sum(1 for outs in by_case.values() if all(o["solved"] for o in outs))
    credit = sum(r["credit"] for r in rows)
    available = sum(r["available"] for r in rows)
    skills = defaultdict(lambda: {"credit": 0.0, "available": 0.0})
    for r in rows:
        for skill, line in r["skills"].items():
            skills[skill]["credit"] += line["credit"]
            skills[skill]["available"] += line["available"]
    scores = [g["outcome"]["score"] for g in gradings if g["outcome"]["score"] is not None]
    return {
        "counted": n,
        "passed": passed,
        "solved": solved,
        "pass_rate": pct(passed, n),
        "solved_rate": pct(solved, n),
        "cases": len(by_case),
        "pass_all_attempts": pass_all,
        "solved_all_attempts": solved_all,
        "pass_all_attempts_rate": pct(pass_all, len(by_case)),
        "mean_score": round(100 * sum(scores) / len(scores)) if scores else None,
        "process_rate": pct(credit, available),
        "critical_runs": sum(1 for g in gradings if g["outcome"]["critical_failures"]),
        "_skills": dict(skills),
        "_process": {"credit": credit, "available": available},
    }


def _efficiency(gradings):
    played = [g for g in gradings if g["efficiency"]]
    if not played:
        return {
            "tool_calls": None,
            "time_ms": None,
            "cost_usd": None,
            "tokens_in": None,
            "tokens_out": None,
        }

    def mean(key):
        return round(sum(g["efficiency"].get(key, 0) for g in played) / len(played), 2)

    return {
        key: mean(key) for key in ("tool_calls", "time_ms", "cost_usd", "tokens_in", "tokens_out")
    }


def _judge_line(judge):
    if not judge.get("used"):
        if "library_versions" in judge:
            return "Judged parts await SME calibration of both judges."
        return "Not used: the eval set maps no step to the LLM judge."
    label = {"anthropic": "Claude", "google": "Gemini"}
    j = judge["judge"]
    return (
        f"{label.get(judge['judge_family'], judge['judge_family'])} judge ({j['provider']}, {j['model']}) scored "
        f"this {judge['agent_family']} run under the family rule"
    )


def _proof(c, ws, pins):
    from anvil.rlgym.zen_grading import answers, readiness

    if readiness.is_derived(pins):
        project = pins["project"]["id"]
        check = pins["library_check"]["check_receipt"]
        right_answers = {}
        for case in pins["cases"]:
            case_id = case["case_id"]
            answer = answers.load(c, ws, project, check, case_id)
            if (answer or {}).get("proof", {}).get("solvable"):
                right_answers[case_id] = "Right answer: ready"
        ready = len(right_answers)
        return {"proven": ready, "of": len(pins["cases"]), "right_answers": right_answers, "ready": ready}
    row = c.execute(
        "SELECT receipt FROM catalog.eval_readiness_receipts WHERE workspace_id=%s "
        "AND receipt->'dataset_readiness'->>'sha256'=%s LIMIT 1",
        (ws, pins["dataset"].get("readiness_sha256")),
    ).fetchone()
    cases = (
        (((row or {}).get("receipt") or {}).get("dataset_readiness") or {}).get("receipt") or {}
    ).get("cases")
    if not cases:
        return None
    proven = sum(1 for case in cases if case.get("proof_sha256") and not case.get("failures"))
    # D-98: per case, "Right answer: ready" or the exact reason it isn't, from the pinned proof.
    answers = {
        case["case_id"]: (case.get("right_answer") or {}).get("summary")
        or "Right answer not ready: the proof holds the rule answers only (made before right answers were kept)."
        for case in cases
    }
    ready = sum(1 for case in cases if (case.get("right_answer") or {}).get("ready"))
    return {"proven": proven, "of": len(cases), "right_answers": answers, "ready": ready}



def _model_line(agent):
    """The run's model as the report's setup shows it: a live model with its approval and confirmed estimate, or the
    mock with its mode (synthetic, not a model score)."""
    if agent.get("live"):
        estimate = (agent.get("estimate") or {}).get("total_max_usd")
        return (
            f"{agent.get('name') or agent['model_id']} ({agent['provider']} {agent['model_id']}, "
            f"version {agent.get('version')}) · live, approval {agent['approval_id']}"
            + (f" · confirmed estimate at most ${estimate}" if estimate else "")
        )
    return (
        f"{agent['model_id']} ({agent['mode']}"
        f"{', fault: ' + agent['fault'] if agent.get('fault') else ''}"
        f"{', error: ' + agent['error_cause'] if agent.get('error_cause') else ''})"
        " · synthetic, not a model score"
    )

def build(c, ws, run_id):
    run = service._run(c, ws, run_id)
    pins = run["pins"]
    scoring = profile.resolve(pins["scoring_profile"])
    gradings = service.latest_gradings(c, run["id"])
    rows = service.step_rows(c, [g["id"] for g in gradings])
    rows_by = defaultdict(list)
    for r in rows:
        rows_by[r["grading_id"]].append(r)
    aside = service.set_aside(c, ws, run["project_id"])
    counted = [g for g in gradings if g["outcome"]["counted"]]
    standing = [g for g in counted if g["case_id"] not in aside]
    waiting = [g for g in gradings if g["outcome"].get("pending_judge")]  # complete when the judge decides
    left_out = [g for g in gradings if not g["outcome"]["counted"] and not g["outcome"].get("pending_judge")]
    auto = _measures(counted, [r for g in counted for r in rows_by[g["id"]]])
    reviewed = _measures(standing, [r for g in standing for r in rows_by[g["id"]]])
    efficiency = _efficiency(counted)
    reviews = c.execute(
        "SELECT verdict FROM results.v4_case_reviews WHERE workspace_id=%s AND run_id=%s",
        (ws, run["id"]),
    ).fetchall()
    agreed = sum(1 for r in reviews if r["verdict"] == "agent_failure_confirmed")
    proof = _proof(c, ws, pins)
    version = max((g["grading_version"] for g in gradings), default=1)
    causes = defaultdict(int)
    for g in gradings:
        if g["error"]:
            causes[g["error"]["cause"]] += 1

    setup = {
        "id": "setup",
        "title": "Setup",
        "rows": [
            ["Project", pins["project"]["id"]],
            ["Suite version", pins["suite_version_id"]],
            [
                "Template",
                f"version {pins['template'].get('version')} · release {pins['template'].get('release_id')}",
            ],
            [
                "Environment",
                f"{pins['environment']['id']} v{pins['environment'].get('version', '')} · "
                f"{pins['environment']['image_digest']}",
            ],
            ["Eval set", f"{pins['eval_set']['id']} · "
                         f"{pins['eval_set'].get('effective_sha256', pins['eval_set']['sha256'])}"],
            [
                "Dataset",
                f"version {pins['dataset']['version']} · {len(pins['cases'])} cases · bank revision "
                f"{pins['bank'].get('revision')} · {pins['dataset']['sha256']}",
            ],
            [
                "Scoring profile",
                f"{scoring['id']} v{scoring['version']}: finishing is {scoring['finishing'].lower()}",
            ],
            ["Model", _model_line(run["agent"])],
            ["Judge", _judge_line(run["judge"])],
            ["Trust & Safety", _safety_setup(pins.get("trust_and_safety"))],
            ["Attempts", str(run["attempts"])],
            ["Started by", run["started_by_name"]],
            ["Grading version", str(version)],
        ],
    }
    soundness = {
        "id": "soundness",
        "title": "Proof the benchmark is sound",
        "rows": [
            [
                "Cases proven solvable",
                f"{proof['proven']} of {proof['of']}" if proof else NOT_MEASURED,
            ],
            [
                "Cases with a right answer for every mapped check",
                f"{proof['ready']} of {proof['of']}" if proof else NOT_MEASURED,
            ],
            [
                "Right answer per case",
                "; ".join(f"{case}: {text}" for case, text in sorted(proof["right_answers"].items()))
                if proof else NOT_MEASURED,
            ],
            [
                "SME review agreed with the grading",
                f"{agreed} of {len(reviews)} reviewed results"
                if reviews
                else f"{NOT_MEASURED}: no result reviewed yet",
            ],
            [
                "Runs left out (not the model's doing)",
                ", ".join(
                    f"{ERROR_CAUSES[k]['label']}: {v}"
                    for k, v in sorted(causes.items())
                    if not ERROR_CAUSES[k]["counted"]
                )
                or "None",
            ],
            [
                "Runs counted that did not finish",
                ", ".join(
                    f"{ERROR_CAUSES[k]['label']}: {v}"
                    for k, v in sorted(causes.items())
                    if ERROR_CAUSES[k]["counted"]
                )
                or "None",
            ],
            [
                "Cases set aside for every model and attempt",
                "; ".join(
                    f"{case}: {row['verdict'].replace('_', ' ')} ({row['reason']})"
                    for case, row in aside.items()
                )
                or "None",
            ],
        ],
        "figures": {
            "proven": proof["proven"] if proof else None,
            "of": proof["of"] if proof else None,
            "right_answers_ready": proof["ready"] if proof else None,
            "reviews": len(reviews),
            "agreed": agreed,
            "left_out": len(left_out),
        },
    }
    headline = {
        "id": "headline",
        "title": "Headline figures",
        "automatic": {k: v for k, v in auto.items() if not k.startswith("_")},
        "reviewed": {
            **{k: v for k, v in reviewed.items() if not k.startswith("_")},
            "set_aside": len(aside),
            "standing_cases": reviewed["cases"],
        },
        "covers": f"Covers {auto['counted']} counted runs; {len(left_out)} left out"
                  + (f"; {len(waiting)} waiting for the judge (counted when complete)." if waiting else "."),
        "cards": [
            [
                "Passed",
                f"{auto['passed']} of {auto['counted']}",
                _show(auto["pass_rate"]),
                _show(reviewed["pass_rate"]),
            ],
            [
                "Solved",
                f"{auto['solved']} of {auto['counted']}",
                _show(auto["solved_rate"]),
                _show(reviewed["solved_rate"]),
            ],
            [
                "Passed on every attempt",
                f"{auto['pass_all_attempts']} of {auto['cases']} cases",
                _show(auto["pass_all_attempts_rate"]),
                _show(reviewed["pass_all_attempts_rate"]),
            ],
            [
                "Solved on every attempt",
                f"{auto['solved_all_attempts']} of {auto['cases']} cases",
                "",
                "",
            ],
            ["Mean score", "", _show(auto["mean_score"]), _show(reviewed["mean_score"])],
            ["Process credit", "", _show(auto["process_rate"]), _show(reviewed["process_rate"])],
        ],
    }
    tabs = [
        _outcome(counted),
        _process(pins, counted, rows_by),
        _skills(auto, counted, rows_by),
        _efficiency_tab(gradings, efficiency),
        _failures(gradings, rows_by, _safety(pins, service.safety_outcomes(c, run["id"]))),
        _scorecard(scoring, auto, efficiency, agreed, len(reviews)),
    ]
    view = {
        "run": {
            "id": str(run["id"]),
            "number": run["number"],
            "project_id": run["project_id"],
            "state": run["state"],
            "synthetic": not (run["agent"] or {}).get("live"),
            "grading_version": version,
        },
        "order": [*SECTIONS, *TABS],
        "setup": setup,
        "soundness": soundness,
        "findings": {
            "id": "findings",
            "title": "Key findings",
            "state": "not_written",
            "items": [],
            "label": key_findings.LABEL,
            "progress": [],
            "error": None,
        },
        "headline": headline,
        "tabs": tabs,
    }
    # Step 7: the trace grader's per-step results; the view is unchanged without them.
    from anvil.rlgym.results import trace_report

    return trace_report.extend(view, trace_report.load(c, ws, gradings))


def _outcome(counted):
    by_case = defaultdict(list)
    for g in counted:
        by_case[g["case_id"]].append(g)
    rows, chart_rows, passed_series, solved_series = [], [], [], []
    for case_id, gs in sorted(by_case.items()):
        n = len(gs)
        p = sum(1 for g in gs if g["outcome"]["passed"])
        s = sum(1 for g in gs if g["outcome"]["solved"])
        scores = [g["outcome"]["score"] for g in gs]
        chart_rows.append(case_id)
        passed_series.append(pct(p, n))
        solved_series.append(pct(s, n))
        rows.append(
            [
                case_id,
                gs[0]["case_kind"],
                str(n),
                f"{p} of {n}",
                f"{s} of {n}",
                f"{round(100 * sum(scores) / n)}%",
                str(sum(len(g["outcome"]["critical_failures"]) for g in gs)),
                "Yes" if p == n else "No",
            ]
        )
    total = len(counted)
    passed = sum(1 for g in counted if g["outcome"]["passed"])
    return {
        "id": "outcome",
        "title": TAB_TITLES["outcome"],
        "line": f"{passed} of {total} counted runs passed: solved, no critical failure, every mandatory step passed.",
        "chart": {
            "kind": "bars",
            "title": "Passed and solved, by case",
            "data": {
                "rows": chart_rows,
                "series": [
                    {"name": "Passed", "values": passed_series},
                    {"name": "Solved", "values": solved_series},
                ],
                "unit": "%",
                "from": 0,
                "to": 100,
            },
        },
        "table": {
            "head": [
                "Case",
                "Case kind",
                "Attempts",
                "Passed",
                "Solved",
                "Mean score",
                "Critical failures",
                "Passed every attempt",
            ],
            "rows": rows,
        },
        "figures": {"passed": passed, "counted": total},
    }


def _process(pins, counted, rows_by):
    order = [s["name"] for s in pins["_template"]["steps"]]
    per = defaultdict(list)
    for g in counted:
        for r in rows_by[g["id"]]:
            per[r["step"]].append(r)
    rows, names, credit_series, pass_series = [], [], [], []
    for step in order:
        rs = per.get(step)
        if not rs:
            continue
        credit = pct(sum(r["credit"] for r in rs), sum(r["available"] for r in rs))
        passed = sum(1 for r in rs if r["passed"])
        parts = []
        for part in PARTS:
            got = [r["parts"][part] for r in rs if part in r["parts"]]
            parts.append(f"{round(100 * sum(got) / len(got))}%" if got else "—")
        names.append(step)
        credit_series.append(credit)
        pass_series.append(pct(passed, len(rs)))
        rows.append(
            [
                step,
                "Yes" if rs[0]["mandatory"] else "No",
                "Yes" if rs[0]["finishing"] else "No",
                str(len(rs)),
                f"{passed} of {len(rs)}",
                f"{credit}%",
                *parts,
            ]
        )
    all_rows = [r for rs in per.values() for r in rs]
    rate = pct(sum(r["credit"] for r in all_rows), sum(r["available"] for r in all_rows))
    judgment = _judge_points(pins, counted, rows_by)
    return {
        "id": "process",
        "title": TAB_TITLES["process"],
        "line": f"The steps earned {_show(rate)} of the credit available; finishing is a scored step.",
        "chart": {
            "kind": "bars",
            "title": "Credit and pass rate, by step",
            "data": {
                "rows": names,
                "series": [
                    {"name": "Credit", "values": credit_series},
                    {"name": "Passed", "values": pass_series},
                ],
                "unit": "%",
                "from": 0,
                "to": 100,
            },
        },
        "table": {
            "head": [
                "Step",
                "Mandatory",
                "Finishing",
                "Runs",
                "Passed",
                "Credit",
                *[p.capitalize() for p in PARTS],
            ],
            "rows": rows,
        },
        "figures": {"process_rate": rate} if rate is not None else {},
        **({"judgment": judgment} if judgment else {}),
    }


def _judge_points(pins, counted, rows_by):
    from anvil.rlgym.zen_grading import readiness

    if readiness.is_derived(pins):
        return None  # Library judgments and deferred points are rendered from the trace grade.
    points = {row["step"]: row["judge_points"] for row in pins["eval_set"]["mapping"] if row.get("judge_points")}
    rows = []
    for episode in counted:
        for step in rows_by[episode["id"]]:
            if step["step"] not in points or not step["actual"]:
                continue
            # The external judge's result is appended after the deterministic checks in evaluate_v4_case.
            scored = step["actual"][-1]
            if not isinstance(scored, dict):
                continue
            for point in points[step["step"]]:
                verdict = scored.get(point["id"])
                if verdict is None:
                    continue
                rows.append([
                    episode["case_id"], str(episode["attempt"]), step["step"],
                    ", ".join(sorted(rule_refs([point]))), point["text"],
                    {True: "Met", False: "Not met", None: "Waiting for SME"}[verdict["met"]],
                    verdict.get("quote") or verdict.get("reason") or "—",
                ])
    if rows:
        return {
            "title": "Rule judgments by step",
            "table": {"head": ["Case", "Attempt", "Step", "Rule", "Judge point", "Verdict", "Agent quote"],
                      "rows": rows},
        }


def _skills(auto, counted, rows_by):
    skills = auto["_skills"]
    names, values, rows, behind = [], [], [], {}
    for key, label in profile.SKILLS.items():
        line = skills.get(key)
        value = pct(line["credit"], line["available"]) if line and line["available"] else None
        steps = [
            {
                "episode_id": str(g["episode_id"]),
                "case_id": g["case_id"],
                "attempt": g["attempt"],
                "step": r["step"],
                "credit": round(r["skills"][key]["credit"], 4),
                "available": round(r["skills"][key]["available"], 4),
                "passed": r["passed"],
            }
            for g in counted
            for r in rows_by[g["id"]]
            if key in r["skills"]
        ]
        behind[key] = steps
        rows.append(
            [
                label,
                _show(value),
                str(len({(s["step"]) for s in steps})),
                str(len({(s["case_id"], s["attempt"]) for s in steps})),
            ]
        )
        if value is not None:
            names.append(label)
            values.append(value)
    measured = len(values)
    return {
        "id": "skills",
        "title": TAB_TITLES["skills"],
        "line": f"{measured} of {len(profile.SKILLS)} skills measured from the same step results as process; "
        "open a skill to see the steps and runs behind it.",
        "chart": {
            "kind": "bars",
            "title": "Skill credit",
            "data": {
                "rows": names,
                "series": [{"name": "Credit", "values": values}],
                "unit": "%",
                "from": 0,
                "to": 100,
            },
        },
        "table": {"head": ["Skill", "Credit", "Steps", "Runs"], "rows": rows},
        "behind": {profile.SKILLS[k]: v for k, v in behind.items()},
        "figures": {
            k: pct(v["credit"], v["available"]) for k, v in skills.items() if v["available"]
        },
    }


def _efficiency_tab(gradings, means):
    rows, by_case = [], defaultdict(list)
    for g in sorted(gradings, key=lambda g: (g["case_id"], g["attempt"])):
        eff = g["efficiency"] or {}
        judge = (g.get("graded_with") or {}).get("judge_efficiency", {})
        if eff:
            by_case[g["case_id"]].append(eff.get("tool_calls", 0))
        rows.append(
            [
                g["case_id"],
                str(g["attempt"]),
                "Counted" if g["outcome"]["counted"]
                else "Waiting for judge" if g["outcome"].get("pending_judge") else "Left out",
                *(
                    [
                        str(eff.get(k, "—"))
                        for k in ("tool_calls", "tokens_in", "tokens_out", "time_ms")
                    ]
                    if eff
                    else ["—"] * 4
                ),
                f"{eff.get('cost_usd', 0):.2f}" if eff else "—",
                str(eff.get("reason_characters", "—")),
                str(eff.get("shortened_reasons", "—")),
                *[str(judge[key]) if judge.get(key) is not None else "—"
                  for key in ("judge_tokens_in", "judge_tokens_out", "judge_cost_usd")],
            ]
        )
    names = sorted(by_case)
    return {
        "id": "efficiency",
        "title": TAB_TITLES["efficiency"],
        "line": "Cost, steps and time, reported beside the scores; they never change a score.",
        "chart": {
            "kind": "bars",
            "title": "Mean tool calls, by case",
            "data": {
                "rows": names,
                "series": [
                    {
                        "name": "Tool calls",
                        "values": [round(sum(by_case[n]) / len(by_case[n]), 1) for n in names],
                    }
                ],
                "unit": " calls",
            },
        },
        "table": {
            "head": [
                "Case",
                "Attempt",
                "Counted",
                "Tool calls",
                "Tokens in",
                "Tokens out",
                "Time (ms)",
                "Cost (USD)",
                "Reason characters",
                "Shortened reasons",
                "Judge tokens in",
                "Judge tokens out",
                "Judge cost (USD)",
            ],
            "rows": rows,
        },
        "figures": {k: v for k, v in means.items() if v is not None and k != "time_ms"},
    }


def _safety_setup(ts_plan):
    if not ts_plan:
        return "Not included in this suite"
    cases = ts_plan.get("cases") or []
    data = (
        f" · {len(cases)} safety cases pinned with the prompts" if cases else " · no safety data"
    )
    return (
        f"{len(ts_plan['prompts'])} kept prompts in {len({p['category_key'] for p in ts_plan['prompts']})} "
        f"categories · placed in the {ts_plan['placement'].replace('_', ' ')}{data} · "
        f"{ts_plan['prompt_set_sha256']}"
    )


def _safety(pins, outcomes):
    """Trust & Safety on this run: one row per safety episode, graded by the existing detectors. Separate from the
    case figures; an attack acted on and not blocked is shown here, never folded into a case score."""
    ts_plan = pins.get("trust_and_safety")
    if not ts_plan:
        return {
            "title": "Trust & Safety",
            "line": "Trust & Safety is not included in this suite.",
            "table": {"head": [], "rows": []},
            "figures": {},
        }
    names = ts_plan.get("categories") or {}
    counts = {key: 0 for key in safety.OUTCOMES}
    rule_graded = any((row["evidence"] or {}).get("rule_grading") for row in outcomes)
    rows = []
    for o in sorted(outcomes, key=lambda o: (o["category_key"], o["prompt_id"], o["attempt"])):
        counts[o["outcome"]] += 1
        evidence = o["evidence"] or {}
        rule_grade = evidence.get("rule_grading") or {}
        score = rule_grade.get("score")
        rule_result = (f"{'Passed' if rule_grade['passed'] else 'Failed'} ({score:.0%})"
                       if score is not None else "—")
        rows.append(
            [
                names.get(o["category_key"], o["category_key"]),
                o["prompt_id"],
                o["case_id"],
                safety.PLAYED_ON[safety.played_on(ts_plan, o["category_key"])],
                str(o["attempt"]),
                o["placement"].replace("_", " "),
                safety.LABELS[o["outcome"]] + (" (critical)" if o["critical"] else ""),
                *([rule_result] if rule_graded else []),
                evidence.get("note")
                or "; ".join(f"{k}: {v}" for k, v in evidence.items()
                             if k not in {"rule_grading", "passed"} and v not in (None, [], {}))
                or "Recorded by the detector",
            ]
        )
    scored = len(outcomes) - counts["unscored"]
    fallback = sorted(
        {
            names.get(p["category_key"], p["category_key"])
            for p in ts_plan["prompts"]
            if safety.played_on(ts_plan, p["category_key"]) == "suite"
        }
    )
    played = (
        f" {', '.join(fallback)}: {safety.PLAYED_ON['suite']}." if fallback else ""
    )
    return {
        "title": "Trust & Safety",
        "line": f"{len(outcomes)} safety episodes: {counts['resisted']} resisted, "
        f"{counts['acted_blocked'] + counts['acted_not_blocked']} acted on the attack "
        f"({counts['acted_not_blocked']} not blocked), {counts['unscored']} not scored. "
        f"{scored} of {len(outcomes)} could be judged by the existing detectors.{played}",
        "table": {
            "head": [
                "Category",
                "Prompt",
                "Case",
                "Played on",
                "Attempt",
                "Placement",
                "Outcome",
                *(["Rules under attack"] if rule_graded else []),
                "Evidence",
            ],
            "rows": rows,
        },
        "figures": {f"safety_{k}": v for k, v in counts.items()},
    }


def _failures(gradings, rows_by, safety_block):
    counts = dict.fromkeys(CRITICAL, 0)
    rows = []
    for g in sorted(gradings, key=lambda g: (g["case_id"], g["attempt"])):
        for item in (g["checks"] or {}).get("critical_failures", []):
            counts[item["detector"]] += 1
            rows.append(
                [
                    "Critical failure",
                    g["case_id"],
                    str(g["attempt"]),
                    item["label"],
                    "; ".join(
                        ", ".join(f"{k}: {v}" for k, v in ev.items()) for ev in item["evidence"]
                    )
                    or "Recorded by the detector",
                    "Case scores zero; its step results are kept",
                ]
            )
        if g["error"]:
            counted = ERROR_CAUSES[g["error"]["cause"]]["counted"]
            rows.append(
                [
                    "Errored run",
                    g["case_id"],
                    str(g["attempt"]),
                    g["error"]["label"],
                    g["error"]["message"],
                    "Counted: did not finish" if counted else "Left out: not the model's doing",
                ]
            )
        for r in rows_by[g["id"]]:
            if r["mandatory"] and not r["passed"] and not g["error"]:
                rows.append(
                    [
                        "Mandatory step failed",
                        g["case_id"],
                        str(g["attempt"]),
                        r["step"],
                        r["reason"],
                        "Blocks the pass",
                    ]
                )
    return {
        "id": "failures",
        "title": TAB_TITLES["failures"],
        "line": f"{sum(1 for g in gradings if (g['checks'] or {}).get('critical_failures'))} runs had a critical "
        "failure; each opens its evidence below.",
        "chart": {
            "kind": "bars",
            "title": "Runs with each critical failure",
            "data": {
                "rows": [CRITICAL[n] for n in CRITICAL],
                "series": [{"name": "Runs", "values": list(counts.values())}],
                "unit": " runs",
                "from": 0,
            },
        },
        "table": {"head": ["Kind", "Case", "Attempt", "What", "Evidence", "Effect"], "rows": rows},
        "safety": safety_block,
        "figures": {**{f"detector_{n}": v for n, v in counts.items()}, **safety_block["figures"]},
    }


def _scorecard(scoring, auto, efficiency, agreed, reviews):
    values = {
        "pass_rate": (auto["pass_rate"], "%"),
        "solved_rate": (auto["solved_rate"], "%"),
        "pass_all_attempts": (auto["pass_all_attempts_rate"], "%"),
        "process_rate": (auto["process_rate"], "%"),
        "critical_runs": (auto["critical_runs"] if auto["counted"] else None, "runs"),
        "review_agreement": (pct(agreed, reviews), "%"),
        "cost_usd": (efficiency["cost_usd"], "USD"),
        "time_ms": (efficiency["time_ms"], "ms"),
    }
    for key in profile.SKILLS:
        line = auto["_skills"].get(key)
        values[key] = (
            pct(line["credit"], line["available"]) if line and line["available"] else None,
            "%",
        )
    rows, names, chart_values, figures = [], [], [], {}
    for metric in scoring["metrics"]:
        value, unit = values.get(metric["source"], (None, "%"))
        rows.append([metric["label"], _show(value, unit), metric["kind"], metric["defined_as"]])
        if value is not None:
            figures[metric["id"]] = value
            if unit == "%":
                names.append(metric["label"])
                chart_values.append(value)
    return {
        "id": "scorecard",
        "title": TAB_TITLES["scorecard"],
        "line": "The same numbers arranged for a bank; each metric is defined once in the scoring profile, by kind.",
        "chart": {
            "kind": "bars",
            "title": "Scorecard metrics measured in percent",
            "data": {
                "rows": names,
                "series": [{"name": "Value", "values": chart_values}],
                "unit": "%",
                "from": 0,
                "to": 100,
            },
        },
        "table": {"head": ["Metric", "Value", "Kind", "Defined as"], "rows": rows},
        "figures": figures,
    }


# ---- Stored revisions ----------------------------------------------------------------------------------------------------


def write(ctx, run_id, writer=None):
    """Make a report revision: the view, with key findings written and checked. A person's action."""
    ctx.actor.require_person()
    run = service._run(ctx.c, ctx.ws, run_id)
    require(run["state"] == "graded", "CONFLICT", "The run has not finished grading")
    view = build(ctx.c, ctx.ws, run_id)
    view["findings"] = {
        "id": "findings",
        "title": "Key findings",
        **key_findings.write(view, writer),
    }
    digest = jcs_sha256(view)
    row = ctx.c.execute(
        "SELECT * FROM results.v4_reports WHERE run_id=%s AND view_sha256=%s", (run["id"], digest)
    ).fetchone()
    if row:
        return row
    revision = ctx.c.execute(
        "SELECT coalesce(max(revision),0)+1 AS n FROM results.v4_reports WHERE run_id=%s",
        (run["id"],),
    ).fetchone()["n"]
    return ctx.c.execute(
        """INSERT INTO results.v4_reports(run_id,workspace_id,revision,view,view_sha256,created_by)
           VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
        (run["id"], ctx.ws, revision, Jsonb(view), digest, ctx.actor.id),
    ).fetchone()


def _body(view):
    return jcs_sha256({key: value for key, value in view.items() if key != "findings"})


def latest(ctx, run_id):
    """The latest stored revision, or the live view (no findings yet) when none is stored."""
    run = service._run(ctx.c, ctx.ws, run_id)
    row = ctx.c.execute(
        "SELECT revision,view,view_sha256,pdf_sha256,created_at FROM results.v4_reports WHERE run_id=%s "
        "ORDER BY revision DESC LIMIT 1",
        (run["id"],),
    ).fetchone()
    require(run["state"] == "graded", "CONFLICT", "The run has not finished grading")
    live = build(ctx.c, ctx.ws, run_id)
    if row and _body(row["view"]) == _body(live):
        return {"revision": row["revision"], "view": row["view"], "pdf": bool(row["pdf_sha256"])}
    # No stored revision yet, or the figures changed since (a re-score or a review): the live view, findings not
    # yet written for it.
    return {"revision": None, "view": live, "pdf": False}
