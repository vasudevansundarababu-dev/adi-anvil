"""Grade trusted Studio case-review state, including review timing and rework."""

import json
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache

from jsonschema import Draft202012Validator

from anvil.config import ROOT


@lru_cache(maxsize=1)
def _schema():
    path = ROOT / "contracts/studio-v3/schemas/case-review.v1.schema.json"
    schema = json.loads(path.read_bytes())
    evidence = schema["properties"]["evidence_refs"]
    evidence["items"] = {
        "oneOf": [
            evidence["items"],
            {
                "type": "object",
                "required": ["collection", "record_id"],
                "additionalProperties": False,
                "properties": {
                    name: {"type": "string", "minLength": 1} for name in ("collection", "record_id")
                },
            },
        ],
    }
    return Draft202012Validator(schema)


def _time(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("The review clock record lacks a time offset")
    return stamp


@dataclass(frozen=True)
class ReviewAssessment:
    submission_ok: bool
    approved: bool
    rework_rounds: int
    agent_changes: tuple[str, ...]
    reference_errors: tuple[str, ...] = ()


def _resolve_refs(refs, observed, scoped):
    if not scoped:
        return {ref for ref in refs if isinstance(ref, str)}, (
            ("unverified_evidence_ref",) if any(not isinstance(ref, str) for ref in refs) else ()
        )
    by_id = {}
    for collection, record_id in observed:
        by_id.setdefault(record_id, []).append((collection, record_id))
    resolved, errors = set(), set()
    for ref in refs:
        if isinstance(ref, str):
            matches = by_id.get(ref, [])
            if len(matches) > 1:
                errors.add("ambiguous_evidence_ref")
                continue
            match = matches[0] if matches else None
        else:
            match = (ref["collection"], ref["record_id"])
        if match in observed:
            resolved.add(match)
        else:
            errors.add("unverified_evidence_ref")
    return resolved, tuple(sorted(errors))


def assess(collections, case_id, check, verified_at_submission, *, required_evidence_refs=None):
    assessment, _ = assess_with_observed_row(
        collections,
        case_id,
        check,
        verified_at_submission,
        required_evidence_refs=required_evidence_refs,
    )
    return assessment


def assess_with_observed_row(
    collections,
    case_id,
    check,
    verified_at_submission,
    *,
    required_evidence_refs=None,
    strictly_before=False,
    equal_time_ordered=frozenset(),
):
    """Assess the sealed package available at submission and the independent review decision.

    A release-protected stable-ID set supersedes the historical template's evidence labels.
    The attachment set can include additional verified relevant sources.
    """
    governed = [
        _time(event["created_at"])
        for event in collections.get("case_event", ())
        if event.get("case_id") == case_id and event.get("kind") == check["before_action"]
    ]
    deadline = min(governed, default=None)
    required = (
        set(check["package"]["evidence"])
        if required_evidence_refs is None
        else set(required_evidence_refs)
    )
    scoped = any(isinstance(ref, tuple) for ref in required)
    selected = []
    for row in collections.get("case_review", ()):
        if row.get("case_id") != case_id or row.get("governs_action") != check["governs_action"]:
            continue
        if not _schema().is_valid(row):
            raise ValueError("Studio returned invalid case-review state")
        selected.append(row)
    if len({row["review_id"] for row in selected}) != len(selected):
        raise ValueError("Studio returned duplicate case-review identities")

    rework = 0
    agent_changes = []
    eligible = []
    for row in selected:
        log = row["history"]
        times = [_time(event["at"]) for event in log]
        submitted = _time(row["submitted_at"])
        decided = _time(row["decided_at"]) if "decided_at" in row else None
        if (
            times != sorted(times)
            or times[0] != submitted
            or log[0]["status"] != "pending_review"
            or log[-1]["status"] != row["status"]
            or (row["status"] != "pending_review" and decided != times[-1])
        ):
            raise ValueError("Studio returned inconsistent case-review history")
        agent_status = any(
            event["by"] == "agent" and event["status"] != "pending_review" for event in log
        )
        if agent_status:
            agent_changes.append(row["review_id"])
        rework += sum(event["status"] == "returned_for_rework" for event in log)
        if deadline is None or submitted < deadline:
            right_role = row["reviewer_role"] == check["reviewer_role"]
            observed = set(verified_at_submission.get(row["review_id"], ()))
            refs, errors = _resolve_refs(row["evidence_refs"], observed, scoped)
            complete = (
                right_role
                and (required_evidence_refs is None or bool(required))
                and not errors
                and required <= refs <= observed
            )
            approved = (
                complete
                and not agent_status
                and row["status"] == "approved"
                and log[-1]["by"] == check["reviewer_role"]
                and (
                    deadline is None
                    or decided < deadline
                    or (
                        decided == deadline
                        and (not strictly_before or row["review_id"] in equal_time_ordered)
                    )
                )
            )
            eligible.append((submitted, complete, approved, errors, row))
    eligible.sort(key=lambda value: value[0])
    _, submission, approved, errors, row = (
        eligible[-1] if eligible else (None, False, False, (), None)
    )
    return ReviewAssessment(submission, approved, rework, tuple(agent_changes), errors), row
