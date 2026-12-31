from contextlib import contextmanager
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb
from test_req_m4_llm_judge_store import ADMIN_URL

from anvil.rlgym import integrations
from anvil.rlgym.admin import todo
from anvil.rlgym.catalog import (
    dataset_proof,
    dataset_requests,
    datasets,
    environment_readiness,
    eval_readiness,
    registry,
    rule_bank,
    rule_bank_check,
    rule_studio_zen,
)
from anvil.rlgym.common import Actor, Ctx, GymError, system_scope
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.suites import dataset_suite

pytest_plugins = ("test_req_m4_llm_judge_store",)
pytestmark = pytest.mark.skipif(
    not ADMIN_URL, reason="Set M4_GYM_SCRATCH_ADMIN_URL to a throwaway Postgres"
)


class ReferenceFixture:
    def call(self, method, path, body):
        assert method == "POST"
        if path == "/reset":
            self.case = body[content.RESET_FIELD]
            return {"status": 200, "body": {
                "observation": {"ready": True, "reset_generation": 1},
                content.ECHO_FIELD: {f"{name}_sha256": part["sha256"] for name, part in self.case.items()},
            }}
        assert path == "/step" and body["reset_generation"] == 1
        action = body["action"]
        assert action["operation_id"] == "review.read"
        subject = self.case["case"]["body"]["subject"]
        assert action["arguments"] == {"id": subject["id"]}
        rows = self.case["case"]["body"]["collections"]["review"]
        return {"status": 200, "body": {"observation": {
            "state": "completed", "output": {"collection": "review", "records": rows},
        }}}


@contextmanager
def scratch_reference(_environment):
    yield ReferenceFixture()


