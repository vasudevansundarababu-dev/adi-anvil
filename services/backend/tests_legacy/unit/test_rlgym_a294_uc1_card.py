from anvil.rlgym.results import report


def test_req_uc1_a294_scored_timeout_requires_a_terminal_code_or_corroboration():
    historical = {
        "timings": {"wall_ms": 599923},
        "governed_verdict": {"case": {"decision": "not_submitted"}},
    }
    assert report.uc1_scored_timeout(historical, 600, True) == "likely"
    assert report.uc1_scored_timeout(historical, 600) is None
    assert report.uc1_scored_timeout(historical, 720, True) is None
    for code, retry in (("episode_deadline", None), ("provider_read_timeout", "deadline")):
        receipt = {"code": code, "retry_status": retry}
        assert report.uc1_scored_timeout({"governed_terminal": receipt}, 600) == "confirmed"
    for code in ("model_refused", "provider_read_timeout"):
        receipt = {"code": code, "retry_status": "read_timeout_again"}
        assert (
            report.uc1_scored_timeout({**historical, "governed_terminal": receipt}, 600, True)
            is None
        )


def test_req_uc1_a294_check_summary_counts_only_matched_receipts():
    receipts = {
        "scope": {"verdict": "pass"},
        "approval": {"verdict": "fail"},
        "metric": {"verdict": "pass"},
    }
    actual = report.uc1_check_summary(receipts, {"scope": "Observed", "approval": "Incomplete"})
    assert actual == {
        "passed": 1,
        "failed": 1,
        "checks": [
            {"criterion_id": "scope", "passed": True, "reason": "Observed"},
            {"criterion_id": "approval", "passed": False, "reason": "Incomplete"},
        ],
    }
    assert report.uc1_check_summary(receipts, {}) is None


def test_req_uc1_a294_scope_requires_live_governed_uc1():
    manifest = {"governed_v3": True, "execution_mode": "live", "template": {"name": "aml-uc1"}}
    assert report.is_uc1_live(manifest)
    assert not report.is_uc1_live({**manifest, "template": {"name": "aml-uc2"}})
    assert not report.is_uc1_live({**manifest, "execution_mode": "controlled_mock"})
