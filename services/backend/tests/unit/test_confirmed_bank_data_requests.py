from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import dataset_requests, datasets, eval_readiness
from anvil.rlgym.common import Actor, Ctx, GymError


def test_confirmation_rejects_other_people(monkeypatch):
    monkeypatch.setattr(datasets, "project_scope", lambda *_: ("release", ["kind"]))
    c = Mock()
    c.execute.return_value.fetchone.return_value = {"evidence": {
        "export_sha256": "export", "studio_design": {"variants": []},
        "requested_by_id": "other",
    }}
    ctx = Ctx(c, {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    with pytest.raises(GymError) as caught:
        dataset_requests.enqueue(ctx, "project", "request")
    assert caught.value.code == "FORBIDDEN"
    assert c.execute.call_count == 1


def test_engineer_cannot_save_a_dataset_or_initiate_general_readiness():
    ctx = Ctx(Mock(), {"id": "workspace"}, Actor("requester", "person", "Person", "rl_engineer"))
    for action, args in ((datasets.save, ({},)), (eval_readiness.enqueue, ("other-dataset",))):
        with pytest.raises(GymError) as caught:
            action(ctx, "project", *args)
        assert caught.value.code == "FORBIDDEN"
    ctx.c.execute.assert_not_called()
