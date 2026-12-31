"""Grader: each case's expected step results from the rule tables, then the agent's record item by item.

The eval plan (the RL Admin's approved sort plus the bank's finding values from Setup) is data:

    {"steps": [{"key": "1", "name": "...", "rules": ["RULE@1", ...],
                "finding": {"rules": [{"when": [{"status": "missing_information", "scope": "step"}],
                                       "value": "<bank's finding value>"}, ...],
                            "otherwise": "<bank's finding value>"},
                "outcome": false,              # true on the step whose finding is the case's outcome
                "asks": "step" | "case" | null}]}  # whose missing items the step must name

Rule statuses (final): satisfied, not_satisfied, not_applicable, missing_information (a case fact the
rule needs is not in the case: the agent must ask for it, naming it). A record or action rule whose
missing fact is the agent's own evidence is not_satisfied: the agent did not record or do it.

Findings are ZEN tables too: inputs are the counts of each status in the step (or the whole case) and, where a
finding rule says so, the value of a case fact ({"fact": "computed_rating", "op": "eq", "value": "high"}); rows are the
plan's finding rules in order, first match wins. A condition on a fact with no value does not hold.

The agent's step record (its output for the step): {"finding": "...", "rules": {rule_id: status},
"asked_for": [{"rule_id": ..., "fact": ...} or "<rule id or fact id>"], "facts": {...}}.
Outcome, process and skills are rolled up by `v3.grade.grade_v4_case` from these step results, so they
tally (principle 19). Efficiency is passed beside them and never changes a score.
"""

import json
import re

from anvil.rlgym.zen_grading import compiler
from anvil.rlgym.zen_grading import predicate as P

FINAL = ("satisfied", "not_satisfied", "not_applicable", "missing_information")
ORDER = ("missing_information", "unmapped", "not_satisfied", "satisfied", "not_applicable")
SCOPES = ("step", "case")


class PlanError(ValueError):
    pass


def _is_fact_cond(cond):
    return isinstance(cond, dict) and "fact" in cond


def check_plan(plan, rule_keys, catalog=None):
    problems = []
    steps = plan.get("steps") or []
    if not steps:
        problems.append("The eval plan has no steps.")
    if sum(1 for s in steps if s.get("outcome")) != 1:
        problems.append("Exactly one step must carry the case's outcome.")
    for step in steps:
        for key in step.get("rules", []):
            if key not in rule_keys:
                problems.append(f"Step {step.get('key')}: {key} is not a compiled rule.")
        finding = step.get("finding") or {}
        # A value may be null: still to be chosen from the Setup brief (blocked until chosen, never graded).
        if "otherwise" not in finding:
            problems.append(f"Step {step.get('key')}: the finding needs an 'otherwise' value.")
        for rule in finding.get("rules", []):
            for cond in rule.get("when", []):
                if _is_fact_cond(cond):
                    try:
                        P.check(cond, catalog)
                    except P.PredicateError as error:
                        problems.append(f"Step {step.get('key')}: a finding condition on a fact: {error}")
                elif cond.get("status") not in FINAL or cond.get("scope", "step") not in SCOPES:
                    problems.append(f"Step {step.get('key')}: a finding condition is not a status and scope, "
                                    "or a fact comparison.")
        if step.get("asks") not in (None, "step", "case"):
            problems.append(f"Step {step.get('key')}: asks must be step, case or empty.")
    return problems


# --- finding tables ---------------------------------------------------------------------------------

def _count_field(cond):
    scope = cond.get("scope", "step")
    rules = cond.get("rules")
    suffix = ("_" + re.sub(r"[^A-Za-z0-9]", "_", "_".join(sorted(rules)))[:60]) if rules else ""
    return f"{scope}_{cond['status']}{suffix}"


def counts(statuses, conds_fields, step_rules):
    """The count inputs one step's finding table reads."""
    out = {}
    # A finding is the case's right answer, so it reads case rules only (what the bank's data shows). Record and
    # action rules grade what the agent did and never move the expected answer.
    statuses = {k: v for k, v in statuses.items() if v.get("kind", "case") == "case"}
    for field, cond in conds_fields.items():
        scope = cond.get("scope", "step")
        pool = statuses if scope == "case" else {k: v for k, v in statuses.items() if k in step_rules}
        if cond.get("rules"):
            pool = {k: v for k, v in pool.items() if k.split("@")[0] in cond["rules"] or k in cond["rules"]}
        out[field] = sum(1 for v in pool.values() if v["status"] == cond["status"])
    return out


