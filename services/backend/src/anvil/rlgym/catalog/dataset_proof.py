"""Derive answers from registered decisions and replay them against qualified tools."""

import time
from contextlib import ExitStack, contextmanager
from uuid import uuid4

from jsonschema import Draft202012Validator

from anvil.rlgym.catalog import (
    bank_snapshot,
    case_reference,
    datasets,
    query_replay,
    registry,
    rule_bank,
    rule_chain,
    rule_studio,
    rule_studio_zen,
)
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content, images, openenv


def environment_spec(c, environment):
    published = registry.registration_entry(c, environment["id"])
    spec = (published or {}).get("spec")
    require(
        spec and jcs_sha256(spec) == environment["spec_sha256"]
        and spec["deployment"]["image_digest"] == environment["image_digest"],
        "HASH_MISMATCH",
        "The registered environment spec failed verification",
    )
    return spec


def rules(ctx, project):
    """Read the approved export and the same library configuration used by Stage A."""
    from anvil.rlgym.zen_grading import readiness

    pin = datasets.project_pin(ctx, project)
    return pin["export_sha256"], readiness.require_rules(ctx, project)


def legacy_rules(ctx, project, *, spec=None, environment=None, judgment_refs=None):
    pin = datasets.project_pin(ctx, project)
    export, sources = rule_studio.source_rows(ctx, project, pin["export_sha256"])
    approved, gaps, scopes = {}, {}, {}
    shape, check_bank = None, None
    for item in sources:
        ref, source = item["reference"], item.get("source")
        scopes[ref] = item["case_kinds"]
        if not source:
            gaps[ref] = item["gap"]
            continue
        if judgment_refs is not None and ref in judgment_refs:
            continue
        text = source["text_sha256"]
        decision = rule_studio.latest_approval(
            ctx.c, ctx.ws, text, project, export,
        )
        if not decision:
            gaps[ref] = "Waits for rule approval"
            continue
        if decision["draft"].get("judge_points"):
            decision = rule_studio.latest_approval(ctx.c, ctx.ws, text, project, export, converted=True)
            if not decision:
                continue
        digest = decision["decision_sha256"]
        try:
            jdm, engine = rule_studio.registered(ctx.c, ctx.ws, decision["id"], text, digest)
            if shape is None:
                shape = rule_studio.bank_shape(ctx, project, pin, spec=spec, environment=environment)
                check_bank = rule_studio.bank_checks(ctx, pin, shape, spec=spec, project=project,
                                                    environment=environment)
            chain = decision["receipt"].get("rule_inputs", {})
            decision_shape = rule_chain.input_shape(shape, chain)
            gap = rule_studio.binding_gap(decision["draft"], decision_shape)
            require(not gap, "CONTENT_BLOCKED", gap)
            real = check_bank(decision, item["case_kinds"])
            require(real["passed"], "CONTENT_BLOCKED", real["reason"])
            fields, _ = rule_bank.bindings(jdm, decision_shape)
        except GymError as error:
            gaps[ref] = error.message
            continue
        approved[ref] = ({"id": str(decision["id"]), "decision_sha256": digest,
                          "text_sha256": text, "engine": engine["image"],
                          **({"rule_inputs": chain} if chain else {})}, jdm, engine, fields, decision_shape)
    return export, approved, gaps, scopes


def _facts(collections, subject, *, scoped=False):
    root = subject["collection"]
    roots = [row for row in collections.get(root, []) if row.get(subject["id_field"]) == subject["id"]]
    if not roots and scoped:
        # The reset validates the subject identity independently of its readable columns.
        roots = collections.get(root) or [{}]
    require(len(roots) == 1, "CONTENT_BLOCKED", "The case subject was not found in the evidence")
    facts = {**roots[0], root: roots[0]}
    for name, rows in collections.items():
        if name != root:
            facts[name] = rows
    return facts


