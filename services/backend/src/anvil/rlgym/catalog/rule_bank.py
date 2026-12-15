"""The bank projection supplied to Rule Studio and the fields used by a JDM."""

import json
import re
from functools import cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from anvil.rlgym.common import require


@cache
def _models():
    return json.loads(Path(__file__).with_name("rule_bank_schema.json").read_text(encoding="utf-8"))


def fact_shape(model_ref, spec):
    """Project canonical records through the same environment schema as dataset_reset."""
    model = _models().get(model_ref)
    require(model, "CONTENT_BLOCKED", "The release's Synthetic Bank schema is unavailable.")
    root = spec["input"]["record_type"]
    collections = {
        row["name"]: {
            field["name"]: model[row["name"]][field["name"]]
            for field in row["fields"] if field["name"] in model[row["name"]]
        }
        for row in spec["schema"]["collections"] if row["name"] in model
    }
    require(root in collections, "CONTENT_BLOCKED", "The environment subject is not in the bank.")
    subject = collections.pop(root)
    return {**subject, root: subject, **{name: [fields] for name, fields in collections.items()}}


IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"
STRING = r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
ACCESS = rf"(?:\.{IDENTIFIER}|\[\s*(?:[0-9]+|{STRING})\s*\])*"
PATH = re.compile(rf"(?:{IDENTIFIER}|#){ACCESS}")
PART = re.compile(rf"{IDENTIFIER}|[0-9]+|{STRING}")
TOKEN = re.compile(rf"{STRING}|\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?|{PATH.pattern}|[^\s]")
PREDICATES = {"all", "some", "none", "one", "filter", "map", "flatMap", "count"}
FUNCTIONS = PREDICATES | {
    "abs", "avg", "bool", "ceil", "contains", "date", "duration", "endsWith", "floor", "isNumeric", "len", "lower",
    "matches", "max", "median", "min", "mode", "number", "round", "split", "startsWith", "string",
    "sum", "trim", "trunc", "type", "upper",
}
LITERALS = {"true", "false", "null", "in", "not", "and", "or"}


def _path(text):
    return tuple(part.strip("\"'") for part in PART.findall(text))


def _resolve(shape, parts):
    for part in parts:
        if part.isdecimal() and isinstance(shape, list):
            shape = shape[0]
        elif part.isdecimal() and shape == "string[]":
            shape = "string"
        elif isinstance(shape, dict) and part in shape:
            shape = shape[part]
        else:
            return None
    return shape


def value_at(value, path):
    for part in path:
        if value is None:
            return None
        if isinstance(value, list) and part.isdecimal():
            index = int(part)
            if index >= len(value):
                return None
            value = value[index]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise KeyError(part)
    return value


def missing_fields(values, fields):
    absent = []
    for path in sorted(fields):
        try:
            value_at(values, path)
        except KeyError:
            absent.append(".".join(path))
    return absent


def missing_reason(missing):
    return f"These facts are not in the bank: {', '.join(sorted(missing))}"


def _arguments(tokens, start):
    """Split a call at its own commas, leaving nested expressions intact."""
    args, depth = [], 0
    for index in range(start, len(tokens)):
        token = tokens[index]
        if depth == 0 and token in {",", ")"}:
            args.append(tokens[start:index])
            start = index + 1
            if token == ")":
                return args, index + 1
        elif token in {"(", "["}:
            depth += 1
        elif token in {")", "]"}:
            depth -= 1
    return [], len(tokens)


def _references(tokens, lookup, missing, local=None):
    """Resolve static ZEN paths, including # inside a predicate over a named collection."""
    fields = set()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not PATH.fullmatch(token) or token in LITERALS:
            if token in {"$", "[", ".", "{", "}"}:
                missing.add("expression with a dynamic path or object")
            continue
        if index < len(tokens) and tokens[index] == "(":
            args, index = _arguments(tokens, index + 1)
            if token not in FUNCTIONS:
                missing.add(token)
            if args:
                # A predicate's # refers to an item of its first argument.
                first = args[0]
                collection = lookup(first[0])[0] if len(first) == 1 and PATH.fullmatch(first[0]) else None
                item = collection[0] if isinstance(collection, list) else (
                    "string" if collection == "string[]" else None
                )
                fields.update(_references(first, lookup, missing, local))
                for arg in args[1:]:
                    scope = item if token in PREDICATES else local
                    fields.update(_references(arg, lookup, missing, scope))
                if token == "date" and len(first) == 1 and first[0].strip("\"'") == "now":
                    missing.add("current time")
        elif token.startswith("#"):
            if local is None or _resolve(local, _path(token)) is None:
                missing.add(token)
        else:
            shape, needed = lookup(token)
            if shape is None:
                missing.add(token)
            fields.update(needed)
    return fields