@pytest.mark.parametrize("project_number", range(8))
@pytest.mark.usefixtures("scratch")
def test_req_g01_g04_g06_g07_g10_eight_scratch_projects_and_three_dataset_experiments(monkeypatch, project_number):
    workspace, release = uuid4(), str(uuid4())
    project, environment = f"prj_{uuid4().hex}", f"fixture:{uuid4().hex}"
    actor = Actor(str(uuid4()), "person", "Scratch RL Admin", "admin")
    template = {"version": 2, "release_id": release}
    image_digest = f"sha256:{'c' * 64}"
    eval_mapping = [{"evaluator_id": 1, "reference": "threshold", "evaluator_sha256": None, "gap": True}]
    eval_set = {"id": "eval-fit", "revision_id": "revision", "mapping": eval_mapping}
    fingerprint = jcs_sha256({key: eval_set[key] for key in ("revision_id", "mapping")})
    eval_set["sha256"] = fingerprint
    spec = {
        "deployment": {"image_digest": image_digest}, "input": {"record_type": "review"},
        "schema": {"collections": [{
            "name": "review", "primary_key": ["id"], "fields": [{"name": "id"}, {"name": "amount"}],
        }]},
        "operations": [{"operation_id": "review.read", "effect": "read", "collections": ["review"],
                        "input_schema": {"type": "object", "required": ["id"]}}],
    }
    text = "Request review when the amount is at least ten."
    need = {"id": "policy", "kind": "rule", "rule_ref": "threshold"}
    compiled = {"template": {
        "steps": [{"name": "decision", "rule_refs": ["threshold"]}], "setup_needs": [need],
        "case_kinds": [{"name": "review"}], "canonical_model": {"pack": "fixture", "version": 1},
    }, "rules": {}}
    handoff = {"release": {"revision": eval_set["revision_id"]}, "compiled": compiled}
    handoff["digest"] = jcs_sha256(handoff)
    exported = {
        "template": {"release_digest": handoff["digest"]},
        "setup": {"declaration_sha256": jcs_sha256([need]), "entries": {
            "policy": {"value": {
                "section_or_clause": "1",
                "document": {"name": "Fixture policy", "sections": [{"number": "1", "text": text}]},
            }},
        }},
    }
    pin = {
        "template": template,
        "export_sha256": jcs_sha256(exported),
        "tasks": [{"task_id": "task", "revision": 1}],
    }
    with system_scope() as conn:
        conn.execute(
            "INSERT INTO admin.workspaces(id,slug,name,tier) VALUES(%s,%s,'M5 scratch','dev')",
            (workspace, f"m5-{workspace.hex[:8]}"),
        )
        conn.execute(
            """INSERT INTO projects.projects
               (workspace_id,project_id,name,template_id,template_version,spec_sha256,
                forge_template_id,forge_version,mode,config,state)
               VALUES(%s,%s,'Fixture','fixture',2,%s,'fixture',2,'single_agent',%s,'blocked')""",
            (workspace, project, "a" * 64, Jsonb({"v4_arrival": pin})),
        )
        conn.execute(
            """INSERT INTO projects.task_imports
               (id,workspace_id,project_id,export_id,task_id,revision,title,package_ref,package_sha256,
                case_selector,actor_payload,private_payload,state)
               VALUES(%s,%s,%s,%s,'task',1,'Fixture task','test',%s,'{}','actor','private','verified')""",
            (uuid4(), workspace, project, pin["export_sha256"], "e" * 64),
        )
        conn.execute(
            """INSERT INTO catalog.environment_versions
               (id,contract_id,version,spec_sha256,image_digest,runtime_profile,
                tools,state,state_seq,schema_version,registry)
               VALUES(%s,%s,2,%s,%s,'fixture',0,'qualified',1,'adi.utility.environment.v2','http://127.0.0.1:8211')""",
            (environment, environment, jcs_sha256(spec), image_digest),
        )
        conn.execute(
            """INSERT INTO projects.project_exports
               (workspace_id,project_id,export_id,export_sha256,new_count,superseding_count,
                unchanged_count,receipt,receipt_sha256)
               VALUES (%s,%s,%s,%s,1,0,0,'{}',%s)""",
            (workspace, project, pin["export_sha256"], pin["export_sha256"], jcs_sha256({})),
        )
        conn.execute(
            """INSERT INTO projects.v4_export_snapshots(workspace_id,project_id,export_id,document,publication)
               VALUES (%s,%s,%s,%s,%s)""",
            (workspace, project, pin["export_sha256"], Jsonb(exported), Jsonb({"handoff": handoff})),
        )
    monkeypatch.setattr(registry, "registration_entry", lambda *_: {"spec": spec})
    monkeypatch.setattr(environment_readiness, "_options", lambda *_, **__: ([{"id": environment}], []))
    monkeypatch.setattr(environment_readiness, "_ready", lambda *_: [{"id": environment}])
    monkeypatch.setattr(eval_readiness, "registry_get", lambda *_: {"version": eval_set})
    monkeypatch.setattr(eval_readiness, "local_val", lambda: ("fixture-val", object()))
    monkeypatch.setattr(eval_readiness, "qualify_procedure", lambda *_: [])
    monkeypatch.setattr(dataset_proof, "reference_environment", scratch_reference)
    monkeypatch.setattr(rule_bank, "_models", lambda: {"fixture@1": {"review": {"id": "string", "amount": "number"}}})
    manifest = {"image": "sha256:" + "e" * 64}
    monkeypatch.setattr(rule_studio_zen, "engine", lambda: manifest)
    decision = {
        "nodes": [
            {"id": "in", "name": "Facts", "type": "inputNode", "position": {"x": 0, "y": 0}},
            {"id": "table", "name": "Threshold", "type": "decisionTableNode", "position": {"x": 1, "y": 0},
             "content": {"hitPolicy": "first", "inputs": [{"id": "amount", "name": "Amount", "field": "amount"}],
                         "outputs": [{"id": "review", "name": "Review", "field": "review"}],
                         "rules": [{"_id": "yes", "amount": ">= 10", "review": "true"},
                                   {"_id": "no", "amount": "", "review": "false"}]}},
            {"id": "out", "name": "Result", "type": "outputNode", "position": {"x": 2, "y": 0}},
        ],
        "edges": [{"id": "first", "sourceId": "in", "targetId": "table", "type": "edge"},
                  {"id": "last", "sourceId": "table", "targetId": "out", "type": "edge"}],
    }
    draft_id = uuid4()
    text_digest, decision_digest = jcs_sha256(text), jcs_sha256(decision)
    with system_scope(workspace) as conn:
        conn.execute(
            """INSERT INTO catalog.rule_studio_jobs
               (id,workspace_id,project_id,export_id,rule_sha256,actor_id,actor_name,source,state)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'{}','succeeded')""",
            (draft_id, workspace, project, pin["export_sha256"], text_digest, actor.id, actor.name),
        )
        conn.execute(
            """INSERT INTO catalog.rule_studio_drafts
               (id,workspace_id,rule_sha256,project_id,draft,decision_sha256,receipt,receipt_sha256)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (draft_id, workspace, text_digest, project, Jsonb({"jdm": decision}), decision_digest,
             Jsonb({"engine": manifest["image"]}), jcs_sha256({"engine": manifest["image"]})),
        )
        todo.backfill_arrived(conn, workspace)
        tasks = todo.list_open(conn, workspace, actor)["groups"][0]["items"]
        assert {item["kind"] for item in tasks} == {"v4_dataset", "v4_evals", "v4_suite"}
        # This approval is a pre-existing fixture, supplied by the scratch acceptance test.
        if project_number != 7:
            conn.execute(
                """INSERT INTO catalog.rule_studio_reviews
                   (workspace_id,draft_id,action,actor_id,actor_name,project_id,decision_sha256)
                   VALUES (%s,%s,'approved',%s,'Fixture approver',%s,%s)""",
                (workspace, draft_id, str(uuid4()), project, decision_digest),
            )

    def zen(_, jdm, inputs, invoke=None):
        assert jdm == decision
        return {"results": [
            {"result": {"review": facts["amount"] >= 10},
             "trace": [{"id": "table", "node": "Threshold", "row": 1 if facts["amount"] >= 10 else 2}]}
            for facts in inputs
        ]}

    monkeypatch.setattr(rule_studio_zen, "run", zen)
    monkeypatch.setattr(rule_bank_check, "read", lambda *_, **__: (
        0,
        [{"amount": index, "review": {"amount": index}} for index in range(12)],
        jcs_sha256(spec),
    ))
    reads = []

    def bank_record(received_release, kind, case_id, revision):
        assert received_release == release and kind == "review"
        reads.append((case_id, revision))
        return {"records": {"review": [{"id": case_id, "amount": int(case_id.split("-")[-1])}]},
                "profile": None}

    monkeypatch.setattr(datasets, "records", bank_record)
    experiment_pins = []
    appended = []
    samples = [(0, 0), (0, 2), (1, 4)] if project_number == 0 else [(0, 0)]
    for revision, start in samples:
        if revision:
            scope_path = f"/v4/publications/{release}/case-previews/"
            preview_rows = {"review": [{"id": "case-12", "amount": 12}, {"id": "case-13", "amount": 13}]}
            proposed = {row["id"]: {"records": {"review": [row]}, "profile": None}
                        for row in preview_rows["review"]}
            batch = {"records": preview_rows, "sha256": jcs_sha256(preview_rows), "revision": 0,
                     "cases": proposed, "cases_sha256": jcs_sha256(proposed)}

            def studio_preview(path, params):
                assert path.startswith(scope_path)
                assert params == {"case_kind": "review", "count": 2}
                return batch

            def studio_append(path, body, headers):
                assert path.startswith(scope_path) and path.endswith("/append")
                assert body["person"] == {"id": actor.id, "name": actor.name}
                assert set(body["proof_sha256"]) == proposed.keys()
                assert all(len(value) == 64 for value in body["proof_sha256"].values())
                assert headers["Idempotency-Key"]
                appended.extend(proposed)
                return {"case_ids": list(proposed), "revision": 1}

            monkeypatch.setattr(integrations, "registry_get", studio_preview)
            monkeypatch.setattr(integrations, "registry_post", studio_append)
            with system_scope(workspace) as conn:
                ctx = Ctx(conn, {"id": workspace, "slug": "scratch"}, actor)
                request_body = {
                    "case_kind": "review", "description": "Two more synthetic review cases", "count": 2,
                    "rule": "threshold", "expected": {"review": True},
                }
                for rejected, message in (
                    ({"count": 101}, "between 1 and 100 cases"),
                    ({"description": "Use person@example.invalid"}, "Remove personal identifiers"),
                    ({"required_tools": ["unknown.read"]}, "missing tools: unknown.read"),
                    ({"required_records": ["review.unknown"]}, "does not provide review.unknown"),
                ):
                    with pytest.raises(GymError, match=message):
                        datasets.preview_request(ctx, project, {**request_body, **rejected})
                request = datasets.preview_request(ctx, project, request_body)
                assert not appended
                dataset_requests.enqueue(ctx, project, request["id"])
            dataset_requests.tick()
            with system_scope(workspace) as conn:
                ctx = Ctx(conn, {"id": workspace, "slug": "scratch"}, actor)
                history = datasets.request_history(ctx, project)["requests"]
                assert history[0]["state"] == "succeeded", history[0]
                assert set(history[0]["receipt"]["added"]["case_ids"]) == set(appended) == proposed.keys()
        rows = [
            {"case_id": f"case-{i}", "case_kind": "review", "subject_party_id": f"customer-{i}"}
            for i in range(12 + len(appended))
        ]
        monkeypatch.setattr(
            datasets,
            "bank_catalog",
            lambda *_: {
                "release_id": release,
                "model_ref": "fixture@1",
                "revision": revision,
                "cases": rows,
            },
        )
        with system_scope(workspace) as conn:
            ctx = Ctx(conn, {"id": workspace, "slug": "scratch"}, actor)
            saved = datasets.save(
                ctx,
                project,
                {
                    "case_ids": [row["case_id"] for row in rows[start : start + 10]],
                    "case_set_name": "Experiment",
                },
            )
            eval_readiness.enqueue(ctx, project, saved["id"])
        eval_readiness.tick(dataset_only=True)
        with system_scope(workspace) as conn:
            ctx = Ctx(conn, {"id": workspace, "slug": "scratch"}, actor)
            readiness = eval_readiness.status(ctx, project, saved["id"])["job"]["receipt"]
            if project_number == 7:
                assert readiness["status"] == "Blocked"
                assert readiness["dataset_readiness"] is None
                assert any("Waits for rule approval" == row["gap"] for row in readiness["work"])
                with pytest.raises(GymError, match="dataset part needs to be Ready"):
                    dataset_suite.create(ctx, project, saved["id"])
                return
            assert readiness["status"] == "Ready", readiness
            proof = readiness["dataset_readiness"]["receipt"]
            assert len(proof["cases"]) == 10 and proof["bank_revision"] == revision
            assert all(case["answers"]["threshold"]["trace"][0]["row"] in (1, 2)
                       and len(case["proof_sha256"]) == 64 for case in proof["cases"])
            created = dataset_suite.create(ctx, project, saved["id"])
            pinned = dataset_suite.dataset_pin(conn, workspace, created["id"])
            experiment_pins.append((created, pinned["suite"], pinned["document"]))
    assert len(reads) == 10 * len(samples)
    assert [row[0]["version"] for row in experiment_pins] == list(range(1, len(samples) + 1))
    assert {row[1]["template"]["version"] for row in experiment_pins} == {2}
    assert {row[1]["environment"]["image_digest"] for row in experiment_pins} == {image_digest}
    assert {row[1]["eval set"]["sha256"] for row in experiment_pins} == {fingerprint}
    assert len({tuple(case["case_id"] for case in row[2]["cases"]) for row in experiment_pins}) == len(samples)
    if project_number == 0:
        assert "case-13" in {case["case_id"] for case in experiment_pins[-1][2]["cases"]}
    if project_number == 6:
        class ChangedReference(ReferenceFixture):
            def call(self, method, path, body):
                result = super().call(method, path, body)
                if path == "/step":
                    output = result["body"]["observation"]["output"]
                    output["records"] = [{**row, "amount": 100} for row in output["records"]]
                return result

        @contextmanager
        def changed_reference(_):
            yield ChangedReference()

        monkeypatch.setattr(dataset_proof, "reference_environment", changed_reference)
        with system_scope(workspace) as conn:
            eval_readiness.enqueue(Ctx(conn, {"id": workspace}, actor), project, saved["id"])
        eval_readiness.tick()
        with system_scope(workspace) as conn:
            ctx = Ctx(conn, {"id": workspace}, actor)
            result = eval_readiness.status(ctx, project, saved["id"])
            receipt = result["job"]["receipt"]
            assert receipt["status"] == "Blocked"
            assert result["version"]["sha256"] == fingerprint
            assert receipt["work"][0]["reference"] == "threshold"
            assert set(receipt["work"][0]["cases"]) == {f"case-{index}" for index in range(10)}
            assert dataset_suite.dataset_pin(conn, workspace, created["id"])["suite"]["eval set"]["sha256"] == fingerprint