def _evaluate(rule, inputs, *, ctx=None):
    pin, jdm, engine, fields, shape = rule
    empty = {name: [] for name, value in shape.items() if isinstance(value, list)}
    blocked, runnable = {}, {}
    cases = [{**empty, **facts} for facts in inputs.values()]
    if chain := pin.get("rule_inputs"):
        try:
            cases = rule_chain.attach_facts(ctx.c, ctx.ws, chain, cases)
        except GymError as error:
            return {}, dict.fromkeys(inputs, error.message)
    for case_id, facts in zip(inputs, cases, strict=True):
        absent = rule_bank.missing_fields(facts, fields)
        if absent:
            blocked[case_id] = f"Missing rule facts: {', '.join(absent)}"
        else:
            runnable[case_id] = facts
    answers = {}
    rows = list(runnable.items())
    for start in range(0, len(rows), 50):
        batch = rows[start:start + 50]
        try:
            evaluated = rule_studio_zen.run(engine, jdm, [facts for _, facts in batch])
        except GymError as error:
            blocked.update(dict.fromkeys((case_id for case_id, _ in batch), error.message))
            continue
        for index, (case_id, facts) in enumerate(batch):
            line = evaluated["results"][index] if "results" in evaluated else {}
            trace = line.get("trace") or []
            if (isinstance(line.get("result"), dict) and line["result"]
                    and any(entry.get("row") is not None for entry in trace)):
                answers[case_id] = {
                    "rule": pin, "answer": line["result"], "trace": trace,
                    "facts_sha256": jcs_sha256({".".join(path): rule_bank.value_at(facts, path) for path in fields}),
                }
            else:
                blocked[case_id] = "No approved decision row settles this case"
    return answers, blocked


@contextmanager
def reference_environment(environment):
    from anvil.rlgym.catalog import registry

    if registry.environment_service(environment):
        with ExitStack() as cleanup:
            yield _ExternalBank(environment, cleanup)
        return
    recipe = openenv.recipe(environment, content_at_reset=True)
    image = openenv.check_image(environment, recipe)
    container, _ = openenv.start_instance(
        f"dataset-proof-{uuid4().hex[:16]}", environment, image, content_at_reset=True
    )
    try:
        bridge = openenv.Bridge(container, recipe["port"], time.monotonic() + 900)
        try:
            yield bridge
        finally:
            bridge.close()
    finally:
        images.stop_instance(container)


class _ExternalBank:
    """Keep a verified tenant per snapshot until the proof or run is finished."""

    def __init__(self, environment, cleanup):
        self.environment, self.cleanup = environment, cleanup
        self.bridges = {}

    def for_snapshot(self, bank, guard):
        from anvil.rlgym.catalog import tenant_runtime

        pin = datasets.snapshot_pin(bank)
        require(pin and guard, "CONTENT_BLOCKED", "The environment service requires a pinned bank snapshot")
        identity = pin[datasets.SNAPSHOT_DIGEST]
        if identity not in self.bridges:
            self.bridges[identity] = self.cleanup.enter_context(
                tenant_runtime.environment(self.environment, bank, guard)
            )
        return self.bridges[identity]


def _action_inputs(operation, known, primary, *, inferred=False):
    schema = operation["input_schema"]
    required = schema.get("required", [])
    validator = Draft202012Validator(schema)
    properties = schema.get("properties", {})
    if not required and validator.is_valid({}):
        yield {}
    for row in known:
        values = {**row, "id": row[primary[0]]} if len(primary) == 1 and primary[0] in row else row
        if inferred:
            values = dict(values)
            for key in properties:
                if key in values or not key.endswith("_id"):
                    continue
                # A record can qualify a foreign key, for example with a role or relationship name.
                matches = [value for field, value in row.items() if field.endswith(f"_{key}")]
                if len(matches) == 1:
                    values[key] = matches[0]
        candidates = (key for key in properties if key == "id" or key.endswith("_id")) if inferred else (
            key for key in ("id", *primary) if key in properties
        )
        keys = required or [key for key in candidates if key in values]
        if keys and all(key in values for key in keys):
            args = {key: values[key] for key in keys}
            if validator.is_valid(args):
                yield args


