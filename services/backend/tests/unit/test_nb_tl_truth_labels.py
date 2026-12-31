import json
from types import SimpleNamespace
from unittest.mock import Mock

from zen_grading_fixture import zen_available

from anvil.rlgym.suite_runs import episode
from anvil.rlgym.zen_grading import answers, facts, library, service, trace_grade


def test_scripted_episode_grades_dataset_labels_without_exposing_them(monkeypatch):
    assert zen_available(), "The pinned offline ZEN verifier image is required for the replay"
    case_id = "fixture-case"
    labelled = "fixture_private_classification"
    unlabelled = "fixture_private_followup"
    value = "fixture-private-marigold"
    labels_document = {"cases": {
        case_id: {"use_case": "fixture", "labels": {
            labelled: {"value": value, "planted_by": "fixture", "recipe": "fixture"},
        }},
        "another-fixture-case": {"use_case": "fixture", "labels": {
            unlabelled: {"value": "fixture-private-lilac"},
        }},
    }}
    catalog = {name: {"type": "string", "availability": "case_data"} for name in (labelled, unlabelled)}
    fmap = {"facts": {labelled: {"status": "dataset_label"}, unlabelled: {"from": "dataset_label"}}}
    assert facts.check_map(fmap, catalog) == []
    rules = [
        library.GradedRule("R-CLASS", 1, "R-CLASS", "case", "case", None,
                           {"fact": labelled, "op": "eq", "value": value}, None, "", None, facts=[labelled]),
        library.GradedRule("R-FOLLOWUP", 1, "R-FOLLOWUP", "case", "case", None,
                           {"fact": unlabelled, "op": "eq", "value": "fixture-private-lilac"}, None, "", None,
                           facts=[unlabelled]),
    ]
    plan = {"steps": [{"key": "1", "name": "Read", "rules": [rule.key for rule in rules],
                       "finding": {"rules": [], "otherwise": "Read"}, "outcome": True}]}
    intake = SimpleNamespace(catalog=catalog, rules=rules, many=frozenset(), derived={}, guidance={})
    case = {"case_id": case_id, "case_kind": "fixture", "records": {}}
    pins = {"environment": {"id": "fixture", "image_digest": "fixture"},
            "dataset": {"id": "fixture", "sha256": "fixture"}, "_template": {}}
    monkeypatch.setattr(episode.content, "load_dataset_episode", lambda *_: (
        {"case": {"sha256": "fixture", "body": {}}}, {},
    ))
    monkeypatch.setattr(episode.content, "check_echo", lambda *_: {})
    seen = []

    def respond(method, path, body=None):
        if (method, path) == ("POST", "/reset"):
            observation = {"ready": True, "reset_generation": 1}
        elif (method, path) == ("POST", "/step"):
            observation = {"state": "completed", "output": {"record": body["action"]["arguments"]["record"]}}
        else:
            assert (method, path) == ("GET", "/state")
            return {"status": 200, "body": {"reset_generation": 1, "collections": {}}}
        response = {"status": 200, "body": {"observation": observation}}
        seen.append(response)
        return response

    def play(session, template, agent_case, exemplar):
        seen.extend([session.observation, session.subject, template, agent_case, exemplar])
        actions = [session.act("fixture.read", {"record": record}) for record in ("one", "two")]
        assert [action["output"] for action in actions] == [{"record": "one"}, {"record": "two"}]
        seen.extend(actions)
        return {"actions": actions, "outputs": {"1": {"finding": "Read"}}}

    bridge = Mock()
    bridge.call.side_effect = respond
    trace, _ = episode.play(None, "fixture", bridge, {}, pins, "fixture", case, SimpleNamespace(play=play), None)
    assert [call.args[:2] for call in bridge.call.call_args_list] == [
        ("POST", "/reset"), ("POST", "/step"), ("POST", "/step"), ("GET", "/state"),
    ]
    run_zen = service.zen_runner()
    trace["episode_id"] = "fixture-episode"
    # This sealed grading fixture is supplied after play. The scripted agent sees only the public payloads above.
    evaluations = [
        {"rule": rules[0].key, "inputs": {labelled: value}, "result": "pass"},
        {"rule": rules[1].key, "inputs": {}, "result": "missing_information"},
    ]

    def grade(current_case, labels=None):
        batch = answers.CaseBatch([current_case])
        answers.evaluate(batch, intake, plan, fmap, run_zen, [], labels_document=labels)
        answer = batch.documents[current_case["case_id"]]
        rule_traces = [
            {**evaluation, "step": "1", "episode_id": trace["episode_id"], "seq": seq,
             "evaluation_id": f"E-fixture-{seq}", "party": {"id": current_case["case_id"], "role": "case"},
             "table_sha256": answer["pins"]["rules"][evaluation["rule"]]}
            for seq, evaluation in enumerate(evaluations, start=1)
        ]
        result = service.grade_episode(
            intake, plan, fmap, current_case, service.step_records(trace), trace, run_zen,
            answer=answer, rule_traces=rule_traces,
        )
        assert result["graded_by"] == trace_grade.SCHEMA
        step = result["steps"][0]["trace_grade"]
        return {
            row["rule"]: (row["expected"], row["got"])
            for row in step["results"]
        }, step["values"]

    matched, values = grade(case, labels_document)
    assert matched == {
        "R-CLASS@1": ("pass", "pass"),
        "R-FOLLOWUP@1": ("missing_information", "missing_information"),
    }
    assert any(row["fact"] == labelled and row["expected"] == value and row["right"] for row in values)
    missing = {**matched, "R-CLASS@1": ("missing_information", "pass")}
    assert grade(case)[0] == missing
    assert grade({**case, "case_id": "absent-fixture-case"}, labels_document)[0] == missing

    for labelled_case in labels_document["cases"].values():
        for name, label in labelled_case["labels"].items():
            for payload in seen:
                serialized = json.dumps(payload)
                assert name not in serialized
                assert label["value"] not in serialized


