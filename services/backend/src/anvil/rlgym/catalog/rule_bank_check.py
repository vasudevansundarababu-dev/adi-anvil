"""Check a decision against a release's existing bank cases before review."""

import re
from collections import Counter, defaultdict
from uuid import UUID

from anvil.rlgym.catalog import datasets, environment_readiness, rule_bank, rule_studio_zen
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs, jcs_sha256
from anvil.rlgym.runs import content

SAMPLE_SIZE = 30
VALUE_LIMIT = 12
CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}")


def read(ctx, pin, kinds, *, spec=None, project=None, environment=None):
    from anvil.rlgym.catalog import case_scope, dataset_proof, eval_readiness, query_replay

    release = str(UUID(pin["template"]["release_id"]))
    if spec is None and environment is None:
        environment, _ = environment_readiness.dataset_environment(ctx, release, allow_registered=True)
        require(environment, "CONTENT_BLOCKED", "The release has no fitted environment for bank checks.")
    if spec is None:
        spec = dataset_proof.environment_spec(ctx.c, environment)
    bank = datasets.release_catalog(release, sorted(set(kinds)))
    revision = bank["revision"]
    cohorts = defaultdict(list)
    for case in sorted(bank["cases"], key=lambda case: jcs_sha256(["rule-studio-bank", case["case_id"]])):
        cohorts[case["case_kind"]].append(case)
    # Take one from each kind before taking a second, preserving the stable order within each kind.
    ranked = sorted((index, kind, case["case_id"]) for kind, rows in cohorts.items()
                    for index, case in enumerate(rows))
    if project is not None and datasets.snapshot_pin(bank) and any(
        operation.get("query_projections") for operation in spec["operations"]
    ):
        compiled, _ = eval_readiness.verified_snapshot(ctx.c, ctx.ws, project, pin["export_sha256"])
        scope = case_scope.fields(compiled["template"])
        if query_replay.projections(spec, scope):
            if environment is None:
                environment, _ = environment_readiness.dataset_environment(ctx, release, allow_registered=True)
            require(environment and environment["spec_sha256"] == jcs_sha256(spec),
                    "CONTENT_BLOCKED", "The release has no fitted environment for bank checks.")
            guard = dataset_proof.snapshot_guard(ctx, project, bank)
            inputs = []
            for _, kind, case_id in ranked:
                payload = datasets.records(release, kind, case_id, revision)
                guard.require_response(payload)
                inputs.append((case_id, kind, *content.dataset_reset(
                    environment, spec, payload, case_id, 1, revision, read_scope=scope,
                )))
            rows, _ = dataset_proof.scoped_source_records(environment, bank, guard, spec, inputs, all_fields=False)
            return revision, [
                dataset_proof.case_facts({**body, "collections": {**body["collections"], **rows[case_id]}},
                                         spec, scoped=True)
                for case_id, _, block, _ in inputs for body in (block["case"]["body"],)
            ], jcs_sha256(spec)
    facts = []
    for _, kind, case_id in ranked:
        payload = datasets.records(release, kind, case_id, revision)
        body = content.dataset_case_body(spec, payload, case_id)
        facts.append(dataset_proof.case_facts(body, spec))
    return revision, facts, jcs_sha256(spec)


def _values(facts, path):
    if not path:
        if facts is not None and facts != [] and facts != {} and (not isinstance(facts, str) or facts.strip()):
            yield facts
        return
    head, *tail = path
    if head == "*" and isinstance(facts, list):
        for row in facts:
            yield from _values(row, tail)
    elif isinstance(facts, list) and head.isdecimal() and int(head) < len(facts):
        yield from _values(facts[int(head)], tail)
    elif isinstance(facts, dict) and head in facts:
        yield from _values(facts[head], tail)