def _read_projection(operation, namespace, primary_keys):
    """Find the collection labels and row fields exposed by a read's registered schema."""
    output = operation.get("output_schema")
    properties = output.get("properties", {}) if isinstance(output, dict) else {}
    label = properties.get("collection")
    declared = label.get("const") if isinstance(label, dict) else None
    for envelope in ("records", "items"):
        container = properties.get(envelope)
        items = container.get("items") if isinstance(container, dict) else None
        if isinstance(items, dict) and (fields := items.get("properties")):
            properties = fields
            break
    if not properties:
        return set(), set()
    labels = {namespace}
    if isinstance(declared, str):
        labels = {declared}
    else:
        labels.update(name for name, keys in primary_keys.items() if keys and properties.keys() >= set(keys))
        # Native reads may return the source table as the collection label.
        for definition in properties.values():
            source = definition.get("x-source") if isinstance(definition, dict) else None
            if isinstance(source, str) and len(parts := source.split(".")) == 3:
                labels.add(parts[1])
    return labels, properties.keys() - {"collection", "next_page"}


def _reference_evidence(bridge, spec, block, sent):
    loaded, reset = openenv._content_reset(bridge, block, sent)
    require(loaded, "CONTENT_BLOCKED",
            reset.get("message") or reset.get("reason") or "The environment refused the case")
    subject = block["case"]["body"]["subject"]
    keys = {entry["name"]: entry["primary_key"] for entry in spec["schema"]["collections"]}
    operations = []
    for operation in spec["operations"]:
        if operation["effect"] != "read":
            continue
        declared = operation.get("collections") or []
        if declared:
            operations.append((operation, set(declared), keys[declared[0]], None))
        else:
            name = operation.get("tool_id", operation["operation_id"]).split(".", 1)[0]
            labels, fields = _read_projection(operation, name, keys)
            if fields:
                operations.append((operation, labels, keys.get(name, (f"{name}_id",)), fields))
    collected, calls, play = {}, {}, []
    # The reference starts with the same subject identity as the agent. Later arguments
    # come from records returned by tools, never from the reset payload.
    seed = {subject["id_field"]: subject["id"]}
    while True:
        known = [seed]
        for rows in collected.values():
            known.extend(rows.values())
        before = len(calls)
        for operation, labels, primary, fields in operations:
            op = operation["operation_id"]
            for args in _action_inputs(operation, known, primary, inferred=fields is not None):
                digest = jcs_sha256([op, args])
                if digest in calls:
                    continue
                require(len(calls) < 500, "CONTENT_BLOCKED", "The reference read limit was reached")
                response = bridge.call("POST", "/step", {
                    "action": {"operation_id": op, "arguments": args},
                    "reset_generation": reset["generation"],
                })
                observation = (response.get("body") or {}).get("observation") or {}
                output = observation.get("output") or {}
                calls[digest] = {
                    "operation": op, "arguments_sha256": jcs_sha256(args),
                    "output_sha256": jcs_sha256(output),
                }
                name = output.get("collection")
                if (response.get("status") != 200 or observation.get("state") != "completed"
                        or name not in labels):
                    continue
                records = [row for row in output.get("records", []) if isinstance(row, dict)]
                if fields is not None:
                    records = [{key: value for key, value in row.items() if key in fields} for row in records]
                # D-98: the reference play keeps each call that returned records, with its arguments, in order.
                play.append({"operation_id": op, "arguments": args, "collection": name, "records": records})
                for row in records:
                    row_keys = keys.get(name, [])
                    if not row or any(key not in row for key in row_keys):
                        continue
                    identity = jcs_sha256([row[key] for key in row_keys] if row_keys else row)
                    if fields is None:
                        collected.setdefault(name, {})[identity] = row
                    else:
                        previous = collected.setdefault(name, {})
                        previous[identity] = {**row, **previous.get(identity, {})}
        if len(calls) == before:
            break
    for projection in query_replay.projections(spec, block.get("read_scope")):
        op, args = projection.operation, projection.arguments()
        require(len(calls) < 500, "CONTENT_BLOCKED", "The reference read limit was reached")
        response = bridge.call("POST", "/step", {
            "action": {"operation_id": op, "arguments": args},
            "reset_generation": reset["generation"],
        })
        observation = (response.get("body") or {}).get("observation") or {}
        output = observation.get("output") or {}
        calls[jcs_sha256([op, args])] = {
            "operation": op, "arguments_sha256": jcs_sha256(args), "output_sha256": jcs_sha256(output),
        }
        if response.get("status") != 200 or observation.get("state") != "completed":
            continue
        records = projection.replay_records(output)
        name = projection.collection
        play.append({"operation_id": op, "arguments": args, "collection": name, "records": records})
        for row in records:
            identity = jcs_sha256([row[key] for key in projection.keys])
            previous = collected.setdefault(name, {})
            previous[identity] = {**previous.get(identity, {}), **row}
    rows = {name: [values[key] for key in sorted(values)] for name, values in collected.items()}
    return rows, list(calls.values()), play, reset["generation"]


