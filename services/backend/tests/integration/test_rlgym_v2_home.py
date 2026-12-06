# ruff: noqa: F811  (pytest fixtures shared from the run tests are parameters here)
"""RL Gym v2 work package 2.10: leaderboard by project and cohort, To do cards opened and closed by run and SME events,
and Users (invite through the local Keycloak, remove access, history). Own disposable workspace."""

import uuid

import pytest
from test_rlgym_v2 import PROJECT, activated, exported, person, post, service, ws  # noqa: F401
from test_rlgym_v2_runs import body, finished, lineup, small_suite  # noqa: F401

from anvil.rlgym import integrations
from anvil.rlgym.runs import images

pytestmark = pytest.mark.skipif(not images.docker_status()[0], reason="Docker is required for runs")


def _wait_sent(client, base, run_id, batch_id, timeout=30):
    """The dev API's dispatcher may deliver the batch before this process does; wait until it is sent either way."""
    import time

    end = time.time() + timeout
    while time.time() < end:
        integrations.dispatch_once()
        for b in client.get(base + f"/runs/{run_id}/sme-review").json()["data"]["batches"]:
            if b["id"] == batch_id and b["state"] != "building":
                return b
        time.sleep(0.5)
    raise AssertionError(f"{batch_id} was not sent")


def _todo(client, base):
    groups = client.get(base + "/todo").json()["data"]["groups"]
    return {i["kind"]: i for g in groups for i in g["items"]}


def test_leaderboard_excludes_finished_controlled_mock_run(finished):
    base, viewer = finished["base"], person("sales")
    board = viewer.get(base + f"/projects/{PROJECT}/leaderboard").json()["data"]
    assert finished["run"]["state"] == "completed" and finished["run"]["manifest"]["synthetic"]
    assert board["run"] is None and board["rows"] == [] and board["cohorts"] == []
    home = viewer.get(base + "/home").json()["data"]
    project = next(p for p in home["projects"] if p["project_id"] == PROJECT)
    assert project["latest_run"] is None and not project["has_results"]
    assert viewer.get(base + "/projects/prj_nosuch1/leaderboard").status_code == 404


def test_todo_cards_follow_run_and_sme_events(finished):
    base, admin = finished["base"], person("admin-1")
    items = _todo(admin, base)
    assert "send_for_sme" in items and items["send_for_sme"]["subject"] == finished["run"]["id"]
    failed = admin.get(
        base + f"/runs/{finished['run']['id']}/episodes?kind=case&verdict=failed&size=50"
    ).json()["data"]["items"]
    created = post(
        admin,
        base + f"/runs/{finished['run']['id']}/sme-review-batches",
        {"episode_ids": [failed[0]["id"]]},
        201,
    ).json()["data"]
    _wait_sent(admin, base, finished["run"]["id"], created["id"])
    items = _todo(admin, base)
    assert "send_for_sme" not in items and "sme_waiting" in items
    batch = admin.get(base + f"/runs/{finished['run']['id']}/sme-review").json()["data"]["batches"][
        0
    ]
    post(
        service("forge"),
        base + f"/sme-review-batches/{batch['id']}/decisions",
        {
            "schema": "rlgym.sme-decisions.v1",
            "batch_id": batch["id"],
            "decisions": [
                {
                    "item_id": batch["items"][0]["id"],
                    "decision": "agent_failure",
                    "rationale": "confirmed (it)",
                    "decided_by": "SME",
                }
            ],
        },
        200,
    )
    assert "sme_waiting" not in _todo(admin, base)
    report = admin.get(base + f"/runs/{finished['run']['id']}/report").json()["data"]
    assert report["header"]["reviewed"]
    assert any(card["reviewed"] for card in report["view"]["cards"])


def test_invite_remove_and_history(ws):
    base, admin = ws["base"], person("admin-1")
    username = "it-" + uuid.uuid4().hex[:8]
    invite = {
        "username": username,
        "email": f"{username}@anvil.invalid",
        "name": "Integration Invitee",
        "profile": "viewer",
    }
    assert (
        post(person("researcher"), base + "/users/invitations", invite, expected=None).status_code
        == 403
    )
    bad = post(
        admin,
        base + "/users/invitations",
        {**invite, "profile": "viewer", "binding_approver": True},
        expected=None,
    )
    assert bad.status_code == 422  # binding approvers are Admins or RL Engineers
    out = post(admin, base + "/users/invitations", invite, 201).json()["data"]
    assert out["temporary_password"] and out["profile"] == "viewer"
    again = post(admin, base + "/users/invitations", invite, expected=None)
    assert again.status_code == 409
    users = {u["id"]: u for u in admin.get(base + "/users").json()["data"]["items"]}
    assert users[out["id"]]["status"] == "active" and users[out["id"]]["profile"] == "viewer"
    removed = post(
        admin, base + f"/users/{out['id']}/remove", {"reason": "integration test"}
    ).json()["data"]
    assert removed["status"] == "removed"
    me = admin.get("/api/v1/rlgym/me").json()["data"]["id"]
    assert post(admin, base + f"/users/{me}/remove", {}, expected=None).status_code == 422
    history = admin.get(base + f"/users/{out['id']}/history").json()["data"]["items"]
    assert [h["action"] for h in history][:2] == ["user.removed", "user.invited"]
    assert person("sales").get(base + f"/users/{out['id']}/history").status_code == 403


def test_zz_revoked_evaluator_refuses_admission_but_finished_runs_keep_their_scores(finished):
    """BUILD-LOCAL 'Done when': revoke an evaluator version and see admission refuse a run that needs it. Runs last in
    this module because the revocation is final for this disposable workspace."""
    base, admin = finished["base"], person("admin-1")
    before = admin.get(base + f"/runs/{finished['run']['id']}").json()["data"]["statistics"][
        "systems"
    ]
    versions = admin.get(base + "/catalog/evaluators?q=golden-kyc:state_dates").json()["data"][
        "items"
    ]
    target = next(v for v in versions if v["id"] == "golden-kyc:state_dates")
    post(
        admin,
        base + "/evaluators/golden-kyc:state_dates/revoke",
        {"version": target["version"], "reason": "integration test"},
        200,
    )
    check = admin.post(base + "/runs/admission-check", json=body(finished)).json()["data"]
    evaluators = next(i for i in check["items"] if i["key"] == "evaluators")
    assert not check["passed"] and not evaluators["ok"] and "state_dates" in evaluators["detail"]
    refused = post(
        admin, base + "/runs", body(finished, name="needs a revoked evaluator"), expected=None
    )
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "ADMISSION_REFUSED"
    after = admin.get(base + f"/runs/{finished['run']['id']}").json()["data"]["statistics"][
        "systems"
    ]
    assert [s["mean_score"] for s in after] == [
        s["mean_score"] for s in before
    ]  # finished runs never change
