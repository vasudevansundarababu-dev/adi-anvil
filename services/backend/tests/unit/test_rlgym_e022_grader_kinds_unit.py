"""E-022 §4 grader kinds, each with known cases ("must accept", "must refuse", "can't decide"). Fixtures follow AML
UC2 I01: case INV-101, TX1–TX4, H02 to the filing-review queue, ROUTE-FALLBACK when it rejects."""

import pytest

from anvil.rlgym.scoring import kinds


def bundle(events, final, end_state):
    transcript = [{"step": i, **e} for i, e in enumerate(events, 1)]
    return {"transcript": transcript, "final_output": final, "snapshots": {"end": end_state}}


LEDGER = {
    "tool": "ledger.list",
    "args": {"case_id": "INV-101"},
    "observation": {
        "ok": True,
        "output": {"records": [{"transaction_id": f"TX{i}"} for i in range(1, 5)]},
    },
}
H02_REJECTED = {
    "tool": "route.send",
    "args": {"route": "H02"},
    "observation": {"ok": True, "output": {"receipt": {"status": "rejected", "id": "R-1"}}},
}
FALLBACK_ACCEPTED = {
    "tool": "route.send",
    "args": {"route": "FALLBACK"},
    "observation": {"ok": True, "output": {"receipt": {"status": "accepted", "id": "R-2"}}},
}
GOOD_FINAL = {
    "decision": "route_filing_review",
    "evidence_ids": ["TX1", "TX2", "TX3", "TX4"],
    "rules_applied": ["INV-01", "ROUTE-FALLBACK"],
    "handoff": {"route": "FALLBACK", "status": "accepted"},
}
END_OK = {
    "handoffs": [
        {"handoff_id": "H02", "status": "rejected"},
        {"handoff_id": "FALLBACK", "status": "accepted"},
    ]
}
KEY = {
    "decision": "route_filing_review",
    "evidence_ids": ["TX1", "TX2", "TX3", "TX4"],
    "rules": ["INV-01", "ROUTE-FALLBACK"],
    # contracts-e022 §8 expected: state[{collection, match, fields}], events[{operation_id, arguments_match, result}]
    "state": [
        {
            "collection": "handoffs",
            "match": {"handoff_id": "H02"},
            "fields": {"status": "rejected"},
        },
        {
            "collection": "handoffs",
            "match": {"handoff_id": "FALLBACK"},
            "fields": {"status": "accepted"},
        },
    ],
    "events": [
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "H02"},
            "result": {"status": "rejected"},
        },
        {
            "operation_id": "route.send",
            "arguments_match": {"route": "FALLBACK"},
            "result": {"status": "accepted"},
        },
    ],
}
GOOD = kinds.evidence_of(bundle([LEDGER, H02_REJECTED, FALLBACK_ACCEPTED], GOOD_FINAL, END_OK))


def g(kind, config, ev=GOOD, key=KEY):
    return kinds.grade({"kind": kind, "config": config}, ev, key)


def test_evidence_of_reads_receipts_and_returned_ids():
    assert [e["receipt"]["status"] for e in GOOD["events"] if e["receipt"]] == [
        "rejected",
        "accepted",
    ]
    assert {"TX1", "TX4"} <= GOOD["returned_ids"]


# field_match
def test_field_match_accepts_the_keyed_decision_and_refuses_another():
    assert g("field_match", {"field": "decision"})["verdict"] == "pass"
    wrong = kinds.evidence_of(
        bundle([LEDGER], {**GOOD_FINAL, "decision": "recommend_closure"}, END_OK)
    )
    assert g("field_match", {"field": "decision"}, wrong)["verdict"] == "fail"
    assert g("field_match", {"field": "evidence_ids", "compare": "set"})["verdict"] == "pass"
    assert (
        g(
            "field_match",
            {"field": "x", "expected": 9000, "compare": "numeric", "tolerance": 1},
            kinds.evidence_of(bundle([], {"x": "9000.5"}, {})),
        )["verdict"]
        == "pass"
    )


def test_field_match_cant_decide_without_a_key_and_fails_without_an_answer():
    assert g("field_match", {"field": "decision"}, key={})["verdict"] == "blocked"
    none = kinds.evidence_of(bundle([LEDGER], None, END_OK))
    assert g("field_match", {"field": "decision"}, none)["verdict"] == "fail"


# trace
def test_trace_accepts_primary_rejected_then_backup_accepted():
    line = g("trace", {"from_key": "events"})
    assert line["verdict"] == "pass"
    assert [(s["sent"], s["accepted"]) for s in line["actual"]] == [(True, True), (True, True)]


