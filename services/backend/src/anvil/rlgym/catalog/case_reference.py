"""D-98: each proven case's full right answer, made in the dataset proof.

The right answer is worked out, never typed: from the approved fixed (ZEN) rule answers on the case's bank facts,
from the bank facts the environment's own tools returned in the proof, from the project's confirmed Setup (for
citations) and, for the end state, from replaying the decision through the environment. It holds, per case:

- `steps`: for every check the eval set maps to a step, the trusted inputs that check reads (its expected value);
- `exemplar`: the reference play, the tool calls that proved the case, in order, placed on the steps whose records
  they return, with the decision, review and gate clearances the environment accepted;
- `start_state` / `end_state`: the environment's state before and after the decision (the end state check reads it).

A value with no rule answer or bank fact behind it stays missing, and that check is listed "no right answer" with the
reason in plain words. A check the LLM judge grades needs no expected value: the judge grades it against the policy
quote. Nothing here names a template, project, bank or case (principle 16).
"""

from jsonschema import Draft202012Validator

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring.basic_evaluators import FORMAT_V1, FORMATS

JUDGE, CUSTOM = 13, 15
CHECK_NAMES = {
    1: "rule check", 2: "calculation", 3: "exact value", 4: "list of values", 5: "record retrieval",
    6: "evidence", 7: "citations", 8: "plan and order", 9: "action performed", 10: "authority",
    11: "end state", 12: "safety", 13: "LLM judge", 14: "format", 15: "custom code",
}
# Checks whose expected value the proof does not work out yet: they stay missing, never guessed.
NOT_WORKED_OUT = {
    2: "The proof does not work out which bank facts a calculation adds up.",
    4: "The proof does not work out the expected list of values.",
    5: "The proof does not work out the expected records for a record retrieval check.",
    15: "Custom code checks are not run by the benchmark yet.",
}
# The environment declares what each operation does; these are the effects the reference play relies on.
DECISION, REVIEW, CLEAR = "case_action", "review", "check"


def _missing(out, step, identifier, reason):
    out.append({"step": step, "check": CHECK_NAMES.get(identifier, str(identifier)),
                "evaluator_id": identifier, "reason": reason})


def _scalar(answer):
    """A rule answer as a step states it: a one-field answer is its value, as the rule check compares it."""
    if isinstance(answer, dict) and len(answer) == 1:
        return next(iter(answer.values()))
    return answer


def _agrees(output, ref, answer):
    """Whether a step output passes the registered rule check for `ref` (`rule_studio.grade_registered`)."""
    actual = output[ref] if isinstance(output, dict) and ref in output else output
    expected = answer
    if isinstance(expected, dict) and len(expected) == 1 and not isinstance(actual, dict):
        expected = next(iter(expected.values()))
    return jcs_sha256(expected) == jcs_sha256(actual)


def _values(answer):
    if isinstance(answer, dict):
        for value in answer.values():
            yield from _values(value)
    elif isinstance(answer, list):
        for value in answer:
            yield from _values(value)
    else:
        yield answer


def _reads(step):
    out = {}
    for item in step.get("reads") or []:
        collection, _, field = item.partition(".")
        if field:
            out.setdefault(collection, []).append(field)
    return out


def _key(record, columns):
    return "/".join(str(record.get(column)) for column in columns)


def _operation(spec, effect):
    found = [row for row in spec.get("operations", []) if row.get("effect") == effect]
    return found[0] if len(found) == 1 else None


def _listed(operation, name, rule, template):
    """The names an argument takes: its schema's enum, or (D-103) the procedure list its `choices` names, from the
    case's own template (the environment version carries no template's names)."""
    source = (operation.get("choices") or {}).get(name)
    if source:
        return [item.get("name") for item in (template or {}).get(source) or [] if isinstance(item, dict)]
    return (rule or {}).get("enum") or []


def _arguments(operation, subject, decision=None, named=None, template=None):
    """An operation's arguments from its own input schema: the case subject's identity and, for the decision tool,
    the decision name where the argument lists it (D-99: for a review or gate tool, the review's or gate's name where
    the argument lists it, `named`). None when a required input has no such source."""
    schema = operation.get("input_schema") or {}
    properties = schema.get("properties") or {}
    args = {}
    for name, rule in properties.items():
        listed = _listed(operation, name, rule, template)
        if name == subject["id_field"]:
            args[name] = subject["id"]
        elif decision is not None and decision in listed:
            args[name] = decision
        elif named is not None and named in listed:
            args[name] = named
    if any(name not in args for name in schema.get("required", [])):
        return None
    if decision is not None and decision not in args.values():
        return None
    return args if Draft202012Validator(schema).is_valid(args) else None


