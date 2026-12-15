"""Custom Python evaluators (EVALS-DESIGN section 5): the card, the contract check and the notebook.

Nothing here names a template, use case or bank. A custom evaluator serves one eval need (a step's result kind that
no standard evaluator can check); its card says what it reads and when it passes, and its code must return the same
result shape as every standard evaluator (`scoring.basic_evaluators.result`).
"""

import ast
import json

from jsonschema import Draft202012Validator

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring.basic_evaluators import PARTS

EVALUATOR_ID = 15
ALLOWED_IMPORTS = frozenset(
    {
        "collections",
        "datetime",
        "decimal",
        "fractions",
        "functools",
        "itertools",
        "json",
        "math",
        "operator",
        "re",
        "statistics",
        "zoneinfo",
    }
)
BANNED_NAMES = frozenset(
    {
        "__import__",
        "breakpoint",
        "compile",
        "delattr",
        "eval",
        "exec",
        "exit",
        "globals",
        "input",
        "locals",
        "open",
        "quit",
        "setattr",
        "vars",
    }
)
INPUT_SOURCES = ("case_reference", "agent_output", "case_records", "setup")

CARD_SCHEMA = {
    "type": "object",
    "required": ["name", "checks", "passes_when", "fails_when", "inputs", "output"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 3, "maxLength": 80},
        "checks": {"type": "string", "minLength": 10},
        "passes_when": {"type": "string", "minLength": 10},
        "fails_when": {"type": "string", "minLength": 10},
        "inputs": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["key", "source", "meaning"],
                "additionalProperties": False,
                "properties": {
                    "key": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,39}$"},
                    "source": {"enum": list(INPUT_SOURCES)},
                    "meaning": {"type": "string", "minLength": 3},
                },
            },
        },
        "output": {"type": "string", "minLength": 3},
    },
}

RESULT_SCHEMA = {
    "type": "object",
    "required": ["passed", "expected", "actual", "reason", "parts"],
    "additionalProperties": False,
    "properties": {
        "passed": {"type": ["boolean", "null"]},
        "expected": {},
        "actual": {},
        "reason": {"type": "string", "minLength": 1},
        "parts": {
            "type": "object",
            "propertyNames": {"enum": list(PARTS)},
            "additionalProperties": {"type": "number", "minimum": 0, "maximum": 1},
        },
        "answer_credit": {"type": "number", "minimum": 0, "maximum": 1},
    },
}

VECTOR_SCHEMA = {
    "type": "object",
    "required": ["name", "inputs", "expected_pass", "why"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 3},
        "inputs": {"type": "object"},
        "expected_pass": {"type": "boolean"},
        "why": {"type": "string", "minLength": 3},
    },
}


def card_problems(card):
    problems = [error.message for error in Draft202012Validator(CARD_SCHEMA).iter_errors(card)]
    if not problems:
        keys = [item["key"] for item in card["inputs"]]
        if len(keys) != len(set(keys)):
            problems.append("Each card input is named once.")
    return problems


def vector_problems(vectors, card, *, faults=False):
    problems = []
    keys = {item["key"] for item in card["inputs"]}
    for index, vector in enumerate(vectors, 1):
        problems += [
            f"{'Fault' if faults else 'Example'} {index}: {error.message}"
            for error in Draft202012Validator(VECTOR_SCHEMA).iter_errors(vector)
        ]
        if isinstance(vector.get("inputs"), dict) and not set(vector["inputs"]) <= keys:
            extra = sorted(set(vector["inputs"]) - keys)
            problems.append(
                f"{'Fault' if faults else 'Example'} {index} uses inputs not on the card: {extra}"
            )
        if faults and vector.get("expected_pass") is not False:
            problems.append(f"Fault {index} must be expected to fail.")
    return problems


def _evaluate_function(tree):
    found = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "evaluate"
    ]
    return found[0] if len(found) == 1 else None


