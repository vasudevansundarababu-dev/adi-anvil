"""D-94: the task diagram reads the released template v4 and orders steps by needs_first only."""

from anvil.rlgym.common import GymError
from anvil.rlgym.projects import task_diagram


def step(name, needs=(), **more):
    return {
        "name": name,
        "establishes": f"{name} done",
        "needs_first": list(needs),
        "mandatory": True,
        "finishing": False,
        "result_kind": "data_read",
        "parts": ["evidence"],
        "reads": ["party.id"],
        **more,
    }


def test_layers_follow_needs_first_and_keep_template_order():
    steps = [step("b"), step("a"), step("c", ["a"]), step("d", ["c", "b"]), step("e", ["a"])]
    rows, unplaced = task_diagram.layers(steps)
    assert rows == [["b", "a"], ["c", "e"], ["d"]]
    assert unplaced == []


def test_unknown_or_cyclic_prerequisites_are_not_placed():
    steps = [step("a"), step("b", ["missing"]), step("c", ["d"]), step("d", ["c"]), step("e", ["b"])]
    rows, unplaced = task_diagram.layers(steps)
    assert rows == [["a"]]
    assert unplaced == ["b", "c", "d", "e"]


def test_procedure_view_carries_only_template_parts():
    template = {
        "schema_version": "4",
        "template": {"key": "t", "title": "T", "version": 2},
        "canonical_model": {"pack": "bank", "version": "1"},
        "steps": [
            step("one", rule_refs=["r1"]),
            step("two", ["one"], finishing=True, result_kind="decision", applies_to=["k"]),
        ],
        "decisions": [{"name": "close"}, {"name": "escalate"}],
        "reviews": [{"name": "rev", "before": {"kind": "decision", "name": "close"}}],
        "safety_gates": [{"name": "g", "when": "x", "forbids": {"kind": "step", "name": "two"}}],
        "case_kinds": [{"name": "k", "required_parties": ["subject"], "required_documents": []}],
        "setup_needs": [{"id": "secret", "kind": "rule", "traces_to": []}],
        "capture": [],
    }
    view = task_diagram.procedure_view(template)
    assert view["layers"] == [["one"], ["two"]]
    assert view["steps"][0]["rule_refs"] == ["r1"]
    assert view["steps"][1]["applies_to"] == ["k"]
    assert view["decisions"] == [{"name": "close"}, {"name": "escalate"}]
    assert view["case_kinds"] == [{"name": "k"}]
    assert view["agents"] is None
    assert "setup_needs" not in view and "capture" not in view and "canonical_model" not in view


def test_task_procedure_reports_a_failed_verification(monkeypatch):
    from anvil.rlgym.catalog import eval_readiness

    def broken(*args, **kwargs):
        raise GymError("HASH_MISMATCH", "The approved export failed verification")

    monkeypatch.setattr(eval_readiness, "verified_snapshot", broken)
    assert task_diagram.task_procedure(None, "ws", "p", "e") == (
        None,
        "The approved export failed verification",
    )

    monkeypatch.setattr(
        eval_readiness, "verified_snapshot", lambda *a, **k: ({"template": {"steps": [step("a")]}}, {})
    )
    view, error = task_diagram.task_procedure(None, "ws", "p", "e")
    assert error is None and view["layers"] == [["a"]]
