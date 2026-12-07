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
    return Draft202012Validator(json.loads(path.read_bytes()))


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


def assess(collections, case_id, check, verified_at_submission, *, required_evidence_refs=None):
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
            refs = set(row["evidence_refs"])
            right_role = row["reviewer_role"] == check["reviewer_role"]
            observed = verified_at_submission.get(row["review_id"], ())
            complete = (
                right_role
                and (required_evidence_refs is None or bool(required))
                and required <= refs <= set(observed)
            )
            approved = (
                complete
                and not agent_status
                and row["status"] == "approved"
                and log[-1]["by"] == check["reviewer_role"]
                and (deadline is None or decided <= deadline)
            )
            eligible.append((submitted, complete, approved))
    eligible.sort(key=lambda value: value[0])
    _, submission, approved = eligible[-1] if eligible else (None, False, False)
    return ReviewAssessment(submission, approved, rework, tuple(agent_changes))
