"""Data Studio makes cases from a situation's facts through Studio's fact-driven generator (owner, 20 Dec 2026).

The RL Admin sends a situation (here K1's "SSN issued before birth", 5 cases). The preview checks it and keeps the
exact request without asking Studio for anything. Only "Make the cases" sends it to Studio's
POST /v4/publications/{release}/situation-cases under the confirming person's name. Studio is stubbed: the stub
refuses what Studio's route refuses (its fields, the person, the catalog named by its canonical hash and matching
the map's) and answers as Studio does.
"""

import json
import re
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from anvil.rlgym import integrations
from anvil.rlgym.catalog import (
    dataset_proof,
    dataset_requests,
    datasets,
    environment_readiness,
    inbox,
    request_versions,
)
from anvil.rlgym.catalog import situation_cases as SC
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import scenario, service

HERE = Path(__file__).resolve().parents[1] / "fixtures" / "studio-fact-maps"
CATALOG = {item["id"]: item for item in json.loads((HERE / "fact-catalog.json").read_text())["facts"]}
K1 = json.loads((HERE / "kyc4-application-file.map.json").read_text())
RELEASE = "6f1d2c3b-0000-4000-8000-000000000001"
EXPORT = "e" * 64
ADMIN = Actor("rl-admin-1", "person", "Fixture RL Admin", "admin")
SSN = [{"fact": "ssn_issued_before_birth", "value": True}]
# The fields of Studio's SituationCaseRequest (api/utility/releases/v4_peer_routes.py), extra="forbid".
STUDIO_FIELDS = {"person", "model", "situations", "fact_map", "catalog", "seed", "as_of", "bank", "case_type",
                 "catalog_sha256"}


class Studio:
    """A stand-in for Studio's situation-cases route: what it checks, and the shape of its answer."""

    def __init__(self):
        self.calls = []

    def post(self, path, body, headers=None, timeout=15):
        self.calls.append((path, body, headers))
        assert re.fullmatch(r"/v4/publications/[0-9a-f-]{36}/situation-cases", path)
        assert set(body) <= STUDIO_FIELDS and {"person", "model", "situations", "fact_map", "catalog_sha256"} <= set(body)
        assert set(body["person"]) == {"id", "name"} and body["person"]["name"]
        assert re.fullmatch(r"^[a-z][a-z0-9_]*@[1-9][0-9]*$", body["model"]) and 1 <= len(body["situations"]) <= 50
        assert 8 <= len(headers["Idempotency-Key"]) <= 200
        sent = jcs_sha256(body["catalog"])
        if body["catalog_sha256"] != sent or body["fact_map"]["catalog"]["facts_sha256"] != sent:
            raise GymError("VALIDATION_FAILED", "The fact map was made for another catalog.")
        cases, n = [], 0
        for index, situation in enumerate(body["situations"]):
            for _ in range(situation["cases"]):
                n += 1
                cases.append({"case_id": f"CASE-SIT-{n:03d}", "situation": index,
                              "checks": [{"fact": f["fact"], "asked": f["value"], "read_back": f["value"], "ok": True}
                                         for f in situation["facts"]],
                              "rows": {"case": 1, "application": 1, "applicant": 1, "verification_result": 1}})
        return {"case_ids": [c["case_id"] for c in cases], "revision": 7, "cases": cases}


class Cursor:
    def __init__(self, bank=None, evidence=None):
        self.sql = []
        self.bank = bank
        self.evidence = evidence

    def execute(self, sql, args=()):
        self.sql.append(sql)
        if "AS bank FROM catalog.dataset_versions" in sql:
            row = {"bank": self.bank}
        elif "SELECT evidence FROM catalog.inbox_items" in sql:
            row = {"evidence": self.evidence}
        else:
            row = {"template_id": "kyc-k1", "template_version": 2} if "template_id" in sql else {"id": "zdr-1"}
        return SimpleNamespace(fetchone=lambda: row, fetchall=lambda: [])