def lint(code):
    """Static rules for evaluator code: stdlib only, no I/O, no dynamic code, one `evaluate(inputs)`."""
    try:
        tree = ast.parse(code, filename="evaluator.py")
    except SyntaxError as error:
        return [f"Line {error.lineno}: {error.msg}"]
    problems = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", "?")
        if isinstance(node, ast.Import):
            names = [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]] if node.level == 0 else ["relative import"]
        else:
            names = []
        for name in names:
            if name not in ALLOWED_IMPORTS:
                problems.append(f"Line {line}: import {name} is not allowed")
        if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            problems.append(f"Line {line}: {node.id} is not allowed")
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            problems.append(f"Line {line}: {node.attr} is not allowed")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            problems.append(f"Line {line}: global state is not allowed")
    function = _evaluate_function(tree)
    if function is None:
        problems.append("The code must define one top-level evaluate(inputs).")
    elif [arg.arg for arg in function.args.args] != ["inputs"] or (
        function.args.vararg or function.args.kwarg or function.args.kwonlyargs
    ):
        problems.append("evaluate takes exactly one argument, inputs.")
    for node in tree.body:
        allowed = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.Assign, ast.AnnAssign)
        docstring = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        if not isinstance(node, allowed) and not docstring:
            problems.append(
                f"Line {node.lineno}: only imports, constants and functions at top level"
            )
    return problems