def _ordered(rows, spec):
    keys = {entry["name"]: entry["primary_key"] for entry in spec["schema"]["collections"]}
    return {
        name: sorted(records, key=lambda row: jcs_sha256([row.get(key) for key in keys[name]]))
        for name, records in rows.items()
    }


def case_facts(body, spec, *, scoped=False):
    return _facts(_ordered(body["collections"], spec), body["subject"], scoped=scoped)


def prove_cases(environment, spec, case_inputs, approved, gaps, scopes, progress=lambda *_: None, procedure=None, *,
                ctx=None, bank=None, label_guard=None, source_records=None):
    """Return evidence for every input case. Any unresolved case keeps the set blocked.

    With `procedure` (the template, the eval set's mapping and the rules' Setup sources), each proven case also gets
    its full right answer (`reference`) and a plain `right_answer` summary (D-98, `catalog/case_reference.py`)."""
    entries, bank_facts, kinds = {}, {}, {}
    for case_id, kind, block, _ in case_inputs:
        kinds[case_id] = kind
        failures = {ref: reason for ref, reason in gaps.items() if kind in scopes[ref]}
        if not failures and not any(kind in scopes[ref] for ref in approved):
            failures["rules"] = "No approved deterministic rule settles this case"
        entries[case_id] = {"case_id": case_id, "answers": {}, "failures": failures}
        body = block["case"]["body"]
        if source_records is not None:
            body = {**body, "collections": {**body["collections"], **source_records[case_id]}}
        bank_facts[case_id] = case_facts(body, spec, scoped="read_scope" in block)
    for ref, rule in approved.items():
        answers, failed = _evaluate(rule, {
            case_id: facts for case_id, facts in bank_facts.items() if kinds[case_id] in scopes[ref]
        }, ctx=ctx)
        for case_id, result in answers.items():
            entries[case_id]["answers"][ref] = result
        for case_id, reason in failed.items():
            entries[case_id]["failures"][ref] = reason
    progress("Working out answers", len(entries))
    if not any(not row["failures"] for row in entries.values()):
        if procedure is not None:
            for entry in entries.values():
                entry["right_answer"] = _not_proven(entry)
        return list(entries.values())
    observed, transcripts, references = {}, {}, {}
    with reference_environment(environment) as bridge:
        if isinstance(bridge, _ExternalBank):
            bridge = bridge.for_snapshot(bank or {}, label_guard)
        for index, (case_id, _, block, sent) in enumerate(case_inputs, 1):
            progress("Proving cases through environment tools", index)
            entry = entries[case_id]
            if entry["failures"]:
                continue
            try:
                rows, calls, play, generation = _reference_evidence(bridge, spec, block, sent)
                observed[case_id] = _facts(rows, block["case"]["body"]["subject"], scoped="read_scope" in block)
                transcripts[case_id] = {"loaded": sent, "calls": calls}
            except GymError as error:
                entry["failures"]["environment"] = error.message
                continue
            if procedure is not None:
                references[case_id] = _right_answer(
                    bridge, spec, procedure, kinds[case_id], block, entry["answers"], play, generation
                )
    for ref, rule in approved.items():
        answers, failed = _evaluate(rule, {
            case_id: facts for case_id, facts in observed.items() if kinds[case_id] in scopes[ref]
        }, ctx=ctx)
        for case_id, result in answers.items():
            if result != entries[case_id]["answers"][ref]:
                failed[case_id] = "The environment tools led to a different decision or rule row"
        for case_id, reason in failed.items():
            entries[case_id]["failures"][ref] = reason
    for case_id, transcript in transcripts.items():
        entry = entries[case_id]
        if not entry["failures"]:
            entry["proof_sha256"] = jcs_sha256({
                "environment_digest": environment["image_digest"], "case_id": case_id,
                "decisions": entry["answers"], **transcript,
            })
            if case_id in references:
                reference, entry["right_answer"] = references[case_id]
                if reference is not None:
                    entry["reference"] = reference
    if procedure is not None:
        for entry in entries.values():
            entry.setdefault("right_answer", _not_proven(entry))
    return list(entries.values())


