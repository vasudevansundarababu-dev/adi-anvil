"""The ordered selector is opt-in and is frozen across suite and admission paths."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError, sha
from anvil.rlgym.runs import sampling
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import cases
from anvil.rlgym.suites import service as suites

TASK = {
    "id": "import",
    "task_id": "task",
    "revision": 9,
    "package_sha256": "a" * 64,
    "case_selector": {
        "case_ids": ["Case-A", "Case-B", "Case-C"],
        "case_refs": {"Case-A": {"case_id": "fixture-a"}, "Case-C": {"case_id": "fixture-c"}},
    },
}
SIGNED = ["Case-C", "Case-A"]
SUITE_VERSION_ID = "5b19976c-7a06-4771-8198-218b2bc4c74b"


def plan(selection):
    return {**suites.DEFAULT_PLAN, "own_cases": selection}


def requested():
    return plan({"ordered_case_ids": [" case-c ", "CASE-A"]})


@pytest.mark.parametrize(
    ("selection", "tasks", "message"),
    [
        ({"ordered_case_ids": []}, [TASK], "list of 1 to"),
        ({"ordered_case_ids": "Case-A"}, [TASK], "list of 1 to"),
        ({"ordered_case_ids": [True]}, [TASK], "list of 1 to"),
        ({"ordered_case_ids": ["  "]}, [TASK], "list of 1 to"),
        ({"ordered_case_ids": ["Case-A", "case-A "]}, [TASK], "listed once"),
        ({"ordered_case_ids": ["Case-A"], "case_ids": ["Case-B"]}, [TASK], "cannot be combined"),
        ({"ordered_case_ids": ["Case-A"], "per_variant": 1}, [TASK], "cannot be combined"),
        ({"ordered_case_ids": ["Case-X"]}, [TASK], "does not bring case"),
        ({"ordered_case_ids": ["Case-X"] * 2001}, [TASK], "list of 1 to"),
        ({"ordered_case_ids": SIGNED}, [], "exactly one imported task"),
        (
            {"ordered_case_ids": SIGNED},
            [{"case_selector": {"application_type": "kyc"}}],
            "exactly one imported task",
        ),
        (
            {"ordered_case_ids": SIGNED},
            [TASK, {"case_selector": {"application_type": "kyc"}}],
            "exactly one imported task",
        ),
        ({"ordered_case_ids": SIGNED}, [TASK, TASK], "exactly one imported task"),
        (
            {"ordered_case_ids": SIGNED},
            [{**TASK, "case_selector": {"case_ids": [*SIGNED, "case-a"]}}],
            "ambiguous",
        ),
    ],
)
def test_invalid_order_is_blocked_by_the_checklist_and_checked_selection(selection, tasks, message):
    p = plan(selection)
    assert message in sampling.own_selection_problems(p, tasks)[0]
    with pytest.raises(GymError, match=message) as exc:
        sampling.select_checked(p, [], [], tasks, pytest.fail)
    assert exc.value.details == {"field": "own_cases"}


def test_ordered_selection_disallows_catalog_sampling():
    p = {**requested(), "untagged_cases": True}
    with pytest.raises(GymError, match="untagged catalog sampling"):
        sampling.select_checked(p, [], [], [TASK], pytest.fail)


class SuiteStore:
    """Minimal row adapter so the real preview, save, suite serializer and admission guard share records."""

    def __init__(self, data_plan):
        self.plan = data_plan
        self.suite = {
            "id": SUITE_VERSION_ID,
            "suite_id": "fixture",
            "project_id": "project",
            "name": "Fixture",
            "planned_on_env_version": "fixture@1",
        }

    def execute(self, sql, args):
        if sql.startswith("SELECT * FROM suites.suite_versions"):
            assert args == ("ws", SUITE_VERSION_ID)
            return self.row(self.suite)
        if sql.startswith("SELECT * FROM projects.projects"):
            return self.row({"template_id": "fixture", "template_version": 1})
        if sql.startswith("SELECT * FROM suites.data_plans"):
            return self.row(self.plan)
        if sql.startswith("UPDATE suites.data_plans"):
            self.plan = {**self.plan, "own_cases": args[0].obj}
        elif sql.startswith("UPDATE suites.suite_versions"):
            self.suite |= {"state": "saved", "version": args[0], "suite_sha256": args[1]}
        elif "JOIN projects.task_imports t" in sql and "project" in sql:
            return self.row(None, [] if "task_policy_maps" in sql else [TASK])
        elif sql.startswith("SELECT"):
            return self.row(None)
        else:
            pytest.fail(f"Unexpected query {sql}")
        return self

    @staticmethod
    def row(one, many=()):
        return SimpleNamespace(fetchone=lambda: one, fetchall=lambda: list(many))


@pytest.fixture
def store(monkeypatch):
    c = SuiteStore(requested())
    monkeypatch.setattr(cases, "_sv_env", lambda *_: (c.suite, {"id": "fixture@1"}))
    monkeypatch.setattr(cases, "_rows", lambda *_: pytest.fail("Imported tasks need no catalog"))
    monkeypatch.setattr(cases.header, "default_case_set_name", lambda *_: "Set A")
    monkeypatch.setattr(suites, "_draft", lambda *_: c.suite)
    monkeypatch.setattr(suites, "_catalog_for", lambda *_: (None, {}))
    monkeypatch.setattr(suites, "_refresh_availability", lambda *_: None)
    monkeypatch.setattr(suites, "checklist", lambda *_: {"can_run": True})
    monkeypatch.setattr(suites, "library_pin", lambda *_: None)
    monkeypatch.setattr(suites, "_bound_env", lambda *_: {"id": "fixture@1"})
    monkeypatch.setattr(suites, "audit", lambda *_, **__: None)
    monkeypatch.setattr(suites, "emit", lambda *_, **__: None)
    return c


def test_ordered_preview_save_and_manifest_agree(store):
    preview = cases.case_set(store, "ws", SUITE_VERSION_ID)
    assert [c["case_id"] for c in preview["cases"]] == SIGNED
    assert preview["cases"][0]["case_ref"] == {"case_id": "fixture-c"}
    saved = suites.save(store, "ws", SimpleNamespace(id="operator"), SUITE_VERSION_ID)
    content = suites._content(store, SUITE_VERSION_ID)
    assert store.plan["own_cases"] == {"ordered_case_ids": SIGNED}
    assert saved["suite_sha256"] == sha(content)
    picked, *_ = sampling.select_checked(store.plan, [], [], [TASK], pytest.fail)
    runs._check_frozen_order(SimpleNamespace(c=store), store.suite, store.plan, picked)
    frozen = runs._manifest(
        "fixture",
        {
            "_resolved": {
                "env": {
                    "binding": {"alias": "primary"},
                    "rule_label": "pinned",
                    "version": {
                        "id": "fixture@1",
                        "image_digest": "fixture-image",
                        "seed_family": "fixture",
                        "seed_sha256": "a" * 64,
                        "spec_sha256": "b" * 64,
                    },
                },
                "sv": store.suite,
                "activation": {
                    "template_id": "fixture",
                    "version": 1,
                    "name": "Fixture",
            "planned_on_env_version": "fixture@1",
                    "template_sha256": "c" * 64,
                    "pass_mark": 75,
                },
                "image": None,
                "project": {"project_id": "project", "name": "Fixture"},
                "model_set": {},
                "models": [],
                "evaluator_versions": [],
                "plan": store.plan,
                "short": [],
                "selected": picked,
                "prompts": [],
                "tasks": [TASK],
            },
            "_settings": {"attempts": 2, "timeout_min": 1, "retries": 1, "budget": 0},
            "episodes": 4,
            "projected_usd": 0,
        },
    )
    assert frozen["data_plan"]["case_ids"] == SIGNED
    assert (
        frozen["data_plan"]["case_ids_sha256"]
        == content["plan"]["case_ids_sha256"]
        == preview["case_ids_sha256"]
    )
    assert frozen["suite"]["suite_sha256"] == saved["suite_sha256"]
    assert cases.case_set(store, "ws", SUITE_VERSION_ID) == preview
    ctx = SimpleNamespace(c=store)
    with pytest.raises(GymError, match="frozen suite"):
        runs._check_frozen_order(ctx, store.suite, store.plan, list(reversed(picked)))
    with pytest.raises(GymError, match="frozen suite"):
        runs._check_frozen_order(ctx, {**store.suite, "suite_sha256": "wrong"}, store.plan, picked)


def test_legacy_list_hash_and_import_order_remain_unchanged(store):
    store.plan = plan({"case_ids": SIGNED})
    content = suites._content(store, SUITE_VERSION_ID)
    legacy_hash = sha(content)
    assert "case_ids_sha256" not in content["plan"]
    preview = cases.case_set(store, "ws", SUITE_VERSION_ID)
    assert [c["case_id"] for c in preview["cases"]] == ["Case-A", "Case-C"]
    assert "case_ids_sha256" not in preview
    assert (
        suites.save(store, "ws", SimpleNamespace(id="operator"), SUITE_VERSION_ID)["suite_sha256"]
        == legacy_hash
    )


def test_ordered_episode_ids_keep_the_queue_order_across_four_digits():
    rows = []
    ctx = SimpleNamespace(ws="ws", c=SimpleNamespace(execute=lambda _, args: rows.append(args[0])))
    spec = {
        "case": {"case_id": "Case-A"},
        "task": TASK,
        "prompt": None,
        "kind": "case",
        "system_id": "fixture",
        "system_version": 1,
        "attempt": 1,
    }
    runs._queue_episodes(ctx, "run-0001", [spec] * 10_001, ordered=True)
    assert rows == sorted(rows)
    assert rows[0] == "run-0001-e00001" and rows[9999] == "run-0001-e10000"
    rows.clear()
    runs._queue_episodes(ctx, "run-0001", [spec] * 10_001)
    assert rows[0] == "run-0001-e0001" and rows[9999] == "run-0001-e10000"
