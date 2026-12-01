"""E-021 (A1) on a disposable, fully migrated PostgreSQL (never the stack's): Studio's POST /templates/activations for a
template v2. A v2 template has no template-level criteria (each task's rubric names its criteria and grader kinds, bound
per project to qualified evaluator versions, A6), so there are no template known-case tests to run. Its output schema
is its authoring profile's outputContract, sent or not. A template v1 without criteria is refused as before.
Run as test_e021_content_store.py says (E021_DB=1). Synthetic, neutral content."""

import copy
import uuid

import pytest
from test_e021_export_v2 import PROFILE, app, ws  # noqa: F401 (fixture)

from anvil.rlgym.catalog import templates
from anvil.rlgym.common import Actor, GymError

STUDIO = Actor("studio", "service", "studio")
REFUSE = [{"operation_id": "rating.change", "reason": "Level 2 may not change a risk rating"}]


def doc(v2=True, **extra):
    d = {"template_id": f"tpl-v2-{uuid.uuid4().hex[:8]}", "key": "neutral", "version": 1, "name": "Neutral v2",
         "mode": "single_agent", "bindings": [], "criteria": [], "workflow": {"nodes": [], "edges": []},
         "case_dimensions": {}, "pass_mark": 75, "forge_template_id": "tpl-neutral", "forge_version": 1,
         "channel": "test", **({"authoring_profile": copy.deepcopy(PROFILE), "refuse": REFUSE} if v2 else {}), **extra}
    d["spec_sha256"] = templates.content_sha256(d)
    return d


def test_a_v2_template_activates_without_template_criteria_and_shows_its_output_contract(ws):  # noqa: F811
    with app(ws) as c:
        row, created = templates.activate(c, ws, STUDIO, doc())
        c.commit()
    assert created and row["state"] == "active"
    assert row["checks"]["known_case_tests"] == "0 of 0" and row["checks"]["known_case_tests_passed"] is True
    assert row["authoring_profile"]["profileId"] == "neutral-investigation" and row["refuse"] == REFUSE
    # The agent's output fields are the template's outputContract, sent as output_schema or not.
    assert row["output_schema"] == PROFILE["outputContract"]


def test_a_v2_template_that_sends_the_same_output_schema_activates(ws):  # noqa: F811
    with app(ws) as c:
        row, _ = templates.activate(c, ws, STUDIO, doc(output_schema=copy.deepcopy(PROFILE["outputContract"])))
        c.commit()
    assert row["state"] == "active" and row["output_schema"] == PROFILE["outputContract"]


def test_a_v2_template_whose_output_schema_differs_from_its_contract_is_refused(ws):  # noqa: F811
    other = {"type": "object", "properties": {"verdict": {"type": "string"}}}
    with app(ws) as c, pytest.raises(GymError) as e:
        templates.activate(c, ws, STUDIO, doc(output_schema=other))
    assert e.value.code == "VALIDATION_FAILED" and "output_schema differs" in e.value.message
    with app(ws) as c:
        check = next(ch for ch in templates.validate(c, ws, doc(output_schema=other))["checks"]
                     if ch["check"] == "template_v2_valid")
    assert check["ok"] is False and "output_schema differs" in check["reason"]


def test_a_v1_template_without_criteria_is_refused_as_before(ws):  # noqa: F811
    with app(ws) as c, pytest.raises(GymError) as e:
        templates.activate(c, ws, STUDIO, doc(v2=False))
    assert e.value.code == "VALIDATION_FAILED" and "No criteria given" in e.value.message
