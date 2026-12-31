import pytest
from zen_grading_fixture import PLAN

from anvil.rlgym.common import GymError
from anvil.rlgym.zen_grading import action_map


@pytest.mark.parametrize("tool", ["case.message", "case.read"])
def test_validate_a_saved_required_action_mapping(tool):
    rule = "R-ID-NUMBER@1"
    mapping = [{"trigger": "rule", "value": "R-REFER@1", "supports": [rule],
                "tools": ["case.request", tool]}]
    if tool == "case.read":
        with pytest.raises(GymError, match="Choose write tools"):
            action_map.validate(mapping, PLAN, {rule: "case", "R-REFER@1": "action"}, {"case.request", "case.message"})
    else:
        action_map.validate(mapping, PLAN, {rule: "case", "R-REFER@1": "action"}, {"case.request", "case.message"})