def prove_library_cases(environment, spec, case_inputs, config, progress, *, requested_rule=None, expected=None,
                        source_records=None, run_zen=None):
    """Derive private Stage A answers, then verify that the environment can load each proven case."""
    from anvil.rlgym.zen_grading import answers, service, trace_grade

    intake, plan, fmap = (
        service._intake(config["library"]), config["plan"]["plan"], config["fact_map"]["fact_map"],
    )
    batch = answers.CaseBatch([
        {"case_id": case_id, "case_kind": kind,
         "records": source_records[case_id] if source_records is not None else block["case"]["body"]["collections"]}
        for case_id, kind, block, _ in case_inputs
    ])
    run_zen = run_zen or service.zen_runner()
    evaluator = getattr(run_zen, "expressions", None)
    if hasattr(evaluator, "start"):
        evaluator.start(fmap.get("expression_budget_s", service.expressions.DEFAULT_BUDGET_S))
    items, evaluated = answers.evaluate(
        batch, intake, plan, fmap, run_zen, service._unmapped(intake, plan, fmap),
        excluded=service.known_gap_rules(intake, fmap),
    )
    progress("Working out answers", len(batch))
    proofs = {}
    for item in items:
        case_id = item["case_id"]
        answer = batch.documents[case_id]
        trace_grade.check_answer(answer)
        reasons = answer["proof"]["reasons"]
        failures = {}
        if not answer["proof"]["solvable"] or item.get("fact_errors"):
            failures["rules"] = " ".join(reasons) or "The case facts could not be resolved."
        if not any(
            result["status"] in {"satisfied", "not_satisfied", "missing_information"}
            and service.case_rule(intake, rule)
            for rule in intake.rules
        if (result := evaluated[case_id]["rules"].get(rule.key))
        ):
            failures.setdefault("rules", "No deciding library rule applies to this case.")
        if requested_rule:
            status = evaluated[case_id]["rules"].get(requested_rule, {}).get("status")
            if status in (None, "unmapped") or expected != {"status": status}:
                failures[requested_rule] = "The rule result differs from the requested outcome."
        proofs[case_id] = {"case_id": case_id, "answers": {}, "failures": failures}
    if not any(not proof["failures"] for proof in proofs.values()):
        return list(proofs.values()), {}
    with reference_environment(environment) as bridge:
        for index, (case_id, _, block, sent) in enumerate(case_inputs, 1):
            proof = proofs[case_id]
            if proof["failures"]:
                continue
            progress("Proving cases through environment tools", index)
            try:
                records, calls, _, _ = _reference_evidence(bridge, spec, block, sent)
                _facts(records, block["case"]["body"]["subject"], scoped="read_scope" in block)
            except GymError as error:
                proof["failures"]["environment"] = error.message
                continue
            proof["proof_sha256"] = jcs_sha256({
                "case_id": case_id, "environment_digest": environment["image_digest"],
                "environment_spec_sha256": environment["spec_sha256"], "loaded": sent, "calls": calls,
                "plan_sha256": config["plan"]["sha256"].strip(),
                "compiled_sha256": config["library"]["compiled_sha256"].strip(),
                "fact_map_sha256": config["fact_map"]["sha256"].strip(),
                "answer_sha256": jcs_sha256(batch.documents[case_id]),
                "facts_sha256": jcs_sha256(evaluated[case_id]["facts"]),
            })
    private = {
        key: {"answer": batch.documents[key], "plan_id": str(config["plan"]["id"]),
              "fact_map_id": str(config["fact_map"]["id"]), "facts": evaluated[key]["facts"]}
        for key, proof in proofs.items() if proof.get("proof_sha256")
    }
    return list(proofs.values()), private


