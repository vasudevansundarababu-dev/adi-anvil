"""Owner, 20 Dec: the template-bound (S7) evaluator path is cut at its entry points. Studio's bindings no longer make
evaluator configurations, no evaluator or framework event goes to Studio, and evaluator known-case tests no longer block
a template release. The older V1-V3 flows stay, and existing configurations stay readable."""

import inspect

from anvil.rlgym.routes import W
from anvil.rlgym.routes import routes as rlgym_routes


def _routes():
    return {(m, r.path.replace(W, "W")) for r in rlgym_routes().routes for m in getattr(r, "methods", set()) or set()}


def test_studio_can_no_longer_create_evaluator_configurations():
    routes = _routes()
    assert ("POST", "W/evaluators") not in routes
    # Existing configurations stay readable and fixable for old runs.
    assert ("GET", "W/catalog/evaluators") in routes
    assert ("POST", "W/evaluators/{cid}/versions") in routes
    # The V4 standard evaluators have their own list.
    assert ("GET", "W/catalog/standard-evaluators") in routes
    # The /actions routes beside the removed one are untouched.
    assert ("POST", "W/actions") in routes


def test_no_outbox_topic_or_plugin_event_goes_to_studio_for_evaluators():
    from anvil.rlgym import integrations
    from anvil.rlgym.plugins import service as plugins

    assert "evaluator.event" not in integrations.DESTINATIONS
    assert "_to_studio" not in inspect.getsource(plugins)


def test_the_grader_kind_registry_moved_unchanged():
    """execution_capabilities is only the grader-kind registry (V3 run pins, dry runs); it lives with the kinds now."""
    from anvil.rlgym.catalog import evaluators
    from anvil.rlgym.scoring import kinds

    got = kinds.execution_capabilities()
    assert got["evaluator_kinds"] == [{"kind": k, "major_version": kinds.KINDS_VERSION} for k in sorted(kinds.KINDS)]
    assert kinds.execution_capabilities(got["registry_sha256"]) == got
    assert not hasattr(evaluators, "execution_capabilities")


def test_known_case_tests_no_longer_block_a_template_release():
    from anvil.rlgym.catalog import templates

    source = inspect.getsource(templates.activate)
    assert 'state = "active" if result["valid"] else "blocked"' in source
    assert 'result["valid"] and kct["passed"]' not in source
