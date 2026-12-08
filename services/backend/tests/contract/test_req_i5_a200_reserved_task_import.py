"""A200 checks the exact prospective reservation at Authoring export import."""

from types import SimpleNamespace

import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.projects import task_reservation

TASK = "6942c29e-a5c9-4c3c-b114-02b611db7e21"
VERSION = "46f0e2c4-d664-4047-9867-2cf313c2043e"


def contract():
    template = {"key": "aml-uc1", "version": 2, "sha256": "b" * 64}
    reservation = {
        "schema_version": "adi.forge.task-reservation.v1",
        "family": "aml-uc1",
        "studio_template_version_id": VERSION,
        "template_sha256": template["sha256"],
        "task_id": TASK,
        "revision": 1,
        "logical_alias": "ordinary-aml-uc1",
    }
    digest = jcs_sha256(reservation)
    protocol = {
        "cases": [{"case_id": f"case-{i}", "task_id": TASK, "revision": 1} for i in range(16)]
    }
    activation = {
        "template_version_id": VERSION,
        "envelope": {"template": template},
        "protocol": protocol,
    }
    source = {"task_reservation_sha256": digest}
    tables = {"ordinary_compile": {"task_reservation_ref": {"sha256": digest}, "family": "aml-uc1"}}
    tasks = [{"task_id": TASK, "revision": 1}]
    return activation, source, tables, tasks, reservation


def test_req_i5_a200_reservation_admits_all_sixteen_protocol_case_ids(monkeypatch):
    activation, source, tables, tasks, reservation = contract()
    monkeypatch.setattr(
        task_reservation.integrations, "authoring_task_reservation", lambda _: reservation
    )
    task_reservation.verify_import(activation, source, tables, tasks)
    assert len(activation["protocol"]["cases"]) == 16


@pytest.mark.parametrize(
    "change", ["alias", "revision", "missing", "different_family", "different_version"]
)
def test_req_i5_a200_import_fails_closed_on_mismatched_task_identity(change, monkeypatch):
    activation, source, tables, tasks, reservation = contract()
    monkeypatch.setattr(
        task_reservation.integrations, "authoring_task_reservation", lambda _: reservation
    )
    if change == "alias":
        activation["protocol"]["cases"][0]["task_id"] = reservation["logical_alias"]
    elif change == "revision":
        tasks[0]["revision"] = 2
    elif change == "missing":
        source.clear()
    elif change == "different_family":
        tables["ordinary_compile"]["family"] = "aml-uc2"
    else:
        activation["template_version_id"] = TASK
    with pytest.raises(GymError):
        task_reservation.verify_import(activation, source, tables, tasks)


def test_req_i5_a200_pre_reservation_release_stays_readable(monkeypatch):
    activate, _, _, old_tasks, _ = contract()
    monkeypatch.setattr(
        task_reservation.integrations,
        "authoring_task_reservation",
        lambda _: pytest.fail("legacy fetch"),
    )
    task_reservation.verify_import(activate, {}, {"ordinary_compile": {}}, old_tasks)


def test_req_i5_a200_reserved_import_selects_all_sixteen_native_cases(monkeypatch):
    from anvil.rlgym import integrations
    from anvil.rlgym.projects import service
    from anvil.rlgym.v3 import case_manifest, compiled_bundle, suite_plan

    activation, source, tables, tasks, receipt = contract()
    brief = activation["protocol"]
    activation["bundle_sha256"] = "d" * 64
    activation["receipt"] = {"state": "active"}
    brief.update(
        schema_id="rlgym.enterprise-metrics.v1",
        scope="pilot",
        environment_version="native@2",
        authoring_coverage_sha256="e" * 64,
        studio_evidence_sha256=activation["bundle_sha256"],
    )
    activation["protocol_sha256"] = jcs_sha256(brief)
    rows = [
        SimpleNamespace(
            case_id=row["case_id"],
            seed_id=row["case_id"],
            coverage_row_id=f"row-{i}",
            application_type="review",
            variant="renamed" if i in (10, 11) else "original",
            split="held_out" if i >= 14 else "eval",
        )
        for i, row in enumerate(brief["cases"])
    ]
    tables.update(
        coverage=[
            {
                "row_id": row.coverage_row_id,
                "type": row.application_type,
                "breaks": [f"b-{i}"],
                "withheld_tools": ["case.read"] if i == 12 else [],
                "injection": i == 13,
                "held_out": i >= 14,
            }
            for i, row in enumerate(rows)
        ],
        coverage_approvals={
            "rows": [
                {
                    "coverage_row_id": row.coverage_row_id,
                    "type_section_key": row.application_type,
                    "approval_status": "approved",
                }
                for row in rows
            ]
        },
        variant_cohorts={
            **{
                kind: [
                    {"case_id": row.case_id, "seed_id": row.seed_id}
                    for row in rows
                    if row.variant == kind
                ]
                for kind in ("original", "renamed")
            },
            "withheld": [{"case_id": rows[12].case_id, "seed_id": rows[12].seed_id}],
            "injection": [{"case_id": rows[13].case_id, "seed_id": rows[13].seed_id}],
        },
        held_out_set={"sha256": "9" * 64},
    )
    dataset = {"alias": "ordinary", "version": 2, "sha256": "c" * 64}
    release = "8" * 64
    source.update(
        dataset=dataset,
        release_sha256=release,
        template={"bundle_sha256": activation["bundle_sha256"]},
    )
    monkeypatch.setattr(integrations, "authoring_task_reservation", lambda _: receipt)
    monkeypatch.setattr(
        integrations, "studio_held_out_set", lambda _: {row.case_id for row in rows[14:]}
    )
    monkeypatch.setattr(
        case_manifest, "load", lambda *a, **k: (SimpleNamespace(cases=rows), "7" * 64)
    )
    monkeypatch.setattr(compiled_bundle, "review_tables", lambda _: tables)
    monkeypatch.setattr(
        service,
        "get_project_row",
        lambda *a: {"config": {"authoring_export": source}, "test_only": False},
    )
    conn = SimpleNamespace(
        execute=lambda *a: SimpleNamespace(
            fetchall=lambda: [
                {
                    **tasks[0],
                    "case_selector": {
                        "dataset": dataset,
                        "coverage_rows": [row.coverage_row_id for row in rows],
                    },
                    "actor": {"assignment": "Review the approved case"},
                }
            ]
        )
    )
    plan = {
        "release_sha256": release,
        "variant_mix": {"original": 10, "renamed": 2, "withheld": 1, "injection": 1, "held_out": 2},
        "attempts": 4,
        "memory_snapshot": "none",
    }
    task_reservation.verify_import(activation, source, tables, tasks)
    scope, protocol = suite_plan.resolve(
        conn, "tenant", {"project_id": "project", "id": "suite"}, plan, activation
    )
    assert [row["case_id"] for row in scope["cases"]] == [row.case_id for row in rows]
    assert protocol == brief
