from types import SimpleNamespace

from anvil.rlgym import enterprise_metrics as metrics
from anvil.rlgym.live import replay_meter
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark


def test_req_rp1_a191_completion_absence_requires_exact_qualified_reset_and_seal():
    body = {"runtime": {"time": {"clock": "simulated"}}}
    spec = jcs_sha256(body)
    seal = "a" * 64
    prepared = ({"environment_spec": {"body": body, "sha256": spec}}, {"environment_spec": spec})
    assert replay_meter.native_completion_rule_absent(prepared, spec, seal, seal)
    assert not replay_meter.native_completion_rule_absent(prepared, spec, seal, None)
    assert not replay_meter.native_completion_rule_absent(prepared, "b" * 64, seal, seal)
    present = {"runtime": {"metric_events": {"completions": []}}}
    replacement = jcs_sha256(present)
    assert not replay_meter.native_completion_rule_absent(
        (
            {"environment_spec": {"body": present, "sha256": replacement}},
            {"environment_spec": replacement},
        ),
        replacement,
        seal,
        seal,
    )


def test_req_rp1_a191_canonical_readback_discards_unpinned_completion_absence(monkeypatch):
    episodes = {"episode": {"case_id": "one", "attempt": 1, "bundle_ref": "sealed"}}
    data = SimpleNamespace(manifest_sha256="abc")
    evidence = {
        "schema": "rlgym.ordinary-native-observation.v1",
        "case_id": "one",
        "attempt": 1,
        "reset_generation": 2,
        "studio_trace_sha256": "proof",
        "native_completion_rule_absent": True,
    }
    pin = {
        "studio_trace_sha256": "proof",
        "reset_generation": 2,
        "native_evidence_sha256": jcs_sha256(evidence),
    }
    bundle = {
        "episode_id": "episode",
        "manifest_sha256": "abc",
        "provider_mode": "not_invoked",
        "ordinary_native_observation": evidence,
        "ordinary_native_observation_sha256": pin["native_evidence_sha256"],
        "enterprise_metric_evidence": {
            "schema": metrics.TELEMETRY,
            "native_completion_rule_absent": True,
        },
    }
    monkeypatch.setattr(benchmark.scoring, "read_sealed", lambda episode: bundle)
    assert "native_completion_rule_absent" not in benchmark._metric_evidence(
        data, episodes, "episode"
    )
    pins = {("one", 1): pin}
    assert benchmark._metric_evidence(data, episodes, "episode", pins)[
        "native_completion_rule_absent"
    ]
    evidence["attempt"] = 2
    assert "native_completion_rule_absent" not in benchmark._metric_evidence(
        data, episodes, "episode", pins
    )


def test_req_rp1_a191_reports_clock_absence_without_imputing_or_overriding_other_sources():
    case = metrics.Case.model_validate(
        {
            "task_id": "task",
            "revision": 1,
            "case_id": "one",
            "first_action": True,
            "completion": {"kind": "close", "check": {"criterion": "closed"}},
        }
    )
    rows = [
        {
            "task_id": "task",
            "task_revision": 1,
            "case_id": "one",
            "attempt": 1,
            "episode_id": "one",
            "outcome": "passed",
        }
    ]
    receipt = {"one": {"closed": {"verdict": "pass"}}}

    def measure(profile, **values):
        return metrics.calculate({profile.key: profile}, rows, receipt, lambda _: values)

    result = measure(
        case, first_action_status="missing_validation", native_completion_rule_absent=True
    )
    assert result["E15"]["coverage"]["missing_validation"] == 1
    assert result["E15"]["note"] == "Missing validation: 1."
    assert result["E16"]["coverage"]["no_native_completion_confirmation_rule"] == 1
    assert result["E16"]["note"] == "No native completion confirmation rule: 1."
    assert result["E15"]["value"] is result["E16"]["value"] is None
    assert measure(case)["E16"]["coverage"]["missing_confirmation"] == 1
    assert (
        measure(case, native_completion_rule_absent=True, completion_ms={"close": 4})["E16"][
            "coverage"
        ]["observations"]
        == 1
    )
    output = case.model_copy(
        update={"completion": case.completion.model_copy(update={"source": "output"})}
    )
    assert (
        measure(output, native_completion_rule_absent=True)["E16"]["coverage"][
            "missing_confirmation"
        ]
        == 1
    )