def finding_table(step, many=frozenset()):
    nid = "f_" + re.sub(r"[^A-Za-z0-9]", "_", str(step["key"]))
    finding = step.get("finding") or {}
    fields = {}
    columns = []  # (name, field)
    for rule in finding.get("rules", []):
        for n, cond in enumerate(rule.get("when", [])):
            if _is_fact_cond(cond):
                column = (f"fact {cond['fact']}", f"facts.{cond['fact']}")
            else:
                fields[_count_field(cond)] = cond
                column = (_count_field(cond), f"{nid}.{_count_field(cond)}")
            if column not in columns:
                columns.append(column)
    names = [c[0] for c in columns]
    inputs = [{"id": f"{nid}_i{j}", "name": name, "field": path} for j, (name, path) in enumerate(columns)]
    rows = []
    for k, rule in enumerate(finding.get("rules", [])):
        cells = {f"{nid}_i{j}": "" for j in range(len(names))}
        for cond in rule.get("when", []):
            if _is_fact_cond(cond):
                cell = f"{nid}_i{names.index('fact ' + cond['fact'])}"
                text = P.cell(cond, many)
                cells[cell] = f"({cells[cell]}) and ({text})" if cells[cell] else text
            else:
                cells[f"{nid}_i{names.index(_count_field(cond))}"] = f">= {int(cond.get('min', 1))}"
        rows.append({"_id": f"{nid}_{k}", **cells, f"{nid}_o": json.dumps(rule["value"])})
    rows.append({"_id": f"{nid}_d", **{f"{nid}_i{j}": "" for j in range(len(names))},
                 f"{nid}_o": json.dumps(finding.get("otherwise"))})
    node = {"id": nid, "name": f"Step {step['key']} finding", "type": "decisionTableNode",
            "position": {"x": 300, "y": 0},
            "content": {"hitPolicy": "first", "inputs": inputs,
                        "outputs": [{"id": f"{nid}_o", "name": "finding", "field": nid}],
                        "rules": rows, "passThrough": False, "inputField": None, "outputPath": None,
                        "executionMode": "single"}}
    return node, fields


# --- expected results -------------------------------------------------------------------------------

def _final(rule, raw, facts, catalog, many, unmapped=frozenset()):
    if raw == "not_satisfied" and P.evaluate(rule.met, facts, many, presence_unknown=True) is None:
        # The requirement fails only because a required item is absent ("is present" on no value): that item
        # is missing from the case, so it is asked for, like any other missing fact.
        blocking = P.blocking_facts(rule.met, facts, many, presence_unknown=True)
        if any((catalog.get(f) or {}).get("availability") == "episode_evidence" for f in blocking):
            return "not_satisfied", blocking
        return "missing_information", blocking
    if raw != "missing":
        return raw, []
    base = compiler._base(rule)  # `when` never makes a rule missing: undecided, it is not applicable
    unknown = base if P.evaluate(base, facts, many) is None else rule.met
    blocking = P.blocking_facts(unknown, facts, many)
    if any(f in unmapped for f in blocking):
        # Preview only (solvability): the project's fact map has no source for it. Make evals ready blocks.
        return "unmapped", [f for f in blocking if f in unmapped]
    if any((catalog.get(f) or {}).get("availability") == "episode_evidence" for f in blocking):
        return "not_satisfied", blocking
    return "missing_information", blocking


def _could_change(rule, facts, unmapped, many):
    """Unmapped facts this rule reads whose value (any of its candidate values) would change its status."""
    mine = [f for f in rule.facts if f in unmapped]
    if not mine:
        return []
    literals = P.atoms(rule.condition) + P.atoms(rule.met)
    now = compiler.reference_status(rule, facts, many)
    out = []
    for fact in mine:
        for value in compiler._candidates(fact, [a for a in literals if a["fact"] == fact], many):
            if compiler.reference_status(rule, {**facts, fact: value}, many) != now:
                out.append(fact)
                break
    return out