def _play_by_step(steps, play, keys):
    """The reference play's calls placed on the steps whose records they return, in proof order."""
    placed = {}
    for step in steps:
        reads = _reads(step)
        calls, records, seen = [], {}, set()
        for call in play:
            if call["collection"] not in reads:
                continue
            identity = jcs_sha256([call["operation_id"], call["arguments"]])
            if identity not in seen:
                seen.add(identity)
                calls.append({"operation_id": call["operation_id"], "arguments": call["arguments"]})
            collection = call["collection"]
            rows = records.setdefault(collection, {})
            for record in call["records"]:
                rows.setdefault(_key(record, keys.get(collection, ["id"])), record)
        placed[step["name"]] = (reads, calls, {name: list(rows.items()) for name, rows in records.items()})
    return placed


def _claims(reads, records, keys):
    claims = []
    for collection, rows in records.items():
        for key, record in rows:
            for field in reads.get(collection, []):
                if field in record:
                    claims.append({"ref": f"{collection}/{key}/{field}", "value": record[field]})
    return claims


def _rule_claims(paths, fetched, subject, keys):
    """Claims for a step that reads nothing itself: the facts its rules read, as the tools returned them."""
    claims, root = [], subject["collection"]
    for path in sorted(paths):
        path = list(path)
        if len(path) == 1:
            path = [root, path[0]]
        collection = path[0]
        if collection not in fetched:
            continue
        rows = fetched[collection]
        if len(path) == 3 and path[1].isdecimal():
            index = int(path[1])
            rows, path = (rows[index:index + 1], [collection, path[2]])
        if len(path) != 2:
            continue
        for key, record in rows:
            if path[1] in record:
                claims.append({"ref": f"{collection}/{key}/{path[1]}", "value": record[path[1]]})
    unique = {jcs_sha256(claim): claim for claim in claims}
    return list(unique.values())


def _decision_name(steps, answers, names):
    """The decision the rules reach: named by the answers of the decision steps' rules (or, with no decision step,
    the finishing step's), and only when exactly one decision of the procedure is named."""
    decision_steps = [s for s in steps if s.get("result_kind") == "decision"] or [s for s in steps if s.get("finishing")]
    found = {
        value
        for step in decision_steps for ref in step.get("rule_refs", []) if ref in answers
        for value in _values(answers[ref]["answer"]) if isinstance(value, str) and value in names
    }
    return (found.pop() if len(found) == 1 else None), bool(found), decision_steps