@pytest.fixture
def gym(monkeypatch):
    studio, inboxed, recorded = Studio(), [], []
    from anvil.rlgym.zen_grading import readiness
    monkeypatch.setattr(readiness, "rule_blockers", lambda *_: [])
    monkeypatch.setattr(datasets, "project_scope", lambda ctx, pid: (RELEASE, ["individual", "custodial-teen"]))
    monkeypatch.setattr(datasets, "project_pin", lambda ctx, pid: {"export_sha256": EXPORT})
    monkeypatch.setattr(environment_readiness, "dataset_environment",
                        lambda ctx, release: ({"id": "env-1", "image_digest": "sha256:" + "1" * 64}, []))
    monkeypatch.setattr(dataset_proof, "environment_spec", lambda c, env: {"schema": {"collections": []},
                                                                          "operations": []})
    monkeypatch.setattr(SC, "project_map", lambda ctx, pid: (K1, CATALOG))

    def no_variant_preview(*a, **k):
        raise AssertionError("A situation is never sent to the variant preview")

    monkeypatch.setattr(integrations, "registry_get", no_variant_preview)
    monkeypatch.setattr(integrations, "registry_post", studio.post)
    monkeypatch.setattr(inbox, "create", lambda c, ws, actor, body, **kwargs: inboxed.append(body) or {"id": "req-1"})
    monkeypatch.setattr(dataset_requests, "_record", lambda job, progress, receipt=None: recorded.append(
        (progress, receipt)))
    return SimpleNamespace(studio=studio, inboxed=inboxed, recorded=recorded)


def _send(situations, cursor=None):
    """The RL Admin's "Send to Data Studio" on the library grading screen, through the service."""
    rule = SimpleNamespace(key="R-SSN-BEFORE-BIRTH", facts=["ssn_issued_before_birth", "product"])
    intake = SimpleNamespace(catalog=CATALOG, rules=[rule], derived={})
    state = {"plan": {"id": "plan-1", "plan": {"steps": [{"key": "1", "rules": [rule.key]}]}},
             "library": {}, "approvals": {"plan": {"id": "approved-plan"}}}
    service_patch = pytest.MonkeyPatch()
    service_patch.setattr(service, "_state", lambda c, ws, project: state)
    service_patch.setattr(service, "_intake", lambda row: intake)
    service_patch.setattr(service, "audit", lambda *a, **k: None)
    service_patch.setattr(service, "_arrived", lambda c, ws, project: None)
    try:
        ctx = Ctx(cursor or Cursor(), {"id": "ws-1"}, ADMIN)
        return service.act(ctx, "prj_k1", "send-data-request", {"situations": situations},
                           case_kinds=["individual", "custodial-teen"], send_request=datasets.preview_request)
    finally:
        service_patch.undo()




def test_an_smes_date_range_is_spread_one_date_per_case():
    facts = [{"fact": "date_of_birth", "value": {"from": "2009-01-01", "to": "2009-01-31"}},
             {"fact": "product", "value": "teen_joint"}]
    out = SC.studio_situations(facts, 4)
    assert [s["facts"][0]["value"] for s in out] == ["2009-01-01", "2009-01-11", "2009-01-21", "2009-01-31"]
    assert all(s["cases"] == 1 and s["facts"][1]["value"] == "teen_joint" for s in out)
    assert SC.studio_situations(facts, 1)[0]["facts"][0]["value"] == "2009-01-16"
    assert SC.studio_situations(SSN, 5) == [{"facts": SSN, "cases": 5}]


def test_catalog_cardinality_controls_situation_lists_without_rewriting_the_input():
    catalog = {
        "regions": {"type": "text", "cardinality": "many", "allowed_values": ["north", "south"]},
        "levels": {"type": "number", "cardinality": "many"},
        "active": {"type": "boolean", "cardinality": "one"},
    }
    facts = [{"fact": "regions", "value": "north", "party": 0},
             {"fact": "levels", "value": [1, 2]}, {"fact": "active", "value": False}]
    assert [scenario._typed(item["value"], catalog[item["fact"]]) for item in facts] == [["north"], [1, 2], False]
    assert SC.studio_situations(facts, 2, catalog=catalog, party_scope=True) == [
        {"facts": [{**facts[0], "value": ["north"]}, *facts[1:]], "cases": 2},
    ]
    assert facts[0]["value"] == "north"
    with pytest.raises(scenario.ScenarioError, match="allowed values"):
        scenario._typed(["north", "invalid"], catalog["regions"])








def test_the_case_kind_is_still_the_rl_admins_pick_from_the_project(gym):
    with pytest.raises(GymError, match="case kind"):
        _send([{"facts": SSN, "cases": 5, "case_kind": "not-a-kind"}])


@pytest.mark.parametrize("facts", [
    ["ssn_issued_before_birth"],
    [{"fact": "date_of_birth", "value": {"from": "2009-02-01", "to": "2009-01-01"}}],
    [{"fact": "date_of_birth", "value": {"from": "not a date", "to": "2009-01-01"}}],
    [{"fact": "date_of_birth", "value": {"from": "2009-01-01"}}],
    [{"value": True}],
])
def test_a_bad_situation_is_a_clear_refusal_not_a_server_error(facts):
    with pytest.raises(GymError) as refused:
        SC.preview(K1, CATALOG, {"facts": facts, "cases": 2})
    assert refused.value.code == "VALIDATION_FAILED"






