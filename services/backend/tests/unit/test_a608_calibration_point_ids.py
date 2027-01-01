from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration_set as sets
from anvil.rlgym.judge import link
from anvil.rlgym.judge.families import ANTHROPIC
from anvil.rlgym.plugins.contract import jcs_sha256

POINTS = ["R-Decision_Rule.Citation@2", "A" * 98 + "@1", "__proto__", "constructor"]
ITEM = {
    "item_id": "n1", "narrative": "A fixture narrative.",
    "narrative_sha256": jcs_sha256("A fixture narrative."), "source": {"note": "Fixture"},
}


def batch_request(ids):
    set_row = {"id": "fixture-set", "set_version": 1, "sha256": "a" * 64, "judge_family": ANTHROPIC}
    version = {"document": {"name": "Fixture", "points": [{"id": id_, "text": "A point."} for id_ in ids]}}
    return sets.batch_request(set_row, version, "label", "fixture-project", [], [ITEM])


@pytest.mark.parametrize("id_", ["", "a" * 101, "Rule/Decision", "Rule ID", "Règle@1", "line\n"])
def test_invalid_point_ids_rejected_at_batch_creation(id_):
    with pytest.raises(GymError, match="Calibration point IDs"):
        batch_request([id_])


def test_authoring_readback_preserves_exact_point_ids(monkeypatch):
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:8212")
    monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture")
    request = batch_request(POINTS)
    assert [point["id"] for point in request["points"]] == POINTS
    batch = {"id": request["batch_id"], "request": request}
    labels = {id_: i % 2 == 0 for i, id_ in enumerate(POINTS)}
    row = {
        "item_id": ITEM["item_id"], "narrative_sha256": ITEM["narrative_sha256"], "labels": labels,
        "labeller": {"id": "fixture-sme", "name": "Fixture SME"}, "labelled_at": "2027-01-01T02:00:00Z",
    }
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"labels": [row]}))
    connection = Mock()
    connection.execute.return_value = SimpleNamespace(rowcount=1)
    assert link.read_labels(connection, "fixture-workspace", batch, transport) == 1
    saved = connection.execute.call_args.args[1]
    assert saved[5].obj == labels
    assert saved[-1] == 1
    connection.reset_mock()
    row["labels"] = {id_.upper(): value for id_, value in labels.items()}
    with pytest.raises(GymError, match="mark every point"):
        link.read_labels(connection, "fixture-workspace", batch, transport)
    connection.execute.assert_not_called()
