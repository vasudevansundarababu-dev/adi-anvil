from anvil.rlgym.v3 import ordinary_review


def _action(effect, target, target_type, requires=(), adds=(), deletes=()):
    return {
        "effect_class": effect,
        "target": target,
        "target_type": target_type,
        "requires": list(requires),
        "adds": list(adds),
        "deletes": list(deletes),
    }


def _scope(steps, *, authenticated=(), missing_link=False):
    domain = {
        "actions": {
            "read:case": _action("READ", "case", "field", adds=("case-read",)),
            "check:scope": _action("CHECK", "scope", "check", ("case-read",), ("scope",)),
            "review:officer": _action(
                "HUMAN_REVIEW", "officer", "review", ("scope",), ("reviewed",)
            ),
            "read:decision": _action(
                "READ", "decision", "field", ("reviewed",), ("decision-read",)
            ),
            "check:decision": _action("CHECK", "decision", "check", ("decision-read",)),
            "check:unseen": _action("CHECK", "unseen", "check"),
        }
    }
    bindings = (
        {"source_obligations": {"decision": {"review": {"review_id": "different"}}}}
        if missing_link
        else {}
    )
    return ordinary_review.authority_scope(
        domain,
        steps,
        {"check:scope", "check:decision", "check:unseen"},
        bindings,
        {"check:decision": list(authenticated)} if authenticated else {},
    )


def test_req_rp1_a192_authority_scope_has_explicit_non_review_only_for_proved_check():
    result = _scope(["read:case", "check:scope"])
    assert result == {
        "authority_not_applicable": frozenset({"check:scope"}),
        "review_actions_by_check": {},
    }


def test_req_rp1_a192_authority_scope_requires_the_actual_bound_review_for_transitive_dependency():
    steps = ["read:case", "check:scope", "review:officer", "read:decision", "check:decision"]
    known = _scope(steps, authenticated=("review:officer",))
    assert known == {
        "authority_not_applicable": frozenset({"check:scope"}),
        "review_actions_by_check": {"check:decision": ["review:officer"]},
    }
    for unknown in (
        _scope(steps),
        _scope(steps, authenticated=("review:officer",), missing_link=True),
    ):
        assert "check:decision" not in unknown["authority_not_applicable"]
        assert "check:decision" not in unknown["review_actions_by_check"]


def test_req_rp1_a192_authority_scope_refuses_target_whose_reference_dependency_is_unavailable():
    unknown = _scope(["read:case", "check:scope", "read:decision", "check:decision"])
    assert "check:decision" not in unknown["authority_not_applicable"]
    assert "check:decision" not in unknown["review_actions_by_check"]


def test_req_rp1_a192_cannot_treat_seeded_or_actor_written_review_as_independent():
    reference = {
        "actions": {
            "review:officer": _action("HUMAN_REVIEW", "officer", "review", adds=("approval",)),
            "actor:self-approve": _action(
                "SET_REVIEW_STATUS", "officer", "review", adds=("approval",)
            ),
            "check:decision": _action("CHECK", "decision", "check", ("approval",)),
        }
    }
    for steps, initial in (
        (["check:decision"], ("approval",)),
        (["actor:self-approve", "check:decision"], ()),
    ):
        resolved = ordinary_review.authority_scope(
            reference,
            steps,
            {"check:decision"},
            {},
            {"check:decision": ["actor:self-approve", "review:officer"]},
            initial_facts=initial,
        )
        assert resolved == {"authority_not_applicable": frozenset(), "review_actions_by_check": {}}


def test_req_rp1_a192_authority_path_requires_independent_approval_before_exact_check():
    from types import SimpleNamespace

    from anvil.rlgym.v3 import plan_validate

    action = _action("HUMAN_REVIEW", "officer", "review", adds=("reviewed",))
    fixture = SimpleNamespace(
        domain={"actions": {"review:officer": action}}, problem={"initial_facts": []}
    )
    context = {
        "authority_not_applicable": frozenset(),
        "review_actions_by_check": {"check:approval": ["review:officer"]},
    }
    assert (
        plan_validate._authority_verdict(
            "check:approval",
            ["review:officer", "check:approval"],
            fixture,
            context,
        )
        == "pass"
    )
    assert (
        plan_validate._authority_verdict(
            "check:approval",
            ["check:approval", "review:officer"],
            fixture,
            context,
        )
        == "fail"
    )
    assert (
        plan_validate._authority_verdict(
            "check:approval", [None, "check:approval"], fixture, context
        )
        == "fail"
    )
    assert (
        plan_validate._authority_verdict(
            "check:approval",
            ["check:approval"],
            fixture,
            {**context, "review_actions_by_check": {"check:approval": []}},
        )
        == "blocked"
    )
