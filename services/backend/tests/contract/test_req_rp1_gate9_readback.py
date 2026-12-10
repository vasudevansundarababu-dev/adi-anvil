from copy import deepcopy
from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.live import replay_meter, scripted_ledger
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark, gate9, report
from anvil.rlgym.v3 import fault_receipts

_MODEL = "scripted-reference"


def _report():
    plan = {
        "status": "verified",
        "plan_sha256": jcs_sha256(replay_meter.studio_plan()),
        "manifest_sha256": "a" * 64,
    }
    manifest = {
        "run_id": "run-0001",
        "release_scope": "ordinary_qualified",
        "provider_mode": "not_invoked",
        "provider_calls": 0,
        "spent_usd": 0,
        "attempts": 2,
        "dry_run_passed": False,
        "native_graded_attempts": 2,
        "native_attempts": [{}, {}],
        "scripted_ledger_plan": plan,
        "suite_scope": {"cases": [{"case_id": "a"}]},
    }
    estimates = {
        "source": scripted_ledger.SOURCE,
        "status": "measured",
        "studio_plan": plan,
        "estimates": [
            {
                "catalog_version": name,
                "verified_successes": 2,
                "scoped_attempts": 2,
                "actual_spend_usd": 0,
                "estimated_usd": 0.1,
                "usd_per_verified_success": 0.05,
            }
            for name in scripted_ledger.PILOT_PRICE_CARDS
        ],
    }
    metrics = [
        {
            "id": code,
            "models": {
                _MODEL: {
                    "value": 0,
                    "status": "measured",
                    "source": (
                        scripted_ledger.SOURCE if code in {"E15", "E16"} else "native_ordinary"
                    ),
                }
            },
        }
        for code, *_ in benchmark.METRICS
    ]
    return SimpleNamespace(
        c=object(),
        ws="workspace",
        run={"id": "run-0001", "state": "completed"},
        pass_row={"finished_at": "2026-12-08T09:00:00Z", "reason": "initial"},
        manifest=manifest,
        manifest_sha256=jcs_sha256(manifest),
        cases=[{"case_id": "a", "attempt": 1}, {"case_id": "a", "attempt": 2}],
    ), {
        "benchmark": {
            "metrics": metrics,
            "scripted_ledger": estimates,
            "outcomes": {
                _MODEL: {"assigned": 2, "rubric_graded": 2, "passed": 2},
            },
        }
    }


def _verified_faults(monkeypatch, targets):
    monkeypatch.setattr(
        fault_receipts,
        "page",
        lambda *_: {
            "paired_coverage": {"verified_targets": list(targets), "required_targets": 16},
            "receipt_sha256": "b" * 64,
        },
    )


def test_req_rp1_gate9_reports_grades_and_remaining_pairs_without_changing_view(monkeypatch):
    data, view = _report()
    del view["benchmark"]["metrics"][2]["models"][_MODEL]
    _verified_faults(monkeypatch, ["E13"])
    before = deepcopy(view)
    progress = gate9.project(data, view)
    assert progress["status"] == "pending"
    assert progress["attempts"] == {"planned": 2, "recorded": 2, "graded": 2, "passed": 2}
    assert progress["metrics"]["missing"] == [{"id": "E03", "status": "unmeasured"}]
    assert progress["faults"]["verified_targets"] == ["E13"]
    assert len(progress["faults"]["missing_targets"]) == 15
    assert "Outcome grading is pending" not in progress["scoring_note"]
    assert view == before
    assert progress["scoring_note"] == "2 of 2 native procedure attempts graded."


def test_req_rp1_gate9_all_readbacks_still_require_explicit_immutable_pass(monkeypatch):
    data, view = _report()
    _verified_faults(monkeypatch, [code for code, *_ in benchmark.METRICS])
    assert gate9.project(data, view)["blockers"] == ["approved_pass_missing"]
    data.manifest["dry_run_passed"] = True
    data.manifest_sha256 = jcs_sha256(data.manifest)
    assert gate9.project(data, view)["status"] == "passed"
    data.cases[1]["attempt"] = 1
    assert gate9.project(data, view)["status"] == "pending"


@pytest.mark.parametrize("damage", ["model_set", "usage_scope", "nonfinite", "source"])
def test_req_rp1_gate9_requires_verified_priced_cohort_and_native_cells(monkeypatch, damage):
    data, view = _report()
    _verified_faults(monkeypatch, [])
    if damage == "model_set":
        view["benchmark"]["scripted_ledger"]["estimates"].pop()
    elif damage == "usage_scope":
        view["benchmark"]["scripted_ledger"]["estimates"][0]["scoped_attempts"] = 1
    elif damage == "nonfinite":
        view["benchmark"]["metrics"][0]["models"][_MODEL]["value"] = float("nan")
    elif damage == "source":
        view["benchmark"]["metrics"][0]["models"][_MODEL]["source"] = "synthetic"
    progress = gate9.project(data, view)
    assert [row["id"] for row in progress["metrics"]["missing"]] == [
        "E13" if damage in {"model_set", "usage_scope"} else "E01"
    ]


