"""Phase 2 (E-007 §0.1, §1, shadow): the release candidate behind a run's verification report, its fingerprint, and
STALE computed on read. Shadow only: none of this blocks anything."""

from anvil.rlgym.verification import candidate

MANIFEST = {
    "template": {"id": "tpl_x", "version": 2, "template_sha256": "t" * 64},
    "environment": {"version_id": "kyc@3", "seed_family": "kyc-judgment"},
    "evaluators": [
        {
            "criterion_id": "rationale",
            "configuration_id": "c:rationale",
            "version": 4,
            "config_sha256": "a" * 64,
        },
        {
            "criterion_id": "rules_applied",
            "configuration_id": "c:rules_applied",
            "version": 2,
            "config_sha256": "b" * 64,
        },
    ],
    "trust_and_safety": {"prompts": [{"id": "ts-1", "text_sha256": "p" * 64}]},
}
CONFIGS = {
    ("c:rationale", 4): {
        "live_judge": {"provider": "google", "model_id": "gemini-3.8-flash"},
        "rubric": {"source": "owner-approved", "thresholds": {"pass": 0.75, "partial": 0.4}},
    },
    ("c:rules_applied", 2): {"grader": "kyc-judgment.g2.rules_applied"},
}


def test_members_cover_every_rl_gym_part_of_the_candidate():
    m = candidate.members(MANIFEST, CONFIGS)
    assert m["template"] == {"id": "tpl_x", "version": 2, "template_sha256": "t" * 64}
    assert m["environment"] == {"version_id": "kyc@3", "seed_family": "kyc-judgment"}
    assert [e["configuration_id"] for e in m["evaluators"]] == ["c:rationale", "c:rules_applied"]
    assert m["judges"] == [
        {
            "configuration_id": "c:rationale",
            "version": 4,
            "provider": "google",
            "model_id": "gemini-3.8-flash",
            "max_output_tokens": None,
            "rubric_source": "owner-approved",
            "thresholds": {"pass": 0.75, "partial": 0.4},
        }
    ]
    assert len(m["trust_and_safety_sha256"]) == 64 and len(m["verifier_pack"]["sha256"]) == 64


def test_fingerprint_changes_with_any_member_and_with_studio():
    m = candidate.members(MANIFEST, CONFIGS)
    base = candidate.fingerprint(m, {"available": False})
    other = candidate.members(
        {**MANIFEST, "environment": {"version_id": "kyc@4", "seed_family": "kyc-judgment"}}, CONFIGS
    )
    assert candidate.fingerprint(other, {"available": False}) != base
    assert candidate.fingerprint(m, {"available": True, "studio_fingerprint": "s" * 64}) != base


def test_studio_part_is_never_assumed():
    def unavailable(*a, **k):
        from anvil.rlgym.common import GymError

        raise GymError("REGISTRY_UNAVAILABLE", "down")

    got = candidate.studio_members(MANIFEST, fetch=unavailable)
    assert got["available"] is False and "not available" in got["reason"]
    got = candidate.studio_members(
        MANIFEST, fetch=lambda *a, **k: {"studio_fingerprint": "s" * 64, "template": {}}
    )
    assert got["available"] is True and got["studio_fingerprint"] == "s" * 64


REPORT = {
    "pass": {"id": "p2", "number": 2},
    "candidate": {
        "fingerprint": "f" * 64,
        "verifier_pack": {"sha256": "v" * 64},
        "studio": {"available": True, "studio_fingerprint": "s" * 64},
        "members": {
            "evaluators": [{"configuration_id": "c:rationale", "version": 4}],
            "environment": {"version_id": "kyc@3"},
        },
    },
}


def test_current_report_is_not_stale():
    assert (
        candidate.stale_reasons(
            REPORT,
            latest_pass_id="p2",
            pack_sha="v" * 64,
            retired=[],
            studio_now={"available": True, "studio_fingerprint": "s" * 64},
        )
        == []
    )


def test_each_change_makes_it_stale():
    r = candidate.stale_reasons(
        REPORT,
        latest_pass_id="p3",
        pack_sha="w" * 64,
        retired=["c:rationale v4 (revoked)"],
        studio_now={"available": True, "studio_fingerprint": "z" * 64},
    )
    assert any("newer scoring pass" in x for x in r)
    assert any("verifier pack" in x for x in r)
    assert any("c:rationale v4 (revoked)" in x for x in r)
    assert any("Studio" in x for x in r)


def test_studio_unavailable_now_is_not_stale_by_itself():
    assert (
        candidate.stale_reasons(
            REPORT,
            latest_pass_id="p2",
            pack_sha="v" * 64,
            retired=[],
            studio_now={"available": False, "reason": "down"},
        )
        == []
    )


def test_old_reports_without_a_candidate_are_only_checked_for_the_pass():
    assert candidate.stale_reasons(
        {"pass": {"id": "p1"}},
        latest_pass_id="p2",
        pack_sha="v",
        retired=[],
        studio_now={"available": False},
    ) == ["a newer scoring pass exists (this report is for an earlier one)"]


def test_a_rescore_refreshes_the_report():
    import inspect

    from anvil.rlgym.runs import service

    src = inspect.getsource(service.rescore)
    assert 'requested_by="rlgym:after-rescore"' in src
