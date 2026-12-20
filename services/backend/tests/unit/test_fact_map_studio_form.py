"""One fact map file for Studio's case generator and the RL Gym's grader (owner, 20 Dec 2026).

Studio's generator reads `"from": "expr"` trees, per-fact `"party": true` and a top-level `setup` block. The RL Gym
now reads the same file, and its earlier forms (`"from": "expression"`, `party_collection`) still work. The maps here
are the project's K1 (kyc@4) and UC1 (aml@5) draft maps, with the common fact catalog. The cases were made by Studio's
own generator (simulator application_cases at 614066f0) from those maps: five "SSN issued before birth" cases and two
teen joint applications on kyc@4, two alerts on aml@5. Each case records the facts Studio read back when it made it.
"""

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.zen_grading import fact_expr, facts, service

HERE = Path(__file__).resolve().parents[1] / "fixtures" / "studio-fact-maps"
CATALOG = {item["id"]: item for item in json.loads((HERE / "fact-catalog.json").read_text())["facts"]}
K1 = json.loads((HERE / "kyc4-application-file.map.json").read_text())
UC1 = json.loads((HERE / "aml5-alert.map.json").read_text())
MADE = {"kyc@4": json.loads((HERE / "studio-made-kyc4.json").read_text()),
        "aml@5": json.loads((HERE / "studio-made-aml5.json").read_text())}
ADMIN = Actor("rl-admin-1", "person", "Fixture RL Admin", "admin")

# Fields the RL Gym deliberately reads its own way, for every map form (not the expression trees): a list field
# held empty in the record is a value, [] (Studio reads it as no value).
OWN_READING = {"expected_countries"}


class Cursor:
    def __init__(self):
        self.inserted = []

    def execute(self, sql, args=()):
        self.inserted.append((sql, args))
        return SimpleNamespace(fetchone=lambda: {"id": "fm-1"})


def _save(monkeypatch, fmap):
    """The RL Admin's upload on the library grading screen ("Save fact map"), through the service."""
    monkeypatch.setattr(service, "_state", lambda c, ws, project: {"library": {}})
    monkeypatch.setattr(service, "_intake", lambda row: SimpleNamespace(catalog=CATALOG, derived={}))
    monkeypatch.setattr(service, "export_summary", lambda c, ws, project: None)
    monkeypatch.setattr(service, "audit", lambda *a, **k: None)
    cursor = Cursor()
    saved = service.act(Ctx(cursor, {"id": "ws-1"}, ADMIN), "prj_k1", "fact-map", {"fact_map": fmap})
    return saved, cursor.inserted


@pytest.mark.parametrize("fmap", [K1, UC1], ids=["K1 kyc@4", "UC1 aml@5"])
def test_the_draft_maps_in_studios_form_are_accepted_and_saved(monkeypatch, fmap):
    sources = {entry["from"] for entry in fmap["facts"].values()}
    assert "expr" in sources and isinstance(fmap["setup"], dict)
    assert facts.check_map(fmap, CATALOG) == []
    saved, inserted = _save(monkeypatch, fmap)
    assert saved["id"] == "fm-1" and "zen_fact_maps" in inserted[0][0]
    assert inserted[0][1][3] == jcs_sha256(fmap)  # saved as sent: the same file Studio reads


def test_k1_party_facts_need_the_party_block():
    assert sum(1 for e in K1["facts"].values() if e.get("party")) > 0
    without = {k: v for k, v in K1.items() if k != "party"}
    assert {p["problem"][:16] for p in facts.check_map(without, CATALOG)} == {"A party fact nee"}
    broken = {**K1, "party": {"collection": "applicant"}}
    assert any(p["fact"] == "party" for p in facts.check_map(broken, CATALOG))


def test_a_bad_tree_or_setup_block_is_refused_and_the_old_forms_still_work(monkeypatch):
    fact = "ssn_issued_before_birth"
    bad = copy.deepcopy(K1)
    bad["facts"][fact] = {"from": "expr", "expr": {"gt": [{"const": 1}]}}
    assert any(p["fact"] == fact and "two arguments" in p["problem"] for p in facts.check_map(bad, CATALOG))
    bad["facts"][fact] = {"from": "expr"}
    assert any(p["fact"] == fact for p in facts.check_map(bad, CATALOG))
    assert any(p["fact"] == "setup" for p in facts.check_map({**K1, "setup": ["x"]}, CATALOG))
    assert any("Unknown source" in p["problem"] for p in facts.check_map(
        {"facts": {fact: {"from": "guess"}}}, CATALOG))
    old = {"fact_map_version": 1, "party_collection": "applicant", "facts": {
        "date_of_birth": {"from": "field", "path": "applicant.date_of_birth"},
        fact: {"from": "expression", "expression": "facts.date_of_birth > '2000-01-01'"}}}
    assert facts.check_map(old, CATALOG) == []
    assert _save(monkeypatch, old)[0]["id"] == "fm-1"
    with pytest.raises(GymError):
        _save(monkeypatch, {**K1, "not_mapped": {"approver_role_level": {}}})