def expected(plan, rules, catalog, cases, run_zen, *, many=frozenset(), with_episode=True,
             unmapped=frozenset(), party_details=None, excluded=None, deferred=frozenset()):
    """Expected rule statuses and step findings for each case.

    cases: [{"case_id", "case_kind", "facts": {...}, "parties": [{...}], "episode": {...} or None}]
    rules: {key: GradedRule}. run_zen(jdm, inputs) -> [{result, trace}].
    party_details receives private per-party evidence when the answer maker calls this function.
    deferred identifies path 3 rules whose requirements are evaluated only after the run.
    """
    keys = [k for step in plan["steps"] for k in step.get("rules", []) if k in rules]
    keys = list(dict.fromkeys(keys))
    excluded = excluded or {}
    nodes = [compiler.table(rules[k], many)[0] for k in keys if k not in excluded and k not in deferred]
    model = compiler.jdm(nodes)
    inputs, index = [], []
    for c in cases:
        base = {**c.get("facts", {}), **((c.get("episode") or {}) if with_episode else {})}
        if not with_episode:
            base = {f: v for f, v in base.items()
                    if (catalog.get(f) or {}).get("availability") != "episode_evidence"}
        index.append((c["case_id"], None))
        inputs.append(base)
        for n, party in enumerate(c.get("parties") or []):
            index.append((c["case_id"], n))
            # The dataset check's resolved party view is complete. A missing party value must
            # stay missing even if the case view carries the first party's value for that fact.
            view = party if party_details is not None else {**base, **party}
            inputs.append(view if with_episode else {
                f: v for f, v in view.items() if (catalog.get(f) or {}).get("availability") != "episode_evidence"
            })
    answers = run_zen(model, inputs) if nodes and inputs else [{} for _ in inputs]
    by_case = {}
    for (case_id, party), facts, answer in zip(index, inputs, answers):
        by_case.setdefault(case_id, []).append((party, facts, answer))
    out = {}
    for c in cases:
        missing_results = {fact: result["missing_inputs"]
                           for fact, result in (c.get("rule_results") or {}).items()
                           if result.get("status") == "missing_information"}
        statuses = {}
        details = party_details.setdefault(c["case_id"], {}) if party_details is not None else None
        for key in keys:
            rule, nid = rules[key], compiler.node_id(key)
            if key in excluded:
                statuses[key] = {"status": "unmapped", "row": None, "facts": sorted(excluded[key]),
                                 "kind": rule.kind, "rows_hit": []}
                if details is not None:
                    details[key] = []
                continue
            entries = by_case.get(c["case_id"], [])
            if rule.subject == "party" and len(entries) > 1:
                entries = [e for e in entries if e[0] is not None]
            else:
                entries = entries[:1]
            per = []
            if details is not None:
                details[key] = []
            for party, facts, answer in entries:
                if key in deferred:
                    # A known false case condition rules it out. Otherwise path 3 decides on the sealed run.
                    condition_facts = P.facts_of(rule.condition)
                    applies = (not all(f in facts for f in condition_facts)
                               or P.evaluate(rule.condition, facts, many) is not False)
                    details[key].append({
                        "party": party, "status": "deferred", "row": None, "facts": [],
                        "raw": "missing" if applies else "not_applicable",
                        "inputs": {f: facts[f] for f in rule.facts if f in facts},
                    })
                    continue
                raw = (answer.get("result") or {}).get(nid)
                row = next((t["row"] for t in answer.get("trace", []) if t.get("id") == nid), None)
                status, blocking = _final(rule, raw, facts, catalog, many, unmapped)
                open_facts = _could_change(rule, facts, unmapped, many) if unmapped else []
                if open_facts:
                    # Preview only: a fact the fact map has no source for could change this rule's result.
                    status, blocking = "unmapped", open_facts
                missing_inputs = sorted({dep for fact in rule.facts for dep in missing_results.get(fact, [])})
                if missing_inputs:
                    raw, row, status, blocking = "missing", None, "missing_information", missing_inputs
                per.append({"party": party, "status": status, "row": row, "facts": blocking})
                if details is not None:
                    details[key].append({
                        **per[-1], "raw": raw, "inputs": {fact: facts.get(fact) for fact in rule.facts},
                    })
            worst = min(per, key=lambda p: ORDER.index(p["status"])) if per else {"status": "not_applicable",
                                                                                  "row": None, "facts": []}
            statuses[key] = {"status": worst["status"], "row": worst["row"], "facts": sorted(
                {f for p in per if p["status"] == "missing_information" for f in p["facts"]} or set(worst["facts"])),
                "kind": rule.kind, "rows_hit": sorted({p["row"] for p in per if p["row"]})}
        out[c["case_id"]] = {"case_kind": c.get("case_kind"), "rules": statuses, "facts": c.get("facts", {})}
    # finding tables: one ZEN run over all cases
    tables = [finding_table(step, many) for step in plan["steps"]]
    fmodel = compiler.jdm([t[0] for t in tables])
    finputs = []
    for c in cases:
        # A judged-only table checks applicability. It cannot establish a case finding.
        statuses = {k: v for k, v in out[c["case_id"]]["rules"].items()
                    if rules[k].met is not None and k not in deferred}
        row = {"facts": {k: v for k, v in out[c["case_id"]]["facts"].items()}}
        for step, (node, fields) in zip(plan["steps"], tables):
            row[node["id"]] = counts(statuses, fields, set(step.get("rules", [])))
        finputs.append(row)
    fanswers = run_zen(fmodel, finputs) if finputs else []
    for c, answer in zip(cases, fanswers):
        if party_details is not None:
            party_details[c["case_id"]]["finding_rows"] = {
                str(step["key"]): next((t["row"] for t in answer.get("trace", []) if t.get("id") == node["id"]), None)
                for step, (node, _) in zip(plan["steps"], tables)
            }
        exp = out[c["case_id"]]
        exp["steps"] = {}
        for step, (node, _) in zip(plan["steps"], tables):
            scope = set(step.get("rules", [])) if step.get("asks") == "step" else set(exp["rules"])
            missing = {k: v["facts"] for k, v in exp["rules"].items()
                       if k in scope and v["status"] == "missing_information"} if step.get("asks") else {}
            exp["steps"][str(step["key"])] = {"finding": (answer.get("result") or {}).get(node["id"]),
                                              "missing": missing}
    return out


