"""30 Nov: the episode page read every evaluator configuration's `rules` as a list of rule objects. A KYC Judgment
rules_applied configuration says `"rules": "decisive"` (D-198), so every run-0256 episode page failed with an
AttributeError. Only rule objects map a criterion to workflow nodes; a mode string maps none."""

from anvil.rlgym.results.episodes import config_rules


def test_decisive_mode_string_has_no_rule_objects():
    assert config_rules({"grader": "rules_applied", "rules": "decisive"}) == []


def test_python_rule_checks_are_kept_and_non_objects_skipped():
    rules = [
        {"tool": "screening.check", "kind": "must_call"},
        "stray",
        None,
        {"kind": "output_equals"},
    ]
    assert config_rules({"rules": rules}) == [rules[0], rules[3]]


def test_missing_or_odd_configs_give_no_rules():
    for config in (None, {}, {"rules": None}, {"rules": {"sha256": "x"}}, "text", []):
        assert config_rules(config) == []
