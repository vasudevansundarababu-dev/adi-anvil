"""D-85 (owner, 14 Dec): a Blocked rule had no way to be converted again from its confirmed text."""

from anvil.rlgym.catalog.rule_studio import retry_allowed


def test_d85_blocked_draft_can_be_converted_again():
    assert retry_allowed({"approved_by": None, "receipt": {"passed": False}})


def test_d85_passing_or_approved_draft_is_kept():
    assert not retry_allowed({"approved_by": None, "receipt": {"passed": True}})
    assert not retry_allowed({"approved_by": "Vasudevan Sundarababu", "receipt": {"passed": False}})
