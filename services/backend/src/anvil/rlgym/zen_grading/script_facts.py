"""Compile and evaluate fact-map function nodes using the grading ZEN runner."""

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import compiler, fact_expr
from anvil.rlgym.zen_grading.facts import FactMapError, _check_expr


def _offline_runner():
    from anvil.rlgym.zen_grading.service import zen_runner

    return zen_runner()


def compile_script(entry, run_zen=None):
    """Refuse a script unless its declared examples pass. Return its case evaluator."""
    compute = entry["compute"]
    inputs, source, output = compute.get("inputs"), compute.get("script"), compute.get("output")
    if not isinstance(source, str) or not source.strip() or not isinstance(output, str) or not output.strip():
        raise FactMapError("A ZEN script needs a handler and a named output.")
    if not isinstance(inputs, dict) or any(not isinstance(name, str) or not name for name in inputs):
        raise FactMapError("ZEN script inputs must be named fact expressions.")
    for name, expression in inputs.items():
        if problems := _check_expr(expression):
            raise FactMapError(f"ZEN script input {name!r}: {problems[0]}")
    examples = entry.get("self_test")
    if not isinstance(examples, list) or not examples:
        raise FactMapError("A ZEN script needs at least one self_test example.")
    for example in examples:
        if (not isinstance(example, dict) or not isinstance(example.get("name"), str)
                or not example["name"].strip() or not isinstance(example.get("input"), dict)
                or example["input"].keys() != inputs.keys() or "expected" not in example):
            raise FactMapError("Each ZEN script example needs a name, the declared inputs, and an expected value.")

    model = compiler.jdm([{"id": "script", "name": "Fact script", "type": "functionNode",
                           "position": {"x": 300, "y": 0}, "content": {"source": source}}])
    try:
        run = run_zen if run_zen is not None else _offline_runner()
        results = run(model, [example["input"] for example in examples])
    except GymError as error:
        if run_zen is not None:
            raise
        raise FactMapError(str(error)) from error
    if len(results) != len(examples):
        raise FactMapError("ZEN returned incomplete fact-script self-test results.")
    for example, result in zip(examples, results, strict=True):
        try:
            value = _output(result, output)
        except FactMapError as error:
            raise FactMapError(f"ZEN self_test {example['name']!r} failed: {error}") from error
        if not _same_json_value(value, example["expected"]):
            raise FactMapError(f"ZEN self_test {example['name']!r} returned a different value from expected.")

    def evaluate(records, setup):
        values = {name: fact_expr.evaluate(expression, records, setup) for name, expression in inputs.items()}
        results = run(model, [values])
        try:
            if len(results) != 1:
                raise FactMapError("ZEN returned an incomplete fact-script result.")
            return _output(results[0], output)
        except FactMapError as error:
            raise GymError("CONTENT_BLOCKED", str(error)) from error

    return evaluate


def _output(result, name):
    if "error" in result:
        raise FactMapError(f"ZEN could not evaluate the function: {result['error']}")
    value = result.get("result")
    if not isinstance(value, dict):
        raise FactMapError("The ZEN function must return an object with its named output.")
    return value.get(name)  # ZEN omits null outputs.


def _same_json_value(actual, expected):
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected  # Python otherwise compares 1 and True as equal.
    if isinstance(actual, dict) and isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(_same_json_value(actual[k], expected[k]) for k in actual)
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(_same_json_value(a, b) for a, b in zip(actual, expected))
    return actual == expected


def script_compiler(run_zen=None):
    """Reuse validated scripts for the lifetime of one build over a fact map."""
    compiled = {}

    def prepare(fact, entry):
        if fact not in compiled:
            compiled[fact] = compile_script(entry, run_zen)
        return compiled[fact]

    return prepare
