"""Data Studio, owner's design of 1 Jan 2027: Find in the bank, Save, Check request (decision #76 applied)."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anvil.rlgym.catalog import data_sets, datasets
from anvil.rlgym.common import GymError
from anvil.rlgym.projects import service as projects
from anvil.rlgym.zen_grading import answers
from anvil.rlgym.zen_grading import service as zen

CATALOG = {"channel": {"type": "string", "label": "Application channel", "allowed_values": ["online", "mail"],
                       "availability": "case_data"},
           "has_ssn": {"type": "boolean", "label": "SSN given", "availability": "case_data"}}
ALLOWED = [{"id": "channel", "type": "string", "label": "Application channel", "allowed_values": ["online", "mail"]},
           {"id": "has_ssn", "type": "boolean", "label": "SSN given", "allowed_values": None}]


class Client:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def complete(self, system, user):
        self.asked.append((system, user))
        return json.dumps(self.reply)

    def record(self):
        return {"model": "test-model", "route": "test"}


def ctx(profile="admin"):
    return SimpleNamespace(actor=SimpleNamespace(profile=profile, id="u1", name="Ada"), c=None, ws="w1")


def bank(monkeypatch, rows, facts, unsolvable=(), coverage_rules=("R-1",), results=None):
    """rows: [(case_id, kind)]; facts: {case_id: {fact: value}}."""
    intake = SimpleNamespace(catalog=CATALOG)
    state = {"plan": {"plan": {}}, "fact_map": {"fact_map": {"facts": {}}}}
    monkeypatch.setattr(data_sets, "_rules", lambda c, p: (state, intake))
    monkeypatch.setattr(data_sets, "_allowed", lambda *a, **k: ALLOWED)
    monkeypatch.setattr(data_sets, "_deciding", lambda i, s: list(coverage_rules))
    monkeypatch.setattr(datasets, "bank_catalog", lambda c, p: {
        "release_id": "r", "revision": 3, "case_kinds": ["custodial", "individual"],
        "cases": [{"case_id": cid, "case_kind": kind, "subject_party_id": f"p-{cid}", "withdrawn": False}
                  for cid, kind in rows]})
    monkeypatch.setattr(data_sets, "_document_cases", lambda c, p, document: document["cases"])

    def check(c, p, cases, run_zen):
        expected = {case["case_id"]: {"case_kind": case["case_kind"], "facts": facts.get(case["case_id"], {}),
                                      "rules": (results or {}).get(case["case_id"], {})} for case in cases}
        lines = [{"case_id": case["case_id"], "scorable": case["case_id"] not in unsolvable} for case in cases]
        return state, {"expected": expected, "solvability": {"cases": lines}}

    monkeypatch.setattr(zen, "check_case_mix", check)
    monkeypatch.setattr(zen, "zen_runner", lambda: None)
    refresh = Mock()
    monkeypatch.setattr(projects, "refresh_state", refresh)
    return refresh


WORDS = {"name": "Custodial online", "reason": "Check the online path", "description": "custodial applications online"}


def test_find_picks_matching_solvable_applications_and_is_valid(monkeypatch):
    rows = [(f"C{n}", "custodial") for n in range(14)] + [("I1", "individual")]
    facts = {f"C{n}": {"channel": "online" if n < 13 else "mail"} for n in range(14)} | {"I1": {"channel": "online"}}
    refresh = bank(monkeypatch, rows, facts, unsolvable={"C12"})
    client = Client({"case_kinds": ["custodial"], "count": None, "facts": [{"fact": "channel", "value": "online",
                                                                           "quote": "online"}]})
    out = data_sets.find(ctx(), "p", WORDS, client=client)
    refresh.assert_called_once_with(None, "w1", "p")
    assert out["valid"] and not out["missing"]
    assert sorted(out["case_ids"]) == sorted(f"C{n}" for n in range(12))
    assert out["bank"] == {"revision": 3, "applications": 15, "candidates": 14, "matching": 13, "proven_solvable": 12}
    assert "1 matching applications could not be proven solvable" in out["note"]
    assert out["cases"][0]["facts"] == {"channel": "online"}
    assert "CASE KINDS\n- custodial\n- individual" in client.asked[0][1]


def test_find_says_what_is_missing_when_the_bank_has_too_few(monkeypatch):
    rows = [(f"C{n}", "custodial") for n in range(5)]
    bank(monkeypatch, rows, {f"C{n}": {"channel": "online"} for n in range(5)})
    client = Client({"case_kinds": ["custodial"], "count": 20, "facts": []})
    out = data_sets.find(ctx("rl_engineer"), "p", WORDS, client=client)
    assert not out["valid"]
    assert any("asks for 20 applications; the bank has 5" in line for line in out["missing"])
    assert any("at least 10 applications" in line for line in out["missing"])


def test_find_refuses_words_outside_the_case_model(monkeypatch):
    rows = [(f"C{n}", "custodial") for n in range(12)]
    bank(monkeypatch, rows, {})
    client = Client({"case_kinds": ["trust"], "count": None, "facts": [{"fact": "citizenship", "value": "US"}],
                     "outside": ["US citizens"]})
    out = data_sets.find(ctx(), "p", WORDS, client=client)
    assert not out["valid"]
    assert "could not be matched" in out["missing"][0] and "trust" in out["missing"][0]


def test_decision_76_coverage_is_information_only(monkeypatch):
    rows = [(f"C{n}", "custodial") for n in range(10)]
    # R-1 passes on every case and never fails: Find is still valid; coverage is only reported.
    results = {f"C{n}": {"R-1": {"status": "satisfied"}} for n in range(10)}
    bank(monkeypatch, rows, {}, results=results)
    out = data_sets.find(ctx(), "p", WORDS, client=Client({"case_kinds": [], "count": None, "facts": []}))
    assert out["valid"]
    assert out["deciding_rule_coverage"] == [{"rule": "R-1", "passing": 10, "failing_or_missing": 0}]


def test_find_needs_an_rl_admin_or_engineer_and_the_three_fields(monkeypatch):
    with pytest.raises(GymError):
        data_sets.find(ctx("viewer"), "p", WORDS, client=Client({}))
    with pytest.raises(GymError):
        data_sets.find(ctx(), "p", {**WORDS, "reason": "  "}, client=Client({}))
    with pytest.raises(GymError):
        data_sets.find(ctx(), "p", {**WORDS, "description": "customer 123-45-6789"}, client=Client({}))


def test_save_keeps_nothing_unless_the_check_passes(monkeypatch):
    monkeypatch.setattr(data_sets, "_rules", lambda c, p: ({}, None))
    saved = {}
    monkeypatch.setattr(datasets, "save", lambda c, p, body: saved.update(body) or {"id": "d1", "version": 2,
                                                                                    "sha256": "s"})
    monkeypatch.setattr(answers, "run_checks", lambda c, p, body, run_zen=None: {
        "id": "k1", "blocked": True, "reason": "Some cases could not be evaluated."})
    body = {**WORDS, "case_ids": [f"C{n}" for n in range(10)]}
    with pytest.raises(GymError) as refused:
        data_sets.save(ctx(), "p", body)
    assert "Find in the bank again" in refused.value.message
    assert saved["reason"] == WORDS["reason"] and saved["case_set_name"] == WORDS["name"]
    monkeypatch.setattr(answers, "run_checks", lambda c, p, body, run_zen=None: {"id": "k2", "blocked": False})
    assert data_sets.save(ctx(), "p", body)["usable_for_run"] is True
    with pytest.raises(GymError):
        data_sets.save(ctx("rl_engineer"), "p", body)


def test_usable_for_run_does_not_ask_for_coverage(monkeypatch):
    receipt = {"scoring_profile": zen.scoring_profile_pin(),
               "deciding_rule_coverage": [{"rule": "R-1", "passing": 3, "failing_or_missing": 0}]}

    def latest(c, ws, table, project, extra="", args=()):
        if table == "zen_libraries":
            return {"id": "lib"}
        return {"receipt": receipt, "blocked": False, "plan_id": "plan-1"}

    monkeypatch.setattr(zen, "_latest", latest)
    monkeypatch.setattr(zen, "_state", lambda c, ws, p: {"plan": {"id": "plan-1"}})
    assert data_sets.usable(None, "w", "p", "d1")["usable"] is True
    monkeypatch.setattr(zen, "_state", lambda c, ws, p: {"plan": {"id": "plan-2"}})
    assert data_sets.usable(None, "w", "p", "d1")["usable"] is False


def test_matches_values_lists_and_date_ranges():
    assert data_sets._matches("online", "online") and not data_sets._matches("mail", "online")
    assert data_sets._matches(["a", "b"], ["a"]) and not data_sets._matches(["a"], ["a", "b"])
    assert data_sets._matches(False, False) and not data_sets._matches(None, False)
    assert data_sets._matches("2026-05-02", {"from": "2026-05-01", "to": "2026-05-31"})
    assert not data_sets._matches("2026-06-02", {"from": "2026-05-01", "to": "2026-05-31"})


def test_request_plan_checks_situations_and_the_limit(monkeypatch):
    from anvil.rlgym.zen_grading import scenario

    intake = SimpleNamespace(catalog=CATALOG, rules=[])
    state = {"plan": {"plan": {}}, "fact_map": {"fact_map": {}}}
    monkeypatch.setattr(data_sets, "_allowed", lambda *a, **k: ALLOWED)
    monkeypatch.setattr(scenario, "allowed_facts", lambda intake, keys: ALLOWED)
    reply = {"situations": [{"case_kind": "custodial", "cases": 40, "facts": [{"fact": "has_ssn", "value": "no"}]},
                            {"case_kind": "individual", "cases": 37, "facts": [{"fact": "channel", "value": "mail"}]}]}
    situations, outside, model = data_sets._plan_request(ctx(), "p", "words", ["custodial", "individual"], intake,
                                                         state, Client(reply))
    assert [(s["case_kind"], s["cases"]) for s in situations] == [("custodial", 40), ("individual", 37)]
    assert situations[0]["facts"] == [{"fact": "has_ssn", "value": False}] and not outside
    monkeypatch.setattr(datasets, "request_limit", lambda: 50)
    with pytest.raises(GymError):
        data_sets._plan_request(ctx(), "p", "words", ["custodial", "individual"], intake, state, Client(reply))
    with pytest.raises(GymError):
        data_sets._plan_request(ctx(), "p", "words", ["custodial"], intake, state, Client(
            {"situations": [{"case_kind": "custodial", "cases": 60, "facts": []}]}))


def test_the_next_part_is_sent_under_the_same_person(monkeypatch):
    from anvil.rlgym.catalog import dataset_requests
    from anvil.rlgym.zen_grading import scenario

    monkeypatch.setattr(data_sets, "_rules", lambda c, p: ({}, SimpleNamespace(catalog=CATALOG)))
    monkeypatch.setattr(scenario, "describe", lambda situation, catalog: "Cases where ...")
    previews, sent = [], []
    monkeypatch.setattr(datasets, "preview_request", lambda c, p, body: previews.append(body) or {"id": "i2"})
    monkeypatch.setattr(dataset_requests, "enqueue", lambda c, p, rid: sent.append((c.actor.id, rid)))
    situation = {"case_kind": "individual", "cases": 3, "facts": [{"fact": "channel", "value": "mail"}]}
    meta = {"name": "K", "reason": "r", "group": "g", "part": 1, "parts": 2, "remaining": [situation]}
    assert data_sets.next_part(ctx(), "p", {"request": meta}) == "i2"
    assert previews[0]["request"]["part"] == 2 and previews[0]["request"]["remaining"] == []
    assert previews[0]["situation"] == {"facts": situation["facts"], "cases": 3}
    assert sent == [("u1", "i2")]
    assert data_sets.next_part(ctx(), "p", {"request": {**meta, "remaining": []}}) is None


def test_request_meta_is_checked():
    meta = {"name": "K", "reason": "r", "group": "g", "part": 1, "parts": 1, "remaining": [], "extra": 1}
    assert "extra" not in data_sets.check_request_meta(meta)
    with pytest.raises(GymError):
        data_sets.check_request_meta({"name": "K"})