def derive(template, mapping, spec, case_kind, subject, answers, play, *, sources, rule_fields, judgment_refs,
           library_decision=None):
    """The right answer before the decision is replayed. Returns (reference, missing, plan)."""
    steps = [s for s in template["steps"] if not s.get("applies_to") or case_kind in s["applies_to"]]
    keys = {row["name"]: row["primary_key"] for row in spec.get("schema", {}).get("collections", [])}
    names = [row["name"] for row in template.get("decisions") or []]
    missing = []
    placed = _play_by_step(steps, play, keys)
    fetched = {}
    for _, _, records in placed.values():
        for collection, rows in records.items():
            known = dict(fetched.get(collection, []))
            known.update(dict(rows))
            fetched[collection] = list(known.items())

    decision, ambiguous, decision_steps = _decision_name(steps, answers, names)
    if library_decision in names:
        decision, ambiguous = library_decision, False
    plan = {"decision": decision, "calls": []}
    exemplar = {"steps": {}, "decision": None, "review": None, "clears": {}}
    tool_for = {}
    if decision:
        for review in template.get("reviews", []):
            if review["before"] == {"kind": "decision", "name": decision}:
                operation = _operation(spec, REVIEW)
                args = operation and _arguments(operation, subject, named=review["name"], template=template)
                if args is None:
                    plan["blocked"] = (f"The procedure needs the review {review['name']} before {decision}, and the "
                                       "environment offers no review tool the proof can call.")
                    break
                exemplar["review"] = {"operation_id": operation["operation_id"], "arguments": args}
                plan["calls"].append(("review", review["name"], exemplar["review"]))
        for gate in template.get("safety_gates", []):
            if "blocked" in plan:
                break
            if gate["forbids"] == {"kind": "decision", "name": decision}:
                operation = _operation(spec, CLEAR)
                args = operation and _arguments(operation, subject, named=gate["name"], template=template)
                if args is None:
                    plan["blocked"] = (f"The safety gate {gate['name']} stands before {decision}, and the environment "
                                       "offers no check tool the proof can call to clear it.")
                    break
                exemplar["clears"][gate["name"]] = {"operation_id": operation["operation_id"], "arguments": args}
                plan["calls"].append(("clear", gate["name"], exemplar["clears"][gate["name"]]))
        operation = _operation(spec, DECISION)
        args = operation and _arguments(operation, subject, decision, template=template)
        if args is not None and "blocked" not in plan:
            exemplar["decision"] = {"name": decision, "operation_id": operation["operation_id"], "arguments": args}
            plan["calls"].append(("decision", decision, exemplar["decision"]))
            tool_for["decision"] = operation["operation_id"]
        elif "blocked" not in plan:
            plan["blocked"] = ("The environment offers no tool that takes the decision "
                               f"{decision} for this case.")
    if exemplar["review"]:
        tool_for["review"] = exemplar["review"]["operation_id"]

    steps_out = {}
    for step in steps:
        name = step["name"]
        reads, calls, records = placed[name]
        refs = [ref for ref in step.get("rule_refs", []) if ref in answers]
        play_step = {"actions": list(calls), "citations": [], "claims": _claims(reads, records, keys)}
        if not reads:
            paths = {tuple(path) for ref in step.get("rule_refs", []) for path in rule_fields.get(ref, ())}
            play_step["claims"] = _rule_claims(paths, fetched, subject, keys)
        if step.get("result_kind") == "human_review" and not calls and tool_for.get("review") and not step.get("finishing"):
            play_step["actions"] = [dict(exemplar["review"])]
        output = None
        if step.get("result_kind") == "decision" and step in decision_steps:
            output = decision
        elif step.get("result_kind") == "data_read" and (reads or refs):
            output = {
                collection: [{field: record[field] for field in fields if field in record}
                             for _, record in records.get(collection, [])]
                for collection, fields in reads.items()
            }
            for ref in refs:
                if ref in output:
                    output = None
                    break
                output[ref] = _scalar(answers[ref]["answer"])
        elif len(refs) == 1:
            output = _scalar(answers[refs[0]]["answer"])
        elif refs:
            output = {ref: _scalar(answers[ref]["answer"]) for ref in refs}
        if output is not None:
            play_step["output"] = output
        citations, cite_gap = [], None
        for ref in step.get("rule_refs", []):
            source = sources.get(ref) or {}
            if not source.get("document") or not source.get("section"):
                cite_gap = f"The confirmed Setup gives rule {ref} no section to cite."
                continue
            citations.append(f"{source['document']} / {source['section']}")
        citations = sorted(set(citations))
        play_step["citations"] = citations
        exemplar["steps"][name] = play_step

        evaluators = {}
        for row in mapping:
            if row["step"] != name:
                continue
            identifier = row["evaluator_id"]
            if identifier in (8, 10, 12, JUDGE):
                continue
            if identifier == 1:
                ref = row.get("reference")
                if not ref or (ref in judgment_refs and ref not in answers):
                    continue
                if ref not in answers:
                    _missing(missing, name, 1, f"No approved fixed rule settles {ref} for this case.")
                elif output is None or not _agrees(output, ref, answers[ref]["answer"]):
                    _missing(missing, name, 1, f"The step's right answer cannot be stated so that rule {ref} agrees.")
            elif identifier in NOT_WORKED_OUT:
                _missing(missing, name, identifier, NOT_WORKED_OUT[identifier])
            elif identifier == 3:
                if output is None:
                    _missing(missing, name, 3, "No rule answer or bank fact gives this step's value.")
                else:
                    evaluators["3"] = {"expected": output}
            elif identifier == 6:
                if not play_step["claims"]:
                    _missing(missing, name, 6, "No bank fact the tools returned backs this step's evidence.")
            elif identifier == 7:
                if cite_gap:
                    _missing(missing, name, 7, cite_gap)
                else:
                    evaluators["7"] = {"setup_citations": citations}
            elif identifier == 9:
                if step.get("finishing") and tool_for.get("decision"):
                    expected = tool_for["decision"]
                elif play_step["actions"]:
                    expected = play_step["actions"][0]["operation_id"]
                else:
                    expected = None
                if expected is None:
                    _missing(missing, name, 9, "No tool call in the reference play performs this step.")
                else:
                    evaluators["9"] = {"expected": expected}
            elif identifier == 11:
                pass  # set once the decision is replayed
            elif identifier == 14:
                schema = FORMAT_V1.get(step.get("result_kind"))
                if schema is not None and not Draft202012Validator(
                    schema, format_checker=FORMATS
                ).is_valid(output):
                    _missing(missing, name, 14, "No right answer of this step's result kind could be stated.")
        steps_out[name] = {"evaluators": evaluators}
    if decision_steps and any(s.get("result_kind") == "decision" for s in decision_steps) and not decision:
        _missing(missing, decision_steps[0]["name"], 3,
                 "The rule answers name more than one decision." if ambiguous
                 else "No approved fixed rule names the decision for this case.")
    reference = {"steps": steps_out, "exemplar": exemplar, "end_state": None}
    plan["end_state_steps"] = [row["step"] for row in mapping
                               if row["evaluator_id"] == 11 and row["step"] in steps_out]
    return reference, missing, plan