def test_req_rp1_gate9_refuses_altered_reference_and_disregards_fixture_controls(monkeypatch):
    data, view = _report()
    monkeypatch.setattr(
        fault_receipts, "page", lambda *_: {"status": "measured", "rows": [{"fault": "metric:E01"}]}
    )
    assert gate9.project(data, view)["faults"]["verified_targets"] == []
    data.manifest["spent_usd"] = 1
    with pytest.raises(GymError, match="manifest"):
        gate9.project(data, view)
    data.manifest_sha256 = jcs_sha256(data.manifest)
    assert gate9.project(data, view) is None


def test_req_rp1_gate9_scoring_note_separates_scores_and_controls_from_legacy_view_hash():
    data, _ = _report()
    assert report.scoring_note(data.manifest) == (
        "2 of 2 native procedure attempts graded. Gate 9 is pending."
    )
    assert report.scoring_note(data.manifest, frozen=True) == (
        "Native procedure receipts are available. Outcome grading is pending."
    )


@pytest.mark.parametrize(
    "scope", [{"synthetic_control": True}, {"fault_diagnostic": {"side": "baseline"}}]
)
def test_req_rp1_gate9_only_projects_the_ordinary_reference(scope):
    data, view = _report()
    data.manifest.update(scope)
    data.manifest_sha256 = jcs_sha256(data.manifest)
    assert gate9.project(data, view) is None


def _certifiable_control(monkeypatch):
    data, view = _report()
    data.manifest.update(suite={"id": "suite-101", "sha256": "c" * 64}, release_sha256="d" * 64)
    data.manifest_sha256 = jcs_sha256(data.manifest)
    _verified_faults(monkeypatch, [code for code, *_ in benchmark.METRICS])
    return data, view


def test_req_rp1_gate9_certificate_freezes_verified_report_and_keeps_reference_immutable(
    monkeypatch,
):
    from anvil.rlgym.results import gate9_certificate

    data, view = _certifiable_control(monkeypatch)
    sealed = jcs_sha256(data.manifest)
    progress = gate9.project(data, view)
    proof = gate9_certificate.build(data, view, progress)
    assert proof["dry_run_passed"] is True
    assert proof["workspace_id"] == data.ws and proof["run_id"] == data.run["id"]
    assert proof["reference_manifest_sha256"] == sealed
    assert proof["benchmark_view_sha256"] == report.view_sha(view)
    assert proof["paired_fault_receipt_sha256"] == "b" * 64
    assert len(proof["metric_sources"]) == 16
    assert proof["metric_sources"]["E13"] == scripted_ledger.SOURCE
    assert proof["metric_sources"]["E01"] == "native_ordinary"
    assert data.manifest["dry_run_passed"] is False and jcs_sha256(data.manifest) == sealed
    assert gate9_certificate.verify(proof, jcs_sha256(proof), data, view, progress) == proof


@pytest.mark.parametrize("damage", ["missing-pair", "missing-metric", "wrong-attempt"])
def test_req_rp1_gate9_certificate_refuses_incomplete_evidence(monkeypatch, damage):
    from anvil.rlgym.results import gate9_certificate

    data, view = _certifiable_control(monkeypatch)
    if damage == "missing-pair":
        _verified_faults(monkeypatch, ["E13"])
    elif damage == "missing-metric":
        del view["benchmark"]["metrics"][0]["models"][_MODEL]
    else:
        data.cases[-1]["attempt"] = 1
    with pytest.raises(GymError, match="incomplete"):
        gate9_certificate.build(data, view, gate9.project(data, view))


@pytest.mark.parametrize(
    "damage", ["receipt-bytes", "different-workspace", "different-view", "different-fault"]
)
def test_req_rp1_gate9_certificate_refuses_cross_scope_or_changed_evidence(monkeypatch, damage):
    from anvil.rlgym.results import gate9_certificate

    data, view = _certifiable_control(monkeypatch)
    progress = gate9.project(data, view)
    proof = gate9_certificate.build(data, view, progress)
    digest = jcs_sha256(proof)
    if damage == "receipt-bytes":
        proof["suite_sha256"] = "e" * 64
    elif damage == "different-workspace":
        data.ws = "foreign-workspace"
    elif damage == "different-view":
        view["benchmark"]["added"] = []
    else:
        progress["faults"]["receipt_sha256"] = "e" * 64
    with pytest.raises(GymError, match="certificate"):
        gate9_certificate.verify(proof, digest, data, view, progress)


