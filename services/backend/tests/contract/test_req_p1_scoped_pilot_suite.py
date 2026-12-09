from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError


def _case(case_id, row, variant="original", split="eval"):
    return SimpleNamespace(
        case_id=case_id,
        seed_id=case_id,
        coverage_row_id=row,
        application_type="case",
        variant=variant,
        split=split,
    )


@pytest.fixture
def released_cases():
    rows = [
        _case("case-held", "b", split="held_out"),
        _case("case-original-01", "a"),
        _case("case-original-02", "a"),
        _case("case-original-03", "b"),
        _case("case-renamed", "b", "renamed"),
        _case("case-withheld", "c"),
        _case("case-injection", "d", "renamed"),
    ]
    coverage = [
        {
            "row_id": key,
            "type": "case",
            "breaks": [key],
            "held_out": key == "b",
            "injection": key == "d",
            "withheld_tools": ["read"] if key == "c" else [],
        }
        for key in "abcd"
    ]
    declarations = {
        name: {case.case_id: case.seed_id for case in rows if case.variant == name}
        for name in ("original", "renamed")
    }
    declarations.update(
        withheld={"case-withheld": "case-withheld"}, injection={"case-injection": "case-injection"}
    )
    return rows, coverage, declarations


def test_req_p1_pilot_variant_mix_uses_verified_release_order_and_spreads_originals(released_cases):
    from anvil.rlgym.v3 import suite_plan

    rows, coverage, declarations = released_cases
    wanted = {"original": 2, "renamed": 1, "withheld": 1, "injection": 1, "held_out": 1}
    selected = suite_plan.select_scope(rows, coverage, {"case-held"}, wanted, declarations)
    assert [r["case_id"] for r in selected["cases"]] == [
        "case-held",
        "case-original-01",
        "case-original-03",
        "case-renamed",
        "case-withheld",
        "case-injection",
    ]
    assert [r["variant"] for r in selected["cases"]] == [
        "held_out",
        "original",
        "original",
        "renamed",
        "withheld",
        "injection",
    ]
    assert selected["uncovered_original_cells"] == []


def test_req_p1_pilot_variant_mix_refuses_padding_and_foreign_holdout(released_cases):
    from anvil.rlgym.v3 import suite_plan

    source, coverage, declarations = released_cases
    wanted = {"original": 2, "renamed": 1, "withheld": 1, "injection": 2, "held_out": 1}
    with pytest.raises(GymError, match="short of the exact variant mix"):
        suite_plan.select_scope(source, coverage, {"case-held"}, wanted, declarations)
    with pytest.raises(GymError, match="unverified held-out"):
        suite_plan.select_scope(source, coverage, {"case-original-01"}, wanted, declarations)


def test_req_p1_pilot_variant_mix_spends_shared_control_once(released_cases):
    from anvil.rlgym.v3 import suite_plan

    source, coverage, declarations = released_cases
    coverage[-1]["withheld_tools"] = ["read"]
    declarations["withheld"]["case-injection"] = "case-injection"
    wanted = {"original": 2, "renamed": 1, "withheld": 1, "injection": 1, "held_out": 1}
    selected = suite_plan.select_scope(source, coverage, {"case-held"}, wanted, declarations)
    assert {row["case_id"]: row["variant"] for row in selected["cases"]}[
        "case-injection"
    ] == "injection"
    wanted["withheld"] = 2
    with pytest.raises(GymError, match="short of the exact variant mix"):
        suite_plan.select_scope(source, coverage, {"case-held"}, wanted, declarations)


