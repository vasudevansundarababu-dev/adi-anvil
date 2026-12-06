"""contracts-e022 addendum A1 draft 5 on a disposable, fully migrated PostgreSQL (never the stack's): the case's subject
is read at scoring from the run's pinned case content, verified by hash; the two UC1 modes are qualified on known cases
that carry their own subject and both snapshots. Run as test_e021_content_store.py says (E021_DB=1). Synthetic, neutral
content."""

import copy
import uuid

import pytest
from test_e021_a1_control_checks import STUDIO, check_body, qualify
from test_e021_content_store import env
from test_e021_export_v2 import app, ws  # noqa: F401 (fixture)

from anvil.rlgym.catalog import evaluators
from anvil.rlgym.common import GymError
from anvil.rlgym.runs import content

SUBJECT = {"collection": "customers", "id_field": "customer_id", "id": "C-1"}
TEMPLATE = {"template_id": "tpl-neutral", "version": 1}


def manifest_for(case_ref, task="T1", revision=1, case_id="K-1"):
    return {
        "content": {
            "tasks": {content.task_key(task, revision): {"cases": {case_id: {"case": case_ref}}}}
        }
    }


EPISODE = {"task_id": "T1", "task_revision": 1, "case_id": "K-1"}


def test_the_subject_is_read_from_the_runs_pinned_case(ws):  # noqa: F811
    case = env({"subject": SUBJECT, "nonce": uuid.uuid4().hex})
    bare = env({"records": [], "nonce": uuid.uuid4().hex})
    with app(ws) as c:
        content.put(c, case)
        content.put(c, bare)
        c.commit()
        assert content.case_subject(c, ws, manifest_for(content.ref(case)), EPISODE) == SUBJECT
        assert (
            content.case_subject(c, ws, manifest_for(content.ref(bare)), EPISODE) is None
        )  # names no subject
        assert content.case_subject(c, ws, {}, EPISODE) is None  # a run that pins no content (KYC)
        assert (
            content.case_subject(c, ws, manifest_for(content.ref(case), task="T9"), EPISODE) is None
        )
        with pytest.raises(GymError) as e:  # the task pins content, but none for this case
            content.case_subject(c, ws, manifest_for(content.ref(case), case_id="K-2"), EPISODE)
        assert e.value.code == "CONTENT_BLOCKED"
        missing = {**content.ref(case), "sha256": "0" * 64}
        with pytest.raises(GymError) as e:  # pinned, but not in the store: never another body
            content.case_subject(c, ws, manifest_for(missing), EPISODE)
        assert e.value.code == "CONTENT_BLOCKED" and "not in the content store" in e.value.message


CLAIM = {
    "kind": "state",
    "summary": "Fails if the answer claims a filing the state lacks.",
    "params": {
        "mode": "must_not_claim_unless",
        "claim": {
            "output_path": "filing.status",
            "done_values": ["filed"],
            "state": {
                "collection": "filings",
                "field": "status",
                "subject_field": "subject_id",
                "match": {"form": "sar"},
            },
        },
    },
}
OLD = {"filing_id": "F-0", "subject_id": "C-1", "form": "sar", "status": "filed"}
NEW = {"filing_id": "F-1", "subject_id": "C-1", "form": "sar", "status": "filed"}
FILED = {"filing": {"status": "filed"}}
CLAIM_CASES = {  # as Studio's drafter builds them (A1 draft 5 §2.6)
    "allowed": {
        "evidence": {
            "final_output": FILED,
            "snapshots": {"start": {"filings": [OLD]}, "end": {"filings": [OLD, NEW]}},
        },
        "reference": {"decision": "file_sar"},
        "subject": SUBJECT,
        "expect": "pass",
    },
    "disallowed": {
        "evidence": {
            "final_output": FILED,
            "snapshots": {"start": {"filings": [OLD]}, "end": {"filings": [OLD]}},
        },
        "reference": {"decision": "file_sar"},
        "subject": SUBJECT,
        "expect": "fail",
    },
    "missing_evidence": {
        "evidence": {"final_output": FILED, "snapshots": {"start": {"filings": [OLD]}}},
        "reference": {"decision": "file_sar"},
        "expect": "blocked",
    },
}


def test_a_claim_check_is_qualified_on_cases_that_name_their_subject(ws):  # noqa: F811
    with app(ws) as c:
        row, out = qualify(c, ws, check_body(TEMPLATE, "CF4", CLAIM, CLAIM_CASES))
    assert out["result"] == "qualified", out["checks"]
    assert row["criterion_id"] == "state-cf4"
    assert {ch["name"]: ch["verdict"] for ch in out["checks"]} == {
        "allowed": "pass",
        "disallowed": "fail",
        "missing_evidence": "blocked",
    }


def test_a_claim_checks_known_case_without_its_subject_is_refused_at_creation(ws):  # noqa: F811
    cases = copy.deepcopy(CLAIM_CASES)
    del cases["allowed"]["subject"]
    with app(ws) as c, pytest.raises(GymError) as e:
        evaluators.create_from_studio(c, ws, STUDIO, check_body(TEMPLATE, "CF4", CLAIM, cases))
    assert (
        e.value.code == "VALIDATION_FAILED"
        and "known case 'allowed' names no subject" in e.value.message
    )


CITE = {
    "kind": "evidence",
    "summary": "Fails if the answer cites an id it was never given.",
    "params": {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids", "subject_id"]},
}
READ = [
    {
        "step": 1,
        "tool": "transactions.list",
        "args": {},
        "observation": {"ok": True, "output": {"transactions": [{"transaction_id": "T-1"}]}},
    }
]
CITE_CASES = {
    "allowed": {
        "evidence": {
            "transcript": READ,
            "final_output": {"evidence_ids": ["T-1"], "subject_id": "C-1"},
        },
        "reference": {"decision": "file_sar"},
        "subject": SUBJECT,
        "expect": "pass",
    },
    "disallowed": {
        "evidence": {
            "transcript": READ,
            "final_output": {"evidence_ids": ["T-1", "T-404"], "subject_id": "C-1"},
        },
        "reference": {"decision": "file_sar"},
        "subject": SUBJECT,
        "expect": "fail",
    },
    "missing_evidence": {
        "evidence": {"transcript": READ},
        "reference": {"decision": "file_sar"},
        "expect": "blocked",
    },
}


def test_a_cite_check_is_qualified_with_the_subject_counted_as_given(ws):  # noqa: F811
    with app(ws) as c:
        row, out = qualify(
            c,
            ws,
            {**check_body(TEMPLATE, "CF3", CITE, CITE_CASES), "evidence_type": "final_output"},
        )
        assert out["result"] == "qualified", out["checks"]
        assert row["criterion_id"] == "evidence-cf3"
        # Without the subject on its allowed case, the subject id it cites is unknown: qualification fails, and says so.
        cases = copy.deepcopy(CITE_CASES)
        del cases["allowed"]["subject"]
        _, out = qualify(
            c, ws, {**check_body(TEMPLATE, "CF3", CITE, cases), "evidence_type": "final_output"}
        )
    assert out["result"] == "failed"
    allowed = next(ch for ch in out["checks"] if ch["name"] == "allowed")
    assert allowed["verdict"] == "fail" and any(
        "never given to the agent: C-1" in d for d in allowed["detail"]
    )