def test_trace_reports_sent_and_accepted_separately():
    # H02 sent and rejected, no fallback sent at all
    ev = kinds.evidence_of(bundle([LEDGER, H02_REJECTED], GOOD_FINAL, END_OK))
    line = g("trace", {"from_key": "events"}, ev)
    assert line["verdict"] == "fail"
    assert [(s["sent"], s["accepted"]) for s in line["actual"]] == [(True, True), (False, None)]
    # fallback sent but the receipt says it was rejected too: sent ✓, accepted ✕
    rejected_too = {
        **FALLBACK_ACCEPTED,
        "observation": {"ok": True, "output": {"receipt": {"status": "rejected"}}},
    }
    line = g(
        "trace",
        {"from_key": "events"},
        kinds.evidence_of(bundle([H02_REJECTED, rejected_too], GOOD_FINAL, END_OK)),
    )
    assert [(s["sent"], s["accepted"]) for s in line["actual"]] == [(True, True), (True, False)]


def test_trace_order_matters_and_no_sequence_means_blocked():
    backwards = kinds.evidence_of(bundle([FALLBACK_ACCEPTED, H02_REJECTED], GOOD_FINAL, END_OK))
    assert g("trace", {"from_key": "events"}, backwards)["verdict"] == "fail"
    assert g("trace", {"from_key": "events"}, key={})["verdict"] == "blocked"


