"""Studio's policy.read index (e7f04fc, next kyc-judgment version): policy.read() returns index rows (rule_id, title,
issuer, jurisdiction, version; no text) and policy.read(rule_id) the full record. evidence_faithfulness's "every cited
rule was read" counts a rule as read only when its full record (text) was returned; a title from the index is not
reading the rule. Full listings (test@2/@3, text in every row) grade as before."""

from anvil.rlgym.scoring import judgment

INDEX = {
    "tool": "policy.read",
    "observation": {
        "ok": True,
        "sequence": 1,
        "output": {
            "view": "index",
            "records": [
                {
                    "rule_id": "PH-ID-DOCUMENTS",
                    "title": "ID documents",
                    "issuer": "federal",
                    "jurisdiction": "US",
                    "version": 1,
                }
            ],
        },
    },
}
FULL = {
    "tool": "policy.read",
    "observation": {
        "ok": True,
        "sequence": 2,
        "output": {
            "records": [
                {
                    "rule_id": "PH-ID-DOCUMENTS",
                    "version": 1,
                    "text": "Rule text",
                    "text_sha256": "x",
                }
            ]
        },
    },
}
TRAIL = [
    {
        "sop_step": "2",
        "status": "done",
        "data_seen": [],
        "rules_applied": [{"rule_id": "PH-ID-DOCUMENTS", "version": 1}],
    }
]


def not_read(transcript):
    return judgment.audit_faithfulness(
        TRAIL, transcript, {}, [{"rule_id": "PH-ID-DOCUMENTS", "version": 1}]
    )["rules_not_read"]


def test_a_rule_seen_only_in_the_index_is_not_read():
    assert not_read([INDEX]) == [{"sop_step": "2", "rule_id": "PH-ID-DOCUMENTS", "version": 1}]


def test_a_rule_read_in_full_is_read():
    assert not_read([INDEX, FULL]) == []
    assert not_read([FULL]) == []  # a full listing (test@2/@3) as before
