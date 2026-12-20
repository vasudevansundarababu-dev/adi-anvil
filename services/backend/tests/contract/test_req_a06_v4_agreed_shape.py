"""The push intake accepts the agreed adi.forge.project-export.v4 shape (owner, 20 Dec: the RL Gym refused the K1
export). Optional setup_brief, rule_library, data_requests and tasks[].steps are read; Setup is confirmed by
setup.confirmed or setup_brief.confirmed; anything else is still refused (extra="forbid")."""

import json
import os
from copy import deepcopy
from uuid import uuid4

import pytest
from test_req_a06_v4_arrival import command_for, export_pair  # noqa: F401

from anvil.rlgym import integrations
from anvil.rlgym.common import Actor, Ctx, GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import export_v4


def _new_setup(document):
    """The same export as a project on the new Setup: no setup.confirmed; the brief confirms it."""
    content = {"steps": {"Review": {"meaning": "", "findingValues": ["Met", "Not met"], "values": []}},
               "routing": {"timeZone": "America/Los_Angeles"}}
    library = {"schema_version": "adi.utility.policy-library.v1.4", "library_id": "fixture.library", "rules": []}
    task_id = document["tasks"][0]["task_id"]
    document["setup"] = {**document["setup"], "revision": 0, "confirmed": None}
    document["setup_brief"] = {"revision": 3, "confirmed": {"by": "Fixture PM", "at": "2026-01-01T10:00:00.000Z"},
                               "content_sha256": jcs_sha256(content), "content": content,
                               "addresses_send_backs": []}
    document["rule_library"] = {"source_project_id": document["project_id"], "revision": 1,
                                "export_id": "plx-fixture-r1", "sha256": jcs_sha256(library), "library": library}
    document["data_requests"] = [{"schema_version": "adi.forge.coverage-situation.v1", "task_id": task_id,
                                  "situation": 1, "cases": 3,
                                  "facts": [{"fact": "process", "value": "account_opening"},
                                            {"fact": "flag", "value": True},
                                            {"fact": "opened_on", "value": {"from": "2026-01-01", "to": "2026-03-31"}}]}]
    document["tasks"][0]["steps"] = [{"key": "1", "name": "Review",
                                      "rules": [{"rule_id": "R-ONE", "version": 2, "rationale": "Governs this step."}]}]
    return document


def _verify(document, publication, monkeypatch):
    monkeypatch.setattr(integrations, "studio_v4_publication", lambda _: publication)
    ctx = Ctx(None, {"slug": document["workspace"]}, Actor(str(uuid4()), "person", "Fixture", "admin"))
    command = command_for(document)
    return export_v4.verify(ctx, f"prj_{command.authoring_project_id.hex}", command, document)


def test_the_new_setup_shape_is_accepted(export_pair, monkeypatch):  # noqa: F811
    source, publication = export_pair
    verified, pinned = _verify(_new_setup(deepcopy(source)), publication, monkeypatch)
    assert verified.setup.confirmed is None and verified.setup_brief.confirmed.by == "Fixture PM"
    assert verified.tasks[0].steps[0].rules[0].rule_id == "R-ONE" and verified.rule_library.revision == 1
    assert verified.data_requests[0].facts[2].value.to.isoformat() == "2026-03-31"
    assert pinned == publication


def test_the_older_setup_shape_still_works(export_pair, monkeypatch):  # noqa: F811
    source, publication = export_pair
    verified, _ = _verify(deepcopy(source), publication, monkeypatch)
    assert verified.setup.confirmed.template_version == 1 and verified.setup_brief is None


@pytest.mark.parametrize("failure", [
    "unknown_top_level", "unknown_in_step", "note_in_data_request", "not_confirmed", "brief_content_changed",
    "library_changed", "data_request_for_another_task", "brief_time_without_zone", "unknown_in_brief",
])
def test_anything_else_is_still_refused(export_pair, monkeypatch, failure):  # noqa: F811
    source, publication = export_pair
    document = _new_setup(deepcopy(source))
    if failure == "unknown_top_level":
        document["surprise"] = {}
    elif failure == "unknown_in_step":
        document["tasks"][0]["steps"][0]["surprise"] = 1
    elif failure == "note_in_data_request":
        document["data_requests"][0]["note"] = "free text"
    elif failure == "not_confirmed":
        document["setup_brief"]["confirmed"] = None
    elif failure == "brief_content_changed":
        document["setup_brief"]["content"]["routing"]["timeZone"] = "UTC"
    elif failure == "library_changed":
        document["rule_library"]["library"]["rules"] = [{"rule_id": "X"}]
    elif failure == "data_request_for_another_task":
        document["data_requests"][0]["task_id"] = str(uuid4())
    elif failure == "brief_time_without_zone":
        document["setup_brief"]["confirmed"]["at"] = "2026-01-01T10:00:00"
    elif failure == "unknown_in_brief":
        document["setup_brief"]["surprise"] = 1
    with pytest.raises(GymError):
        _verify(document, publication, monkeypatch)


class _ReachedPublication(Exception):
    pass


@pytest.mark.skipif(not os.environ.get("K1_REFUSED_EXPORT"),
                    reason="Set K1_REFUSED_EXPORT to the K1 export body the build refused (not kept in the repo)")
def test_the_k1_export_the_build_refused_now_passes_every_check_before_the_publication(monkeypatch):
    """The real body (read from the build database by Authoring) passes the wire format and every Setup, library,
    task and data-request check; only Studio's publication lookup is left, which this test stops at."""
    with open(os.environ["K1_REFUSED_EXPORT"], encoding="utf-8") as handle:
        document = json.load(handle)

    def stop(*a, **k):
        raise _ReachedPublication

    monkeypatch.setattr(integrations, "studio_v4_publication", stop)
    ctx = Ctx(None, {"slug": document["workspace"]}, Actor(str(uuid4()), "person", "Fixture", "admin"))
    command = command_for(document)
    with pytest.raises(_ReachedPublication):
        export_v4.verify(ctx, f"prj_{command.authoring_project_id.hex}", command, document)
    surprise = {**document, "surprise": 1}
    with pytest.raises(GymError) as refused:
        export_v4.verify(ctx, f"prj_{command.authoring_project_id.hex}", command_for(surprise), surprise)
    assert refused.value.code == "VALIDATION_FAILED"
