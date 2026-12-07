"""E-017 Admin → Runner: maximum lanes and provider pacing are changed by an Admin (a person) only, validated, and
audited; the run page shows one progress line per lane."""

import pytest
from conftest import seed_run

from anvil.rlgym.common import Actor, Ctx, GymError, system_scope
from anvil.rlgym.runs import service, worker


def _ctx(c, ws, profile="admin", kind="person"):
    return Ctx(c, {"id": ws, "slug": "e017"}, Actor("u-1", kind, "Test person", profile=profile))


def test_defaults_then_an_admin_changes_them(owner, ws):
    with system_scope(ws) as c:
        s = service.runner_settings(_ctx(c, ws))
        assert s["max_lanes"] == 4 and s["provider_rpm"] == {} and s["lanes_per_model"] == 1
        out = service.set_runner_settings(
            _ctx(c, ws), {"max_lanes": 2, "provider_rpm": {"anthropic": 40}}
        )
        assert out["max_lanes"] == 2 and out["provider_rpm"] == {"anthropic": 40}
        out = service.set_runner_settings(_ctx(c, ws), {"provider_rpm": {"anthropic": None}})
        assert out["provider_rpm"] == {} and out["max_lanes"] == 2
    rows = owner.execute(
        "SELECT * FROM admin.audit_events WHERE workspace_id=%s AND action='runner.settings_changed'",
        (ws,),
    ).fetchall()
    assert len(rows) == 2 and {r["details"]["max_lanes"] for r in rows} == {2}
    assert {r["actor"] for r in rows} == {"u-1"}


@pytest.mark.parametrize(
    "profile,kind",
    [("rl_engineer", "person"), ("viewer", "person"), ("admin", "service")],
)
def test_only_an_admin_person_changes_them(owner, ws, profile, kind):
    with system_scope(ws) as c, pytest.raises(GymError) as e:
        service.set_runner_settings(_ctx(c, ws, profile, kind), {"max_lanes": 8})
    assert e.value.code in ("FORBIDDEN", "PEOPLE_ONLY", "PERSON_REQUIRED") or e.value.status in (
        401,
        403,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"max_lanes": 0},
        {"max_lanes": 33},
        {"max_lanes": "4"},
        {"max_lanes": True},
        {"provider_rpm": {"x": 5}},
        {"provider_rpm": {"anthropic": -1}},
    ],
)
def test_bad_values_are_refused(owner, ws, body):
    with system_scope(ws) as c, pytest.raises(GymError) as e:
        service.set_runner_settings(_ctx(c, ws), body)
    assert e.value.code == "VALIDATION_FAILED"


def test_the_run_page_shows_a_line_per_lane(owner, ws):
    run = seed_run(owner, ws, models=[("a", "mock/x"), ("b", "mock/x")], cases=["c1", "c2"])
    worker.SESSION_FACTORY = object()
    try:
        worker.start_lanes(ws)
    finally:
        worker.SESSION_FACTORY = None
    with system_scope(ws) as c:
        from anvil.rlgym.runs import lanes

        rows = lanes.progress(c, run)
    assert [(r["system_id"], r["state"], r["total"], r["queued"]) for r in rows] == [
        ("a", "active", 2, 2),
        ("b", "active", 2, 2),
    ]