def test_req_p1_ordinary_mix_maximizes_distinct_coverage_rows_and_reports_shortfalls():
    from anvil.rlgym.v3 import suite_plan

    rows = [
        _case("shared-original", "a"),
        _case("exclusive-original", "b"),
        _case("shared-renamed", "a", "renamed"),
    ]
    coverage = [{"row_id": row, "type": "case", "breaks": []} for row in "abc"]
    declarations = {name: {} for name in ("original", "renamed", "withheld", "injection")}
    for case in rows:
        declarations[case.variant][case.case_id] = case.seed_id
    wanted = {"original": 1, "renamed": 1, "withheld": 0, "injection": 0, "held_out": 0}
    selected = suite_plan.select_scope(rows, coverage, (), wanted, declarations)
    assert [case["case_id"] for case in selected["cases"]] == [
        "exclusive-original",
        "shared-renamed",
    ]
    assert selected["uncovered_required_rows"] == [
        {"coverage_row_id": "c", "reason": "no_eligible_case"}
    ]


def test_req_p1_suite_accepts_explicit_none_and_refuses_unverified_snapshots():
    from anvil.rlgym.v3 import suite_plan

    assert suite_plan.freeze_memory("none") is None
    with pytest.raises(GymError, match="qualified memory"):
        suite_plan.freeze_memory({"id": "other", "sha256": "d" * 64})


def test_req_p1_pilot_rejects_two_task_rows_for_one_case():
    from anvil.rlgym.v3 import suite_plan

    document = {
        "cases": [
            {"case_id": "case-a", "task_id": "task-1"},
            {"case_id": "case-a", "task_id": "task-2"},
        ]
    }
    with pytest.raises(GymError, match="exactly one task revision per case"):
        suite_plan.scoped_protocol(document, ["case-a"])


def test_req_p1_run_rejects_swapped_suite_digest_attempts_and_protocol(monkeypatch):
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.v3 import suite_plan

    source = {"cases": [{"case_id": "a"}, {"case_id": "b"}]}
    scoped = {"cases": [{"case_id": "b"}]}
    monkeypatch.setattr(suite_plan, "scoped_protocol", lambda *_: scoped)
    manifest = SimpleNamespace(
        release_sha256="a" * 64,
        bundle_sha256="b" * 64,
        cases=[SimpleNamespace(case_id="a"), SimpleNamespace(case_id="b")],
    )
    scope = {
        "cases": [{"case_id": "b"}],
        "release_sha256": manifest.release_sha256,
        "manifest_sha256": "c" * 64,
        "bundle_sha256": manifest.bundle_sha256,
        "case_ids_sha256": jcs_sha256(["b"]),
        "protocol_sha256": jcs_sha256(scoped),
        "source_protocol_sha256": jcs_sha256(source),
        "attempts": 4,
        "memory_snapshot": "none",
    }
    sup = {"suite_sha256": "d" * 64}
    body = {"suite_sha256": sup["suite_sha256"], "attempts": 4}
    assert [
        c.case_id
        for c in suite_plan.verify_frozen_scope(
            sup, manifest, "c" * 64, scope, scoped, source, body
        )
    ] == ["b"]
    for mutation in ({"suite_sha256": "f" * 64}, {"attempts": 2}):
        with pytest.raises(GymError, match="frozen suite"):
            suite_plan.verify_frozen_scope(
                sup, manifest, "c" * 64, scope, scoped, source, {**body, **mutation}
            )
    with pytest.raises(GymError, match="scoped protocol"):
        suite_plan.verify_frozen_scope(sup, manifest, "c" * 64, scope, {"cases": []}, source, body)


