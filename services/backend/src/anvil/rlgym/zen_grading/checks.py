"""Solvability and rule coverage from the pinned case evaluations."""

from anvil.rlgym.zen_grading import predicate as P


def solvability(exp, unmapped_needed, *, documents=None):
    """List the cases, missing inputs and evidence that a case could not be evaluated."""
    lines = []
    for case_id, item in exp.items():
        missing = set(item.get("missing_rule_inputs", ()))
        missing.update(f for v in item["rules"].values() if v["status"] == "missing_information"
                       for f in v["facts"])
        proof = (documents or {}).get(case_id, {}).get("proof", {})
        errors = item.get("fact_errors") or []
        lines.append({"case_id": case_id, "case_kind": item["case_kind"],
                      "missing_facts": sorted(missing), "fact_errors": errors,
                      "reasons": proof.get("reasons", []),
                      "scorable": not unmapped_needed and not errors and proof.get("solvable", True)})
    return {"cases": lines, "unmapped": unmapped_needed,
            "scorable": sum(1 for line in lines if line["scorable"])}


def coverage(compiled_rows, exp, case_kinds):
    """compiled_rows: {rule key: [(literals, status), ...]}. Returns one line per row."""
    out = []
    for key, rows in compiled_rows.items():
        for n, (literals, status) in enumerate(rows, start=1):
            counts = {kind: 0 for kind in case_kinds}
            for item in exp.values():
                rule = item["rules"].get(key)
                if rule and n in rule["rows_hit"]:
                    counts[item["case_kind"]] = counts.get(item["case_kind"], 0) + 1
            out.append({"rule": key, "row": n, "status": status,
                        "when": [P.label(a) for a in literals] or ["otherwise"],
                        "cases": counts, "total": sum(counts.values())})
    return out


def deciding_rule_coverage(keys, expected):
    """Count case outcomes for each deciding rule. An inapplicable case supplies neither side."""
    counts = {key: {"rule": key, "passing": 0, "failing_or_missing": 0} for key in keys}
    for item in expected.values():
        for key, result in item["rules"].items():
            if key in counts:
                if result["status"] == "satisfied":
                    counts[key]["passing"] += 1
                elif result["status"] in {"not_satisfied", "missing_information"}:
                    counts[key]["failing_or_missing"] += 1
    return list(counts.values())


def data_request_lines(lines):
    """Rows no case reaches, as plain data-request lines."""
    return [{"rule": line["rule"], "row": line["row"], "status": line["status"],
             "need": "A case where " + " and ".join(line["when"]) + f" (expected: {line['status']})."}
            for line in lines if line["total"] == 0]
