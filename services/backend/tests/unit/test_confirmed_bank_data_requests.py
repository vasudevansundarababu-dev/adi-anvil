from contextlib import contextmanager, nullcontext
from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import dataset_requests, datasets, eval_readiness, request_versions
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.zen_grading import service as grading


def test_projected_mix_allows_exactly_half_and_refuses_an_unbalanced_batch():
    prior = {"admit": 5, "review": 5}
    mixed = request_versions.projection(prior, {"admit": 2, "review": 2}, 0.5)
    assert not mixed["blocked"]
    assert {row["share"] for row in mixed["answers"]} == {0.5}
    skewed = request_versions.projection(prior, {"admit": 3, "review": 1}, 0.5)
    assert skewed["blocked"]
    assert "8 of 14" in skewed["reason"]


@pytest.mark.parametrize("preview_owner,reason,code", [
    ("other", None, "FORBIDDEN"),
    ("requester", "The new mix would be over half.", "CONFLICT"),
])
def test_confirmation_rejects_other_people_and_refused_previews(monkeypatch, preview_owner, reason, code):
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", ["kind"]))
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"evidence": {
        "export_sha256": "export", "studio_design": {"variants": []},
        "decision_preview": {"reason": reason}, "requested_by_id": preview_owner,
    }}
    ctx = Ctx(c, {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    with pytest.raises(GymError) as caught:
        dataset_requests.enqueue(ctx, "project", "request")
    assert caught.value.code == code
    assert c.execute.call_count == 1


def test_engineer_cannot_save_a_dataset_or_initiate_general_readiness():
    ctx = Ctx(Mock(), {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    for action, args in ((datasets.save, ({},)), (eval_readiness.enqueue, ("other-dataset",))):
        with pytest.raises(GymError) as caught:
            action(ctx, "project", *args)
        assert caught.value.code == "FORBIDDEN"
    ctx.c.execute.assert_not_called()


@pytest.mark.parametrize("profile", ["rl_engineer", "admin"])
@pytest.mark.parametrize("failure", [None, "The judge is unapproved", "The scripted proof failed"])
def test_confirmed_request_saves_versions_as_requester_only_after_checks(monkeypatch, profile, failure):
    from anvil.rlgym.catalog import bank_snapshot, environment_readiness
    from anvil.rlgym.suites import dataset_safety
    from anvil.rlgym.zen_grading import answers

    stages = []
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"version": 2}
    c.transaction.return_value = nullcontext()
    @contextmanager
    def database(*_):
        yield c

    monkeypatch.setattr(dataset_requests, "system_scope", database)
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", ["kind"]))
    monkeypatch.setattr(datasets, "project_pin", lambda *_: {"export_sha256": "export"})
    monkeypatch.setattr(datasets, "request_limit", lambda: 10)
    monkeypatch.setattr(environment_readiness, "dataset_environment",
                        lambda *_: ({"id": "env", "image_digest": "image"}, []))
    monkeypatch.setattr(grading, "_ready_state",
                        lambda *_: {"plan": {"id": "plan"}, "fact_map": {"id": "facts"}})
    monkeypatch.setattr(grading, "constant_answer_limit", lambda: ({}, 0.5))
    monkeypatch.setattr(bank_snapshot, "verify", lambda *_, **__: {})
    monkeypatch.setattr(dataset_safety, "lock", lambda *_: None)
    monkeypatch.setattr(grading, "zen_runner", lambda: None)
    monkeypatch.setattr(grading, "check_case_mix", lambda *_a, **_k: (
        {}, {"constant_answer": {"blocked": False, "reason": None}}))
    monkeypatch.setattr(request_versions, "dataset_document", lambda *_: {"bank": {}, "cases": []})

    def readiness(ctx, _project, data, _progress):
        stages.append(("readiness", ctx.actor.name, ctx.actor.profile, data["version"]))
        return {"id": "eval-version"}, {
            "status": "Blocked" if failure else "Ready", "reason": failure or "Ready",
            "dataset_readiness": {"receipt": {"cases": [{"case_id": "new", "proof_sha256": "proof"}]}}
            if not failure else None,
            "work": [{"gap": failure}] if failure else [],
        }, []

    def write(ctx, _project, _document, ready, _checked, _suite, *, answer_batch):
        assert ready[1]["status"] == "Ready"
        assert isinstance(answer_batch, answers.CaseBatch)
        stages.append(("write", ctx.actor.name, ctx.actor.profile))
        return {"dataset": {"version": 2}, "suite": {"version": 2}, "eval_readiness_sha256": "receipt"}

    monkeypatch.setattr(eval_readiness, "check_confirmed_request", readiness)
    monkeypatch.setattr(request_versions, "write", write)
    monkeypatch.setattr(dataset_requests, "_save_outcome", lambda _c, _job, _progress, result: stages.append(result))
    evidence = {
        "requested_by_id": "requester", "decision_preview": {"blocked": False, "limit": 0.5},
        "release_id": "release", "case_kind": "kind", "count": 1, "export_sha256": "export",
        "environment_id": "env", "environment_digest": "image", "plan_id": "plan", "fact_map_id": "facts",
        "suite_version_id": "from-suite",
    }
    job = {"actor_id": "requester", "actor_name": "Person", "actor_profile": profile, "project_id": "project",
           "workspace_id": "workspace", "request_id": "request", "progress": {"added": {"case_ids": ["new"]}}}
    dataset_requests._append_snapshot(c, job, evidence)
    assert stages[0] == ("readiness", "Person", profile, 2)
    if failure:
        assert len(stages) == 2
        assert stages[-1]["refused"] == {"request": failure}
    else:
        assert stages[1] == ("write", "Person", profile)
        assert stages[-1]["suite"] == {"version": 2}
