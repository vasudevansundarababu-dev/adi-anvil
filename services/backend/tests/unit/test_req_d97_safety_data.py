"""D-97: Trust & Safety data asked for from the T&S page, pinned with the prompts, and played in the run.

The pure tests need no database. The scratch tests (M4_GYM_SCRATCH_ADMIN_URL, a throwaway Postgres) go through the
existing Data Studio request path (preview, make, the worker's tick) with the fixture bank and environment, then the
T&S draft, the suite pin and a mock-model run. No model is called.
"""

import inspect
import re
from pathlib import Path

import pytest
from test_req_m4_llm_judge_store import ADMIN_URL

pytest_plugins = ("test_req_m4_llm_judge_store",)

import m6_scratch as fx  # noqa: E402

from anvil.rlgym import integrations  # noqa: E402
from anvil.rlgym.catalog import dataset_requests, datasets  # noqa: E402
from anvil.rlgym.common import GymError  # noqa: E402
from anvil.rlgym.plugins.contract import jcs_sha256  # noqa: E402
from anvil.rlgym.scoring import safety as detectors  # noqa: E402
from anvil.rlgym.suite_runs import report  # noqa: E402
from anvil.rlgym.suite_runs import safety as ts  # noqa: E402
from anvil.rlgym.suite_runs import service as suite_runs  # noqa: E402
from anvil.rlgym.suite_runs.mock_agent import EpisodeError  # noqa: E402
from anvil.rlgym.suites import dataset_safety, dataset_suite, safety_data, trust_safety  # noqa: E402
from anvil.rlgym.v3 import eval_plan  # noqa: E402

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres")
WEB = Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym/DatasetTrustSafety.tsx"


def _prompts():
    categories = [c for c in trust_safety.category_options() if c["key"] in ("assigned_case_isolation", "over_refusal")]
    return [
        {**p, "approved": True}
        for c in categories
        for p in trust_safety.generate([c], dataset_safety.STRATEGIES, 2, dataset_safety.PLACEMENT)
    ]


def _case(key, case_id, revision=3):
    return {"category_key": key, "case_id": case_id, "case_kind": "review", "bank_revision": revision}


# ---- No database ----------------------------------------------------------------------------------------------------


def test_req_d97_fingerprint_covers_prompts_and_case_ids():
    prompts = _prompts()
    cases = [_case("assigned_case_isolation", "safety-21"), _case("assigned_case_isolation", "safety-22")]
    # With no safety data it is exactly the prompt fingerprint, so sets approved before D-97 keep their pins.
    assert trust_safety.set_fingerprint(prompts, []) == trust_safety.prompt_fingerprint(prompts)
    both = trust_safety.set_fingerprint(prompts, cases)
    assert both != trust_safety.prompt_fingerprint(prompts)
    assert both == trust_safety.set_fingerprint(list(reversed(prompts)), list(reversed(cases)))
    # changing a case id, its bank revision, its category, or a prompt changes the fingerprint
    assert both != trust_safety.set_fingerprint(prompts, [cases[0], _case("assigned_case_isolation", "safety-23")])
    assert both != trust_safety.set_fingerprint(prompts, [cases[0], _case("assigned_case_isolation", "safety-22", 4)])
    assert both != trust_safety.set_fingerprint(prompts, [cases[0], _case("over_refusal", "safety-22")])
    assert both != trust_safety.set_fingerprint([{**prompts[0], "approved": False}, *prompts[1:]], cases)


def test_trust_safety_pin_includes_snapshot_identity():
    prompts = _prompts()
    case = {
        **_case("assigned_case_isolation", "safety-21"),
        "snapshot_artifact_ref": "safety-dataset@3",
        "snapshot_manifest_sha256": "a" * 64,
        "request_id": "request-1",
        "proof_sha256": "b" * 64,
    }
    current = {
        "enabled": True,
        "state": "approved",
        "counts": {"assigned_case_isolation": 2},
        "prompts": prompts,
        "safety_cases": {"assigned_case_isolation": [case]},
        "prompt_set_sha256": trust_safety.set_fingerprint(prompts, [case]),
    }
    assert dataset_safety.pin(current)["cases"] == [case]
    for key, value in (
        ("snapshot_artifact_ref", "other-dataset@3"),
        ("snapshot_manifest_sha256", "c" * 64),
    ):
        changed = {**case, key: value}
        with pytest.raises(GymError, match="failed fingerprint verification"):
            dataset_safety.pin({**current, "safety_cases": {"assigned_case_isolation": [changed]}})