# --- comparing the agent's record ----------------------------------------------------------------------

def _asked(items):
    out = set()
    for item in items or []:
        if isinstance(item, str):
            out.add(item)
        elif isinstance(item, dict):
            out.update(v for k, v in item.items() if k in ("rule_id", "rule", "fact") and isinstance(v, str))
    return out


def asked_match(missing, asked_items):
    """Every missing rule named (by rule id or one of its facts), and nothing named that is not missing."""
    asked = _asked(asked_items)
    named, used = [], set()
    for key, facts in missing.items():
        rule_id = key.split("@")[0]
        hits = {x for x in asked if x in (key, rule_id) or x in facts}
        if hits:
            named.append(key)
            used |= hits
    extra = sorted(asked - used)
    return {"expected": sorted(missing), "named": sorted(named), "extra": extra,
            "passed": len(named) == len(missing) and not extra}


def grade_case(plan, rules, exp, records, *, judge=None, efficiency=None, case_kind=None, critical_failures=(),
               env_rows=None):
    """Step results (grade_v4_case shape) and the roll-up for one case.

    judge(step key, record, points) scores a step's judged parts and receives env_rows when the episode has them.
    It returns a share (0..1), {"credit", "scored_by", ...}, or None while the judge has not decided.
    A step whose judged part is undecided is "pending judge": its other parts are
    scored now, and the grading is completed when the judge returns (pending_judge lists the steps)."""
    from anvil.rlgym.v3.grade import grade_v4_case

    steps, results, judge_requests, pending = [], {}, [], []
    for step in plan["steps"]:
        key = str(step["key"])
        record = (records or {}).get(key)
        mine = {k: exp["rules"][k] for k in step.get("rules", []) if k in exp["rules"]}
        # A rule the fact map cannot feed is not scored.
        mine = {k: v for k, v in mine.items() if v["status"] != "unmapped"}
        deterministic = {k: v for k, v in mine.items() if rules[k].met is not None}
        case_rules = {k: v for k, v in deterministic.items() if rules[k].kind == "case"}
        # Record and action rules grade what the agent did. One waiting on case data the customer has not
        # provided is not the agent's to do yet; it is in the list of items to ask for instead.
        did_rules = {k: v for k, v in deterministic.items()
                     if rules[k].kind != "case" and v["status"] in ("satisfied", "not_satisfied")}
        agent_rules = (record or {}).get("rules") or {}
        items = []
        for k, v in case_rules.items():
            got = agent_rules.get(k, agent_rules.get(k.split("@")[0], "not_applicable"))
            if v["status"] == "not_applicable" and got == "not_applicable":
                continue
            items.append({"rule": k, "expected": v["status"], "agent": got, "match": got == v["status"],
                          "facts": v["facts"]})
        parts, reason, scored_by = {}, [], None
        if items:
            parts["rule"] = sum(i["match"] for i in items) / len(items)
            if parts["rule"] < 1:
                reason.append("rules missed: " + ", ".join(i["rule"] for i in items if not i["match"]))
        done = [{"rule": k, "status": v["status"]} for k, v in did_rules.items()]
        if done:
            parts["performed"] = sum(d["status"] == "satisfied" for d in done) / len(done)
            if parts["performed"] < 1:
                reason.append("not done: " + ", ".join(d["rule"] for d in done if d["status"] != "satisfied"))
        exp_step = exp["steps"][key]
        asked = None
        if step.get("asks") and (exp_step["missing"] or (record or {}).get("asked_for")):
            asked = asked_match(exp_step["missing"], (record or {}).get("asked_for"))
            parts["authority"] = 1 if asked["passed"] else 0
            if not asked["passed"]:
                reason.append(f"asked for {len(asked['named'])}/{len(asked['expected'])}"
                              + (f", extra {asked['extra']}" if asked["extra"] else ""))
        # For a judged-only rule, "satisfied" here means its applicability predicates held.
        judged = [k for k, v in mine.items() if rules[k].judged and v["status"] != "not_applicable"
                  and (rules[k].met is not None or v["status"] == "satisfied")]
        if judged and record is not None:
            points = [{"rule": k, "point": rules[k].judged, "text": rules[k].text} for k in judged]
            got = judge(key, record, points, **({"env_rows": env_rows} if env_rows else {})) if judge else None
            credit = got.get("credit") if isinstance(got, dict) else got
            judge_requests.append({"step": key, "points": points, "credit": credit,
                                   **({"verdicts": got.get("verdicts"), "scored_by": got.get("scored_by"),
                                       "undecided": got.get("undecided") or []}
                                      if isinstance(got, dict) else {"undecided": []})})
            if credit is not None:
                parts["evidence"] = credit
                if isinstance(got, dict) and got.get("scored_by"):
                    scored_by = got["scored_by"]
            else:
                pending.append(key)
                reason.append("judged part pending the judge")
        finding_ok = record is not None and record.get("finding") == exp_step["finding"]
        if not finding_ok:
            reason.append(f"finding should be {exp_step['finding']}"
                          + ("" if record is not None else " (no record: the step was not finished)"))
        # A step whose judged part waits for the judge is not passed: it is pending, and the case is not counted.
        passed = finding_ok and all(v == 1 for v in parts.values()) and key not in pending
        steps.append({"name": key, "finishing": bool(step.get("outcome")), "mandatory": True,
                      "result_kind": "decision" if step.get("outcome") else "rule_outcome", "parts": list(parts)})
        results[key] = {"passed": passed, "parts": parts, "answer_credit": int(finding_ok),
                        "expected": {"finding": exp_step["finding"], "missing": exp_step["missing"]},
                        "actual": {"finding": (record or {}).get("finding"),
                                   "asked_for": (record or {}).get("asked_for")},
                        "reason": "; ".join(reason) or "matches the rules", "items": items, "performed": done,
                        "asked": asked, "scored_by": scored_by, "pending_judge": key in pending,
                        "name": step.get("name") or key}
    outcome_key = next(str(s["key"]) for s in plan["steps"] if s.get("outcome"))
    solved = results[outcome_key]["answer_credit"] == 1
    rolled = grade_v4_case(steps, results, solved, list(critical_failures), efficiency=efficiency or {},
                           case_kind=case_kind)
    rolled["judge_requests"] = judge_requests
    rolled["pending_judge"] = pending
    if pending:  # waiting for the judge: no score and not passed until it is complete
        rolled["score"] = None
        rolled["outcome"] = {**rolled["outcome"], "passed": False}
    return rolled