def inputs_read(code):
    """The input keys the code reads as inputs["key"] or inputs.get("key")."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set()
    keys = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "inputs"
            and isinstance(node.slice, ast.Constant)
        ):
            keys.add(node.slice.value)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "inputs"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            keys.add(node.args[0].value)
    return keys


def compiles(code):
    try:
        compile(code, "evaluator.py", "exec", dont_inherit=True)
        return None
    except SyntaxError as error:
        return f"Line {error.lineno}: {error.msg}"


def result_problems(value):
    return [error.message for error in Draft202012Validator(RESULT_SCHEMA).iter_errors(value)]


def calls_for(examples, faults):
    calls = [{"id": f"example-{n}", "inputs": item["inputs"]} for n, item in enumerate(examples, 1)]
    calls += [{"id": f"fault-{n}", "inputs": item["inputs"]} for n, item in enumerate(faults, 1)]
    return calls


def check(card, code, examples, faults, sandbox):
    """Compile, lint, contract and qualification in one receipt.

    `sandbox(code, calls)` runs the code in the no-network grading container and returns its result document.
    """
    receipt = {
        "card_problems": card_problems(card),
        "compile": compiles(code),
        "lint": lint(code),
        "examples": [],
        "faults": [],
    }
    keys = {item["key"] for item in card["inputs"]} if not receipt["card_problems"] else set()
    extra = sorted(inputs_read(code) - keys)
    contract = {
        "inputs_on_card": not extra,
        "inputs_not_on_card": extra,
        "network": None,
        "shape_problems": [],
    }
    receipt["contract"] = contract
    runnable = not (receipt["card_problems"] or receipt["compile"])
    outcome = sandbox(code, calls_for(examples, faults)) if runnable else None
    if outcome is not None:
        contract["network"] = outcome.get("network")
        receipt["runtime"] = {"python": outcome.get("python"), "image": outcome.get("image")}
        if outcome.get("load_error"):
            receipt["load_error"] = outcome["load_error"]
        by_id = {row["id"]: row for row in outcome.get("results") or []}
        for group, vectors in (("examples", examples), ("faults", faults)):
            for n, vector in enumerate(vectors, 1):
                row = by_id.get(f"{group[:-1] if group == 'examples' else 'fault'}-{n}")
                entry = {"name": vector["name"], "expected_pass": vector["expected_pass"]}
                if not row:
                    entry.update(
                        ok=False, error=outcome.get("load_error") or "No result was returned."
                    )
                elif not row["ok"]:
                    entry.update(ok=False, error=row["error"])
                else:
                    problems = result_problems(row["result"])
                    contract["shape_problems"] += [f"{vector['name']}: {p}" for p in problems]
                    passed = (
                        row["result"].get("passed") if isinstance(row["result"], dict) else None
                    )
                    entry.update(
                        ok=not problems and passed is vector["expected_pass"],
                        result=row["result"],
                    )
                receipt[group].append(entry)
    contract["passed"] = bool(
        outcome is not None
        and contract["inputs_on_card"]
        and contract["network"] == "blocked"
        and not contract["shape_problems"]
        and not receipt.get("load_error")
    )
    receipt["examples_pass"] = bool(receipt["examples"]) and all(
        e["ok"] for e in receipt["examples"]
    )
    receipt["faults_caught"] = bool(receipt["faults"]) and all(e["ok"] for e in receipt["faults"])
    receipt["passed"] = bool(
        not receipt["card_problems"]
        and receipt["compile"] is None
        and not receipt["lint"]
        and contract["passed"]
        and receipt["examples_pass"]
        and receipt["faults_caught"]
    )
    receipt["sha256"] = jcs_sha256(
        {"card": card, "code": code, "examples": examples, "faults": faults}
    )
    return receipt


def check_summary(receipt):
    """Plain lines for the notebook and the page."""
    lines = [
        "Compiled." if receipt["compile"] is None else f"Does not compile: {receipt['compile']}"
    ]
    lines.append(
        "Lint: all rules passed." if not receipt["lint"] else "Lint: " + "; ".join(receipt["lint"])
    )
    contract = receipt["contract"]
    if contract["passed"]:
        lines.append("Contract OK: inputs are on the card, the result shape matches, no network.")
    else:
        why = []
        if contract["inputs_not_on_card"]:
            why.append("reads inputs not on the card: " + ", ".join(contract["inputs_not_on_card"]))
        if contract["network"] != "blocked":
            why.append(f"network was {contract['network'] or 'not checked'}")
        why += contract["shape_problems"][:3]
        if receipt.get("load_error"):
            why.append(receipt["load_error"])
        lines.append("Contract failed: " + "; ".join(why or ["the code did not run"]))
    return lines


def notebook(evaluator, version):
    """The .ipynb document: card, code, compile and check, examples, planted faults, try your own input."""

    def markdown(text):
        return {"cell_type": "markdown", "metadata": {}, "source": text}

    def code_cell(source, tag):
        return {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {"tags": [tag]},
            "outputs": [],
            "source": source,
        }

    card = version["card"]
    inputs = "\n".join(f"- `{i['key']}` ({i['source']}): {i['meaning']}" for i in card["inputs"])
    first_example = version["examples"][0]["inputs"] if version["examples"] else {}
    cells = [
        markdown(
            f"# {card['name']} · version {version['version']}\n\n"
            f"**What it checks.** {card['checks']}\n\n**Passes when.** {card['passes_when']}\n\n"
            f"**Fails when.** {card['fails_when']}\n\n**Inputs**\n{inputs}\n\n**Output.** {card['output']}\n\n"
            "Edits here never change this version. Save edits as a new draft in the RL Gym: it goes through the "
            "same checks and the same two approvals."
        ),
        code_cell("%%writefile evaluator.py\n" + version["code"], "code"),
        code_cell(
            "import py_compile, json\n"
            "py_compile.compile('evaluator.py', doraise=True)\n"
            "from evaluator import evaluate\n"
            "print('compiled')",
            "check",
        ),
        code_cell(
            "examples = " + json.dumps(version["examples"], indent=1) + "\n"
            "for e in examples:\n"
            "    got = evaluate(e['inputs'])\n"
            "    print('Pass' if got['passed'] is e['expected_pass'] else 'FAIL', '·', e['name'], '·', got['reason'])",
            "examples",
        ),
        code_cell(
            "faults = " + json.dumps(version["faults"], indent=1) + "\n"
            "for f in faults:\n"
            "    got = evaluate(f['inputs'])\n"
            "    print('Caught' if got['passed'] is False else 'MISSED', '·', f['name'], '·', got['reason'])",
            "faults",
        ),
        code_cell("evaluate(" + json.dumps(first_example, indent=1) + ")", "try"),
    ]
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {"name": "python3", "display_name": "Grading image, no network"},
            "language_info": {"name": "python"},
            "adi": {
                "evaluator": str(evaluator["id"]),
                "version": version["version"],
                "sha256": version["sha256"],
            },
        },
        "cells": cells,
    }
