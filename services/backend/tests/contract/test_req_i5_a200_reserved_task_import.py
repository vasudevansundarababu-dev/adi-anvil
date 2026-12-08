"""A200 checks the exact prospective reservation at Authoring export import."""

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
