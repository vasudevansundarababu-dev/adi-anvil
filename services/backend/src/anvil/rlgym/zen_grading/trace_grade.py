"""Trace grader: compare an episode's rule traces with the case's pinned answer (contract zen-trace-grader.v1.1,
sections 2, 4, 5 and 6; design GRADER-DESIGN-ZEN-TRACE revision 2, section 5).

The grader never runs a rule table. Episode facts the fact map writes as expressions are worked out by the caller
with ZEN's expression evaluator, as grading does today (v1.1, L4-3); this module itself never calls ZEN. It reads:
  - the case answer (adi.case-answer.v1, grading side only, made once by the RL Gym),
  - the episode's rule traces (adi.rule-trace.v1, kept by the rule service),
  - the episode's write-tool calls with their `evaluation_ids`, its decision and its step records,
  - for record, action and timing rules only: the episode's own evidence facts (`facts.episode_facts`).

Paths, per step:
  1 case rules from traces: rules called (right, missing, extra); per party; a rule's values are right only when
    the party matches and every input is right (each input is also reported); the result is kept to explain.
  2 missing items: the answer's items against those the agent named (step record or a request it sent).
  3 record, action and timing rules: from the episode's own evidence, with the library's predicate evaluator.
  4 guidance rules: to the existing judge.
Rule-triggered actions are graded from their supporting evaluation ids.

Counting: the last call per step, rule and party counts; a rule decided without rule.run is not called; a call to a
rule that does not apply is an extra. Efficiency is reported beside the score and never changes it (principle 19).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from anvil.rlgym.v3.step_order import NOT_COMPLETED
from anvil.rlgym.zen_grading import party_roles

SCHEMA = "adi.trace-grade.v1"
CONTRACT = "zen-trace-grader.v1.1"
ANSWER_SCHEMA = "adi.case-answer.v1"
TRACE_SCHEMA = "adi.rule-trace.v1"
_ABSENT = object()


class AnswerError(ValueError):
    pass


# --- reading the answer and the traces ---------------------------------------------------------------------------


def _party_id(party):
    return (party or {}).get("id")


def _party_role(party):
    return (party or {}).get("role")


def _same_role(left, right):
    """Decision #114.1: a role named in the case's words or the RL Gym's is the same role."""
    return left == right or party_roles.same(left, right)


# Older libraries name this input as an equality. For a record rule it is
# satisfied by performing the versioned call and recording the disposition.
DISPOSITION_FACT = "agent_decision_equals_computed"


def check_answer(answer):
    """The shape rules the grader relies on (contract section 2). Raises AnswerError."""
    if not isinstance(answer, dict) or answer.get("schema") != ANSWER_SCHEMA:
        raise AnswerError(f"The case answer must be {ANSWER_SCHEMA}.")
    for field in (
        "case_id",
        "rules",
        "missing_items",
        "required_actions",
    ):
        if field not in answer:
            raise AnswerError(f"The case answer has no {field!r}.")
    for row in answer["rules"]:
        if "@" not in str(row.get("rule", "")):
            raise AnswerError(f"Rule key without a version: {row.get('rule')!r}.")
        if row.get("kind") not in ("case", "record", "action"):
            raise AnswerError(f"Rule {row.get('rule')}: kind must be case, record or action.")
        if not _party_id(row.get("party")):
            raise AnswerError(f"Rule {row.get('rule')}: no party.")


def _episode_traces(traces, episode_id):
    """This episode's traces in call order; a record of another episode is not this episode's evidence."""
    mine = [t for t in traces or [] if t.get("episode_id") == episode_id and t.get("evaluation_id")]
    return sorted(mine, key=lambda t: (t.get("seq") is None, t.get("seq") or 0))


# --- comparing values ---------------------------------------------------------------------------------------------


