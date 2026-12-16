"""D-106: a confirmed Setup clause brings its sub-clauses; sibling clauses stay out.

The same example and expected text as Authoring's apps/api/test/rule-studio.test.ts, so both products build one text.
"""

from anvil.rlgym.catalog import setup_clause
from anvil.rlgym.judge import calibration_set

SECTIONS = [
    {"number": "7", "text": "Funding Policy"},
    {"number": "7.1", "text": "Hold outbound debits until checks clear."},
    {"number": "7.2", "text": "First funding must be first-party."},
    {"number": "8", "text": "Other policy"},
    {"heading": "Part A", "text": "Before opening, collect at least:"},
    {"number": "1", "text": "the name;"},
    {"number": "2", "text": "an address."},
    {"heading": "Part B", "text": "Owners."},
    {"heading": "9. Receipt Rule", "text": "Look up status before sending."},
    {"number": "10", "text": "Regulatory Requirements Rule"},
]


def value(clause, sections=SECTIONS):
    return {"section_or_clause": clause, "document": {"name": "policy.md", "sections": sections}}


def test_req_d106_number_brings_numbered_sub_clauses():
    assert setup_clause.clause_text(value("7")) == (
        "Funding Policy\n7.1. Hold outbound debits until checks clear.\n7.2. First funding must be first-party."
    )


def test_req_d106_heading_brings_list_under_it():
    assert setup_clause.clause_text(value("Part A")) == "Before opening, collect at least:\n1. the name;\n2. an address."


def test_req_d106_clause_without_sub_clauses_keeps_its_own_text():
    assert setup_clause.clause_text(value("part b")) == "Owners."
    # "10" after "9. Receipt Rule" is a sibling clause, not part of it.
    assert setup_clause.clause_text(value("9. Receipt Rule")) == "Look up status before sending."


def test_req_d106_ambiguous_or_missing_clause_is_none():
    twice = SECTIONS + [{"number": "3", "text": "a"}, {"number": "3", "text": "b"}]
    assert setup_clause.clause_text(value("3", twice)) is None
    assert setup_clause.clause_text(value("Part Z")) is None


def test_req_d106_phrase_in_unnumbered_document():
    doc = [{"text": "Intro. Review is required at the threshold. More."}]
    assert setup_clause.clause_text(value("Review is required at the threshold.", doc)) == (
        "Review is required at the threshold."
    )


def test_req_d106_judge_points_use_the_full_clause():
    row = calibration_set._section(value("7"))
    assert "First funding must be first-party." in row["text"]
