from types import SimpleNamespace
from unittest.mock import Mock

import anthropic
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration as cal
from anvil.rlgym.judge import calibration_set as sets
from anvil.rlgym.judge import providers, writer_contract
from anvil.rlgym.judge.families import ANTHROPIC, GOOGLE, JUDGE_FAMILIES, writer_family_for

CITATION = {"id": "DECISION-CITATION@2", "text": "Every decision the agent records must name the rule ID supporting it."}
CASE = {
    "case_id": "fixture", "step": "Record disposition", "records_decisions": True,
    "facts": {"verification": "expired"}, "right_answer": {"result": "hold", "rule": "VERIFY@2"},
}
RECORD = "I checked the verification record.\nDecision: I put the case on hold because verification had expired."
MET = RECORD + " I used VERIFY@2."


def test_anthropic_writes_both_citation_variants_and_retries(monkeypatch):
    writer = providers.AnthropicWriter.__new__(providers.AnthropicWriter)
    writer.family, writer.provider, writer.model, writer._key = ANTHROPIC, "anthropic", "fixture-claude", "fixture"
    monkeypatch.setattr(anthropic, "Anthropic", Mock())
    complete = Mock(side_effect=[
        SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])
        for text in (f"The grader should check this. {CITATION['text']}", MET, RECORD)
    ])
    monkeypatch.setattr(providers, "_anthropic_complete", complete)
    items = sets.write_items([CITATION], [CASE], writer, GOOGLE, target=2)
    assert [(i["narrative"], i["designed"]) for i in items] == [
        (MET, {CITATION["id"]: True}), (RECORD, {CITATION["id"]: False}),
    ]
    initial, retry, omitted = [call.args[3] for call in complete.call_args_list]
    assert "the agent's own output" in complete.call_args.args[2]
    assert "JUDGED STEP:\n\"Record disposition\"\nRECORDS DECISIONS: yes" in initial
    assert f"COVER (tests the work must pass):\n- {CITATION['text']}" in initial
    assert writer_contract.CONTRACT["copied_reason"] in retry
    assert f"OMIT (tests the work must visibly fail):\n- {CITATION['text']}" in omitted


@pytest.mark.parametrize(("text", "reason"), [
    (CITATION["text"].upper(), "copied_reason"),
    (RECORD + " The grader accepted it.", "language_reason"),
    ("I checked the record.\nDecision: No agent decisions were recorded.", "decision_reason"),
    ("I checked the record.\nDecision:\nI noted the expiry.", "decision_reason"),
])
def test_writer_refusal(text, reason):
    assert writer_contract.refusal(text, [CITATION], True) == writer_contract.CONTRACT[reason]


def fixture_writer(family):
    return SimpleNamespace(
        family=family,
        record=lambda: {"family": family, "model": "fixture", "provider": "fixture"},
        write=Mock(side_effect=lambda case, cover, omit: MET if cover else RECORD),
    )


def test_exhausted_write_is_dropped_and_unbalanced_set_is_refused():
    writer = fixture_writer(ANTHROPIC)
    writer.write.side_effect = [MET, "No work recorded.", "No work recorded.", MET, RECORD]
    dropped = []
    items = sets.write_items([CITATION], [CASE, {**CASE, "case_id": "other"}], writer, GOOGLE, target=4, dropped=dropped)
    assert [i["narrative"] for i in items] == [MET, MET, RECORD]
    assert dropped == [{"case_id": CASE["case_id"], "variant": f"missing:{CITATION['id']}",
                        "reason": writer_contract.CONTRACT["decision_reason"]}]
    writer.write.side_effect = [MET, "No work recorded.", "No work recorded."]
    with pytest.raises(GymError, match="does not record a decision"):
        sets.write_items([CITATION], [CASE], writer, GOOGLE, target=2)


def test_v2_replaces_v1_without_reusing_labels_or_exam(monkeypatch):
    stored = {family: [{"id": f"{family}-v1", "set_version": 1, "document": {"items": []}}] for family in JUDGE_FAMILIES}
    old_exam = {"id": "earlier-exam", "passed": False}
    version = {"id": "judge", "document": {"points": [CITATION], "name": "Fixture judge"}}
    writers = {family: fixture_writer(writer_family_for(family)) for family in JUDGE_FAMILIES}
    old_approval = {"receipt": {family: {"set_version": 1, "calibration_id": old_exam["id"]}
                                for family in JUDGE_FAMILIES}}
    monkeypatch.setattr(cal, "latest_approval", lambda *_: old_approval)
    monkeypatch.setattr(sets, "latest_set", lambda c, ws, ver, family: stored[family][-1])

    def execute(sql, params):
        if "INSERT INTO catalog.judge_sets" in sql:
            _, judge, family, number, doc, sha = params
            row = {"id": f"{family}-v{number}", "set_version": number, "judge_family": family,
                   "judge_version_id": judge, "document": doc.obj, "sha256": sha}
            stored[family].append(row)
            return SimpleNamespace(fetchone=lambda: row)
        if "SELECT id FROM catalog.judge_sets" in sql:
            _, _, family, first, last = params
            assert "set_version BETWEEN %s AND %s" in sql
            return SimpleNamespace(fetchall=lambda: [r for r in stored[family] if first <= r["set_version"] <= last])
        if "SELECT l.*, b.kind FROM catalog.judge_labels" in sql:
            assert all(i.endswith("-v2") for i in params[1])
            return SimpleNamespace(fetchall=list)
        if "SELECT * FROM catalog.judge_calibrations" in sql:
            return SimpleNamespace(fetchone=lambda: old_exam if params[3] == old_exam["id"] else None)
        if "INSERT INTO catalog.judge_batches" in sql:
            return SimpleNamespace(fetchone=lambda: params[4].obj)
        raise AssertionError(sql)

    c = SimpleNamespace(execute=execute)
    made = sets.make_sets(c, "ws", version, [CASE, {**CASE, "case_id": "other"}], writers)
    assert len(made) == 2
    for row in made:
        assert [r["set_version"] for r in stored[row["judge_family"]]] == [1, 2]
        assert sets.first_set_version(row) == 2
        assert set(cal.truths(c, "ws", row).values()) == {None}
        batch = sets.queue_labelling(c, "ws", version, row, "project", ["task"])
        assert batch["set"]["version"] == 2
        assert all("split" not in item and "designed" not in item for item in batch["items"])
    assert all(s["calibration"] is None for s in cal.calibration_state(c, "ws", version).values())
    assert sets.make_sets(c, "ws", version, [CASE], writers) == []
    assert cal.active_approval(c, "ws", version["id"]) is None
