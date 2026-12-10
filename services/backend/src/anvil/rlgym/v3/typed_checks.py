"""Answer formats for an exact authored template, independent of the private reference."""

import json
import re
from functools import lru_cache
from importlib.resources import files

from anvil.rlgym.plugins.contract import jcs_sha256

MISSING = object()


@lru_cache(maxsize=1)
def _packs():
    return json.loads(files(__name__).joinpath("typed-check-submissions.json").read_bytes())


def for_template(template):
    pack = _packs().get(template.get("key"), {})
    if (str(template.get("version")), template.get("sha256")) == (
        pack.get("version"),
        pack.get("sha256"),
    ):
        return pack["checks"]
    return {}


def _scalar(spec, value):
    kind = spec["type"]
    if kind == "boolean" and type(value) is bool:
        return value
    if (
        kind == "record_set"
        and isinstance(value, list)
        and all(
            isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"] for row in value
        )
    ):
        return value
    if not isinstance(value, str):
        return MISSING
    value = value.strip()
    if kind == "identifier" and re.fullmatch(spec["id_pattern"], value, flags=re.IGNORECASE):
        return value
    labels = spec.get("labels", {})
    if value.casefold() in labels:
        return labels[value.casefold()]
    if len(value) > 4000:
        return MISSING
    prose_labels = set(spec.get("prose_labels", ()))
    conclusions = [
        labels[part]
        for fragment in re.split(r"[,;:.!?](?:\s+|$)", value)
        if (part := fragment.strip().casefold()) in prose_labels
    ]
    return _same_or_missing(conclusions)


def _same_or_missing(normalized):
    if not normalized or MISSING in normalized:
        return MISSING
    if len(normalized) > 1 and len({jcs_sha256(item) for item in normalized}) != 1:
        return MISSING
    return normalized[0]


def value(spec, candidate):
    if not isinstance(candidate, dict):
        return _scalar(spec, candidate)
    slots = [
        candidate[key]
        for key in spec["wrappers"]
        if key in candidate and candidate[key] not in spec.get("neutral", ())
    ]
    normalized = [_scalar(spec, item) for item in slots]
    for claim in spec.get("object_claims", ()):
        phrase = candidate.get(claim["field"])
        if (
            isinstance(phrase, str)
            and len(phrase) <= 200
            and all(candidate.get(key) == item for key, item in claim["requires"].items())
            and re.fullmatch(claim["pattern"], phrase, flags=re.IGNORECASE)
        ):
            normalized.append(claim["value"])
    return _same_or_missing(normalized)


def instructions(checks, actions):
    rows = [
        {
            "check_id": cid,
            "value": checks[cid]["instruction"],
            "facts_used": action["fields"],
        }
        for action in actions.values()
        if action["effect_class"] == "CHECK" and (cid := action["target"]) in checks
    ]
    if not rows:
        return ""
    return (
        "\n\nCheck answer formats. Use exact field IDs in facts_used from successful reads. "
        "Include every listed field; for checks with no fixed fields, cite the successful reads supporting "
        "your finding. Do not use prose in place of a field ID or a prescribed value.\n"
        + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    )


def _tail(field):
    return field.partition(".")[2]


def citation(raw, observed, record_fields):
    if isinstance(raw, dict) and raw.keys() == {"field"}:
        raw = raw["field"]
    if not isinstance(raw, str):
        return None
    if raw in observed:
        return raw
    tokens = raw.replace(":", " ").split()
    if not tokens:
        return None
    if len(tokens) >= 2 and (key := (tokens[0], tokens[1])) in record_fields:
        fields = record_fields[key]
        exact = {field for field in fields if _tail(field) in tokens[2:]}
        matches = exact or fields
    else:
        # A canonical or split field name at the start is an explicit citation. A
        # leaf name resolves only when exactly one observed field has that name.
        matches = set()
        for field in observed:
            collection, _, leaf = field.partition(".")
            if tokens[0] in {field, leaf} or tokens[:2] == [collection, leaf]:
                matches.add(field)
    return next(iter(matches)) if len(matches) == 1 else None


def record_references(facts, binding, output):
    references = {}
    if not isinstance(output, dict):
        return references
    typed_records = output.get("records")
    for field, source in binding.get("result_fields", {}).items():
        if field not in facts or not isinstance(typed_records, list):
            continue
        path = facts[field].get("locator", "").split("/")
        if len(path) != 4 or path[1] != "records" or not path[2].isascii() or not path[2].isdigit():
            continue
        index = int(path[2])
        if index < len(typed_records) and isinstance(typed_records[index], dict):
            key = typed_records[index].get(source["primary_key"])
            if isinstance(key, str) and key:
                references.setdefault((source["collection"], key), set()).add(field)
    if query := binding.get("scoped_record_query"):
        columns = query["columns"]
        rows = output.get("rows")
        if columns == output.get("columns") and isinstance(rows, list):
            key_index = columns.index(query["key_column"])
            for row in rows:
                if isinstance(row, list) and len(row) == len(columns):
                    key = row[key_index]
                    if isinstance(key, str) and key:
                        references.setdefault((query["collection"], key), set()).update(facts)
    return references
