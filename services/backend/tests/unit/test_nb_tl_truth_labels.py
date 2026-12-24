import json
from types import SimpleNamespace
from unittest.mock import Mock

from zen_grading_fixture import zen_available

from anvil.rlgym.suite_runs import episode
from anvil.rlgym.zen_grading import facts, library, service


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
                           {"fact": labelled, "op": "eq", "value": value}, None, "", None),
        library.GradedRule("R-FOLLOWUP", 1, "R-FOLLOWUP", "case", "case", None,
                           {"fact": unlabelled, "op": "eq", "value": "fixture-private-lilac"}, None, "", None),
    ]
    plan = {"steps": [{"key": "1", "name": "Read", "rules": [rule.key for rule in rules],
                       "finding": {"rules": [], "otherwise": "Read"}, "outcome": True}]}
    intake = SimpleNamespace(catalog=catalog, rules=rules, many=frozenset(), derived={})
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

    def grade(current_case, **grading_args):
        result = service.grade_episode(
            intake, plan, fmap, current_case, service.step_records(trace), trace, run_zen, **grading_args,
        )
        return {key: rule["status"] for key, rule in result["expected"]["rules"].items()}

    assert grade(case, labels_document=labels_document) == {
        "R-CLASS@1": "satisfied", "R-FOLLOWUP@1": "missing_information",
    }
    missing = {"R-CLASS@1": "missing_information", "R-FOLLOWUP@1": "missing_information"}
    assert grade(case) == missing
    assert grade({**case, "case_id": "absent-fixture-case"}, labels_document=labels_document) == missing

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
    rule = library.GradedRule("R-RECORD", 1, "", "case", "record", trigger, met, None, "", None, when=trigger)
    intake = SimpleNamespace(catalog={
        truth: {"type": "boolean", "availability": "case_data"},
        recorded: {"type": "boolean", "availability": "episode_evidence"},
    }, rules=[rule], many=frozenset(), derived={})
    fmap = {"facts": {truth: {"from": "dataset_label"},
                      recorded: {"from": "step_record", "step": "1", "path": "recorded"}}}
    plan = {"steps": [{"key": "1", "rules": [rule.key], "outcome": True,
                       "finding": {"rules": [], "otherwise": "Done"}}]}
    run_zen = service.zen_runner()

    def grade(case_id, *, found):
        return service.grade_episode(
            intake, plan, fmap, {**case, "case_id": case_id},
            {"1": {"finding": "Done", **({"recorded": True} if found else {})}},
            {}, run_zen, labels_document=labels,
        )

    missed = grade("fixture", found=False)
    assert missed["expected"]["rules"][rule.key]["status"] == "not_satisfied"
    assert grade("fixture", found=True)["expected"]["rules"][rule.key]["status"] == "satisfied"
    assert grade("control", found=False)["expected"]["rules"][rule.key]["status"] == "not_applicable"
