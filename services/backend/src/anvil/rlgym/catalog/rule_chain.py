"""Bind Rule Studio inputs to approved decisions within the arrived project."""

from anvil.rlgym.catalog import rule_bank, rule_studio_zen
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256


def candidates(ctx, project, export, rows, target, shape):
    from anvil.rlgym.catalog.rule_studio import latest_approval

    inputs, unavailable = {}, []
    for row in rows:
        source = row.get("source")
        if (not source or source["text_sha256"] == target["source"]["text_sha256"]
                or not set(target["case_kinds"]).issubset(row["case_kinds"])):
            continue
        ref, text = row["reference"], source["text_sha256"]
        revision = latest_approval(ctx.c, ctx.ws, text, project, export, project_only=True, fixed=True)
        if not revision:
            unavailable.append(ref)
            continue
        fields = output_fields(revision["draft"].get("examples", []))
        if not fields:
            unavailable.append(ref)
            continue
        alias = "rule_" + jcs_sha256(ref)[:16]
        require(alias not in shape and alias not in inputs, "CONFLICT", "A rule input name overlaps another field.")
        inputs[alias] = {
            "reference": ref, "id": str(revision["id"]), "text_sha256": text,
            "decision_sha256": revision["decision_sha256"], "fields": fields,
        }
    return inputs, unavailable


def output_fields(examples):
    """The passing ZEN examples establish the decision's named output fields and types."""
    types = {bool: "boolean", int: "number", float: "number", str: "string", list: "json", dict: "json"}
    fields = {}
    for example in examples:
        for name, value in example["expected"].items():
            kind = types.get(type(value))
            if kind and name:
                fields[name] = kind if fields.get(name, kind) == kind else "json"
    return fields


def input_shape(shape, inputs):
    return {**shape, **{alias: pin["fields"] for alias, pin in inputs.items()}}


def attach_facts(c, ws, inputs, cases, *, invoke=None):
    """Evaluate the immutable approvals in dependency order on each case's own facts."""
    from anvil.rlgym.catalog.rule_studio import _registered

    cache = {}

    def enrich(bindings, facts):
        enriched = [case.copy() for case in facts]
        for alias, pin in bindings.items():
            if pin["id"] not in cache:
                draft, receipt, manifest = _registered(c, ws, pin["id"], pin["text_sha256"], pin["decision_sha256"])
                vectors = enrich(receipt.get("rule_inputs", {}), facts)
                values = [None for _ in vectors]
                for start in range(0, len(vectors), 50):
                    batch = vectors[start:start + 50]
                    reply = rule_studio_zen.run(manifest, draft["jdm"], batch, invoke=invoke)
                    for index, line in enumerate(reply.get("results", []), start):
                        answer = line.get("result")
                        if isinstance(answer, dict) and any(node.get("row") is not None for node in line.get("trace", [])):
                            values[index] = answer
                cache[pin["id"]] = values
            for case, answer in zip(enriched, cache[pin["id"]], strict=True):
                require(alias not in case, "CONFLICT", "A rule input overlaps a bank field.")
                # ZEN omits null output fields. A matched row can supply null; an
                # unmatched row has no answer to provide to the next rule.
                selected = {} if answer is None else {field: answer.get(field) for field in pin["fields"]}
                issue = rule_bank.invalid_example(selected, pin["fields"])
                require(not issue, "CONTENT_BLOCKED",
                        f"Rule {pin['reference']} returned an unexpected type for {issue}.")
                case[alias] = selected
        return enriched

    return enrich(inputs, cases)