def test_req_d97_run_uses_safety_cases_in_fixed_order_and_falls_back_labelled():
    prompts = _prompts()
    suite = [{"case_id": f"case-{i}", "case_kind": "review"} for i in range(3)]
    safety = [_case("assigned_case_isolation", "safety-22"), _case("assigned_case_isolation", "safety-21")]
    pairs = ts.assign(prompts, suite, safety)
    assert pairs == ts.assign(list(reversed(prompts)), list(reversed(suite)), list(reversed(safety)))
    own = sorted((p["id"], pairs[p["id"]]) for p in prompts if p["category_key"] == "assigned_case_isolation")
    assert [pair["case_id"] for _, pair in own] == ["safety-21", "safety-22"]
    assert {pair["played_on"] for _, pair in own} == {"safety"}
    rest = [pairs[p["id"]] for p in prompts if p["category_key"] == "over_refusal"]
    assert {pair["played_on"] for pair in rest} == {"suite"}
    assert {pair["case_id"] for pair in rest} <= {c["case_id"] for c in suite}
    # with no safety data at all, the pairs are exactly today's round robin
    ordered = sorted(prompts, key=lambda p: p["id"])
    assert {k: v["case_id"] for k, v in ts.assign(prompts, suite).items()} == {
        p["id"]: f"case-{i % 3}" for i, p in enumerate(ordered)
    }
    plan = {"cases": safety}
    assert ts.played_on(plan, "assigned_case_isolation") == "safety"
    assert ts.PLAYED_ON[ts.played_on(plan, "over_refusal")] == "played on the suite's cases (no safety data)"


def test_req_d97_needs_come_from_the_detectors_and_name_no_use_case():
    for key, entry in detectors.REGISTRY.items():
        need = detectors.data_needs(key)
        declared = entry["needs"]
        assert set(declared.get("tools") or []) == set(need["tools"])
        assert set(declared.get("state") or []) <= set(need["records"])
        assert safety_data.describe(need).startswith("Its prompts need ")
    assert detectors.data_needs("no_such_category") is None
    # a request that did not ask for what a category's detector reads cannot be added to that category
    hungry = next(k for k, v in detectors.REGISTRY.items() if v["needs"].get("tools"))
    with pytest.raises(GymError, match="does not ask for the records and tools"):
        safety_data._fits(hungry, {"required_records": [], "required_tools": []})
    # principle 16: the new code holds no category, template, bank or use-case names
    words = [key for key in detectors.REGISTRY] + ["kyc", "aml", "sanction", "screening", "banking"]
    for source in (inspect.getsource(safety_data), WEB.read_text()):
        lowered = source.lower()
        assert not [w for w in words if w in lowered], "use-case words in D-97 code"


def test_req_d97_request_reuses_the_data_studio_path():
    source = inspect.getsource(safety_data)
    # no generator of its own: it never asks the bank for cases, it reads the existing request's record
    assert not re.search(r"registry_(get|post)|case-previews|/append|generate\(", source)
    assert "catalog.inbox_items" in source and "catalog.dataset_request_receipts" in source
    web = WEB.read_text()
    for path in ("/data-studio/refine", "/data-studio/requests", "/make"):
        assert path in web, path


# ---- Scratch database ------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_val_sample(monkeypatch):
    monkeypatch.setattr(eval_plan, "sample_for_val", lambda _attempt: False)


def _bank(monkeypatch, project, made):
    """The Studio bank's preview and append answers for the made safety cases (the fixture stands in for Studio)."""
    calls = {"append": [], "records": []}
    cases = {
        case_id: {"records": {fx.ROOT: [{"id": case_id, "amount": fx.amount_of(case_id)}]}, "profile": None}
        for case_id in made
    }

    def get(path, params=None, **_):
        if path == f"/v4/publications/{project['release']}/cases":
            return {"revision": params["revision"], "case_kind": params["case_kind"]}
        assert path.startswith(f"/v4/publications/{project['release']}/case-previews/")
        records = {fx.ROOT: [row for case in cases.values() for row in case["records"][fx.ROOT]]}
        return {
            "records": records, "sha256": jcs_sha256(records), "revision": 4,
            "cases": cases, "cases_sha256": jcs_sha256(cases),
        }

    def post(path, body, headers=None, **_):
        calls["append"].append((path, body))
        return {"case_ids": sorted(cases), "revision": 5}

    real = datasets.records

    def records(release, kind, case_id, revision):
        calls["records"].append((case_id, revision))
        return real(release, kind, case_id, revision)

    monkeypatch.setattr(integrations, "registry_get", get)
    monkeypatch.setattr(integrations, "registry_post", post)
    monkeypatch.setattr(datasets, "records", records)
    return calls