def bindings(jdm, shape):
    """Verify dependency paths as they enter each node, following graph edges."""
    if any(not isinstance(node.get("id"), str) for node in jdm["nodes"]):
        return set(), {"decision node without an id"}
    nodes = {node.get("id"): node for node in jdm["nodes"]}
    if len(nodes) != len(jdm["nodes"]):
        return set(), {"decision nodes with duplicate ids"}
    parents = {key: set() for key in nodes}
    for edge in jdm["edges"]:
        if not isinstance(edge, dict) or any(
            not isinstance(edge.get(name), str) or edge[name] not in nodes for name in ("targetId", "sourceId")
        ):
            return set(), {"unconnected decision graph"}
        parents[edge["targetId"]].add(edge["sourceId"])
    try:
        order = list(TopologicalSorter(parents).static_order())
    except CycleError:
        return set(), {"cyclic decision graph"}

    missing, needed, outputs = set(), set(), {}
    for key in order:
        node = nodes[key]
        kind, content = node["type"], node.get("content") or {}
        inputs = [outputs[parent] for parent in parents[key]]
        available = {name: (value, {(name,)}) for name, value in shape.items()} if kind == "inputNode" else {}
        if inputs:
            for name in set.intersection(*(set(fields) for fields in inputs)):
                types = [fields[name][0] for fields in inputs]
                if all(value == types[0] for value in types):
                    available[name] = (types[0], set.union(*(fields[name][1] for fields in inputs)))

        def lookup(text):
            if not isinstance(text, str) or not PATH.fullmatch(text) or text.startswith("#"):
                return None, set()
            head, *tail = _path(text)
            source, refs = available.get(head, (None, set()))
            resolved = _resolve(source, tail)
            if source is not None and refs == {(head,)}:
                refs = {tuple([head, *tail])}
            return resolved, refs

        if kind in {"expressionNode", "decisionTableNode"}:
            expected = ("expressions",) if kind == "expressionNode" else ("inputs", "outputs")
            if not isinstance(content, dict) or any(
                not isinstance(content.get(name), list) or not all(isinstance(item, dict) for item in content[name])
                for name in expected
            ):
                missing.add(f"{node.get('name', kind)} has an invalid node definition")
                outputs[key] = {}
                continue
            if content.get("inputField") or content.get("outputPath") or content.get("executionMode") == "loop":
                missing.add(f"{node.get('name', kind)} must use the whole fact object")
            produced = {}
            if kind == "expressionNode":
                for expression in content.get("expressions", []):
                    name, value = expression.get("key"), expression.get("value")
                    if not isinstance(name, str) or not re.fullmatch(IDENTIFIER, name) or name in shape:
                        missing.add(str(name))
                    elif isinstance(value, str) and value.strip():
                        unknown = set()
                        refs = _references(TOKEN.findall(value), lookup, unknown)
                        missing.update(unknown)
                        if not unknown:
                            produced[name] = ("derived", refs)
                    else:
                        missing.add(name)
            else:
                for column in content.get("inputs", []):
                    field = column.get("field")
                    resolved, refs = lookup(field)
                    if resolved is None:
                        missing.add(str(field or column.get("name") or "unnamed input"))
                    needed.update(refs)
                # A decision-table output is not an expression-derived fact.
                for column in content.get("outputs", []):
                    if path := _path(str(column.get("field", ""))):
                        available.pop(path[0], None)
            outputs[key] = {**(available if content.get("passThrough") else {}), **produced}
        else:
            outputs[key] = available if kind in {"inputNode", "switchNode"} else {}
    return needed, missing


def invalid_example(value, shape, path=""):
    """Check the structure; ZEN checks the example's decision and expected value."""
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            return path or "input"
        for name, item in value.items():
            child = f"{path}.{name}" if path else name
            if name not in shape:
                return child
            if issue := invalid_example(item, shape[name], child):
                return issue
    elif isinstance(shape, list):
        if not isinstance(value, list):
            return path
        for index, item in enumerate(value):
            if issue := invalid_example(item, shape[0], f"{path}[{index}]"):
                return issue
    elif shape == "string[]" and value is not None:
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            return path
    elif value is not None and shape != "json":
        types = {"boolean": (bool,), "integer": (int,), "number": (int, float)}
        if type(value) not in types.get(shape, (str,)):
            return path
    return None
