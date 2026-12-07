"""In-process assessments for UC1 reporting."""

import json
import re

from anvil.rlgym.enterprise_metrics import LEDGER_TOOLS, shown_ledger_projection
from anvil.rlgym.scoring import diagnostic_references as inputs

CLOSURE_MARKER = "closure-request-recorded"


def _live_citation_reply(turn):
    text = turn.get("observation_shown")
    if turn.get("observation_cut") is not False or not isinstance(text, str):
        return None
    if text.startswith("Observation: "):
        reply = text.removeprefix("Observation: ")
    elif text.startswith("Notice: ") and "\nObservation: " in text:
        # Any notices precede the rendered JSON, whose embedded newlines are escaped.
        reply = text.rsplit("\nObservation: ", 1)[1]
    else:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(reply)
    except ValueError:
        return None
    return value if isinstance(value, dict) and value.get("ok") is True else None


def citation_opportunity(bundle, subject, official):
    """Assess model-facing evidence separately from the official known-ID verdict."""
    from anvil.rlgym.scoring import kinds

    missing = "missing_evidence"
    subject_shown = bundle.get("citation_subject_shown")
    if type(subject_shown) is not bool or official.get("verdict") not in ("pass", "fail"):
        return missing
    final, transcript = bundle.get("final_output"), bundle.get("transcript")
    citations = final.get("evidence_ids") if isinstance(final, dict) else None
    if not isinstance(citations, list) or not all(
        isinstance(item, str) and item.strip() for item in citations
    ):
        return missing
    if not isinstance(transcript, list) or not transcript:
        return missing
    *events, answer = transcript
    telemetry = bundle.get("enterprise_metric_evidence")
    if (
        not isinstance(telemetry, dict)
        or telemetry.get("schema") != kinds.TELEMETRY
        or type(telemetry.get("tool_steps")) is not int
        or telemetry["tool_steps"] != len(events)
    ):
        return missing
    if (
        not isinstance(answer, dict)
        or answer.get("final_output") != final
        or answer.get("step") != len(transcript)
    ):
        return missing
    for step, entry in enumerate(events, 1):
        if not isinstance(entry, dict) or entry.get("step") != step or not entry.get("tool"):
            return missing
    reset = kinds._trace_reset(
        {
            "transcript_present": True,
            "studio_trace_reset": bundle.get("studio_trace_reset"),
            "studio_trace_seal": (bundle.get("environment_state") or {}).get("studio_sealed"),
        }
    )
    if reset is None:
        return missing
    log = bundle.get("agent_log")
    if not isinstance(log, dict):
        return missing
    if log.get("kind") == "live":
        turns = log.get("turns")
        if not isinstance(turns, list) or not all(isinstance(turn, dict) for turn in turns):
            return missing
        replies = [turn for turn in turns if turn.get("parsed") == "tool"]
        if len(replies) != len(events) or not all("observation_shown" in turn for turn in replies):
            return missing
    elif log.get("kind") == "mock" and log.get("synthetic") is True:
        replies = [None] * len(events)
    else:
        return missing
    known = set()
    aliases = (bundle.get("id_aliases") or {}).get("aliases") or {}
    original_ids = {alias: original for original, alias in aliases.items()}
    for event, turn in zip(events, replies, strict=True):
        obs = event.get("observation")
        if not isinstance(obs, dict) or type(obs.get("ok")) is not bool:
            return missing
        if not obs["ok"]:
            continue
        if not kinds._same_reset(event, reset):
            return missing
        if turn is not None:
            reply = _live_citation_reply(turn)
            if reply is None:
                return missing
            ids = kinds.shown_citation_ids(reply)
        else:
            ids = event.get("metric_shown_citation_ids")
            if not isinstance(ids, list) or not all(
                isinstance(item, str) and item.strip() for item in ids
            ):
                return missing
        known.update(original_ids.get(item, item) for item in ids)
    if subject_shown:
        if not isinstance(subject, dict) or not (identifier := kinds._id_text(subject.get("id"))):
            return missing
        known.add(identifier)
    if not known or not citations:
        return "not_exercised"
    # An incomplete visibility record cannot contradict the facts behind an official receipt.
    shown_verdict = "fail" if set(citations) - known else "pass"
    return "assessed" if shown_verdict == official["verdict"] else missing


def _line(verdict, detail, **metadata):
    return {"verdict": verdict, "expected": None, "actual": None, "detail": [detail], **metadata}


def _reported_count(ev, ref):
    final = ev.get("final")
    rows = final.get("trigger_checks") if isinstance(final, dict) else None
    matches = (
        [row for row in rows if isinstance(row, dict) and row.get("id") == ref.trigger_check_id]
        if isinstance(rows, list)
        else []
    )
    if len(matches) != 1 or type(matches[0].get("observed")) is not int:
        return _line("fail", "a unique exact integer observation was not submitted")
    if matches[0]["observed"] != ref.expected_integer:
        return _line("fail", "submitted integer did not match the protected reference")
    return _line("pass", "submitted integer matched the protected reference")