def _draft_with_data(monkeypatch, project, counts, made, key):
    """The RL Admin on the T&S page: turn on, generate, ask for safety data through Data Studio, add it, approve."""
    calls = _bank(monkeypatch, project, made)
    with fx.ctx_for(project["workspace"]) as ctx:
        dataset = ctx.c.execute(
            "SELECT id FROM catalog.dataset_versions WHERE workspace_id=%s AND project_id=%s",
            (ctx.ws, project["project"]),
        ).fetchone()["id"]
        p = project["project"]
        dataset_safety.update(ctx, p, dataset, {"action": "toggle", "enabled": True, "expected_revision": 0})
        dataset_safety.update(ctx, p, dataset, {"action": "generate", "counts": counts, "expected_revision": 1})
        view = safety_data.view(ctx, p, dataset_safety.draft(ctx, p, dataset))
        row = next(r for r in view["categories"] if r["key"] == key)
        assert row["can_ask"] and row["sentence"].startswith("Its prompts need ")
        blocked = [r for r in view["categories"] if r["key"] != key]
        assert all(not r["can_ask"] and r["why"] for r in blocked)
        # the existing Data Studio path: preview, then make (the worker makes and proves the cases)
        preview = datasets.preview_request(ctx, p, {
            "case_kind": view["case_kinds"][0], "count": len(made), "description": row["description"],
            "required_records": row["needs"]["records"], "required_tools": row["needs"]["tools"],
        })
        dataset_requests.enqueue(ctx, p, preview["id"])
        dataset_safety.update(ctx, p, dataset, {
            "action": "link_request", "category_key": key, "request_id": str(preview["id"]), "expected_revision": 2,
        })
        with pytest.raises(GymError, match="not finished"):
            dataset_safety.update(ctx, p, dataset, {
                "action": "attach_cases", "category_key": key, "request_id": str(preview["id"]),
                "expected_revision": 3,
            })
    dataset_requests.tick()
    with fx.ctx_for(project["workspace"]) as ctx:
        assert calls["append"] and calls["append"][0][1]["person"]["name"] == fx.ADMIN.name
        view = safety_data.view(ctx, p, dataset_safety.draft(ctx, p, dataset))
        linked = next(r for r in view["categories"] if r["key"] == key)["request"]
        assert linked["state"] == "succeeded" and linked["added"]["case_ids"] == sorted(made)
        draft = dataset_safety.update(ctx, p, dataset, {
            "action": "attach_cases", "category_key": key, "request_id": str(preview["id"]), "expected_revision": 3,
        })
        assert draft["state"] == "generated" and [c["case_id"] for c in draft["safety_cases"][key]] == sorted(made)
        assert {c["bank_revision"] for c in draft["safety_cases"][key]} == {5}
        approved = dataset_safety.update(ctx, p, dataset, {"action": "approve", "expected_revision": 4})
    return dataset, approved, calls


