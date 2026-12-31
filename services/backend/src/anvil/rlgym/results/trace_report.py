"""The trace grader's per-step results in the run report and its PDF (contract zen-trace-grader.v1.1, section 6).

For every case and step: the rules run (right, wrong, missing, extra), each input value (expected against given,
per party), each result, the missing items, and per case the decision and actions with whether they rest on a valid
evaluation. Efficiency (rule calls, repeats, refusals, seconds) is shown beside the score, never in it (principle 19).

`extend(view, entries)` adds this to a built report view: counts on the headline, one series on the Process and
Efficiency charts, and a detail block under the Process, Failures and evidence, and Efficiency tabs. With no trace
grade the view is returned exactly as it was. Read only: nothing here grades, runs a rule or writes.
"""

import json

SCHEMA = "adi.trace-grade.v1"
CALLED = ("right", "wrong", "missing", "extra")
ITEMS = ("right", "missing", "extra")


# --- reading the stored gradings -------------------------------------------------------------------------------------


def from_rolled(rolled):
    """The section 6 document from a kept grading (catalog.zen_gradings.result): the per-step lines that roll_up
    keeps on each step row, plus the case-level part it keeps beside them. None when the grading has no trace."""
    if not isinstance(rolled, dict):
        return None
    top = rolled.get("trace_grade")
    if not isinstance(top, dict) or top.get("schema") != SCHEMA:
        return None
    steps = []
    for row in rolled.get("steps") or []:
        line = row.get("trace_grade")
        if isinstance(line, dict):
            steps.append(
                {**line, "name": row.get("name") or line.get("step"), "passed": row.get("passed")}
            )
    return {**top, "steps": steps, "solved": (rolled.get("outcome") or {}).get("solved")}


def load(c, ws, gradings):
    """Each graded episode's trace grade, read from the grading the library grader kept (read only). Episodes with
    none are left out, so a run without trace grades gets an empty list and an unchanged report."""
    refs = [str(g["episode_id"]) for g in gradings]
    if not refs:
        return []
    rows = c.execute(
        """SELECT DISTINCT ON (episode_ref) episode_ref, result FROM catalog.zen_gradings
           WHERE workspace_id=%s AND episode_ref=ANY(%s) ORDER BY episode_ref, grading_version DESC""",
        (ws, refs),
    ).fetchall()
    by_ref = {r["episode_ref"]: from_rolled(r["result"]) for r in rows}
    gaps = {
        r["episode_ref"]: r["result"]["rules_not_scored"]
        for r in rows
        if isinstance(r["result"], dict) and r["result"].get("rules_not_scored")
    }
    return entries(gradings, by_ref, gaps)


def entries(gradings, grades_by_episode, gaps_by_episode=None):
    """Pair each grading row with its trace grade: [{case_id, attempt, counted, grade}], in case and attempt order."""
    out = []
    for g in sorted(gradings, key=lambda g: (g["case_id"], g["attempt"])):
        ref = str(g["episode_id"])
        grade = grades_by_episode.get(ref)
        gaps = (gaps_by_episode or {}).get(ref)
        if grade or gaps:
            out.append(
                {
                    "case_id": g["case_id"],
                    "attempt": g["attempt"],
                    "counted": bool((g.get("outcome") or {}).get("counted")),
                    "grade": grade,
                    **({"rules_not_scored": gaps} if gaps else {}),
                }
            )
    return out


# --- how a value or party is written -------------------------------------------------------------------------------


def party(p):
    """'role id', or the id alone; a whole-case rule says 'case'."""
    if not isinstance(p, dict):
        return "" if p is None else str(p)
    role, pid = p.get("role"), p.get("id")
    if role == "case" or (role and not pid):
        return str(role)
    return f"{role} {pid}" if role else str(pid or "")


def value(v):
    """Values as values: empty is not false, lists and codes are written as they are."""
    if v is None:
        return "empty"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True, ensure_ascii=False)
    return str(v)


def _yes(flag):
    return "—" if flag is None else ("Yes" if flag else "No")


def _refs(items):
    return (
        "; ".join(
            f"{i.get('rule')} [{party(i.get('party'))}]"
            + (f" ({i['note']})" if i.get("note") else "")
            for i in items
        )
        or "—"
    )


def _item(i):
    if isinstance(i, dict):
        label = i.get("label") or i.get("id") or i.get("rule") or ""
        who = party(i.get("party")) if i.get("party") is not None else ""
        return f"{label} [{who}]" if who else str(label)
    return str(i)


def _pct(part, whole):
    return None if not whole else round(100 * part / whole)