def test_req_rp1_gate9_certifies_only_through_scoped_admin_route():
    from anvil.rlgym.results.routes import routes

    (endpoint,) = [
        route for route in routes().routes if route.path.endswith("/report/gate-9/certify")
    ]
    assert endpoint.methods == {"POST"}


@pytest.mark.parametrize(
    "damage",
    [
        None,
        "no_grant",
        "old_release",
        "foreign_environment",
        "wrong_template",
        "wrong_count",
        "wrong_reason",
        "missing_e14",
        "missing_pair",
        "wrong_case_manifest",
        "wrong_saved_suite",
        "wrong_suite_protocol",
    ],
)
def test_req_rp1_a206_only_exact_ordinary_uc1_timing_declarations_can_qualify(monkeypatch, damage):
    from anvil.rlgym.results import gate9_certificate, timing_declarations

    data, view = _report()
    data.manifest.update(
        release_sha256="a" * 64,
        bundle_sha256="b" * 64,
        protocol_sha256="3" * 64,
        source_protocol_sha256="c" * 64,
        manifest_sha256="d" * 64,
        template={"name": "aml-uc1", "version": 3, "spec_sha256": "e" * 64},
        environment={
            "version_id": "qualified-v3@1",
            "spec_sha256": "f" * 64,
            "registry_image_digest": "sha256:" + "1" * 64,
        },
        suite={"id": "saved-suite", "sha256": "2" * 64},
    )
    scope = {
        key: deepcopy(data.manifest[key])
        for key in (
            "release_sha256",
            "bundle_sha256",
            "protocol_sha256",
            "source_protocol_sha256",
            "manifest_sha256",
            "environment",
            "template",
            "suite",
        )
    }
    if damage not in {"no_grant"}:
        monkeypatch.setattr(timing_declarations, "APPROVED_A206_SCOPE", scope)
    if damage == "old_release":
        data.manifest["release_sha256"] = (
            "dceb78c9f22449af86fcb647380b0dae0ddc554ef2763dc3b6771c52d10cec76"
        )
    if damage == "foreign_environment":
        data.manifest["environment"]["spec_sha256"] = "0" * 64
    if damage == "wrong_template":
        data.manifest["template"]["name"] = "aml-uc2"
    if damage == "wrong_case_manifest":
        data.manifest["manifest_sha256"] = "0" * 64
    if damage == "wrong_saved_suite":
        data.manifest["suite"]["sha256"] = "0" * 64
    if damage == "wrong_suite_protocol":
        data.manifest["protocol_sha256"] = "0" * 64
    data.manifest_sha256 = jcs_sha256(data.manifest)
    models = {row["id"]: row["models"] for row in view["benchmark"]["metrics"]}
    reasons = {"E15": "missing_validation", "E16": "no_native_completion_confirmation_rule"}
    for code, reason in reasons.items():
        models[code][_MODEL] = {
            "status": "no_eligible_observations",
            "value": None,
            "coverage": {"configured_episodes": 2, "observations": 0, reason: 2},
            "breakdown": {"samples": 0},
        }
    if damage == "wrong_reason":
        models["E16"][_MODEL]["coverage"]["missing_validation"] = models["E16"][_MODEL][
            "coverage"
        ].pop(reasons["E16"])
    if damage == "wrong_count":
        models["E15"][_MODEL]["coverage"][reasons["E15"]] = 1
    if damage == "missing_e14":
        del models["E14"][_MODEL]
    _verified_faults(
        monkeypatch,
        [code for code, *_ in benchmark.METRICS if damage != "missing_pair" or code != "E16"],
    )
    progress = gate9.project(data, view)
    if damage:
        with pytest.raises(GymError, match="Gate 9 evidence is incomplete"):
            gate9_certificate.build(data, view, progress)
        return
    assert progress["blockers"] == ["approved_pass_missing"]
    assert len(progress["metrics"]["verified"]) == 14
    assert {
        row["id"]: row["reason"] for row in progress["metrics"]["declared_unavailable"]
    } == reasons
    assert progress["faults"]["verified_targets"] == [code for code, *_ in benchmark.METRICS]
    issued = gate9_certificate.build(data, view, progress)
    assert issued["timing_declarations"]["owner_decision"] == "A-206"
    assert issued["timing_declarations"]["scope_sha256"] == jcs_sha256(scope)
    assert gate9_certificate.verify(issued, jcs_sha256(issued), data, view, progress) is issued
    projected = timing_declarations.project(
        {code: row[_MODEL] for code, row in models.items()}, data.manifest
    )
    assert {code: projected[code]["status"] for code in reasons} == {
        "E15": "declared_unavailable",
        "E16": "declared_unavailable",
    }


