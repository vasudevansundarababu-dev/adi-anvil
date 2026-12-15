"""D-82 (owner, 14 Dec): Rule Studio showed every rule Blocked, "No matching confirmed Setup rule was
found". Authoring's export carries one fingerprint for the whole Setup (`setup.declaration_sha256`,
over the release's needs sorted by id) and no fingerprint on each entry. These tests use that shape."""

from anvil.rlgym.catalog import eval_readiness
from anvil.rlgym.plugins.contract import jcs_sha256

NEEDS = [
    {"id": "scope_rule", "kind": "rule", "rule_ref": "scope-rule"},
    {"id": "procedure_document", "kind": "document"},
    {"id": "decision_rule", "kind": "rule", "rule_ref": "decision-rule"},
]
VALUE = {
    "section_or_clause": "2",
    "document": {
        "name": "Bank procedure",
        "sections": [
            {"number": "1", "text": "Purpose."},
            {"number": "2", "text": "Review the named party and every account it holds."},
        ],
    },
}


def _export_setup(needs=NEEDS):
    # The exported shape: entries carry value, by, name and at, but no per-entry declaration.
    entries = {
        "scope_rule": {"value": VALUE, "by": "person", "name": "Admin", "at": "2026-12-14T00:00:00Z"},
        "decision_rule": {"value": VALUE, "by": "person", "name": "Admin", "at": "2026-12-14T00:00:00Z"},
    }
    return {"declaration_sha256": jcs_sha256(sorted(needs, key=lambda n: n["id"])), "entries": entries}


def test_d82_whole_setup_fingerprint_confirms_every_rule_entry():
    entries = eval_readiness.confirmed_entries(_export_setup(), NEEDS)
    rows = [{"evaluator_id": 1, "reference": "scope-rule"}, {"evaluator_id": 1, "reference": "decision-rule"}]
    eval_readiness.resolve_rules(rows, NEEDS, entries, include_text=True)
    assert [row.get("status") for row in rows] == [None, None]
    assert rows[0]["source"]["text"] == VALUE["document"]["sections"][1]["text"]


def test_d82_setup_made_for_other_needs_stays_blocked():
    other = NEEDS + [{"id": "extra_rule", "kind": "rule", "rule_ref": "extra-rule"}]
    entries = eval_readiness.confirmed_entries(_export_setup(other), NEEDS)
    rows = [{"evaluator_id": 1, "reference": "scope-rule"}]
    eval_readiness.resolve_rules(rows, NEEDS, entries)
    assert rows[0]["status"] == "Blocked"
    assert rows[0]["gap"] == "No matching confirmed Setup rule was found."


def test_d82_exported_entries_are_not_changed_in_place():
    setup = _export_setup()
    eval_readiness.confirmed_entries(setup, NEEDS)
    assert "declaration" not in setup["entries"]["scope_rule"]
