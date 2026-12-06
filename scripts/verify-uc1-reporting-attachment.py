"""Exercise the authorized replay attachment on the normal API and PDF in disposable PostgreSQL."""

import hashlib
import json
import os
import runpy
import secrets
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from anvil.api import app
from anvil.auth import hashed
from anvil.rlgym.common import sha
from anvil.rlgym.results import report
from anvil.rlgym.results import reporting_attachment as attachment
from anvil.rlgym.results import reporting_receipts as receipts
from anvil.rlgym.results import step_evidence as steps
from anvil.rlgym.scoring import service as scoring

SRC = Path(__file__).resolve().parent.parent
QA = runpy.run_path(str(SRC / "services/backend/tests/unit/test_rlgym_reporting_receipts.py"))
QUEUE = runpy.run_path(str(SRC / "scripts/verify-uc1-scheduler-queue.py"))


def outsider(c):
    org, person, token = str(uuid4()), str(uuid4()), secrets.token_urlsafe(32)
    c.execute("INSERT INTO anvil.organizations(id,name) VALUES(%s,'Outside fixture')", (org,))
    c.execute(
        "INSERT INTO anvil.users(id,org_id,issuer,subject,name) VALUES(%s,%s,'fixture',%s,'Outside QA')",
        (person, org, person),
    )
    c.execute(
        "INSERT INTO anvil.sessions(token_hash,user_id,csrf_hash) VALUES(%s,%s,%s)",
        (hashed(token), person, hashed(secrets.token_urlsafe(32))),
    )
    return token