def _fields(shape, prefix=()):
    for name, field in shape.items():
        path = (*prefix, name)
        if isinstance(field, dict):
            yield from _fields(field, path)
        elif isinstance(field, list):
            yield from _fields(field[0], (*path, "*"))
        else:
            yield path, field


def _codes(values):
    return sorted({value for value in values if isinstance(value, str)})


def _pattern(values):
    if values and all(CODE.fullmatch(value) for value in values):
        patterns = {"[0-9]+".join(re.escape(part) for part in re.split(r"\d+", value)) for value in values}
        if len(patterns) == 1 and "[0-9]+" in next(iter(patterns)):
            return next(iter(patterns))
    return None


def value_sets(shape, facts):
    """Send per-field aggregates only. High-cardinality identifiers can supply a pattern."""
    summary = {}
    for path, field in _fields(shape):
        examples = [value for case in facts for value in _values(case, path)]
        name = ".".join(path)
        if not examples:
            summary[name] = {"count": 0, "distinct_count": 0}
        elif field in rule_bank.CODED:
            values = _codes(examples)
            detail = {"count": len(examples), "distinct_count": len(values)}
            if field == "enum" or (len(values) <= VALUE_LIMIT and all(CODE.fullmatch(value) for value in values)):
                detail["values"] = values
            elif pattern := _pattern(values):
                detail["pattern"] = pattern
            summary[name] = detail
    return summary


def check(manifest, jdm, shape, bank, *, invoke=None):
    revision, facts, spec_sha = bank
    sampled = facts[:SAMPLE_SIZE]
    receipt = {"bank_revision": revision, "environment_spec_sha256": spec_sha,
               "run": 0, "outputs": [], "passed": False}
    if not sampled:
        return {**receipt, "reason": "The bank has no cases for this rule's case kinds."}

    referenced, comparisons = set(), set()
    required, _ = rule_bank.bindings(jdm, shape, uses=(referenced, comparisons))
    absent = [path for path in sorted(required | referenced) if not any(
        any(True for _ in _values(case, path)) for case in sampled
    )]
    reason = None
    missing = []
    if absent:
        reason = f"This field is empty in the bank: {'.'.join(absent[0])}."
        missing = [".".join(path) for path in absent]
    else:
        for path, value in sorted(comparisons):
            values = _codes(item for case in facts for item in _values(case, path))
            if values and value not in values:
                observed = ", ".join(jcs(item) for item in values[:VALUE_LIMIT])
                if len(values) > VALUE_LIMIT:
                    observed += f" and {len(values) - VALUE_LIMIT} more"
                reason = reason or (
                    f"This value never occurs in the bank: {jcs(value)} for {'.'.join(path)}, "
                    f"the bank has: {observed}."
                )
                missing.append(f"{'.'.join(path)} with value {jcs(value)}")

    empty = {name: [] for name, field in shape.items() if isinstance(field, list)}
    response = rule_studio_zen.run(manifest, jdm, [{**empty, **case} for case in sampled], invoke=invoke)
    if "error" in response:
        return {**receipt, "reason": reason or "ZEN could not compile the rule for bank cases."}
    outputs = Counter()
    errors = 0
    for line in response["results"]:
        result = rule_studio_zen.without_nulls(line.get("result"))
        if "error" in line:
            errors += 1
        elif result and any(node.get("row") is not None for node in line.get("trace", [])):
            outputs[jcs(result)] += 1
        else:
            outputs["no decision"] += 1
    if errors:
        reason = reason or f"ZEN could not evaluate {errors} of {len(sampled)} bank cases."
        outputs["evaluation error"] = errors
    elif len(outputs) == 1:
        reason = reason or f"On {len(sampled)} bank cases this rule always gives {next(iter(outputs))[:240]}."
    return {
        **receipt, "run": len(sampled),
        "outputs": [{"result": value[:240], "count": count} for value, count in sorted(outputs.items())],
        "passed": reason is None, "reason": reason,
        **({"missing_fields": missing} if missing else {}),
    }