def safety_answer(c, workspace, pinned, *, plan_id, fact_map_id):
    """The grader's private Stage A answer, bound to the safety pin and the suite's plan."""
    row = c.execute(
        """SELECT receipt,sha256 FROM catalog.dataset_request_receipts
           WHERE workspace_id=%s AND request_id::text=%s""",
        (workspace, pinned["request_id"]),
    ).fetchone()
    require(row and jcs_sha256(row["receipt"]) == row["sha256"].strip(), "HASH_MISMATCH",
            "The safety case's request receipt failed verification.")
    receipt = row["receipt"]
    proof = next((item for item in receipt["cases"] if item["case_id"] == pinned["case_id"]), {})
    require(proof.get("proof_sha256") == pinned["proof_sha256"] and not proof.get("failures"),
            "HASH_MISMATCH", "The safety case differs from the proof the suite pinned.")
    private = (receipt.get("_library_answers") or {}).get(pinned["case_id"])
    require(private and private["plan_id"] == str(plan_id) and private["fact_map_id"] == str(fact_map_id),
            "CONTENT_BLOCKED", "The safety case needs a proof for the current library plan and fact map.")
    return private


def _right_answer(bridge, spec, procedure, kind, block, answers, play, generation):
    subject = block["case"]["body"]["subject"]
    try:
        reference, missing, plan = case_reference.derive(
            procedure["template"], procedure["mapping"], spec, kind, subject, answers, play,
            sources=procedure["sources"], rule_fields=procedure["rule_fields"],
            judgment_refs=procedure["judgment_refs"],
        )
    except (KeyError, TypeError, ValueError) as error:
        # A malformed procedure or mapping leaves the right answer missing; the proof itself still stands.
        reason = f"The right answer could not be worked out ({type(error).__name__}: {error})."
        return None, {"ready": False, "summary": f"Right answer not ready: {reason}", "missing": []}
    try:
        start, end, reason = case_reference.replay(bridge, spec, generation, subject, plan)
    except (GymError, RuntimeError) as error:
        start, end, reason = None, None, getattr(error, "message", None) or "The environment did not answer."
    return reference, case_reference.finish(reference, missing, plan, start, end, reason)


def _not_proven(entry):
    reasons = "; ".join(f"{ref}: {reason}" for ref, reason in sorted(entry["failures"].items()))
    return {"ready": False, "summary": f"Right answer not ready: the case is not proven ({reasons}).",
            "missing": []}


def procedure_for(compiled, mapping, sources, approved, judgment_refs):
    """What the right answer is worked out against: the template's steps and plan rules, the eval set's mapping, the
    confirmed Setup's rule sections and each approved rule's bank inputs."""
    from anvil.rlgym.suite_runs.service import grading_template

    return {
        "template": grading_template(compiled),
        "mapping": mapping,
        "sources": {row["reference"]: row.get("source") or {} for row in sources},
        "rule_fields": {ref: sorted(tuple(path) for path in rule[3]) for ref, rule in approved.items()},
        "judgment_refs": set(judgment_refs or ()),
    }