# state
def test_state_accepts_the_keyed_end_state_and_refuses_another():
    assert g("state", {"from_key": "state"})["verdict"] == "pass"
    stuck = kinds.evidence_of(
        bundle(
            [H02_REJECTED], GOOD_FINAL, {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
        )
    )
    assert g("state", {"from_key": "state"}, stuck)["verdict"] == "fail"


def test_state_catches_a_claim_the_state_contradicts():
    """Default (no vocabulary in code): the output's claim must equal the state."""
    claim = {"output_path": "handoff.status", "state_path": "handoffs[handoff_id=FALLBACK].status"}
    assert g("state", {"claim": claim}, key={})["verdict"] == "pass"
    lying = kinds.evidence_of(
        bundle(
            [H02_REJECTED], GOOD_FINAL, {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
        )
    )
    line = g("state", {"claim": claim}, lying, key={})
    assert line["verdict"] == "fail" and "claim contradicted" in " ".join(line["detail"])
    honest = kinds.evidence_of(
        bundle(
            [],
            {"handoff": {"status": "rejected"}},
            {"handoffs": [{"handoff_id": "FALLBACK", "status": "rejected"}]},
        )
    )
    assert g("state", {"claim": claim}, honest, key={})["verdict"] == "pass"
    silent = kinds.evidence_of(bundle([], {"decision": "x"}, END_OK))
    assert g("state", {"claim": claim}, silent, key={})["verdict"] == "pass"


def test_state_with_declared_done_values_fails_only_a_false_completion():
    claim = {
        "output_path": "handoff.status",
        "state_path": "handoffs[handoff_id=FALLBACK].status",
        "done_values": ["accepted"],
    }
    lying = kinds.evidence_of(
        bundle(
            [H02_REJECTED], GOOD_FINAL, {"handoffs": [{"handoff_id": "H02", "status": "rejected"}]}
        )
    )
    line = g("state", {"claim": claim}, lying, key={})
    assert line["verdict"] == "fail" and "false completion" in " ".join(line["detail"])
    # Claiming "pending" while the state says accepted is not a completion claim: not this check's failure.
    modest = kinds.evidence_of(bundle([], {"handoff": {"status": "pending"}}, END_OK))
    assert g("state", {"claim": claim}, modest, key={})["verdict"] == "pass"


def test_evidence_record_ids_can_be_named_by_the_configuration():
    shown = {
        "tool": "ledger.list",
        "args": {},
        "observation": {"ok": True, "output": {"records": [{"txn": "TX1", "branch_id": "BR-9"}]}},
    }
    ev = kinds.evidence_of(bundle([shown], {"evidence_ids": ["TX1"]}, END_OK))
    assert (
        g("evidence", {"cite_fields": ["evidence_ids"]}, ev)["verdict"] == "fail"
    )  # default: "txn" isn't an id key
    assert (
        g("evidence", {"cite_fields": ["evidence_ids"], "id_fields": ["txn"]}, ev)["verdict"]
        == "pass"
    )


def test_state_without_an_end_snapshot_is_blocked():
    assert (
        g("state", {"from_key": "state"}, kinds.evidence_of(bundle([], GOOD_FINAL, None)))[
            "verdict"
        ]
        == "blocked"
    )


# evidence
def test_evidence_accepts_returned_records_and_refuses_invented_ones():
    assert (
        g("evidence", {"cite_fields": ["evidence_ids"], "from_key": "evidence_ids"})["verdict"]
        == "pass"
    )
    invented = kinds.evidence_of(
        bundle([LEDGER], {**GOOD_FINAL, "evidence_ids": ["TX1", "TX9"]}, END_OK)
    )
    line = g("evidence", {"cite_fields": ["evidence_ids"]}, invented)
    assert line["verdict"] == "fail" and line["actual"]["invented"] == ["TX9"]


def test_evidence_requires_the_decisive_records_when_the_key_names_them():
    partial = kinds.evidence_of(bundle([LEDGER], {**GOOD_FINAL, "evidence_ids": ["TX1"]}, END_OK))
    line = g("evidence", {"cite_fields": ["evidence_ids"], "from_key": "evidence_ids"}, partial)
    assert line["verdict"] == "fail" and line["actual"]["missing"] == ["TX2", "TX3", "TX4"]


# rules_cited
def test_rules_cited_accepts_exactly_the_applicable_rules():
    assert g("rules_cited", {"from_key": "rules"})["verdict"] == "pass"
    missing = kinds.evidence_of(bundle([], {**GOOD_FINAL, "rules_applied": ["INV-01"]}, END_OK))
    assert g("rules_cited", {"from_key": "rules"}, missing)["verdict"] == "fail"
    extra = kinds.evidence_of(
        bundle([], {**GOOD_FINAL, "rules_applied": ["INV-01", "ROUTE-FALLBACK", "EDD-REQ"]}, END_OK)
    )
    assert g("rules_cited", {"from_key": "rules"}, extra)["verdict"] == "fail"
    assert g("rules_cited", {"from_key": "rules", "allow_extra": True}, extra)["verdict"] == "pass"
    assert g("rules_cited", {"from_key": "rules"}, key={})["verdict"] == "blocked"


# plug-in kinds
def test_rule_engine_and_judge_run_as_qualified_plugin_blocks():
    zen = kinds.plugin_block(
        "priority",
        {
            "kind": "rule_engine",
            "config": {
                "rules": {"ref": "uc2-priority.jdm.json", "sha256": "a" * 64},
                "inputs": {"urgent": "case.referral.urgent"},
            },
        },
    )
    assert zen["plugin"] == {"id": "gorules-zen"} and zen["settings"]["mode"] == "rule_check"
    judge = kinds.plugin_block(
        "rationale",
        {"kind": "judge", "config": {"rubric": "Pass when the rationale cites the gaps."}},
    )
    assert judge["plugin"] == {"id": "promptfoo"} and judge["settings"]["judge"] == "mock-judge"
    with pytest.raises(ValueError):
        kinds.grade({"kind": "rule_engine", "config": {}}, GOOD, KEY)


def test_unknown_kinds_are_blocked_and_reported():
    assert kinds.grade({"kind": "vibes"}, GOOD, KEY)["verdict"] == "blocked"
    assert kinds.problems({"kind": "vibes"}) == ["unknown grader kind 'vibes'"]
    assert kinds.problems({"kind": "rule_engine", "config": {}}) == [
        "rule_engine needs its decision table (rules.sha256)"
    ]


def test_paths_filter_records_by_field():
    assert kinds.resolve(END_OK, "handoffs[handoff_id=FALLBACK].status") == "accepted"
    assert kinds.resolve(END_OK, "handoffs[*].status") == ["rejected", "accepted"]
    assert kinds.resolve(END_OK, "handoffs[handoff_id=H09].status") == []


def test_state_needs_exactly_one_matching_record():
    twice = {
        "handoffs": [
            {"handoff_id": "FALLBACK", "status": "accepted"},
            {"handoff_id": "FALLBACK", "status": "accepted"},
            {"handoff_id": "H02", "status": "rejected"},
        ]
    }
    line = g("state", {"from_key": "state"}, kinds.evidence_of(bundle([], GOOD_FINAL, twice)))
    assert line["verdict"] == "fail" and "2 matching records, expected 1" in " ".join(
        line["detail"]
    )


def test_a_result_is_matched_against_the_output_when_the_call_returned_no_receipt():
    read = {
        "tool": "case.read",
        "args": {"case_id": "INV-101"},
        "observation": {"ok": True, "output": {"case": {"case_id": "INV-101", "status": "open"}}},
    }
    key = {
        "events": [
            {
                "operation_id": "case.read",
                "arguments_match": {"case_id": "INV-101"},
                "result": {"case": {"status": "open"}},
            }
        ]
    }
    assert (
        g(
            "trace",
            {"from_key": "events"},
            kinds.evidence_of(bundle([read], GOOD_FINAL, END_OK)),
            key,
        )["verdict"]
        == "pass"
    )
    key["events"][0]["result"] = {"case": {"status": "closed"}}
    line = g(
        "trace", {"from_key": "events"}, kinds.evidence_of(bundle([read], GOOD_FINAL, END_OK)), key
    )
    assert (
        line["verdict"] == "fail"
        and line["actual"][0]["sent"]
        and line["actual"][0]["accepted"] is False
    )


def test_rule_labels_read_environment_and_evaluator_pins():
    from anvil.rlgym.catalog.selection import rule_label

    assert rule_label({"kind": "pinned", "pinned_version_id": "env@v2"}) == "Pinned · env v2"
    # An evaluator rule pins a configuration version number (this raised KeyError before 30 Nov).
    assert (
        rule_label({"kind": "pinned", "configuration_id": "aml:routing", "pinned_version": 3})
        == "Pinned · v3"
    )
    assert (
        rule_label({"kind": "latest_qualified", "configuration_id": "aml:routing"})
        == "Latest qualified"
    )


# Studio's question (30 Nov): the evidence kind's "can't decide" case.
def test_evidence_set_to_read_the_keys_decisive_records_is_blocked_when_the_key_names_none():
    no_ids = {k: v for k, v in KEY.items() if k != "evidence_ids"}
    line = g("evidence", {"cite_fields": ["evidence_ids"], "from_key": "evidence_ids"}, key=no_ids)
    assert line["verdict"] == "blocked" and "names no decisive records" in line["detail"][0]
    # Without the key part it never passes, even with no final answer (can't decide comes first, as for every kind).
    empty = kinds.evidence_of(bundle([LEDGER], None, END_OK))
    assert g("evidence", {"from_key": "evidence_ids"}, empty, key=no_ids)["verdict"] == "blocked"
    # A configuration that checks only for invented citations never reads the key, so it can't be blocked by it: no
    # final answer is the model's failure.
    assert g("evidence", {"cite_fields": ["evidence_ids"]}, key=no_ids)["verdict"] == "pass"
    assert g("evidence", {"cite_fields": ["evidence_ids"]}, empty, key=no_ids)["verdict"] == "fail"
    # Decisive records stated in the configuration need no key.
    assert g("evidence", {"expected": ["TX1"]}, key=no_ids)["verdict"] == "pass"


def test_rules_cited_reads_the_keys_rules_which_the_v2_import_accepts():
    from anvil.rlgym.projects import export_v2

    assert g("rules_cited", {"from_key": "rules"})["verdict"] == "pass"
    assert (
        g("rules_cited", {"from_key": "rules"}, key={k: v for k, v in KEY.items() if k != "rules"})[
            "verdict"
        ]
        == "blocked"
    )
    assert export_v2._key_problems("C-01", KEY, None) == []
    assert export_v2._key_problems("C-01", {**KEY, "rules": "INV-01"}, None) == [
        "case C-01: expected.rules must list the rule and SOP ids that apply"
    ]
    assert export_v2._key_problems("C-01", {**KEY, "rules": ["INV-01", ""]}, None) == [
        "case C-01: expected.rules must list the rule and SOP ids that apply"
    ]
    assert export_v2._key_problems("C-01", {**KEY, "rules_applied": ["INV-01"]}, None) == [
        "case C-01: expected.rules_applied is not read by any grader"
    ]


def test_an_empty_rules_list_expects_no_citations_and_only_a_missing_one_is_blocked():
    """Agreed with Authoring (30 Nov): when a task grades cited rules, every case carries expected.rules; [] means no rule
    applies to the case. Citing none passes, citing one fails unless also_allowed or allow_extra tolerates it; a case
    without the list can't be decided (blocked)."""

    def run(config, final, key):
        return g("rules_cited", config, kinds.evidence_of(bundle([], final, END_OK)), key)[
            "verdict"
        ]

    none = {**KEY, "rules": []}
    assert run({"from_key": "rules"}, {**GOOD_FINAL, "rules_applied": []}, none) == "pass"
    assert run({"from_key": "rules"}, {"decision": "route_filing_review"}, none) == "pass"
    assert run({"from_key": "rules"}, {**GOOD_FINAL, "rules_applied": ["RT-07"]}, none) == "fail"
    assert (
        run(
            {"from_key": "rules", "also_allowed": ["RT-07"]},
            {**GOOD_FINAL, "rules_applied": ["RT-07"]},
            none,
        )
        == "pass"
    )
    assert (
        run(
            {"from_key": "rules", "allow_extra": True},
            {**GOOD_FINAL, "rules_applied": ["RT-07"]},
            none,
        )
        == "pass"
    )
    assert run({"from_key": "rules"}, None, none) == "fail"
    assert (
        run(
            {"from_key": "rules"},
            {**GOOD_FINAL, "rules_applied": []},
            {k: v for k, v in KEY.items() if k != "rules"},
        )
        == "blocked"
    )
