"""Phase 3 (E-005 §3, §3.1): the browse table's expected-outcome column (Studio contract A, RL Engineer/Admin only,
read-only, audited per page) and the split choices from the environment's own case properties (contract B), with a
fallback to the fixed list. A split never groups on a reference field."""

from types import SimpleNamespace

import pytest

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError
from anvil.rlgym.suites import cases

ENV = {"id": "kyc@3", "registry": None}


class Ctx:
    def __init__(self, profile):
        self.actor = SimpleNamespace(id="u-1", profile=profile, require_person=lambda: None)
        self.c, self.ws = None, "ws"


@pytest.fixture
def fake(monkeypatch):
    calls = []

    def registry_get(path, params=None, headers=None, base=None, **k):
        calls.append({"path": path, "params": params, "headers": headers})
        if path.endswith("/case-properties"):
            return {
                "properties": [
                    {
                        "id": "application_type",
                        "label": "Application type",
                        "source": "field",
                        "values": {"individual": 2, "custodial": 2},
                    }
                ],
                "split": {
                    "by": ["application_type"],
                    "cells": [{"values": {"application_type": "individual"}, "count": 2}],
                },
            }
        rows = [{"case_id": "kj-1", "application_type": "individual"}]
        if (params or {}).get("include") == "expected_outcome":
            rows = [
                {
                    **r,
                    "expected_outcome": {
                        "recommendation": "request_information",
                        "parties": [],
                        "outcome_status": "complete",
                    },
                }
                for r in rows
            ]
        return {"total": 1, "items": rows}

    monkeypatch.setattr(integrations, "registry_get", registry_get)
    monkeypatch.setattr(cases, "_sv_env", lambda c, ws, sv: ({}, ENV))
    audits = []
    monkeypatch.setattr(cases, "audit", lambda *a, **k: audits.append(a))
    return calls, audits


def test_an_rl_engineer_sees_the_expected_outcome_column(fake):
    calls, audits = fake
    out = cases.browse_for(Ctx("rl_engineer"), "sv", {}, 0, 50)
    assert out["items"][0]["expected_outcome"]["recommendation"] == "request_information"
    assert out["expected_outcome"] == {"shown": True, "note": "SME-owned; read-only here"}
    assert calls[0]["params"]["include"] == "expected_outcome"
    assert calls[0]["headers"] == {
        "X-ADI-Audience": "engineer",
        "X-ADI-Viewer-Id": "u-1",
        "X-ADI-Viewer-Role": "rl_engineer",
    }
    assert len(audits) == 1  # one audit per page


def test_other_roles_get_no_expected_outcome_and_no_engineer_headers(fake):
    calls, audits = fake
    out = cases.browse_for(Ctx("sme"), "sv", {}, 0, 50)
    assert "expected_outcome" not in out["items"][0]
    assert out["expected_outcome"]["shown"] is False
    assert "include" not in (calls[0]["params"] or {}) and not calls[0]["headers"]
    assert audits == []


def test_a_studio_refusal_falls_back_and_says_so(monkeypatch, fake):
    def refuse(path, params=None, headers=None, **k):
        if (params or {}).get("include"):
            raise GymError("FORBIDDEN", "403")
        return {"total": 1, "items": [{"case_id": "kj-1"}]}

    monkeypatch.setattr(integrations, "registry_get", refuse)
    out = cases.browse_for(Ctx("admin"), "sv", {}, 0, 50)
    assert out["items"] == [{"case_id": "kj-1"}]
    assert (
        out["expected_outcome"]["shown"] is False
        and "not available" in out["expected_outcome"]["note"]
    )


def test_split_choices_come_from_the_environment(fake):
    calls, _ = fake
    out = cases.case_properties(None, "ws", "sv", ["application_type"])
    assert out["available"] is True and out["properties"][0]["values"] == {
        "individual": 2,
        "custodial": 2,
    }
    assert calls[0]["params"] == {"by": "application_type"}


def test_split_choices_fall_back_to_the_fixed_list(monkeypatch, fake):
    def down(*a, **k):
        raise GymError("REGISTRY_UNAVAILABLE", "down")

    monkeypatch.setattr(integrations, "registry_get", down)
    out = cases.case_properties(None, "ws", "sv", [])
    assert out["available"] is False
    assert [p["id"] for p in out["properties"]] == [
        "application_type",
        "completeness",
        "edge_family",
    ]


def test_a_split_never_groups_on_a_reference_field(fake):
    with pytest.raises(GymError):
        cases.case_properties(None, "ws", "sv", ["recommendation"])
    with pytest.raises(GymError):
        cases.case_properties(None, "ws", "sv", ["application_type", "expected_outcome"])
    with pytest.raises(GymError):
        cases.case_properties(None, "ws", "sv", ["a", "b", "c"])
