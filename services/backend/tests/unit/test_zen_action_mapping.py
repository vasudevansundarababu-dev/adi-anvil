from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from zen_grading_fixture import PLAN

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import service


@pytest.mark.parametrize("problem", [None, "unknown-tool", "stale-plan", "engineer"])
def test_only_the_project_admin_can_save_a_mapping_as_a_new_version(monkeypatch, problem):
    actor = SimpleNamespace(
        profile="rl_engineer" if problem == "engineer" else "admin",
        id="person-1",
        name="Test Admin",
        require_person=Mock(),
    )
    ctx = SimpleNamespace(ws="workspace", actor=actor, c=Mock())
    state = {"plan": {"id": "plan-1", "plan": PLAN}, "library": {"id": "library-1"}}
    monkeypatch.setattr(service, "_state", Mock(return_value=state))
    monkeypatch.setattr(service, "_write_tools", Mock(return_value={"case.request", "case.message"}))
    monkeypatch.setattr(service, "_intake", Mock(return_value=SimpleNamespace(
        rules=[SimpleNamespace(key="R-ID-NUMBER@1", kind="case")],
    )))
    audit = Mock()
    monkeypatch.setattr(service, "audit", audit)
    ctx.c.execute.side_effect = [
        None,  # project lock
        SimpleNamespace(fetchone=lambda: {"v": 2}),
        SimpleNamespace(fetchone=lambda: {"id": "plan-2", "version": 2}),
        SimpleNamespace(fetchall=lambda: []),
    ]
    mapping = [{
        "trigger": "decision", "value": "Ask", "supports": ["R-ID-NUMBER@1"],
        "tools": ["case.request", "case.read" if problem == "unknown-tool" else "case.message"],
    }]
    body = {"plan_id": "old" if problem == "stale-plan" else "plan-1", "action_mapping": mapping}

    if problem:
        with pytest.raises(GymError):
            service.act(ctx, "project", "action-mapping", body)
        assert all("INSERT INTO catalog.zen_plans" not in call.args[0] for call in ctx.c.execute.call_args_list)
        audit.assert_not_called()
        return

    assert service.act(ctx, "project", "action-mapping", body) == {"id": "plan-2", "version": 2}
    actor.require_person.assert_called_once()
    query, args = ctx.c.execute.call_args_list[2].args
    assert "INSERT INTO catalog.zen_plans" in query
    assert args[0:4] == ("workspace", "project", "library-1", 2)
    assert args[5].obj == {**PLAN, "action_mapping": mapping}
    assert args[7:9] == ("person-1", "Test Admin")
    assert "action_mapping" not in PLAN
    audit.assert_called_once_with(ctx.c, "workspace", actor, "zen_plan.action_mapping", "project",
                                  details={"version": 2, "entries": 1})
