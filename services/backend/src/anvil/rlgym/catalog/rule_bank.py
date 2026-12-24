"""The bank projection supplied to Rule Studio and the fields used by a JDM."""

import ast
import json
import re
from functools import cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from anvil.rlgym.common import require


@cache
def _models():
    return json.loads(Path(__file__).with_name("rule_bank_schema.json").read_text(encoding="utf-8"))


def fact_shape(model_ref, spec, *, registered_model=None):
    """Project canonical records through the same environment schema as dataset_reset."""
    require(
        registered_model == model_ref or (registered_model is None and model_ref == "banking-canonical@4"),
        "CONTENT_BLOCKED", "The release's Synthetic Bank schema is unavailable.",
    )
    root = spec["input"]["record_type"]
    if registered_model is None:
        model = _models()[model_ref]
        collections = {
            row["name"]: {
                field["name"]: model[row["name"]][field["name"]]
                for field in row["fields"] if field["name"] in model[row["name"]]
            }
            for row in spec["schema"]["collections"] if row["name"] in model
        }
    else:
        private = {"private_reference", "private_rubric"}
        collections = {
            row["name"]: {
                field["name"]: "enum" if field.get("enum") else field["type"]
                for field in row["fields"] if field.get("visibility") not in private
            }
            for row in spec["schema"]["collections"]
            if row.get("visibility") not in private and row["name"] != "reference_answers"
        }
    require(root in collections, "CONTENT_BLOCKED", "The environment subject is not in the bank.")
    subject = collections.pop(root)
    return {**subject, root: subject, **{name: [fields] for name, fields in collections.items()}}


IDENTIFIER = r"[A-Za-z_][A-Za-z_0-9]*"
STRING = r"""(?:"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')"""
ACCESS = rf"(?:\.{IDENTIFIER}|\[\s*(?:[0-9]+|{STRING})\s*\])*"
PATH = re.compile(rf"(?:{IDENTIFIER}|#){ACCESS}")
PART = re.compile(rf"{IDENTIFIER}|[0-9]+|{STRING}")
TOKEN = re.compile(rf"{STRING}|==|!=|\d+(?:\.\d+)?(?:[Ee][+-]?\d+)?|{PATH.pattern}|[^\s]")
CODED = {"string", "enum"}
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


def value_at(value, path, *, missing=None):
    for part in path:
        if value is None:
            return missing
        if isinstance(value, list) and part.isdecimal():
            index = int(part)
            if index >= len(value):
                return missing
            value = value[index]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise KeyError(part)
    return value


def missing_fields(values, fields):
    missing = object()
    absent = []
    for path in sorted(fields):
        try:
            if value_at(values, path, missing=missing) is not missing:
                continue
        except KeyError:
            pass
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


def _literal(token):
    if isinstance(token, str) and re.fullmatch(STRING, token):
        try:
            return ast.literal_eval(token)
        except (SyntaxError, ValueError):
            return None
    return None


def _literal_list(tokens):
    if not tokens or len(tokens) % 2 == 0 or any(token != "," for token in tokens[1::2]):
        return []
    values = [_literal(token) for token in tokens[::2]]
    return values if all(value is not None for value in values) else []


def _array_literals(tokens, index):
    end = next((pos for pos in range(index + 1, len(tokens)) if tokens[pos] == "]"), index)
    return _literal_list(tokens[index + 1:end]), end + 1


def _references(tokens, lookup, missing, local=None, *, uses=None, prefix=None):
    """Resolve static ZEN paths, including # inside a predicate over a named collection."""
    fields = set()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token == "[" and index > 1 and tokens[index - 2] == "in":
            values, end = _array_literals(tokens, index - 1)
            if values:
                index = end
                continue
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
                fields.update(_references(first, lookup, missing, local, uses=uses, prefix=prefix))
                for arg in args[1:]:
                    scope = item if token in PREDICATES else local
                    path = prefix
                    if token in PREDICATES:
                        refs = lookup(first[0])[1] if collection is not None else set()
                        path = (*next(iter(refs)), "*") if len(refs) == 1 else None
                    fields.update(_references(arg, lookup, missing, scope, uses=uses, prefix=path))
                if token == "date" and len(first) == 1 and first[0].strip("\"'") == "now":
                    missing.add("current time")
            continue
        elif token.startswith("#"):
            parts = _path(token)
            shape = _resolve(local, parts)
            if shape is None:
                missing.add(token)
            needed = {(*prefix, *parts)} if prefix else set()
        else:
            shape, needed = lookup(token)
            if shape is None:
                missing.add(token)
            fields.update(needed)
        if uses is not None:
            paths, comparisons = uses
            paths.update(needed)
            if isinstance(shape, str) and shape in CODED and len(needed) == 1:
                values = []
                if index + 2 < len(tokens) and tokens[index] == "in" and tokens[index + 1] == "[":
                    values, _ = _array_literals(tokens, index + 1)
                if (index + 1 < len(tokens) and tokens[index] in {"==", "!="}
                        and (index + 2 == len(tokens) or tokens[index + 2] in {"and", "or", ")", "?", "&", "|"})):
                    value = _literal(tokens[index + 1])
                    if value is not None:
                        values.append(value)
                if (index > 2 and tokens[index - 2] in {"==", "!="}
                        and (index == 3 or tokens[index - 4] in {"and", "or", "(", "?", "&", "|"})):
                    value = _literal(tokens[index - 3])
                    if value is not None:
                        values.append(value)
                comparisons.update((next(iter(needed)), value) for value in values)
    return fields


def bindings(jdm, shape, *, uses=None):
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
                        refs = _references(TOKEN.findall(value), lookup, unknown, uses=uses)
                        missing.update(unknown)
                        if not unknown:
                            alias, _ = lookup(value.strip())
                            produced[name] = (alias if isinstance(alias, str) and alias in CODED else "derived", refs)
                    else:
                        missing.add(name)
            else:
                for column in content.get("inputs", []):
                    field = column.get("field")
                    resolved, refs = lookup(field)
                    if resolved is None:
                        missing.add(str(field or column.get("name") or "unnamed input"))
                    needed.update(refs)
                    if uses is not None and isinstance(resolved, str) and resolved in CODED and len(refs) == 1:
                        for row in content.get("rules", []):
                            cell = row.get(column.get("id"))
                            if not isinstance(cell, str):
                                continue
                            tokens = TOKEN.findall(cell)
                            if tokens and tokens[0] in {"==", "!=", "in"}:
                                tokens = tokens[1:]
                            values = (
                                _literal_list(tokens[1:-1]) if tokens[:1] == ["["] and tokens[-1:] == ["]"]
                                else _literal_list(tokens)
                            )
                            uses[1].update((next(iter(refs)), value) for value in values)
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