def test_not_mapped_facts_keep_blocking_with_their_reason():
    left = K1["not_mapped"]
    assert {"address_discrepancy_resolved", "approver_role_level", "backup_withholding_applied",
            "executive_and_bsa_approval"} <= set(left)
    assert set(UC1["not_mapped"]) == {"decisive_evidence_gap", "l1_disposition", "material_concern_remains",
                                      "needs_documentary_proof", "potential_structuring", "unexplained_corridor_change"}
    assert facts.unmapped(K1, ["approver_role_level", "date_of_birth"]) == ["approver_role_level"]
    clash = {**K1, "not_mapped": {"date_of_birth": {"reason": "x"}}}
    assert any(p["fact"] == "date_of_birth" for p in facts.check_map(clash, CATALOG))


@pytest.mark.parametrize("fmap", [K1, UC1], ids=["K1 kyc@4", "UC1 aml@5"])
def test_the_map_names_its_catalog_by_studios_canonical_hash(fmap):
    covered = {fact: CATALOG[fact] for fact in fmap["facts"]}
    assert jcs_sha256(covered) == fmap["catalog"]["facts_sha256"]


def _rlgym_reading(fmap, records):
    split = facts.by_party(fmap, CATALOG, records)
    if split is None:
        return facts.case_facts(fmap, CATALOG, records), []
    case, parties = split
    return case, [p for p, _ in parties]


@pytest.mark.parametrize("model", ["kyc@4", "aml@5"])
def test_the_grader_reads_studios_cases_as_studio_read_them_back(model):
    fmap = K1 if model == "kyc@4" else UC1
    assert MADE[model]
    for case in MADE[model]:
        studio = dict(case["facts"])
        studio_parties = studio.pop("_parties", None) or []
        case_level, parties = _rlgym_reading(fmap, case["records"])
        for fact, entry in fmap["facts"].items():
            if entry.get("party") or fact in OWN_READING:
                continue
            assert case_level.get(fact) == studio.get(fact), (case["case_id"], fact)
        assert len(parties) == len(studio_parties)
        for mine, theirs in zip(parties, studio_parties, strict=True):
            for fact, value in theirs.items():
                assert mine.get(fact) == value, (case["case_id"], fact)


def test_ssn_issued_before_birth_reads_true_on_every_case_made_for_it():
    made = [c for c in MADE["kyc@4"] if c["situation"] == 0]
    assert len(made) == 5
    for case in made:
        assert _rlgym_reading(K1, case["records"])[0]["ssn_issued_before_birth"] is True


def test_a_teen_joint_application_is_graded_once_per_party():
    from anvil.rlgym.zen_grading.service import _case_inputs

    teen = [c for c in MADE["kyc@4"] if c["situation"] == 1]
    intake = SimpleNamespace(catalog=CATALOG, derived={})
    items = _case_inputs(intake, K1, [{"case_id": c["case_id"], "case_kind": "custodial-teen",
                                       "records": c["records"]} for c in teen])
    for item, case in zip(items, teen, strict=True):
        roles = sorted(p.get("party_role") for p in item["parties"])
        assert len(item["parties"]) == 2 and roles == sorted(p["party_role"] for p in case["facts"]["_parties"])
        assert item["facts"]["product"] == "teen_joint"
        assert all(p["product"] == "teen_joint" for p in item["parties"])  # the case's facts beside each party's


def test_setup_values_and_names_are_read_like_studio():
    records = {"applicant": [{"full_name": "José Álvarez"}], "screening_hit": [{"score": 90}]}
    node = {"gte": [{"max": {"values": "screening_hit.score"}}, {"setup": "screening_match_threshold"}]}
    assert fact_expr.evaluate(node, records, K1["setup"]) is True
    assert fact_expr.evaluate(node, records, {"screening_match_threshold": 95}) is False
    relation = {"name_relation": [{"const": "Jose Alvarez"}, {"first": {"values": "applicant.full_name"}}]}
    assert fact_expr.evaluate(relation, records) == "accent"