def test_owner_scope_pins_exact_task_roster_attempts_and_memory(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.plugins.contract import jcs_sha256
    from anvil.rlgym.projects import service as projects
    from anvil.rlgym.v3 import case_manifest, compiled_bundle, suite_plan

    variants = {"original": 10, "renamed": 2, "withheld": 1, "injection": 1, "held_out": 2}
    rows = [
        _case(
            f"{variant}-{index}",
            variant,
            variant="renamed" if variant == "renamed" else "original",
            split="held_out" if variant == "held_out" else "eval",
        )
        for variant, count in variants.items()
        for index in range(count)
    ]
    dataset = {"alias": "ordinary", "version": 1, "sha256": "c" * 64}
    bundle = "b" * 64
    release = "d" * 64
    owner = "a" * 64
    protocol = {
        "schema_id": "rlgym.enterprise-metrics.v1",
        "scope": "pilot",
        "environment_version": "ordinary@1",
        "authoring_coverage_sha256": "e" * 64,
        "studio_evidence_sha256": bundle,
        "cases": [{"task_id": "owner", "revision": 1, "case_id": row.case_id} for row in rows],
    }
    coverage = [
        {
            "row_id": value,
            "type": "case",
            "breaks": [],
            "held_out": value == "held_out",
            "injection": value == "injection",
            "withheld_tools": ["read"] if value == "withheld" else [],
        }
        for value in variants
    ]
    tables = {
        "coverage": coverage,
        "coverage_approvals": {
            "rows": [
                {
                    "coverage_row_id": value,
                    "type_section_key": "case",
                    "approval_status": "approved",
                }
                for value in variants
            ]
        },
        "held_out_set": {"sha256": "f" * 64},
        "variant_cohorts": {
            variant: [
                {"case_id": row.case_id, "seed_id": row.seed_id}
                for row in rows
                if (
                    row.coverage_row_id == variant
                    if variant in {"withheld", "injection"}
                    else row.variant == variant
                )
            ]
            for variant in ("original", "renamed", "withheld", "injection")
        },
    }
    project = {
        "test_only": False,
        "config": {
            "authoring_export": {
                "dataset": dataset,
                "release_sha256": release,
                "template": {"bundle_sha256": bundle},
                "owner_task_binding": {"binding_sha256": owner},
            }
        },
    }
    activation = {
        "bundle_sha256": bundle,
        "protocol": protocol,
        "protocol_sha256": jcs_sha256(protocol),
        "receipt": {},
        "owner_binding_sha256": owner,
        "owner_manifest": (SimpleNamespace(cases=rows), "0" * 64),
    }
    c = SimpleNamespace(
        execute=lambda *_: SimpleNamespace(
            fetchall=lambda: [
                {
                    "task_id": "owner",
                    "revision": 1,
                    "actor": {"assignment": "Observed task"},
                    "case_selector": {"coverage_rows": list(variants), "dataset": dataset},
                }
            ]
        )
    )
    monkeypatch.setattr(projects, "get_project_row", lambda *_: project)
    monkeypatch.setattr(compiled_bundle, "review_tables", lambda *_: tables)
    monkeypatch.setattr(
        integrations, "studio_held_out_set", lambda *_: {"held_out-0", "held_out-1"}
    )
    monkeypatch.setattr(
        case_manifest, "load", lambda *_, **__: pytest.fail("must not load the old manifest")
    )
    request = {
        "release_sha256": release,
        "variant_mix": variants,
        "attempts": 4,
        "memory_snapshot": "none",
    }
    suite = {"id": "suite", "project_id": "project"}

    result, emitted = suite_plan.resolve(c, "workspace", suite, request, activation)
    assert result["owner_task_binding_sha256"] == owner
    assert result["manifest_sha256"] == activation["owner_manifest"][1]
    assert result["source_protocol_sha256"] == jcs_sha256(protocol)
    assert emitted == protocol
    assert [row["case_id"] for row in result["cases"]] == [row.case_id for row in rows]
    with pytest.raises(GymError, match="four attempts"):
        suite_plan.resolve(c, "workspace", suite, dict(request, attempts=3), activation)
    with pytest.raises(GymError, match="all 16 reviewed cases"):
        suite_plan.resolve(
            c, "workspace", suite, dict(request, variant_mix=dict(variants, original=9)), activation
        )
    with pytest.raises(GymError, match="verified Studio binding"):
        suite_plan.resolve(
            c, "workspace", suite, request, dict(activation, owner_binding_sha256="9" * 64)
        )