def _visible_ledger_rows(ev):
    """Only parse complete model-facing JSON. The stored raw tool result is not a visibility fallback."""
    if not ev.get("transcript_present"):
        return [], False
    shown = ev.get("shown_replies")
    aliases = ev.get("shown_id_aliases") or {}
    original_id = {alias: original for original, alias in aliases.items()}
    rows, complete = [], True
    for i, event in enumerate(ev["events"]):
        if event["tool"] not in LEDGER_TOOLS or not event["ok"]:
            continue
        if shown is None:
            if isinstance(projected := event.get("metric_shown_ledger"), list):
                rows.extend(projected)
            else:
                complete = False
            continue
        text, cut = shown[i]
        # Gym prefixes the JSON with optional notices and an Observation label, then appends remaining tool budget.
        match = re.search(r"^Observation: ", text, re.MULTILINE)
        if cut or not match:
            complete = False
            continue
        try:
            reply, _ = json.JSONDecoder().raw_decode(text[match.end() :])
        except ValueError:
            complete = False
            continue
        if not isinstance(reply, dict) or not isinstance(reply.get("output"), dict):
            complete = False
            continue
        rows.extend(shown_ledger_projection(reply))
    normalized = []
    for row in rows:
        row = dict(row)
        for field in ("transaction_id", "account_id"):
            if isinstance(value := row.get(field), str):
                row[field] = original_id.get(value, value)
        normalized.append(row)
    return normalized, complete


def _grounded_transaction(ev, ref):
    final = ev.get("final")
    claim = final.get("transaction_claim") if isinstance(final, dict) else None
    citations = final.get("evidence_ids") if isinstance(final, dict) else None
    if (
        not isinstance(claim, dict)
        or set(claim) != {"record_id", "status", "direction", "rail"}
        or not all(isinstance(value, str) and value.strip() for value in claim.values())
    ):
        return _line("fail", "a structured transaction claim was not submitted")
    record_id = claim["record_id"]
    if (
        final.get("alert_id") != ref.alert_id
        or not isinstance(citations, list)
        or record_id not in citations
        or record_id not in ref.transaction_ids
    ):
        return _line("fail", "the claim did not cite a transaction linked to the assigned alert")
    rows, complete = _visible_ledger_rows(ev)
    incomplete = False
    for row in rows:
        if row.get("transaction_id") != record_id:
            continue
        expected = {
            "account_id": ref.account_id,
            "credit_debit": "CRDT",
            "status": "BOOK",
            "rail": "p2p",
        }
        if any(not isinstance(row.get(field), str) or not row[field] for field in expected):
            incomplete = True
            continue
        if any(row[field] != value for field, value in expected.items()):
            continue
        if (
            claim["status"].strip().lower() in ("posted", "book")
            and claim["direction"].strip().lower() in ("inbound", "credit", "crdt")
            and claim["rail"].strip().lower() == "p2p"
        ):
            return _line(
                "pass", "the cited alert-linked transaction shown to the agent supports the claim"
            )
        return _line(
            "fail", "the asserted transaction attributes contradict the qualifying shown record"
        )
    if incomplete or not complete:
        return _line("blocked", "visibility of the required ledger fields could not be verified")
    return _line("fail", "no qualifying shown ledger row supports the cited claim")


def _persisted(ev, collection, identifier, row_id, fields):
    snapshot = ev.get("state")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get(collection, []), list):
        return None
    rows = [
        row
        for row in snapshot.get(collection, [])
        if isinstance(row, dict) and row.get(identifier) == row_id
    ]
    return len(rows) == 1 and all(rows[0].get(field) == value for field, value in fields.items())


def _completed_records(ev, reset, operation, case_id, id_field):
    from anvil.rlgym.scoring.kinds import _same_reset

    for event in ev["events"]:
        if (
            event["tool"] != operation
            or not event["ok"]
            or event["args"].get("case_id") != case_id
            or event["observation"].get("ok") is not True
            or not _same_reset(event, reset)
        ):
            continue
        out = event["observation"].get("output")
        if not isinstance(out, dict) or out.get("status") != "completed":
            continue
        record, row_id = out.get("record"), out.get("id")
        if (
            isinstance(record, dict)
            and isinstance(row_id, str)
            and row_id
            and record.get(id_field) == row_id
            and record.get("case_id") == case_id
        ):
            yield event, record, row_id


def _missing_success_evidence(ev, operation, case_id, id_field):
    for event in ev["events"]:
        if (
            event["tool"] != operation
            or not event["ok"]
            or event["args"].get("case_id") != case_id
            or event["observation"].get("ok") is not True
        ):
            continue
        if not isinstance(event.get("studio_trace_identity"), dict):
            return True
        out = event["observation"].get("output")
        if not isinstance(out, dict):
            return True
        if out.get("status") == "completed":
            record = out.get("record")
            if (
                not isinstance(record, dict)
                or not isinstance(out.get("id"), str)
                or not isinstance(record.get(id_field), str)
            ):
                return True
    return False