def test_dataset_label_preserves_a_planted_false_value():
    catalog = {"fixture_flag": {"type": "boolean", "availability": "case_data"}}
    fmap = {"facts": {"fixture_flag": {"from": "dataset_label"}}}
    assert facts.case_facts(fmap, catalog, {}, case_labels={"fixture_flag": {"value": False}}) == {
        "fixture_flag": False,
    }


def test_dataset_label_uses_compute_key_when_it_differs_from_fact_id():
    catalog = {"fixture_fact": {"type": "string", "availability": "case_data"}}
    fmap = {"facts": {"fixture_fact": {
        "status": "dataset_label",
        "compute": {"from": "dataset_label", "key": "fixture_label"},
    }}}
    case_labels = {
        "fixture_fact": {"value": "value under fact ID"},
        "fixture_label": {"value": "value under label key"},
    }
    assert facts.case_facts(fmap, catalog, {}, case_labels=case_labels) == {
        "fixture_fact": "value under label key",
    }


def test_dataset_label_uses_fact_id_when_compute_key_is_absent():
    catalog = {"fixture_fact": {"type": "string", "availability": "case_data"}}
    fmap = {"facts": {"fixture_fact": {
        "status": "dataset_label",
        "compute": {"from": "dataset_label"},
    }}}
    case_labels = {"fixture_fact": {"value": "value under fact ID"}}
    assert facts.case_facts(fmap, catalog, {}, case_labels=case_labels) == {
        "fixture_fact": "value under fact ID",
    }


def test_nb_f_missed_planted_finding_fails_the_truth_triggered_rule():
    assert zen_available()
    truth = "truth_fixture_review"
    recorded = "fixture_recorded"
    case = {"case_id": "fixture", "case_kind": "fixture", "records": {}}
    labels = {"cases": {"fixture": {"labels": {truth: {"value": True}}},
                        "control": {"labels": {truth: {"value": False}}}}}
    trigger = {"fact": truth, "op": "eq", "value": True}
    met = {"fact": recorded, "op": "eq", "value": True}
    rule = library.GradedRule("R-RECORD", 1, "", "case", "record", trigger, met, None, "", None,
                              facts=[truth, recorded], when=trigger)
    intake = SimpleNamespace(catalog={
        truth: {"type": "boolean", "availability": "case_data"},
        recorded: {"type": "boolean", "availability": "episode_evidence"},
    }, rules=[rule], many=frozenset(), derived={}, guidance={})
    fmap = {"facts": {truth: {"from": "dataset_label"},
                      recorded: {"from": "step_record", "step": "1", "path": "recorded"}}}
    plan = {"steps": [{"key": "1", "rules": [rule.key], "outcome": True,
                       "finding": {"rules": [], "otherwise": "Done"}}]}
    run_zen = service.zen_runner()

    batch = answers.CaseBatch([case, {**case, "case_id": "control"}])
    answers.evaluate(batch, intake, plan, fmap, run_zen, [], labels_document=labels)

    def grade(case_id, *, found):
        result = service.grade_episode(
            intake, plan, fmap, {**case, "case_id": case_id},
            {"1": {"finding": "Done", **({"recorded": True} if found else {})}},
            {}, run_zen, answer=batch.documents[case_id], rule_traces=[],
        )
        assert result["graded_by"] == trace_grade.SCHEMA
        return result["steps"][0].get("trace_grade", {}).get("episode_rules", [])

    assert [(row["rule"], row["status"], row["right"]) for row in grade("fixture", found=False)] == [
        (rule.key, "not_satisfied", False),
    ]
    assert [(row["rule"], row["status"], row["right"]) for row in grade("fixture", found=True)] == [
        (rule.key, "satisfied", True),
    ]
    control_rule, = batch.documents["control"]["rules"]
    assert control_rule["expected_result"] == "not_applicable"
    assert grade("control", found=False) == []