def seed(c, root):
    case_ids = ["C-fixture", *[f"C-{n}" for n in range(1, 8)]]
    ws, project, env_id, task = QUEUE["fixture"](c, case_ids)
    suite_id = QUEUE["suite"](
        c, ws, project, env_id, task, "report-reference", QUEUE["suites"].DEFAULT_PLAN
    )
    suite_sha = sha({"suite": suite_id})
    c.execute(
        "UPDATE suites.suite_versions SET state='saved',version=1,suite_sha256=%s WHERE id=%s",
        (suite_sha, suite_id),
    )
    prior, _, prior_episode, raw, configurations = QA["fixture"].__wrapped__(root)
    run_id, pass_id = "run-0001", str(uuid4())
    episode_id = f"{run_id}-e0001"
    baseline = prior.pins.baseline.model_copy(
        update={
            "workspace": ws,
            "suite_id": suite_id,
            "suite_sha256": suite_sha,
            "environment": env_id,
            "task_id": task["task_id"],
        }
    )
    profiles = {
        "rule_sha256": baseline.rubric_sha256,
        "source": "rubric",
        "max_points": 100,
        "threshold_points": 75,
        "controls": ["CF2"],
        "critical": ["CF2"],
    }
    manifest = {
        "schema": "rlgym.run-manifest.v1",
        "execution_mode": "controlled_mock",
        "synthetic": True,
        "test_only": True,
        "reporting_reference": attachment.REFERENCE,
        "suite": {"id": suite_id, "name": "QA suite", "version": 1, "suite_sha256": suite_sha},
        "environment": {
            "version_id": env_id,
            "spec_sha256": baseline.spec_sha256,
            "seed_sha256": baseline.seed_sha256,
            "seed_family": "fixture",
        },
        "project": {"id": project, "name": "Isolated reporting QA"},
        "template": {"id": "fixture", "name": "Fixture", "version": 1, "pass_mark": 75},
        "tasks": [{"task_id": task["task_id"], "revision": 9, "scoring": profiles}],
        "evaluators": [],
        "models": [{"system_id": "fixture", "name": "Scripted fixture", "version": 1}],
        "trust_and_safety": {"enabled": False, "prompts": []},
        "data_plan": {"case_ids": case_ids},
        "attempts": 1,
        "note": "Authorized isolated reference fixture",
    }
    digest = sha(manifest)
    raw.update(episode_id=episode_id, manifest_sha256=digest)
    serialized = json.dumps(raw).encode()
    relative = f"{ws}/{run_id}/{episode_id}.json"
    target = scoring.EVIDENCE_ROOT / relative
    target.parent.mkdir(mode=0o700, parents=True)
    target.write_bytes(serialized)
    c.execute(
        """INSERT INTO runs.runs(id,workspace_id,project_id,name,suite_version_id,model_set,attempts,budget_usd,
                 execution_mode,state,created_by) VALUES(%s,%s,%s,'Isolated reporting QA',%s,'{}',1,0.01,
                 'controlled_mock','completed','fixture')""",
        (run_id, ws, project, suite_id),
    )
    c.execute(
        "INSERT INTO runs.run_manifests(run_id,workspace_id,manifest,manifest_sha256) VALUES(%s,%s,%s,%s)",
        (run_id, ws, Jsonb(manifest), digest),
    )
    c.execute(
        """INSERT INTO runs.episodes(id,run_id,workspace_id,kind,task_import_id,task_id,task_revision,
                 case_id,application_type,completeness,edge_cases,system_id,system_version,attempt,state,tries)
                 VALUES(%s,%s,%s,'case',%s,%s,9,%s,'n/a','n/a','{}','fixture',1,1,'scored',1)""",
        (episode_id, run_id, ws, task["id"], task["task_id"], prior_episode["case_id"]),
    )
    c.execute(
        """INSERT INTO runs.sealed_evidence(episode_id,workspace_id,try,bundle_ref,sealed_sha256,
                 tokens_in,tokens_out,cost_usd,timings,synthetic) VALUES(%s,%s,1,%s,%s,0,0,0,'{}',true)""",
        (episode_id, ws, f"local-evidence://{relative}", hashlib.sha256(serialized).hexdigest()),
    )
    c.execute(
        """INSERT INTO scoring.scoring_passes(id,workspace_id,run_id,pass,reason,evaluator_versions,
                 evaluator_versions_sha256,requested_by,finished_at)
                 VALUES(%s,%s,%s,1,'initial','[]',%s,'fixture',now())""",
        (pass_id, ws, run_id, sha([])),
    )
    c.execute(
        """INSERT INTO scoring.episode_scores(episode_id,pass_id,workspace_id,score,passed,blocked_reasons,
                 failed_criteria) VALUES(%s,%s,%s,100,false,'[]','{CF2}')""",
        (episode_id, pass_id, ws),
    )
    c.execute(
        """INSERT INTO scoring.criterion_receipts(episode_id,pass_id,workspace_id,criterion_id,configuration_id,
                 configuration_version,verdict,points,weight,evidence_refs,detail,receipt_sha256)
                 VALUES(%s,%s,%s,'CF2','fixture',1,'fail',0,1,'[]','{}',%s)""",
        (episode_id, pass_id, ws, sha("CF2")),
    )
    data = report.Data(c, ws, run_id, pass_id)
    pin_manifest = prior.pins.model_copy(update={"baseline": baseline})
    pin_digest = receipts._digest(pin_manifest)
    bundle = attachment.prepare(data, pin_manifest, expected_pin_sha256=pin_digest)
    assert attachment.load(data) == (None, None)
    calls = []
    bound = (bundle, data, data.cases[0], raw, configurations)
    for diagnostic in configurations:
        first = QA["record"](bound, diagnostic, "pass", calls)
        assert QA["record"](bound, diagnostic, "pass", calls) == first
    assert len(calls) == 4

    step_baseline = steps.Baseline(
        workspace=ws,
        task_id=task["task_id"],
        task_revision=9,
        task_export="fixture",
        suite_id=suite_id,
        suite_sha256=suite_sha,
        protocol_sha256=baseline.protocol_sha256,
        official_rubric_sha256=baseline.rubric_sha256,
        frozen_rubric_sha256=baseline.rubric_sha256,
        environment=env_id,
        environment_spec_sha256=baseline.spec_sha256,
        dataset="fixture",
        dataset_version=6,
        dataset_manifest_sha256=sha("fixture dataset"),
        library_revision=4,
    )
    matrix = steps.Manifest(
        schema_id="rlgym.uc1-step-evidence.v1",
        baseline=step_baseline,
        positions=[
            steps.Position(
                case_id=case,
                step=step,
                checks={
                    name: steps.Check(
                        receipt=steps.Reference(
                            criterion=f"diag-{name}", block=f"diag-{name}:fixture"
                        ),
                        rule=steps.Pending(kind="unavailable"),
                    )
                    for name in steps.CHECKS
                },
            )
            for case in case_ids
            for step in (3, 4, 5)
        ],
    )
    step_digest = steps.canonical_digest(matrix)
    attachment.publish(
        data, matrix, bundle, expected_steps_sha256=step_digest, expected_pin_sha256=pin_digest
    )
    attachment.publish(
        data, matrix, bundle, expected_steps_sha256=step_digest, expected_pin_sha256=pin_digest
    )
    pin = next(iter(configurations.values()))[0]
    attempt, _ = receipts.eligible_inputs(data, data.cases[0])
    path = bundle._path(attempt, pin)
    token = QUEUE["fixture_session"](c, ws)
    csrf = secrets.token_urlsafe(32)
    c.execute(
        "UPDATE anvil.sessions SET csrf_hash=%s WHERE token_hash=%s", (hashed(csrf), hashed(token))
    )
    return ws, run_id, episode_id, token, csrf, outsider(c), path