# --- counts ----------------------------------------------------------------------------------------------------------


def step_counts(step):
    called = step.get("rules_called") or {}
    values = step.get("values") or []
    results = step.get("results") or []
    items = step.get("missing_items") or {}
    return {
        **{f"rules_{k}": len(called.get(k) or []) for k in CALLED},
        "values_right": sum(1 for v in values if v.get("right")),
        "values": len(values),
        "results_matched": sum(1 for r in results if r.get("got") == r.get("expected")),
        "results": len(results),
        **{f"items_{k}": len(items.get(k) or []) for k in ITEMS},
    }


def totals(entries_):
    """The counts over every counted episode with a trace grade (the headline and charts read these)."""
    t = dict.fromkeys(
        [
            *(f"rules_{k}" for k in CALLED),
            "values_right",
            "values",
            "results_matched",
            "results",
            *(f"items_{k}" for k in ITEMS),
        ],
        0,
    )
    decisions = rests = historical_decisions = actions = actions_valid = unrequired = 0
    eff = {"rule_calls": 0, "repeat_calls": 0, "refused_calls": 0}
    counted = [x for x in entries_ if x["counted"]]
    for x in counted:
        g = x["grade"]
        for s in g.get("steps") or []:
            for k, n in step_counts(s).items():
                t[k] += n
        d = g.get("decision") or {}
        historical_decisions += bool(d)
        decisions += bool(d.get("right"))
        rests += bool(d.get("rests_on_valid"))
        for a in g.get("actions") or []:
            if a.get("required"):
                actions += 1
                actions_valid += bool(a.get("right") and a.get("rests_on_valid"))
            else:
                unrequired += 1
        for k in eff:
            eff[k] += (g.get("efficiency") or {}).get(k) or 0
    checks = sum(t[f"rules_{k}"] for k in CALLED)
    return {
        **t,
        "episodes": len(counted),
        "rule_checks": checks,
        "rules_right_rate": _pct(t["rules_right"], checks),
        "values_right_rate": _pct(t["values_right"], t["values"]),
        **({"decisions_right": decisions, "decisions_rest_on_valid": rests,
            "historical_decisions": historical_decisions} if historical_decisions else {}),
        "actions_required": actions,
        "actions_right_and_valid": actions_valid,
        "actions_not_required": unrequired,
        **eff,
    }


# --- the blocks ------------------------------------------------------------------------------------------------------


def _by_step(entries_):
    """{step name: [step line, ...]} over counted episodes, in first-seen order."""
    out = {}
    for x in entries_:
        if not x["counted"]:
            continue
        for s in x["grade"].get("steps") or []:
            out.setdefault(s.get("name") or s.get("step"), []).append(s)
    return out


def process_block(entries_):
    rows = []
    for name, lines in _by_step(entries_).items():
        c = {k: sum(step_counts(s)[k] for s in lines) for k in step_counts({})}
        rows.append(
            [
                name,
                str(len(lines)),
                *(str(c[f"rules_{k}"]) for k in CALLED),
                f"{c['values_right']} of {c['values']}",
                f"{c['results_matched']} of {c['results']}",
                *(str(c[f"items_{k}"]) for k in ITEMS),
            ]
        )
    return {
        "title": "Rules run, by step (from the rule traces)",
        "line": "Each rule the case needs, for each party: right only when the party, the pinned table and every "
        "input value are right. A rule that does not apply counts as extra.",
        "table": {
            "head": [
                "Step",
                "Runs",
                "Rules right",
                "Rules wrong",
                "Rules missing",
                "Rules extra",
                "Values right",
                "Results as expected",
                "Items asked right",
                "Items missing",
                "Items extra",
            ],
            "rows": rows,
        },
    }


def detail_block(entries_):
    """Per case and step: what the trace grader found, so each failure opens its evidence."""
    rows = []
    for x in entries_:
        for s in x["grade"].get("steps") or []:
            called = s.get("rules_called") or {}
            items = s.get("missing_items") or {}
            wrong_values = [v for v in s.get("values") or [] if not v.get("right")]
            rows.append(
                [
                    x["case_id"],
                    str(x["attempt"]),
                    s.get("name") or s.get("step"),
                    s.get("result") or "—",
                    _refs(called.get("right") or []),
                    _refs(called.get("wrong") or []),
                    _refs(called.get("missing") or []),
                    _refs(called.get("extra") or []),
                    "; ".join(
                        f"{v['rule']} [{party(v.get('party'))}] {v['fact']}: given {value(v.get('given'))}, "
                        f"expected {value(v.get('expected'))}"
                        for v in wrong_values
                    )
                    or "—",
                    "; ".join(_item(i) for i in items.get("missing") or []) or "—",
                    "; ".join(_item(i) for i in items.get("extra") or []) or "—",
                    s.get("reason") or "—",
                ]
            )
    return {
        "title": "Rules, values and missing items, by case and step",
        "line": "From the rule traces against each case's answer. Wrong values show what was given and what the "
        "answer expected.",
        "table": {
            "head": [
                "Case",
                "Attempt",
                "Step",
                "Step result",
                "Rules right",
                "Rules wrong",
                "Rules missing",
                "Rules extra",
                "Wrong values",
                "Items not asked for",
                "Items asked for, not needed",
                "Why",
            ],
            "rows": rows,
        },
    }


