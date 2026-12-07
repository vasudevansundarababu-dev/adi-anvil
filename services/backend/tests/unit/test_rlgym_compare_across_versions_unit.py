"""Skill-compare across versions of the same system (Haiku pilot, 26 Nov 2026: v7 can't return a Judgment final output
within 4096 output tokens, so the Judgment run uses v8 and the v8 golden KYC run used v7). Opt-in (across_versions):
the default join stays by system@version. Across versions, two runs join by system when each has exactly one version
of it, and every setting that differs between the two versions is listed beside the comparison."""

import inspect

from anvil.rlgym.results import skills

A = {"claude-haiku-5.5-live@7": {"tool_calling": {"value": 100.0, "n": 8, "measured": True}}}
B = {"claude-haiku-5.5-live@8": {"tool_calling": {"value": 80.0, "n": 8, "measured": True}}}


def test_by_default_versions_never_join():
    assert skills.compare(A, B)["models"] == []


def test_across_versions_join_by_system():
    a, b = skills.rekey_by_system(A), skills.rekey_by_system(B)
    out = skills.compare(a, b)
    assert out["models"] == ["claude-haiku-5.5-live"]
    assert out["by_model"]["claude-haiku-5.5-live"]["tool_calling"]["delta"] == -20.0


def test_a_run_with_two_versions_of_a_system_keeps_them_apart():
    two = {**A, **B}
    out = skills.rekey_by_system(two)
    assert set(out) == {"claude-haiku-5.5-live@7", "claude-haiku-5.5-live@8"}


def test_the_differing_settings_are_listed():
    v7 = {
        "model_id": "claude-haiku-5-5",
        "params": {"max_output_tokens": 4096, "timeout_s": 120},
        "limits": {"spend_per_episode_usd": 0.8, "rpm": 30},
    }
    v8 = {
        "model_id": "claude-haiku-5-5",
        "params": {"max_output_tokens": 16000, "timeout_s": 120},
        "limits": {"spend_per_episode_usd": 1.5, "rpm": 30},
    }
    diff = skills.settings_diff(v7, v8)
    assert diff == [
        {"setting": "limits.spend_per_episode_usd", "first": 0.8, "second": 1.5},
        {"setting": "params.max_output_tokens", "first": 4096, "second": 16000},
    ]
    assert skills.settings_diff(v7, v7) == []


def test_wired_as_an_option():
    assert "across_versions" in inspect.getsource(skills.compare_runs)
    from anvil.rlgym.results import routes

    assert "across_versions" in inspect.getsource(routes)


def test_the_report_has_the_across_versions_toggle():
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym/Report.tsx"
    ).read_text()
    assert "across_versions=" in src and "Across versions of the same model" in src
    assert "version_notes" in src  # the differing settings are shown
