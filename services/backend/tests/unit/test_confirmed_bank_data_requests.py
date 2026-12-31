from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import dataset_requests, datasets, eval_readiness, request_versions
from anvil.rlgym.common import Actor, Ctx, GymError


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