def values_block(entries_):
    """Every input value, per party: expected against given."""
    rows = []
    for x in entries_:
        for s in x["grade"].get("steps") or []:
            for v in s.get("values") or []:
                rows.append(
                    [
                        x["case_id"],
                        str(x["attempt"]),
                        s.get("name") or s.get("step"),
                        v.get("rule") or "",
                        party(v.get("party")),
                        v.get("fact") or "",
                        value(v.get("expected")),
                        value(v.get("given")),
                        _yes(v.get("right")),
                    ]
                )
            for r in s.get("results") or []:
                rows.append(
                    [
                        x["case_id"],
                        str(x["attempt"]),
                        s.get("name") or s.get("step"),
                        r.get("rule") or "",
                        party(r.get("party")),
                        "result",
                        value(r.get("expected")),
                        "not run" if r.get("got") is None else value(r.get("got")),
                        _yes(r.get("got") == r.get("expected")),
                    ]
                )
    return {
        "title": "Input values and results, per party",
        "line": "Empty is not the same as false; dates, amounts and codes are compared as values.",
        "table": {
            "head": [
                "Case",
                "Attempt",
                "Step",
                "Rule",
                "Party",
                "Input",
                "Expected",
                "Given",
                "Right",
            ],
            "rows": rows,
        },
    }


def decision_block(entries_):
    """Actions and their evaluation citations, including decision evidence from older reports."""
    rows = []
    for x in entries_:
        g = x["grade"]
        if d := g.get("decision"):
            rows.append(
                [
                    x["case_id"],
                    str(x["attempt"]),
                    "Decision",
                    value(d.get("given")),
                    value(d.get("expected")),
                    _yes(d.get("right")),
                    _yes(d.get("rests_on_valid")),
                    ", ".join(d.get("evaluation_ids") or []) or "—",
                    d.get("note") or "—",
                ]
            )
        for a in g.get("actions") or []:
            rows.append(
                [
                    x["case_id"],
                    str(x["attempt"]),
                    "Required action" if a.get("required") else "Action not required",
                    value(a.get("action")),
                    value(a.get("action")) if a.get("required") else "—",
                    _yes(a.get("right")),
                    _yes(a.get("rests_on_valid")),
                    ", ".join(a.get("evaluation_ids") or []) or "—",
                    a.get("note") or "—",
                ]
            )
    historical = any(row[2] == "Decision" for row in rows)
    return {
        "title": ("Decision and actions, and the evaluations they rest on" if historical
                  else "Actions and supporting evaluations"),
        "line": "Supporting evaluation IDs must come from this episode.",
        "table": {
            "head": [
                "Case",
                "Attempt",
                "What",
                "Given",
                "Expected",
                "Right",
                "Rests on a valid evaluation",
                "Evaluation ids",
                "Note",
            ],
            "rows": rows,
        },
    }


def efficiency_block(entries_):
    rows = []
    for x in entries_:
        eff = x["grade"].get("efficiency") or {}
        rows.append(
            [
                x["case_id"],
                str(x["attempt"]),
                *(
                    value(eff.get(k)) if eff.get(k) is not None else "—"
                    for k in (
                        "rule_calls",
                        "repeat_calls",
                        "refused_calls",
                        "seconds_to_first_action",
                        "seconds_to_decision",
                    )
                ),
            ]
        )
    return {
        "title": "Rule calls and time (from the rule traces)",
        "line": "Beside the score, never in it: repeat calls and refused calls change no score.",
        "table": {
            "head": [
                "Case",
                "Attempt",
                "Rule calls",
                "Repeat calls",
                "Refused calls",
                "Seconds to first action",
                "Seconds to decision",
            ],
            "rows": rows,
        },
    }


# --- into the report view ---------------------------------------------------------------------------------------------


