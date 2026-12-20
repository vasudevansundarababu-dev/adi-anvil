"""A saved dataset version pins one bank revision for the whole bank; its cases carry none of their own."""

import pytest

from anvil.rlgym.catalog import datasets
from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import service


def _capture(monkeypatch):
    seen = []

    def records(release, kind, case_id, revision):
        seen.append(revision)
        return {"records": {"case": [{"case_id": case_id}]}}

    monkeypatch.setattr(datasets, "records", records)
    return seen


def test_case_without_revision_is_read_at_the_dataset_banks_revision(monkeypatch):
    seen = _capture(monkeypatch)
    case = service._bank_case("acdce0f3-b0e4-45bd-ac71-b11cf043b6e0",
                              {"case_id": "SYN-1", "case_kind": "individual", "split": "teach"}, 0)
    assert seen == [0]
    assert case["case_kind"] == "individual"


def test_a_cases_own_revision_wins(monkeypatch):
    seen = _capture(monkeypatch)
    service._bank_case("r", {"case_id": "SYN-1", "case_kind": "individual", "revision": 3}, 0)
    assert seen == [3]


def test_no_revision_anywhere_is_refused(monkeypatch):
    _capture(monkeypatch)
    with pytest.raises(GymError):
        service._bank_case("r", {"case_id": "SYN-1", "case_kind": "individual"})
