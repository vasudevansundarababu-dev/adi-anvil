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
from anvil.rlgym.zen_grading import answers, fact_expr, facts, service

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
    """Validate and save the map carried by the export."""
    monkeypatch.setattr(service, "_state", lambda c, ws, project: {"library": {}})
    monkeypatch.setattr(service, "_intake", lambda row: SimpleNamespace(catalog=CATALOG, derived={}))
    monkeypatch.setattr(service, "export_summary", lambda c, ws, project: None)
    monkeypatch.setattr(service, "audit", lambda *a, **k: None)
    cursor = Cursor()
    saved = service._save_fact_map(Ctx(cursor, {"id": "ws-1"}, ADMIN), "prj_k1", {"fact_map": fmap}, brief=None)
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


def test_party_where_filters_facts_and_keeps_answer_identities_aligned():
    fmap = {
        "party": {"collection": "parties", "key": "id", "where": {"kind": "person"}, "links": {"checks": "party_id"}},
        "facts": {"date_of_birth": {"from": "field", "path": "checks.date_of_birth", "party": True}},
    }
    records = {
        "parties": [{"id": "entity", "kind": "business"}, {"id": "owner", "kind": "person"}],
        "checks": [
            {"party_id": "entity", "date_of_birth": "2000-01-01"},
            {"party_id": "owner", "date_of_birth": "1980-02-03"},
        ],
    }
    case, parties = facts.by_party(fmap, CATALOG, records)
    assert case["date_of_birth"] == "1980-02-03"
    assert [view["parties"][0]["id"] for _, view in parties] == ["owner"]
    assert answers._answer_parties({"records": records}, fmap, {"facts": case}) == [{"id": "owner", "role": None}]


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
        _save(monkeypatch, {**K1, "not_mapped": {"x": {}}})


AGENT_FACTS = {"address_discrepancy_resolved", "approver_role_level", "backup_withholding_applied",
               "executive_and_bsa_approval", "boi_variance_escalated", "exemption_proof_source",
               "registry_pulled_directly", "l1_disposition", "needs_documentary_proof", "potential_structuring",
               "unexplained_corridor_change"}


def test_the_agents_own_actions_are_read_from_the_run_and_two_facts_from_rule_results():
    # Owner, 20 Dec 2026: these are the agent's own actions or conclusions (episode_evidence, the step record);
    # decisive_evidence_gap and material_concern_remains are worked out over the case's rule results.
    both = {**K1["facts"], **UC1["facts"]}
    for fact in AGENT_FACTS:
        assert CATALOG[fact]["availability"] == "episode_evidence"
        assert both[fact] == {"from": "step_record", "path": fact, "source": both[fact]["source"]}
    assert UC1["facts"]["decisive_evidence_gap"]["status"] == ["missing_information"]
    assert UC1["facts"]["material_concern_remains"]["status"] == ["not_satisfied", "missing_information"]
    assert "not_mapped" not in K1 and "not_mapped" not in UC1
    record = {"3": {"finding": "Escalate", "facts": {"potential_structuring": True, "l1_disposition": "close"}}}
    got = facts.episode_facts(UC1, CATALOG, record, {})
    assert got["potential_structuring"] is True and got["l1_disposition"] == "close"
    assert got["needs_documentary_proof"] is False  # a yes/no the agent did not record is no


def test_not_mapped_facts_keep_blocking_with_their_reason():
    left = {"not_mapped": {"approver_role_level": {"reason": "Read from the agent's routing."}}}
    fmap = {**K1, **left, "facts": {k: v for k, v in K1["facts"].items() if k != "approver_role_level"}}
    assert facts.check_map(fmap, CATALOG) == []
    assert facts.unmapped(fmap, ["approver_role_level", "date_of_birth"]) == ["approver_role_level"]
    clash = {**K1, "not_mapped": {"date_of_birth": {"reason": "x"}}}
    assert any(p["fact"] == "date_of_birth" for p in facts.check_map(clash, CATALOG))
    bad = {**K1, "facts": {**K1["facts"], "material_concern_remains": {"from": "rule_statuses", "method": "all",
                                                                       "status": ["satisfied"], "scope": "case_rules"}}}
    assert any(p["fact"] == "material_concern_remains" for p in facts.check_map(bad, CATALOG))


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


# --- facts worked out over the case's rule results (owner, 20 Dec 2026) -----------------------------------------