def _number(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _when(value, kind):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return stamp.date() if kind == "date" else stamp


def same_value(expected, given, item=None, *, name=False):
    """Compared as values: empty (null) is not false; dates, amounts and codes by value; names by the name matcher."""
    expected = None if expected is _ABSENT else expected
    given = None if given is _ABSENT else given
    if expected is None or given is None:
        return expected is None and given is None
    if isinstance(expected, bool) or isinstance(given, bool):
        return type(expected) is type(given) and expected == given
    if isinstance(expected, list) or isinstance(given, list):
        if not (isinstance(expected, list) and isinstance(given, list)) or len(expected) != len(
            given
        ):
            return False
        left = sorted(json.dumps(x, sort_keys=True) for x in expected)
        right = sorted(json.dumps(x, sort_keys=True) for x in given)
        return left == right
    kind = (item or {}).get("type")
    if kind in ("date", "datetime"):
        a, b = _when(expected, kind), _when(given, kind)
        return a is not None and a == b
    if isinstance(expected, (int, float, Decimal)) or kind in ("number", "integer"):
        a, b = _number(expected), _number(given)
        return a is not None and a == b
    if isinstance(expected, str) and isinstance(given, str):
        if name:
            from anvil.rlgym.zen_grading import name_match

            return name_match.score(expected, given)[0] >= name_match.threshold()
        return expected.strip() == given.strip()
    return expected == given


def _show(value):
    return None if value is _ABSENT else value


# --- path 1: case rules from the traces ----------------------------------------------------------------------------


def _path1(step, expected, last, by_key, catalog, name_facts, pins):
    called = {"right": [], "missing": [], "extra": []}
    values, results = [], []
    for row in expected:
        key = (step, row["rule"], _party_id(row["party"]))
        ref = {"rule": row["rule"], "party": row["party"]}
        call = last.get(key)
        if call is None:
            called["missing"].append(ref)
            results.append({**ref, "expected": row.get("expected_result"), "got": None})
            continue
        party_right = _same_role(_party_role(call.get("party")), _party_role(row["party"]))
        pinned = (pins or {}).get("rules") or {}
        version_right = call.get("rule") == row["rule"] and (
            row["rule"] not in pinned or call.get("table_sha256") == pinned[row["rule"]]
        )
        given = call.get("inputs") or {}
        every = True
        for fact, want in (row.get("expected_inputs") or {}).items():
            got = given.get(fact, _ABSENT)
            ok = same_value(want, got, (catalog or {}).get(fact), name=fact in name_facts) or (
                fact == "party_role" and _same_role(want, _show(got)))
            every &= ok
            values.append(
                {
                    "rule": row["rule"],
                    "party": row["party"],
                    "fact": fact,
                    "expected": want,
                    "given": _show(got),
                    "right": ok,
                }
            )
        results.append(
            {
                **ref,
                "expected": row.get("expected_result"),
                "got": call.get("result"),
                "evaluation_id": call["evaluation_id"],
                "matched_row": call.get("matched_row"),
                "expected_row": row.get("matched_row"),
            }
        )
        entry = {
            **ref,
            "evaluation_id": call["evaluation_id"],
            "party_right": party_right,
            "version_right": version_right,
            "values_right": every,
        }
        (
            called["right"]
            if party_right and version_right and every
            else called.setdefault("wrong", [])
        ).append(entry)
    return called, values, results


def _extras(steps, last, answer, excluded):
    """Calls whose step, rule and party no applying case rule asks for. A call under a step the procedure does not
    have goes to the step the answer gives the rule, else to the last step (it is never free)."""
    applying = {
        (r["step"], r["rule"], _party_id(r["party"]))
        for r in answer["rules"]
        if r.get("applies") and r["kind"] == "case"
    }
    # Record, action and guidance rules that apply are graded by paths 3 and 4: running them is not an extra.
    graded_elsewhere = {
        (r["step"], r["rule"], _party_id(r["party"]))
        for r in answer["rules"]
        if r.get("applies") and r["kind"] != "case"
    }
    graded_elsewhere |= {
        (g.get("step"), g.get("rule"), _party_id(g.get("party")))
        for g in answer.get("guidance_rules") or []
        if g.get("applies")
    }
    rule_step = {r["rule"]: r["step"] for r in answer["rules"]}
    out = {}
    for key, call in last.items():
        if key in applying or key in graded_elsewhere or key[:2] in excluded:
            continue
        step, rule, _ = key
        note = None
        if step not in steps:
            note = f"run under a step the procedure does not have: {step!r}"
            step = rule_step.get(rule) if rule_step.get(rule) in steps else steps[-1]
        does_not_apply = any(
            r["rule"] == rule and _party_id(r["party"]) == key[2] and not r.get("applies")
            for r in answer["rules"]
        )
        out.setdefault(step, []).append(
            {
                "rule": rule,
                "party": call.get("party"),
                "evaluation_id": call["evaluation_id"],
                "note": note
                or ("does not apply" if does_not_apply else "not a rule of this step or party"),
            }
        )
    return out


# --- path 2: missing items ----------------------------------------------------------------------------------------


def _named(item):
    """(rule key or id, party id or None) or an item id, from what the agent named."""
    if isinstance(item, str):
        return {"id": item}
    if isinstance(item, dict):
        party = item.get("party")
        return {
            "id": item.get("id"),
            "rule": item.get("rule") or item.get("rule_id"),
            "fact": item.get("fact"),
            "party_id": _party_id(party)
            if isinstance(party, dict)
            else item.get("party_id", party),
        }
    return {}


def _matches_item(expected, named, aliases=None):
    """aliases: {id the agent sees: id in the case answer} for this case's own parties (decisions #106, #114.3), so an
    item named by either id of the same party matches; no other id maps."""
    party = named.get("party_id")
    if party is not None:
        party = (aliases or {}).get(str(party), party)
    party_ok = party is None or str(party) == str(_party_id(expected.get("party")))
    for key in ("id", "fact"):
        if named.get(key) and named[key] == expected.get("id"):
            return party_ok
    rule = named.get("rule")
    if not rule:
        return False
    same_rule = rule == expected.get("rule") or rule == str(expected.get("rule", "")).split("@")[0]
    return same_rule and party_ok


def _path2(expected_items, named_items, aliases=None, ungraded=()):
    """ungraded: items of answer rows left out of grading (decision #115): naming one is neither right nor extra."""
    got = [_named(x) for x in named_items]
    used, right, missing = set(), [], []
    for item in expected_items:
        hit = next((n for n, g in enumerate(got) if n not in used and _matches_item(item, g, aliases)), None)
        if hit is None:
            missing.append(item)
        else:
            used.add(hit)
            right.append(item)
    extra = [named_items[n] for n, g in enumerate(got)
             if n not in used and not any(_matches_item(item, g, aliases) for item in ungraded)]
    return {"right": right, "missing": missing, "extra": extra}


# --- path 3: record, action and timing rules from the episode's own evidence ---------------------------------------


def episode_rule_status(rule, case_inputs, episode, catalog, many=frozenset()):
    """A record, action or timing rule on the episode's evidence, with the library's predicate evaluator (no ZEN).
    A requirement that cannot be decided because the agent's own evidence is absent is not met: it did not do it."""
    from anvil.rlgym.zen_grading import compiler
    from anvil.rlgym.zen_grading import predicate as P

    known = {**(case_inputs or {}), **(episode or {})}
    status = compiler.reference_status(rule, known, many)
    if status != "missing":
        return status, []
    blocking = P.blocking_facts(rule.met, known, many) if rule.met is not None else []
    if not blocking or any(
        (catalog.get(f) or {}).get("availability") == "episode_evidence" for f in blocking
    ):
        return "not_satisfied", blocking
    return "waiting_on_case_data", blocking


def _path3(rows, rules, episode, catalog, many, action_evidence, disposition):
    out = []
    for row in rows:
        rule = (rules or {}).get(row["rule"])
        if rule is None or rule.met is None:
            out.append(
                {
                    "rule": row["rule"],
                    "party": row["party"],
                    "kind": row["kind"],
                    "status": "not_graded",
                    "right": None,
                    "note": "no compiled requirement for this rule",
                }
            )
            continue
        local = {**(episode or {}), **action_evidence.get(row["rule"], {})}
        if rule.kind == "record" and DISPOSITION_FACT in rule.facts:
            local[DISPOSITION_FACT] = disposition(row)
        status, blocking = episode_rule_status(
            rule, row.get("expected_inputs"),
            local, catalog, many
        )
        right = {"satisfied": True, "not_satisfied": False}.get(status)
        out.append(
            {
                "rule": row["rule"],
                "party": row["party"],
                "kind": row["kind"],
                "status": status,
                "right": right,
                "facts": sorted(blocking),
            }
        )
    return out


# --- path 4: guidance rules to the judge ---------------------------------------------------------------------------


def _path4(step, rows, rules, record, judge, env_rows):
    if not rows or record is None:
        return [], None, []
    points = [
        {
            "rule": g["rule"],
            "party": g.get("party"),
            "point": getattr((rules or {}).get(g["rule"]), "judged", None),
            "text": getattr((rules or {}).get(g["rule"]), "text", None),
        }
        for g in rows
    ]
    got = (
        judge(step, record, points, **({"env_rows": env_rows} if env_rows else {}))
        if judge
        else None
    )
    credit = got.get("credit") if isinstance(got, dict) else got
    verdict = {
        "points": points,
        "credit": credit,
        **(
            {"verdicts": got.get("verdicts"), "scored_by": got.get("scored_by")}
            if isinstance(got, dict)
            else {}
        ),
    }
    return [verdict], credit, [g["rule"] for g in rows] if credit is None else []


# --- decision and actions -----------------------------------------------------------------------------------------


def _mapped_support(cited, needed, answer, by_id, valid):
    if needed in ((), []) and not cited:
        return True, None  # the action still had to be taken; its supporting rules have known gaps
    if not cited or not needed or any(evaluation not in valid for evaluation in cited):
        return False, "does not cite valid evaluations for this action"
    have = {
        (by_id[i]["step"], by_id[i]["rule"], _party_id(by_id[i]["party"])) for i in cited
    }
    need = {
        (r["step"], r["rule"], _party_id(r["party"]))
        for r in answer["rules"]
        if r.get("answer_evaluation") in needed
    }
    return (True, None) if need <= have else (False, "does not point to the evaluations it rests on")


def _match_actions(candidates):
    """Assign each valid write at most once, even when obligations share alternatives."""
    owners = {}

    def assign(need, seen):
        for index, _, valid, _ in candidates[need]:
            if not valid or index in seen:
                continue
            seen.add(index)
            if index not in owners or assign(owners[index], seen):
                owners[index] = need
                return True
        return False

    for need in range(len(candidates)):
        assign(need, set())
    return {need: index for index, need in owners.items()}


def _actions(answer, episode, by_id, *, mapping=None, valid=frozenset(), excluded=None):
    from anvil.rlgym.zen_grading import action_map

    taken = list(episode.get("actions") or [])
    required = answer["required_actions"]
    choices = [(need["action"],) for need in required]
    if mapping:
        mapped = action_map.obligations(mapping, answer["rules"], excluded=excluded)
        for tools, ids in mapped:
            need = {"action": tools[0], "rests_on": list(ids or ())}
            if need not in required:
                raise AnswerError("A rule-required action differs from the pinned eval plan.")
            choices[required.index(need)] = tools
        if "decision" in answer and any(entry["trigger"] == "decision" for entry in mapping):
            # An old pin can still contain writes sourced from its retired decision.
            required = [{"action": tools[0], "rests_on": list(ids or ())} for tools, ids in mapped]
            choices = [tools for tools, _ in mapped]
    candidates = []
    for i, (need, tools) in enumerate(zip(required, choices, strict=True)):
        rests_on = need.get("rests_on")
        candidates.append([
            (n, a, *(
                _mapped_support(a.get("evaluation_ids") or [], rests_on, answer, by_id, valid)
            ))
            for n, a in enumerate(taken)
            if a.get("action") in tools
        ])
    matched = _match_actions(candidates) if mapping else {}
    reserved = set(matched.values())
    used, out = set(), []
    for i, (need, checked) in enumerate(zip(required, candidates, strict=True)):
        mine = [c for c in checked if c[0] not in used and (c[0] not in reserved or c[0] == matched.get(i))]
        if not mine:
            out.append(
                {
                    "action": need["action"],
                    "required": True,
                    "right": False,
                    "rests_on_valid": False,
                    "note": "not taken",
                }
            )
            continue
        preferred = next((c for c in mine if c[0] == matched.get(i)), None)
        n, a, rests, note = preferred or next((c for c in mine if c[2]), mine[0])
        used.add(n)
        out.append(
            {
                "action": a["action"],
                "required": True,
                "right": True,
                "rests_on_valid": rests,
                "evaluation_ids": list(a.get("evaluation_ids") or []),
                **({"note": note} if note else {}),
            }
        )
    for n, a in enumerate(taken):
        if n in used:
            continue
        ids = a.get("evaluation_ids") or []
        forged = [i for i in ids if i not in by_id]
        out.append(
            {
                "action": a.get("action"),
                "required": False,
                "right": False,
                "rests_on_valid": bool(ids) and not forged,
                "evaluation_ids": list(ids),
                "note": "not required by any rule in this case"
                + (f"; evaluation ids the tool never issued: {forged}" if forged else ""),
            }
        )
    return out


# --- efficiency (beside the score) -------------------------------------------------------------------------------


def _efficiency(traces, calls, episode):
    timing = episode.get("timing") or {}
    return {
        "rule_calls": len(traces),
        "repeat_calls": sum(n - 1 for n in calls.values()),
        "refused_calls": episode.get("refused_calls", 0),
        "seconds_to_first_action": timing.get("seconds_to_first_action"),
        "seconds_to_decision": timing.get("seconds_to_decision"),
    }


# --- one result per step ------------------------------------------------------------------------------------------


def grade(
    answer,
    traces,
    episode,
    *,
    steps=None,
    records_by_step=None,
    episode_evidence=None,
    rules=None,
    catalog=None,
    many=frozenset(),
    judge=None,
    env_rows=None,
    name_facts=frozenset(),
    action_mapping=None,
    action_evidence=None,
    excluded=frozenset(),
    finished=True,
):
    """Grade one episode against its case answer (contract section 6).

    episode: {"episode_id", "actions": [{"action", "evaluation_ids", "items"?}], "decision": {"decision",
    "evaluation_ids"}, "timing"?, "refused_calls"?}. steps: the procedure's step keys in order (default: the
    answer's). records_by_step: the agent's complete_step outputs. episode_evidence: facts.episode_facts output.
    rules: {key: GradedRule} for paths 3 and 4. judge: the existing judge callable (path 4).
    """
    check_answer(answer)
    catalog = catalog or {}
    records_by_step = records_by_step or {}
    episode_id = episode.get("episode_id")
    mine = _episode_traces(traces, episode_id)
    by_id = {t["evaluation_id"]: t for t in mine}
    last, calls = {}, {}
    for t in mine:
        key = (t.get("step"), t.get("rule"), _party_id(t.get("party")))
        last[key] = t
        calls[key] = calls.get(key, 0) + 1
    order = [str(s) for s in (steps or list(dict.fromkeys(r["step"] for r in answer["rules"])))]
    rule_step = {(r["rule"], _party_id(r["party"])): r["step"] for r in answer["rules"]}
    extras = _extras(order, last, answer, excluded)
    request_items = [i for a in episode.get("actions") or [] for i in (a.get("items") or [])]

    def _expected_step(m):
        """A missing item's step (v1.1 L4-5), else the step of its rule for that party (v1)."""
        return (
            str(m["step"])
            if m.get("step") is not None
            else rule_step.get((m.get("rule"), _party_id(m.get("party"))))
        )

    item_steps = {m.get("id"): _expected_step(m) for m in answer["missing_items"]}
    first_asking = next(
        (s for s in order if s in item_steps.values()), order[-1] if order else None
    )

    def _item_step(item):
        """The step an item the agent named belongs to: its rule's step, else its id's; else the first step
        that asks for items (so an item that fits nowhere is counted once, as an extra)."""
        n = _named(item)
        rule = n.get("rule")
        if rule:
            party = n.get("party_id")
            party = (episode.get("party_aliases") or {}).get(str(party), party) if party is not None else None
            hit = rule_step.get((rule, party)) or next(
                (st for (r, _), st in rule_step.items() if r == rule or r.split("@")[0] == rule),
                None,
            )
            if hit in order:
                return hit
        return item_steps.get(n.get("id")) or first_asking

    def disposition(row):
        call = last.get((row["step"], row["rule"], _party_id(row["party"])))
        pin = ((answer.get("pins") or {}).get("rules") or {}).get(row["rule"])
        recorded = (episode.get("decision") or {}).get("decision")
        return bool(call and _same_role(_party_role(call.get("party")), _party_role(row["party"]))
                    and (pin is None or call.get("table_sha256") == pin)
                    and isinstance(recorded, str) and recorded.strip())

    out_steps = []
    for step in order:
        applying = [r for r in answer["rules"] if r["step"] == step and r.get("applies")]
        case_rows = [r for r in applying if r["kind"] == "case"]
        did_rows = [r for r in applying if r["kind"] != "case"]
        guide_rows = [
            g
            for g in answer.get("guidance_rules") or []
            if g.get("step") == step and g.get("applies")
        ]
        exp_items = [m for m in answer["missing_items"] if _expected_step(m) == step]
        record = records_by_step.get(step)
        named = list((record or {}).get("asked_for") or [])
        if not named:
            # Items asked for in a request the agent sent count when its step record names none.
            named = [i for i in request_items if _item_step(i) == step]
        if not (case_rows or did_rows or guide_rows or exp_items or named or extras.get(step)):
            continue
        called, values, results = _path1(
            step, case_rows, last, by_id, catalog, name_facts, answer.get("pins")
        )
        called["extra"] = extras.get(step, [])
        wrong = called.pop("wrong", [])
        items = _path2(exp_items, named, episode.get("party_aliases"), answer.get("ungraded_missing_items") or ())
        episode_rules = _path3(
            did_rows, rules, episode_evidence, catalog, many, action_evidence or {}, disposition
        )
        guidance, judged, pending = _path4(step, guide_rows, rules, record, judge, env_rows)

        parts = {}
        rule_total = len(case_rows) + len(called["extra"])
        if rule_total:
            parts["rule"] = len(called["right"]) / rule_total
        scored = [e for e in episode_rules if e["right"] is not None]
        if scored:
            parts["performed"] = sum(e["right"] for e in scored) / len(scored)
        if exp_items or named:
            parts["authority"] = 1 if not items["missing"] and not items["extra"] else 0
        if guide_rows and record is not None and judged is not None:
            parts["evidence"] = judged
        answer_credit = (
            (sum(r["got"] == r["expected"] for r in results) / len(results)) if results else 1
        )
        reasons = []
        if called["missing"]:
            reasons.append(
                "rules not run: "
                + ", ".join(f"{m['rule']} [{_party_id(m['party'])}]" for m in called["missing"])
            )
        if wrong:
            reasons.append(
                "wrong party, version or values: "
                + ", ".join(f"{w['rule']} [{_party_id(w['party'])}]" for w in wrong)
            )
        if called["extra"]:
            reasons.append("extra rules: " + ", ".join(e["rule"] for e in called["extra"]))
        if items["missing"] or items["extra"]:
            reasons.append(
                f"items asked for {len(items['right'])}/{len(exp_items)}"
                + (f", extra {len(items['extra'])}" if items["extra"] else "")
            )
        if scored and parts["performed"] < 1:
            reasons.append("not done: " + ", ".join(e["rule"] for e in scored if not e["right"]))
        if pending:
            reasons.append("judged part pending the judge")
        out_steps.append(
            {
                "step": step,
                "rules_called": {
                    "right": called["right"],
                    "missing": called["missing"],
                    "extra": called["extra"],
                    "wrong": wrong,
                },
                "values": values,
                "results": results,
                "missing_items": items,
                "episode_rules": episode_rules,
                "guidance": guidance,
                "parts": parts,
                "answer_credit": answer_credit,
                "pending_judge": pending,
                "reason": "; ".join(reasons) or "matches the answer",
            }
        )

    valid = {
        call["evaluation_id"]
        for step in out_steps
        for call in step["rules_called"]["right"]
        if any(result.get("evaluation_id") == call["evaluation_id"]
               and result["expected"] == result["got"] for result in step["results"])
    }
    actions = _actions(answer, episode, by_id, mapping=action_mapping, valid=valid,
                       excluded={rule for _, rule in excluded})
    for s in out_steps:
        full = (
            all(v == 1 for v in s["parts"].values())
            and s["answer_credit"] == 1
            and not s["pending_judge"]
        )
        none = all(v == 0 for v in s["parts"].values()) and s["answer_credit"] == 0
        s["result"] = "pass" if full else ("fail" if none else "partial")
    return {
        "schema": SCHEMA,
        "case_id": answer["case_id"],
        "episode_id": episode_id,
        "steps": out_steps,
        "actions": actions,
        "finished": finished,
        "efficiency": _efficiency(mine, calls, episode),
        "foreign_traces": sorted(
            str(t.get("evaluation_id")) for t in traces or [] if t.get("episode_id") != episode_id
        ),
        "answer_pins": answer.get("pins"),
    }


# --- into the existing roll-up (grade_v4_case) -------------------------------------------------------------------


def roll_up(graded, plan, *, case_kind=None, critical_failures=(), efficiency=None,
            procedure=None, order=None):
    """The per-step results into grade_v4_case, so outcome, process and skills tally (principle 19).

    plan: the eval plan ({"steps": [{"key", "name"?, "outcome"?}]}). The finishing step is the plan's outcome step;
    it always takes part (finishing the case counts) and passes only when the case is solved."""
    from anvil.rlgym.v3.grade import grade_v4_case

    by_step = {s["step"]: s for s in graded["steps"]}
    steps, results = [], {}
    outcome = next((str(step["key"]) for step in plan["steps"] if step.get("outcome")), None)
    actions_ok = all(action["right"] and action["rests_on_valid"]
                     for action in graded["actions"] if action["required"])
    outcome_result = by_step.get(outcome)
    solved = bool(graded["finished"] and outcome_result and outcome_result["result"] == "pass" and actions_ok)
    for p in plan["steps"]:
        key = str(p["key"])
        name = p.get("name") or key
        finishing = bool(p.get("outcome"))
        missing = (order or {}).get(name)
        line = by_step.get(key)
        if line is None and not finishing and missing is None:
            continue
        line = line or {
            "parts": {},
            "answer_credit": 1,
            "pending_judge": [],
            "reason": "matches the answer",
            "result": "pass",
        }
        credit = int(solved) if finishing else line["answer_credit"]
        if missing and NOT_COMPLETED in missing:
            credit = 0  # a step never completed earns no result credit
        passed = (
            line["result"] == "pass"
            and not line["pending_judge"]
            and (not finishing or solved)
        )
        parts, reason = dict(line["parts"]), line["reason"]
        if missing is not None:
            parts["order"] = int(not missing)
        if missing:
            reason += " Order requirements unmet: " + ", ".join(missing) + "."
        steps.append(
            {
                "name": key,
                "finishing": finishing,
                "mandatory": True if procedure is None else procedure[name]["mandatory"],
                "result_kind": "decision" if finishing else "rule_outcome",
                "parts": list(parts),
            }
        )
        results[key] = {
            "passed": passed and not missing,
            "parts": parts,
            "answer_credit": credit,
            "reason": reason,
            "name": name,
            "pending_judge": line["pending_judge"],
            "trace_grade": line,
        }
    pending = [k for k, r in results.items() if r["pending_judge"]]
    rolled = grade_v4_case(
        steps,
        results,
        solved,
        list(critical_failures),
        efficiency={**(efficiency or {}), "trace": graded["efficiency"]},
        case_kind=case_kind,
    )
    rolled["pending_judge"] = pending
    if pending:  # waiting for the judge: no score and not passed until it is complete
        rolled["score"] = None
        rolled["outcome"] = {**rolled["outcome"], "passed": False}
    rolled["trace_grade"] = {
        k: graded[k]
        for k in (
            "schema",
            "case_id",
            "episode_id",
            "actions",
            "efficiency",
            "answer_pins",
        )
    }
    return rolled


# --- from a played episode --------------------------------------------------------------------------------------


def episode_from_trace(trace, records_by_step, plan, *, episode_id=None):
    """The episode the grader reads, from the run's trace and the agent's step records.

    Actions are the applied write-tool calls, with the optional `evaluation_ids` and `items` of their arguments
    (contract section 5). The decision is the outcome step's finding; the ids it rests on are that record's
    `evaluation_ids`, else those of the applied write-tool call whose `decision` argument is that finding."""
    trace = trace or {}
    actions = []
    for call in trace.get("actions") or []:
        if call.get("applied", True) is False:
            continue
        arguments = call.get("arguments") or {}
        actions.append(
            {
                "action": call.get("operation_id"),
                "evaluation_ids": list(arguments.get("evaluation_ids") or []),
                "items": list(arguments.get("items") or []),
                "decision": arguments.get("decision"),
            }
        )
    outcome = next((str(s["key"]) for s in plan["steps"] if s.get("outcome")), None)
    record = (records_by_step or {}).get(outcome) or {}
    given = record.get("finding")
    ids = record.get("evaluation_ids")
    if not ids and given is not None:
        ids = next((a["evaluation_ids"] for a in actions if a["decision"] == given), [])
    return {
        "episode_id": episode_id or trace.get("episode_id"),
        "actions": [{k: v for k, v in a.items() if k != "decision"} for a in actions],
        "decision": {"decision": given, "evaluation_ids": list(ids or [])},
        "timing": trace.get("timing") or {},
        "party_aliases": dict(trace.get("party_aliases") or {}),
        "refused_calls": trace.get("refused_rule_calls", 0),
    }


def case_inputs(answer):
    """The whole-case true values the answer holds (rules about the case, not one party), for episode facts that
    read case facts. Party values stay on each party's row."""
    out = {}
    for row in answer["rules"]:
        if _party_role(row.get("party")) == "case":
            out.update(row.get("expected_inputs") or {})
    return out


def _invented_facts(answer, records, catalog, case_values, fact_map):
    from anvil.rlgym.zen_grading import facts

    whole, parties = dict(case_values), {}
    for row in answer["rules"] + answer.get("guidance_rules", []):
        party = row["party"]
        if _party_role(party) == "case":
            continue
        own = parties.setdefault(str(_party_id(party)), {})
        own.update({key: value for key, value in (row.get("expected_inputs") or {}).items()
                    if value is not None})
    for item in answer["missing_items"]:
        party = item["party"]
        target = whole if _party_role(party) == "case" else parties.setdefault(str(_party_id(party)), {})
        target.setdefault(item["id"], None)
    scoped = {key for key, entry in (fact_map.get("facts") or {}).items() if entry.get("party")}
    # Some maps use per-party rule inputs without marking the map entry as party-scoped.
    scoped.update(key for own in parties.values() for key in own if key not in whole)
    return facts.invented_facts(records, whole, catalog, parties=parties, party_facts=scoped)


RUN_FACT_SOURCES = {
    "agent_invented_fact": lambda answer, episode, **inputs: _invented_facts(answer, **inputs),
}


def _equals_pinned_rule_result(answer, spec, *, evidence, catalog):
    from anvil.rlgym.common import require
    from anvil.rlgym.zen_grading import value_rules

    fact = spec["expected_fact"]
    allowed = catalog[fact]["allowed_values"]
    pinned = (answer.get("rule_results") or {}).get(fact) or {}
    expected = pinned.get("value")
    proposal = evidence.get(spec["proposed_fact"])
    if pinned.get("status") == value_rules.MISSING and expected is None:
        return proposal is None
    require(expected in allowed, "CONTENT_BLOCKED", f"The pinned case answer has no valid rule result for {fact}.")
    return isinstance(proposal, str) and proposal == expected


def catalog_run_facts(answer, catalog, needed, evidence):
    """Resolve registered run facts by their owning catalog entry's fact id."""
    from anvil.rlgym.zen_grading import value_rules

    methods = {value_rules.COMPARE: _equals_pinned_rule_result}
    result = {}
    for key in needed:
        spec = catalog.get(key, {}).get("run_fact")
        if spec:
            result[key] = methods[spec["method"]](answer, spec, evidence=evidence, catalog=catalog)
    return result
