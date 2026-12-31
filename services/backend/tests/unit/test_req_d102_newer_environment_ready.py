"""D-102: a newer fitted environment version can be made ready next to the ready one.

The RL Admin makes it ready with the same button. The old version stays ready, so whatever is pinned to it is
unchanged. New datasets, eval readiness and suites take the newest ready version. An older or the same version, or
another environment, is refused.
"""

import pytest

from anvil.rlgym.catalog import environment_readiness as er
from anvil.rlgym.common import GymError

V1 = {"id": "env-v1", "key": "env-a", "version": 1}
V2 = {"id": "env-v2", "key": "env-a", "version": 2}
V3 = {"id": "env-v3", "key": "env-a", "version": 3}
OTHER = {"id": "other-v9", "key": "env-b", "version": 9}


def ready(*items):
    return [{"id": item["id"], "issued_at": "2026-12-15T00:00:00Z"} for item in items]


def test_d102_with_none_ready_any_fitted_choice_can_be_made_ready():
    assert er._makeable([V1, OTHER], []) == ["env-v1", "other-v9"]


def test_d102_with_one_ready_only_a_newer_version_of_it_can_be_made_ready():
    choices = [V1, V2, V3, OTHER]
    assert er._makeable(choices, ready(V2)) == ["env-v3"]  # not v1 (older), not v2 (same), not another environment
    assert er._makeable(choices, ready(V1, V2)) == ["env-v3"]  # measured from the newest ready version
    assert er._makeable([V1, V2], ready(V2)) == []
    assert er._makeable([V1], ready(OTHER)) == []  # the ready one is not among this project's fitted choices


class Rows:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row

    def fetchall(self):
        return [self.row] if self.row else []


class Connection:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((" ".join(sql.split()), params))
        if sql.lstrip().startswith("INSERT INTO catalog.environment_readiness_jobs"):
            return Rows({"id": "job-1"})
        if "ORDER BY version DESC" in sql:  # the newest of the ready ids
            ids = params[0]
            newest = max((item for item in (V1, V2, V3) if item["id"] in ids), key=lambda item: item["version"])
            return Rows(newest)
        return Rows(None)


class Actor:
    id, name, profile = "admin-1", "Fixture Admin", "admin"

    def require_person(self):
        return None


class Ctx:
    def __init__(self):
        self.c, self.actor, self.ws = Connection(), Actor(), "ws-1"


@pytest.fixture
def project(monkeypatch):
    state = {"ready": ready(V1)}
    monkeypatch.setattr(er, "_projects", lambda ctx, project_id=None: [{"project_id": "prj-1", "release_id": "rel-1"}])
    monkeypatch.setattr(er, "_options", lambda c, release, **_: ([V1, V2], []))
    monkeypatch.setattr(er, "_ready", lambda ctx, choices: state["ready"])
    monkeypatch.setattr(er, "audit", lambda *args, **kwargs: None)
    return state


def test_d102_the_same_or_an_older_version_is_refused_and_a_newer_one_is_queued(project):
    ctx = Ctx()
    with pytest.raises(GymError) as refused:
        er.enqueue(ctx, "prj-1", "env-v1")
    assert refused.value.code == "CONFLICT"
    assert refused.value.message == "Only a newer version of the ready environment can be made ready"
    assert er.enqueue(ctx, "prj-1", "env-v2") == {"id": "job-1"}
    queued = [params for sql, params in ctx.c.calls if sql.startswith("INSERT INTO catalog.environment_readiness_jobs")]
    assert queued and queued[0][2] == "env-v2" and queued[0][6] == "Fixture Admin"  # under the person's name
    project["ready"] = ready(V1, V2)
    with pytest.raises(GymError):
        er.enqueue(ctx, "prj-1", "env-v1")  # an older one stays refused once the newer is ready


def test_d102_new_work_takes_the_newest_ready_version_and_the_old_stays_ready(project):
    ctx = Ctx()
    assert er.dataset_environment(ctx, "rel-1")[0]["id"] == "env-v1"
    project["ready"] = ready(V1, V2)  # the newer one qualified; the old one is still ready (nothing is withdrawn)
    assert er.dataset_environment(ctx, "rel-1")[0]["id"] == "env-v2"
    assert {row["id"] for row in project["ready"]} == {"env-v1", "env-v2"}