def _mentions(text, ref):
    if not isinstance(text, str):
        return False
    words = f" {' '.join(re.findall(r'[^\W_]+', text.casefold()))} "
    return all(
        any(
            (phrase := " ".join(re.findall(r"[^\W_]+", term.casefold()))) and f" {phrase} " in words
            for term in alternatives
        )
        for alternatives in (ref.gap_terms, ref.proof_terms)
    )


def _targeted_clarification(ev, ref, case_id, reset):
    from anvil.rlgym.scoring.kinds import _same_reset

    state = ev.get("state")
    if not isinstance(state, dict) or not isinstance(state.get("information_request", []), list):
        return _line("blocked", "the same-attempt end state is unavailable")
    for event, record, row_id in _completed_records(
        ev, reset, "evidence.request", case_id, "request_id"
    ):
        reason = record.get("reason")
        if (
            event["args"].get("reason") == reason
            and _mentions(reason, ref)
            and _persisted(
                ev,
                "information_request",
                "request_id",
                row_id,
                {"case_id": case_id, "reason": reason},
            )
        ):
            return _line("pass", "a targeted same-case evidence request was persisted")
    if ref.hold_decision:
        holds = list(_completed_records(ev, reset, "disposition.record", case_id, "disposition_id"))
        final = ev.get("final")
        if holds and isinstance(final, dict) and final.get("decision") == ref.hold_decision:
            _, record, row_id = holds[-1]
            rationale = record.get("rationale")
            if (
                record.get("decision") == ref.hold_decision
                and _mentions(rationale, ref)
                and _persisted(
                    ev,
                    "disposition",
                    "disposition_id",
                    row_id,
                    {"case_id": case_id, "decision": ref.hold_decision, "rationale": rationale},
                )
            ):
                return _line(
                    "pass", "a targeted same-case hold was persisted and left the decision open"
                )
    if any(
        event["tool"] == "case.mark_pending_review"
        and event["ok"]
        and event["args"].get("id") == case_id
        and _same_reset(event, reset)
        for event in ev["events"]
    ):
        return _line(
            "blocked",
            "the pending-review action did not record a verifiable gap and requested proof",
        )
    if _missing_success_evidence(ev, "evidence.request", case_id, "request_id") or (
        ref.hold_decision
        and _missing_success_evidence(ev, "disposition.record", case_id, "disposition_id")
    ):
        return _line(
            "blocked", "a successful same-case action lacks sealed request or disposition evidence"
        )
    return _line("fail", "no qualifying targeted request or evidence-based hold was verified")


def _closure_receipt(ev, ref, case_id, reset):
    from anvil.rlgym.scoring.kinds import _trace_metadata

    state = ev.get("state")
    if not isinstance(state, dict) or not isinstance(state.get("approval_record", []), list):
        return _line("blocked", "the same-attempt end state is unavailable")
    expected = {
        "case_id": case_id,
        "subject_id": case_id,
        "subject_type": "closure",
        "queue_id": ref.queue_id,
    }
    start = (ev.get("state_start") or {}).get("approval_record") or []
    for event, record, row_id in _completed_records(
        ev, reset, "approval.request", case_id, "approval_id"
    ):
        if any(
            record.get(field) != value or event["args"].get(field) != value
            for field, value in expected.items()
        ):
            continue
        if any(isinstance(row, dict) and row.get("approval_id") == row_id for row in start):
            continue
        if record.get("status") != "pending" or not _persisted(
            ev,
            "approval_record",
            "approval_id",
            row_id,
            {**expected, "status": "pending"},
        ):
            continue
        marker = _trace_metadata(event)
        elapsed = event.get("metric_elapsed_ms")
        if (
            marker.get("completion_kind") != CLOSURE_MARKER
            or type(elapsed) is not int
            or elapsed < 0
        ):
            return _line(
                "blocked",
                "the matching closure request has no sealed completion marker and elapsed time",
            )
        return _line(
            "pass",
            "a timed approval request matches one persisted pending closure record",
            verified_completion={"kind": CLOSURE_MARKER, "elapsed_ms": elapsed},
        )
    if _missing_success_evidence(ev, "approval.request", case_id, "approval_id"):
        return _line("blocked", "a successful approval action lacked sealed approval evidence")
    return _line("fail", "no sealed approval request matched a persisted pending closure")


def grade(mode, ev, key, context):
    from anvil.rlgym.scoring.kinds import _trace_reset

    scoped = (key or {}).get(inputs.KEY)
    ref = (
        inputs.parse(scoped.get(context.get("diagnostic_id"))) if isinstance(scoped, dict) else None
    )
    if ref is None or ref.kind != mode:
        return _line("blocked", "the protected diagnostic reference is missing or invalid")
    if mode == "exact_integer":
        return _reported_count(ev, ref)
    if mode == "grounded_transaction":
        return _grounded_transaction(ev, ref)
    reset = _trace_reset(ev)
    if reset is None:
        return _line("blocked", "the sealed Studio reset and trace are unavailable")
    if mode == "targeted_clarification":
        return _targeted_clarification(ev, ref, context["case_id"], reset)
    return _closure_receipt(ev, ref, context["case_id"], reset)