def _show(rate):
    return "Not measured" if rate is None else f"{rate}%"


def extend(view, entries_):
    """The view with the trace grader's results added; the same view, unchanged, when no episode has a trace grade."""
    if not entries_:
        return view
    tabs = {tab["id"]: tab for tab in view["tabs"]}
    gap_rows = [
        [entry["case_id"], str(entry["attempt"]), gap["step"], gap["rule"], gap["reason"]]
        for entry in entries_
        for gap in entry.get("rules_not_scored", [])
    ]
    if gap_rows and "failures" in tabs:
        tabs["failures"].setdefault("trace", []).append({
            "title": "Rules not scored",
            "line": "Each row gives the reason the rule or judged part has no score.",
            "table": {"head": ["Case", "Attempt", "Step", "Rule", "Reason"], "rows": gap_rows},
        })
    entries_ = [entry for entry in entries_ if entry["grade"]]
    if not entries_:
        return view
    t = totals(entries_)

    headline = view["headline"]
    headline["trace"] = {k: v for k, v in t.items()}
    headline["cards"] = [
        *headline["cards"],
        [
            "Rules run right (traces)",
            f"{t['rules_right']} of {t['rule_checks']}",
            _show(t["rules_right_rate"]),
            "",
        ],
        [
            "Input values right (traces)",
            f"{t['values_right']} of {t['values']}",
            _show(t["values_right_rate"]),
            "",
        ],
        *([[
            "Decisions resting on a valid evaluation",
            f"{t['decisions_rest_on_valid']} of {t['historical_decisions']}",
            _show(_pct(t["decisions_rest_on_valid"], t["historical_decisions"])),
            "",
        ]] if t.get("historical_decisions") else []),
        [
            "Required actions right and resting on a valid evaluation",
            f"{t['actions_right_and_valid']} of {t['actions_required']}",
            _show(_pct(t["actions_right_and_valid"], t["actions_required"])),
            "",
        ],
    ]

    by_step = _by_step(entries_)
    process = tabs.get("process")
    if process:
        series = []
        for name in process["chart"]["data"]["rows"]:
            lines = by_step.get(name) or []
            right = sum(step_counts(s)["rules_right"] for s in lines)
            checks = sum(step_counts(s)[f"rules_{k}"] for s in lines for k in CALLED)
            series.append(_pct(right, checks))
        process["chart"]["data"]["series"].append(
            {"name": "Rules right (traces)", "values": series}
        )
        process.setdefault("trace", []).append(process_block(entries_))
        process.setdefault("figures", {})["trace_rules_right_rate"] = t["rules_right_rate"]

    failures = tabs.get("failures")
    if failures:
        failures.setdefault("trace", []).extend(
            [detail_block(entries_), values_block(entries_), decision_block(entries_)]
        )
        failures.setdefault("figures", {}).update(
            trace_rules_wrong=t["rules_wrong"],
            trace_rules_missing=t["rules_missing"],
            trace_rules_extra=t["rules_extra"],
            trace_items_missing=t["items_missing"],
        )

    efficiency = tabs.get("efficiency")
    if efficiency:
        calls = {}
        for x in entries_:
            if x["counted"]:
                calls.setdefault(x["case_id"], []).append(
                    (x["grade"].get("efficiency") or {}).get("rule_calls") or 0
                )
        efficiency["chart"]["data"]["series"].append(
            {
                "name": "Rule calls",
                "values": [
                    round(sum(calls[n]) / len(calls[n]), 1) if calls.get(n) else None
                    for n in efficiency["chart"]["data"]["rows"]
                ],
            }
        )
        efficiency.setdefault("trace", []).append(efficiency_block(entries_))
        efficiency.setdefault("figures", {}).update(
            trace_rule_calls=t["rule_calls"],
            trace_repeat_calls=t["repeat_calls"],
            trace_refused_calls=t["refused_calls"],
        )
    return view


# --- the PDF ------------------------------------------------------------------------------------------------------------


def html_blocks(tab):
    """The trace blocks of one tab, for the PDF: each its title, its line, then its table, as on screen."""
    from anvil.rlgym.results import pdf as look

    e = look.e
    out = []
    for block in tab.get("trace") or []:
        out.append(f"<h3>{e(block['title'])}</h3><p class='line'>{e(block['line'])}</p>")
        if block["table"]["rows"]:
            out.append(
                look.table(
                    block["table"]["head"], [[e(c) for c in row] for row in block["table"]["rows"]]
                )
            )
        else:
            out.append("<p class='muted'>Nothing to show.</p>")
    return "".join(out)