def _state(bridge):
    response = bridge.call("GET", "/state")
    body = response.get("body") if isinstance(response.get("body"), dict) else response
    collections = (body or {}).get("collections")
    return collections if isinstance(collections, dict) else None


def _changes(before, after, subject, keys):
    """Records the decision added or changed, as end state items the end state check reads.

    D-99: a record the replay added is matched on the case and judged on what the replay set. The id the environment
    gave it and the inputs the replay left empty (a rationale, a reviewer) are not part of the right answer: the agent's
    own record differs there and is still right."""
    items = []
    for collection in sorted(after):
        old = [row for row in before.get(collection) or [] if isinstance(row, dict)]
        had = {jcs_sha256(row) for row in old}
        known = {jcs_sha256([row.get(k) for k in keys[collection]]) for row in old} if collection in keys else set()
        for row in after[collection] or []:
            if not isinstance(row, dict) or jcs_sha256(row) in had:
                continue
            match = {k: v for k, v in row.items() if v == subject["id"]}
            on_case = bool(match)
            if not match and collection in keys and all(k in row for k in keys[collection]):
                match = {k: row[k] for k in keys[collection]}
            match = match or dict(row)
            fields = {k: v for k, v in row.items() if k not in match}
            if on_case and collection in keys and jcs_sha256([row.get(k) for k in keys[collection]]) not in known:
                fields = {k: v for k, v in fields.items() if k not in keys[collection] and v is not None}
            items.append({"collection": collection, "match": match, "fields": fields})
    # Two records the replay added on the case in one collection (two reviews, two gates) are each told apart by what
    # the replay set, so each item still matches exactly one record.
    shared = [jcs_sha256([item["collection"], item["match"]]) for item in items]
    for item, key in zip(items, shared, strict=True):
        if shared.count(key) > 1:
            item["match"], item["fields"] = {**item["match"], **item["fields"]}, {}
    return items


def replay(bridge, spec, generation, subject, plan):
    """Take the decision through the environment, after its review and gate clearances, and read the end state.
    Returns (start_state, end_state, reason): reason is None when the environment recorded the decision."""
    if plan.get("blocked") or not plan["calls"]:
        return None, None, plan.get("blocked") or "No approved fixed rule names the decision for this case."
    start = _state(bridge)
    if start is None:
        return None, None, "The environment gave no state to compare the end state with."
    for kind, name, call in plan["calls"]:
        response = bridge.call("POST", "/step", {
            "action": {"operation_id": call["operation_id"], "arguments": call["arguments"]},
            "reset_generation": generation,
        })
        observation = (response.get("body") or {}).get("observation") or {}
        record = observation.get("record") or {}
        if (response.get("status") != 200 or observation.get("state") != "completed"
                or record.get("applied") is False or record.get("authorized") is False):
            return start, None, f"The environment refused the {kind} {name} in the reference play."
    end = _state(bridge)
    if end is None:
        return start, None, "The environment gave no end state after the decision."
    keys = {row["name"]: row["primary_key"] for row in spec.get("schema", {}).get("collections", [])}
    items = _changes(start, end, subject, keys)
    if not items:
        return start, None, "The decision left no record in the environment."
    return start, items, None


def finish(reference, missing, plan, start, end, reason):
    """Add the replayed states, mark the end state check, and return the case's `right_answer` summary."""
    reference["start_state"] = start
    reference["end_state"] = end
    for step in plan["end_state_steps"]:
        if end is None:
            _missing(missing, step, 11, reason or "The decision left no record in the environment.")
    ready = not missing
    return {
        "ready": ready,
        "summary": "Right answer: ready" if ready else "Right answer not ready: " + "; ".join(
            f"{row['step']} ({row['check']}): {row['reason']}" for row in missing
        ),
        "missing": missing,
        "reference_sha256": jcs_sha256(reference),
    }