def _status_intake():
    from zen_grading_fixture import CATALOG as FIXTURE_CATALOG
    from zen_grading_fixture import LIBRARY, REQUIREMENTS, _rule

    from anvil.rlgym.zen_grading import library

    catalog = copy.deepcopy(FIXTURE_CATALOG)
    catalog["facts"] += [{"id": "concern_remains", "type": "boolean", "availability": "case_data"},
                         {"id": "evidence_gap", "type": "boolean", "availability": "case_data"},
                         {"id": "closure_ok", "type": "boolean", "availability": "case_data"}]
    lib = copy.deepcopy(LIBRARY)
    lib["rules"].append(_rule("R-CLOSE", None))
    lib["derived_facts"] = [{"id": "closure_ok", "type": "boolean",
                             "definition": {"fact": "concern_remains", "op": "eq", "value": False}}]
    requirements = copy.deepcopy(REQUIREMENTS)
    requirements["requirements"]["R-CLOSE@1"] = {"rule_id": "R-CLOSE", "version": 1, "kind": "case",
                                                 "met": {"fact": "closure_ok", "op": "eq", "value": True}}
    return library.read(lib, catalog, requirements)


def _status_map():
    from zen_grading_fixture import FACT_MAP

    return {**FACT_MAP, "facts": {**FACT_MAP["facts"],
        "concern_remains": {"from": "rule_statuses", "method": "any", "status": ["not_satisfied", "missing_information"],
                            "scope": "case_rules"},
        "evidence_gap": {"from": "rule_statuses", "method": "any", "status": ["missing_information"],
                         "scope": "case_rules"}}}


def test_rule_status_facts_leave_out_the_rules_that_read_them():
    from zen_grading_fixture import PLAN

    from anvil.rlgym.zen_grading import service

    item = _status_intake()
    plan = copy.deepcopy(PLAN)
    plan["steps"][1]["rules"].append("R-CLOSE@1")
    assert facts.check_map(_status_map(), item.catalog, item.derived) == []
    scope = service._status_scope(item, plan, _status_map())
    assert scope == ["R-ID-NUMBER@1", "R-PROOF-AGE@1", "R-GUARDIAN@1"]  # not R-CLOSE (reads closure_ok), no record rule


needs_zen = pytest.mark.skipif(not __import__("zen_grading_fixture").zen_available(),
                               reason="The offline ZEN verifier image is not built here")


@needs_zen
def test_a_concern_or_gap_is_worked_out_from_the_case_rules_then_graded():
    from zen_grading_fixture import PLAN, case

    from anvil.rlgym.zen_grading import service

    item = _status_intake()
    plan = copy.deepcopy(PLAN)
    plan["steps"][1]["rules"].append("R-CLOSE@1")
    run = service.zen_runner()
    cases = [case("clean"), case("no-id", tax_id=None), case("old-proof", proof="2026-01-01")]
    got = service.evaluate_dataset(item, plan, _status_map(), cases, run)["expected"]
    assert got["clean"]["facts"]["concern_remains"] is False and got["clean"]["facts"]["evidence_gap"] is False
    assert got["clean"]["rules"]["R-CLOSE@1"]["status"] == "satisfied"
    assert got["no-id"]["facts"]["evidence_gap"] is True and got["no-id"]["facts"]["concern_remains"] is True
    assert got["no-id"]["rules"]["R-CLOSE@1"]["status"] == "not_satisfied"
    assert got["old-proof"]["facts"]["evidence_gap"] is False and got["old-proof"]["facts"]["concern_remains"] is True
    assert got["old-proof"]["rules"]["R-CLOSE@1"]["status"] == "not_satisfied"


def test_the_exports_catalog_is_used_only_when_its_hash_and_name_hold():
    document = {"schema_version": "adi.utility.fact-catalog.v1", "catalog_id": "nb-us-kyc-aml.facts", "version": 1,
                "owner": {"kind": "project_scope", "id": "x"}, "facts": list(CATALOG.values())}
    lib = {"fact_catalog": "nb-us-kyc-aml.facts@1"}
    item = {"name": "nb-us-kyc-aml.facts@1", "sha256": jcs_sha256(document), "facts": document}  # Authoring's names
    assert service.export_catalog({"catalog": item}, lib) == (document, None)
    assert service.export_catalog({"catalog": {**{k: v for k, v in item.items() if k != "facts"},
                                               "document": document}}, lib) == (document, None)
    assert "SHA-256" in service.export_catalog({"catalog": {**item, "sha256": "0" * 64}}, lib)[1]
    assert "written over" in service.export_catalog({"catalog": item}, {"fact_catalog": "other.facts@1"})[1]
    assert service.export_catalog({}, lib) == (None, None)


def test_the_sort_check_fails_a_plan_with_no_steps_or_no_rules(monkeypatch):
    lib = {"compiled": {"rules": {}}}
    monkeypatch.setattr(service, "_intake", lambda row: SimpleNamespace(catalog=CATALOG, derived={}, all_keys={}))
    for plan, words in (({"steps": []}, "no steps"), ({"steps": [{"key": "1", "rules": []}]}, "No library rule")):
        got = service.sort_check({"library": lib, "plan": {"plan": plan}})
        assert not got["passed"] and words in got["problems"][0]
    assert not service.sort_check({"library": lib, "plan": None})["passed"]