def test_snapshot_situation_confirmation_adds_cases_to_the_same_lineage(gym, monkeypatch):
    bank = {"release_id": RELEASE, "model_ref": "synthetic-bank@1", "revision": 2,
            "snapshot_artifact_ref": "fixture@3", "snapshot_manifest_sha256": "b" * 64,
    }
    recorded_bank = {**bank, "revision": 3, "snapshot_artifact_ref": "fixture@4", "snapshot_manifest_sha256": "c" * 64}
    fact = "ssn_issued_before_birth"
    expression = {"exists": {"rows": "dt_identity_document"}}
    fact_map = {**K1, "model": "synthetic-bank@3",
                "facts": {**K1["facts"], fact: {"from": "expr", "expr": expression, "party": True}}}
    monkeypatch.setattr(SC, "project_map", lambda ctx, pid: (fact_map, CATALOG))
    monkeypatch.setattr(datasets, "publication_snapshot", lambda release, kind, revision: datasets.snapshot_pin(
        bank if revision == 2 else recorded_bank,
    ))
    original = {
        "bank": bank, "cases": [{"case_id": "original", "case_kind": "individual", "variation": "party-1", "split": "locked_test"}],
        "sampling_seed": 1, "check_share": 15, "test_share": 15,
    }
    added = {"case_ids": ["new"], "revision": 3, **datasets.snapshot_pin(recorded_bank)}
    calls = []

    class SnapshotCursor(Cursor):
        transaction = staticmethod(nullcontext)

        def execute(self, sql, args=()):
            if "SELECT document,sha256 FROM catalog.dataset_versions" in sql:
                return SimpleNamespace(fetchone=lambda: {"document": original, "sha256": jcs_sha256(original)})
            if "INSERT INTO catalog.dataset_request_jobs" in sql:
                return SimpleNamespace(fetchone=lambda: {"request_id": "req-1"})
            return super().execute(sql, args)

    def post(path, body, headers, timeout):
        calls.append((path, body, headers))
        return added

    monkeypatch.setattr(integrations, "registry_post", post)
    monkeypatch.setattr(datasets, "release_catalog", lambda release, kinds, revision: {
        **recorded_bank, "case_kinds": ["individual"],
        "cases": [{"case_id": "new", "case_kind": "individual", "subject_party_id": "party-2"}],
    })
    saved = []
    monkeypatch.setattr(request_versions, "save_dataset", lambda ctx, project, document: (
        saved.append(document) or {"version": 2}
    ))
    monkeypatch.setattr(dataset_requests, "_save_outcome", lambda c, job, progress, receipt:
                        gym.recorded.append((progress, receipt)))
    monkeypatch.setattr(dataset_requests, "audit", lambda *args, **kwargs: None)
    cursor = SnapshotCursor(bank)
    _send([{"facts": [{"fact": fact, "value": True, "party": 0}], "cases": 1, "case_kind": "individual"}], cursor)
    assert calls == []
    cursor.evidence = evidence = gym.inboxed[0]["evidence"]
    assert evidence["situation"]["model"] == "synthetic-bank@1"
    assert "situation_request" not in evidence
    assert evidence["snapshot_situation"]["case_design"]["situations"] == [
        {"cases": 1, "facts": [{"fact": fact, "value": True, "party": 0, "expression": expression}]},
    ]
    dataset_requests.enqueue(Ctx(cursor, {"id": "ws-1"}, ADMIN), "prj_k1", "req-1")
    dataset_requests._advance(cursor, {
        "request_id": "req-1", "workspace_id": "ws-1", "project_id": "prj_k1", "actor_id": ADMIN.id,
        "actor_name": ADMIN.name, "actor_profile": ADMIN.profile, "progress": {},
    })
    [(path, payload, _)] = calls
    assert path == f"/v4/publications/{RELEASE}/bank-data-requests"
    assert payload["person"] == {"id": ADMIN.id, "name": ADMIN.name, "role": ADMIN.profile}
    assert payload["case_design"]["schema_version"] == "adi.bank-data.situation-input.v1"
    assert gym.recorded[-1][1]["dataset"] == {"version": 2}
    assert saved[0]["bank"] == recorded_bank
    assert [case["case_id"] for case in saved[0]["cases"]] == ["original", "new"]
    assert saved[0]["cases"][0]["split"] == "locked_test"