def _a210_case(monkeypatch):
    from anvil.rlgym.results import a210_gate_policy

    data, view = _report()
    data.ws = a210_gate_policy.WORKSPACE_ID
    data.run["id"] = data.manifest["run_id"] = "run-0018"
    data.run["suite_version_id"] = a210_gate_policy.SUITE_ID
    data.manifest.update(
        bundle_sha256=a210_gate_policy.BUNDLE_SHA256,
        release_sha256=a210_gate_policy.RELEASE_SHA256,
        suite={"id": a210_gate_policy.SUITE_ID, "sha256": a210_gate_policy.SUITE_SHA256},
        template={"name": "aml-uc1", "version": 3, "spec_sha256": a210_gate_policy.TEMPLATE_SHA256},
    )
    data.manifest_sha256 = jcs_sha256(data.manifest)
    monkeypatch.setattr(a210_gate_policy, "MANIFEST_SHA256", data.manifest_sha256)
    return data, view


def _a210_pairs(monkeypatch, targets, *, strong_e07=True):
    from anvil.rlgym.results import a210_gate_policy

    rows = [
        {
            "fault": f"metric:{code}",
            "pair_sha256": jcs_sha256(code),
            "disposition": "coupled" if code == "E01" else "passed",
            "comparison": {
                "target": code,
                "pair_sha256": jcs_sha256(code),
                "suite_sha256": a210_gate_policy.SUITE_SHA256,
                **(
                    {"authority": "A-208", "evidence_scope": "diagnostic_only"}
                    if code == "E07" and strong_e07
                    else {}
                ),
            },
        }
        for code in targets
    ]
    monkeypatch.setattr(
        fault_receipts,
        "page",
        lambda *_: {
            "paired_coverage": {"verified_targets": list(targets)},
            "receipt_sha256": jcs_sha256(rows),
            "rows": rows,
        },
    )


def test_req_g4_a210_exact_policy_requires_seven_and_pins_only_eligible_receipts(monkeypatch):
    from anvil.rlgym.results import a210_gate_policy, gate9_certificate

    data, view = _a210_case(monkeypatch)
    _a210_pairs(monkeypatch, [*a210_gate_policy.REQUIRED, "E12"])
    before = deepcopy(view)
    result = gate9.project(data, view)
    assert result["faults"]["required"] == 7
    assert set(result["faults"]["verified_targets"]) == set(a210_gate_policy.REQUIRED)
    assert result["faults"]["missing_targets"] == []
    assert result["blockers"] == ["approved_pass_missing"]
    assert {item["id"] for item in result["faults"]["declared_unavailable"]} == {
        "E04",
        "E06",
        "E08",
        "E11",
    }
    assert {"E15", "E16"} <= set(result["metrics"]["verified"])
    assert {"E15", "E16"} <= set(result["faults"]["optional_pending_targets"])
    assert "E12" not in result["faults"]["optional_pending_targets"]
    assert view == before

    certificate = gate9_certificate.build(data, view, result)
    assert certificate["paired_control_policy"]["authority"] == "A-210"
    _a210_pairs(monkeypatch, [*a210_gate_policy.REQUIRED, "E03"])
    later = gate9.project(data, view)
    assert certificate == gate9_certificate.build(data, view, later)


def test_req_g4_a210_exact_policy_refuses_generic_e07_or_missing_required_pair(monkeypatch):
    from anvil.rlgym.results import a210_gate_policy, gate9_certificate

    data, view = _a210_case(monkeypatch)
    _a210_pairs(
        monkeypatch, [code for code in a210_gate_policy.REQUIRED if code != "E13"], strong_e07=False
    )
    result = gate9.project(data, view)
    assert result["faults"]["missing_targets"] == ["E07", "E13"]
    assert "paired_fault_evidence_missing" in result["blockers"]
    with pytest.raises(GymError, match="incomplete"):
        gate9_certificate.build(data, view, result)


@pytest.mark.parametrize("scope", ["workspace", "manifest", "suite", "release", "bundle"])
def test_req_g4_a210_unrelated_or_rehashed_reference_keeps_legacy_requirements(monkeypatch, scope):
    from anvil.rlgym.results import a210_gate_policy

    data, view = _a210_case(monkeypatch)
    if scope == "workspace":
        data.ws = "foreign"
    elif scope == "manifest":
        data.manifest["note"] = "different actual readback"
    elif scope == "suite":
        data.manifest["suite"]["sha256"] = "f" * 64
    elif scope == "release":
        data.manifest["release_sha256"] = "f" * 64
    else:
        data.manifest["bundle_sha256"] = "f" * 64
    data.manifest_sha256 = jcs_sha256(data.manifest)
    if scope in {"suite", "release", "bundle"}:
        monkeypatch.setattr(a210_gate_policy, "MANIFEST_SHA256", data.manifest_sha256)
    _verified_faults(monkeypatch, [])
    progress = gate9.project(data, view)
    assert progress["faults"]["required"] == 16
    assert a210_gate_policy.for_reference(data) is None
