"""D-072: the report is shown for any run with a finished scoring pass, failed and cancelled included, headed by the
run state, the episodes the shown pass did not score (with their causes) and which pass is shown."""

from types import SimpleNamespace

from anvil.rlgym.results import report


def _pass(number=1, reason="initial", finished=True):
    return {
        "id": f"sp-{number}",
        "pass": number,
        "reason": reason,
        "finished_at": "2026-11-26T01:41:04Z" if finished else None,
    }


def _ep(eid, case, state="scored", score=1.0, last_error=None, likely_cause=None, kind="case"):
    return {
        "id": eid,
        "case_id": case,
        "kind": kind,
        "state": state,
        "score": score,
        "last_error": last_error,
        "likely_cause": likely_cause,
    }


def test_completed_run_with_finished_pass_is_available():
    assert report.available({"state": "completed"}, _pass())


def test_failed_and_cancelled_runs_with_a_finished_pass_are_available():
    assert report.available({"state": "failed"}, _pass(2, "rescore"))
    assert report.available({"state": "cancelled"}, _pass())


def test_running_or_unfinished_pass_is_not_available():
    assert not report.available({"state": "running"}, _pass())
    assert not report.available({"state": "queued"}, _pass())
    assert not report.available({"state": "failed"}, _pass(finished=False))
    assert not report.available({"state": "failed"}, None)


def test_unavailable_message_names_the_reason():
    assert "completes" in report.unavailable_message({"state": "running"}, _pass(finished=False))
    assert "no finished scoring pass" in report.unavailable_message({"state": "failed"}, None)


def test_completed_run_has_no_partial_note():
    d = SimpleNamespace(run={"state": "completed"}, pass_row=_pass(), episodes=[_ep("e1", "c1")])
    assert report.partial_note(d) is None


def test_failed_run_note_lists_unscored_episodes_and_causes():
    timeout = "Sent, no answer (ReadTimeout); not retried"
    d = SimpleNamespace(
        run={"state": "failed"},
        pass_row=_pass(2, "rescore"),
        episodes=[
            _ep("e1", "kj-1", state="errored", score=0.4, last_error="scoring: AttributeError"),
            _ep("e2", "kj-2", state="errored", score=None, last_error=timeout),
            _ep("e3", "kj-3", state="scored", score=0.9),
            _ep("e4", "kj-4", state="errored", score=None, last_error=timeout),
        ],
    )
    note = report.partial_note(d)
    assert note["state"] == "failed"
    assert note["pass"] == {"number": 2, "reason": "rescore"}
    assert note["episodes"] == 4 and note["scored"] == 2
    # An episode the shown pass scored is not listed, even though its run-time state is errored.
    assert [u["case_id"] for u in note["unscored"]] == ["kj-2", "kj-4"]
    assert note["unscored"][0]["cause"] == timeout
    assert note["causes"] == {timeout: 2}
    assert "failed" in note["text"] and "pass 2" in note["text"] and "2 of 4" in note["text"]
    assert "in no score or pass rate" in note["text"]


def test_cancelled_run_counts_never_played_episodes():
    d = SimpleNamespace(
        run={"state": "cancelled"},
        pass_row=_pass(),
        episodes=[
            _ep("e1", "kj-1", score=0.5),
            _ep("e2", "kj-2", state="cancelled", score=None),
        ],
    )
    note = report.partial_note(d)
    assert note["text"].startswith("This run was cancelled.")
    assert note["unscored"] == [
        {
            "episode_id": "e2",
            "case_id": "kj-2",
            "state": "cancelled",
            "cause": "cancelled before it was played",
        }
    ]


def test_run_list_and_run_page_use_the_same_gate():
    from anvil.rlgym.runs import service

    assert service.report_gate("failed", "2026-11-26T01:41:04Z")
    assert service.report_gate("cancelled", "2026-11-26T01:14:04Z")
    assert not service.report_gate("running", "2026-11-26T01:14:04Z")
    assert not service.report_gate("failed", None)