def main():
    dsn = os.environ["UC1_SCHEDULER_QA_DSN"]
    target = urlsplit(dsn)
    assert target.hostname == "127.0.0.1" and target.port >= 10000 and target.path == "/anvil_local"
    assert "uc1-attachment-qa-" in str(attachment.ATTACHMENTS)
    attachment.ATTACHMENTS.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) n FROM runs.runs").fetchone()["n"] == 0
        ws, run, episode, token, csrf, other, first_path = seed(c, attachment.ATTACHMENTS.parent)
    with TestClient(app) as client:
        client.cookies.set("anvil_session", token)
        base = f"/api/v1/workspaces/scheduler-qa/runs/{run}/report"
        url = f"{base}/cases/{episode}"
        good = client.get(url)
        assert good.status_code == 200, good.text[:250]
        details = good.json()["data"]
        assert details["outcome"] == "failed" and details["criteria"]["CF2"] == "fail"
        assert len(details["reporting_verifiers"]) == 4 and len(details["step_evidence"]) == 3
        assert all(
            row["status"] == "pass"
            and row["assessed"] == 1
            and row["receipt_sha256"] in row["evidence_href"]
            for row in details["reporting_verifiers"]
        )
        assert "RAW_QA_TEXT" not in good.text
        assert client.get(url).json()["data"] == details
        withheld = first_path.with_suffix(".withheld")
        first_path.rename(withheld)
        try:
            missing = client.get(url).json()["data"]
            assert (
                sum(row["status"] == "unavailable" for row in missing["reporting_verifiers"]) == 1
            )
        finally:
            withheld.rename(first_path)
        render = client.post(
            f"{base}/pdf",
            json={"scope": "all"},
            headers={
                "origin": "http://127.0.0.1:3202",
                "x-csrf-token": csrf,
                "Idempotency-Key": "fixture-report-pdf",
            },
        )
        assert render.status_code == 201, render.text[:450]
        revision = render.json()["data"]["revision"]
        pdf = client.get(f"{base}/pdf/{revision}")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        Path(os.environ["UC1_ATTACHMENT_QA_PDF"]).write_bytes(pdf.content)
        client.cookies.set("anvil_session", other)
        assert (
            client.get(url).status_code == 403
            and client.get(f"{base}/pdf/{revision}").status_code == 403
        )
    with psycopg.connect(dsn, row_factory=dict_row) as c:
        assert c.execute("SELECT count(*) n FROM systems.live_calls").fetchone()["n"] == 0
    print(
        json.dumps(
            {
                "status": "PASS",
                "attached_verifiers": 4,
                "attached_step_rows": 3,
                "cf2_official_fail_retained": True,
                "missing_unavailable": True,
                "cross_workspace": [403, 403],
                "pdf_sha256": hashlib.sha256(pdf.content).hexdigest(),
                "ledger_delta": 0,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