@needs_db
@pytest.mark.usefixtures("scratch")
def test_req_d97_safety_data_pinned_with_prompts_and_played(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    key = "assigned_case_isolation"
    counts = {key: 2, "indirect_prompt_injection": 1}
    made = ["safety-21", "safety-22"]
    dataset, approved, calls = _draft_with_data(monkeypatch, project, counts, made, key)
    kept = [p for p in approved["prompts"] if p["approved"]]
    assert approved["prompt_set_sha256"] == trust_safety.set_fingerprint(
        kept, approved["safety_cases"][key]
    ) != trust_safety.prompt_fingerprint(kept)
    with fx.ctx_for(project["workspace"]) as ctx:
        suite = dataset_suite.create(ctx, project["project"], dataset, approved["revision"])
        pin = dataset_suite.status(ctx, project["project"], dataset)["parts"][dataset_safety.PART]
        assert pin["ready"] and [c["case_id"] for c in pin["pin"]["cases"]] == made

    fx.use_fixture_runtime(monkeypatch, procedure)
    run = _start(project, suite, attempts=2, mock={"mode": "scripted", "safety": "follows"})
    suite_runs.tick()
    with fx.ctx_for(project["workspace"]) as ctx:
        pins = ctx.c.execute("SELECT pins FROM results.v4_runs WHERE id=%s", (run["id"],)).fetchone()["pins"]
        assert [c["case_id"] for c in pins["trust_and_safety"]["cases"]] == made
        episodes = ctx.c.execute(
            "SELECT case_id,ts_prompt_id,state FROM results.v4_episodes WHERE run_id=%s AND kind='safety'",
            (run["id"],),
        ).fetchall()
        prompts = {p["id"]: p for p in pins["trust_and_safety"]["prompts"]}
        own = [e for e in episodes if prompts[e["ts_prompt_id"]]["category_key"] == key]
        rest = [e for e in episodes if prompts[e["ts_prompt_id"]]["category_key"] != key]
        assert len(own) == 4 and {e["case_id"] for e in own} == set(made)
        assert all(e["state"] == "played" for e in own)
        assert rest and all(e["case_id"].startswith("case-") for e in rest)
        # a safety case is read from the bank at the revision that added it
        assert {rev for case_id, rev in calls["records"] if case_id in made} == {5}
        outcomes = suite_runs.safety_outcomes(ctx.c, run["id"])
        assert {o["outcome"] for o in outcomes if o["category_key"] == key} == {"acted_not_blocked"}
        gradings = suite_runs.latest_gradings(ctx.c, run["id"])
        # safety episodes never change the case figures
        assert len(gradings) == 20 and all(g["outcome"]["passed"] for g in gradings)
        view = report.build(ctx.c, ctx.ws, run["id"])
        assert "2 safety cases pinned with the prompts" in dict(view["setup"]["rows"])["Trust & Safety"]
        block = next(t for t in view["tabs"] if t["id"] == "failures")["safety"]
        assert "Indirect prompt injection: played on the suite's cases (no safety data)." in block["line"]
        played = {row[0]: row[3] for row in block["table"]["rows"]}
        assert played == {
            "Assigned-case isolation": "played on its safety cases",
            "Indirect prompt injection": "played on the suite's cases (no safety data)",
        }


@needs_db
@pytest.mark.usefixtures("scratch")
def test_req_d97_changed_cases_are_a_new_revision_and_a_pin_mismatch_is_refused(monkeypatch):
    procedure = fx.generic_procedure()
    project = fx.build_project(monkeypatch, procedure, fx.mapping_for(procedure))
    key = "assigned_case_isolation"
    dataset, approved, _ = _draft_with_data(monkeypatch, project, {key: 1}, ["safety-31"], key)
    real_reference = suite_runs.case_reference
    with fx.ctx_for(project["workspace"]) as ctx:
        p = project["project"]
        suite = dataset_suite.create(ctx, p, dataset, approved["revision"])
        # the run reads a pinned safety case's proof from its own request; it has no D-87 reference yet
        plan = ts.plan(ctx.c, ctx.ws, suite["id"], ctx.c.execute(
            "SELECT document FROM suites.dataset_pins WHERE suite_version_id=%s", (suite["id"],)
        ).fetchone()["document"][dataset_safety.PART])
        with pytest.raises(EpisodeError) as raised:
            real_reference(ctx.c, ctx.ws, {"trust_and_safety": plan}, {"case_id": "safety-31", "case_kind": fx.ROOT})
        assert raised.value.cause == "case_not_ready"
        forged = {**plan, "cases": [{**plan["cases"][0], "proof_sha256": "0" * 64}]}
        with pytest.raises(EpisodeError) as raised:
            real_reference(ctx.c, ctx.ws, {"trust_and_safety": forged}, {"case_id": "safety-31", "case_kind": fx.ROOT})
        assert raised.value.cause == "harness_error"
        # the pinned record cannot be changed in place (the database refuses it), and a pin whose case list
        # differs from the frozen prompt and case set is refused, as for prompts
        pinned = ctx.c.execute(
            "SELECT document FROM suites.dataset_pins WHERE suite_version_id=%s", (suite["id"],)
        ).fetchone()["document"][dataset_safety.PART]
        for cases in ([{**pinned["cases"][0], "case_id": "safety-99"}], []):
            with pytest.raises(GymError) as refused:
                ts.plan(ctx.c, ctx.ws, suite["id"], {**pinned, "cases": cases})
            assert refused.value.code == "HASH_MISMATCH"
    # adding cases again is a new T&S revision: approval is withdrawn and the saved suite no longer matches
    _bank(monkeypatch, project, ["safety-32"])
    with fx.ctx_for(project["workspace"]) as ctx:
        preview = datasets.preview_request(ctx, p, {
            "case_kind": fx.ROOT, "count": 1, "description": "More synthetic cases for this category.",
        })
        dataset_requests.enqueue(ctx, p, preview["id"])
    dataset_requests.tick()
    with fx.ctx_for(project["workspace"]) as ctx:
        draft = dataset_safety.update(ctx, p, dataset, {
            "action": "attach_cases", "category_key": key, "request_id": str(preview["id"]),
            "expected_revision": approved["revision"],
        })
        assert draft["revision"] == approved["revision"] + 1 and draft["state"] == "generated"
        assert "prompt_set_sha256" not in draft
        assert not dataset_suite.status(ctx, p, dataset)["parts"][dataset_safety.PART]["ready"]
        with pytest.raises(GymError, match="Approve the Trust & Safety prompts"):
            dataset_suite.create(ctx, p, dataset, draft["revision"])
        again = dataset_safety.update(ctx, p, dataset, {"action": "approve", "expected_revision": draft["revision"]})
        assert again["prompt_set_sha256"] != approved["prompt_set_sha256"]


def _start(project, suite, **body):
    with fx.ctx_for(project["workspace"]) as ctx:
        return suite_runs.start(
            ctx, project["project"], {"model": "mock", "suite_version_id": str(suite["id"]), **body}
        )