def dataset(ctx, project, data, environment, progress, *, judgment_refs=None, compiled=None, mapping=None,
            request_records=None):
    document = data["document"]
    bank = document["bank"]
    require(jcs_sha256(document) == data["sha256"], "HASH_MISMATCH", "Dataset content differs")
    guard = snapshot_guard(ctx, project, bank)
    spec = environment_spec(ctx.c, environment)
    export, approved, gaps, scopes = legacy_rules(ctx, project, spec=spec, environment=environment,
                                          judgment_refs=judgment_refs)
    inputs, unavailable = [], []
    # D-103: the reference play's resets carry the procedure's own names, as the suite's episodes do.
    from anvil.rlgym.catalog import case_scope, eval_readiness
    from anvil.rlgym.suite_runs.service import grading_template

    scope_compiled = compiled
    if scope_compiled is None and guard and any(op.get("query_projections") for op in spec["operations"]):
        scope_compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, export)
    template = grading_template(scope_compiled) if scope_compiled is not None else None
    suite_project = {"project": {"id": project, "export_sha256": export}}
    for case in document["cases"]:
        case_id = case["case_id"]
        try:
            if not guard:
                case_scope.requires_scoped_service(ctx.c, ctx.ws, suite_project, case)
            scope = case_scope.for_case(ctx.c, ctx.ws, suite_project, case, template or {}) if guard else None
            payload = datasets.records(bank["release_id"], case["case_kind"], case_id, bank["revision"])
            if guard:
                guard.require_response(payload)
            inputs.append((case_id, case["case_kind"], *content.dataset_reset(
                environment, spec, payload, case_id, data["version"], bank["revision"], template, read_scope=scope,
            )))
        except GymError as error:
            unavailable.append({"case_id": case_id, "answers": {}, "failures": {"bank": error.message}})
        progress("Checking pinned bank cases", len(inputs) + len(unavailable))
    procedure = None
    if compiled is not None and mapping is not None:
        _, sources = rule_studio.source_rows(ctx, project, export)
        procedure = procedure_for(compiled, mapping, sources, approved, judgment_refs)
    external = {"bank": bank, "label_guard": guard} if guard else {}
    projected = any(query_replay.projections(spec, block.get("read_scope")) for _, _, block, _ in inputs)
    if inputs and (request_records is not None or projected):
        require(guard, "CONFLICT", "The data request needs a pinned tenant to prove the cases")
        source, grading_cases = scoped_source_records(environment, bank, guard, spec, inputs,
                                                       all_fields=request_records is not None)
        external["source_records"] = source
        if request_records is not None:
            request_records.extend(grading_cases)
    evidence = prove_cases(environment, spec, inputs, approved, gaps, scopes, progress, procedure, ctx=ctx,
                           **external) + [
        {**entry, **({"right_answer": _not_proven(entry)} if procedure else {})} for entry in unavailable
    ]
    work = {}
    for entry in evidence:
        for rule, reason in entry["failures"].items():
            work.setdefault((rule, reason), []).append(entry["case_id"])
    receipt = {
        "dataset_sha256": data["sha256"], "export_sha256": export,
        "environment_id": environment["id"], "environment_digest": environment["image_digest"],
        "environment_spec_sha256": environment["spec_sha256"], "bank_revision": bank["revision"],
        "cases": evidence,
    }
    return {"receipt": receipt, "sha256": jcs_sha256(receipt)}, [
        {"reference": rule, "evaluator_id": 1, "status": "Blocked", "gap": reason, "cases": cases}
        for (rule, reason), cases in work.items()
    ]


def snapshot_guard(ctx, project, bank):
    bank_snapshot.verify(bank)
    if not datasets.snapshot_pin(bank):
        return None
    from anvil.rlgym.catalog import tenant_scan
    from anvil.rlgym.zen_grading import service

    fact_map = service._latest(ctx.c, ctx.ws, "zen_fact_maps", project)
    return tenant_scan.LabelGuard(bank, (fact_map or {}).get("fact_map") or {})


def scoped_source_records(environment, bank, guard, spec, inputs, *, all_fields=True):
    """Read the scoped source independently of the procedure's tool replay."""
    from anvil.rlgym.catalog import tenant_runtime
    from anvil.rlgym.zen_grading import run_facts

    collections = {row["name"]: {field["name"] for field in row["fields"]}
                   for row in spec["schema"]["collections"]}
    source, grading_cases = {}, []
    with tenant_runtime.environment(environment, bank, guard) as bridge:
        for case_id, kind, block, sent in inputs:
            loaded, reset = openenv._content_reset(bridge, block, sent)
            require(loaded, "CONTENT_BLOCKED", reset.get("reason") or f"The bank could not load case {case_id}")
            projections = query_replay.projections(spec, block["read_scope"])
            fields = block["read_scope"] if all_fields else sorted({
                path for projection in projections for path in projection.paths
            })
            rows = run_facts.scoped_records(bridge, reset["generation"], fields)
            ordinary = {alias: rows[table] for alias, table in run_facts._table_aliases(rows).items()}
            source[case_id] = {
                name: [{key: value for key, value in record.items() if key in fields} for record in ordinary[name]]
                for name, fields in collections.items() if name in ordinary
            }
            for projection in projections:
                source[case_id][projection.collection] = projection.records(rows[projection.source])
            grading_cases.append({"case_id": case_id, "case_kind": kind, "records": ordinary})
    return source, grading_cases
