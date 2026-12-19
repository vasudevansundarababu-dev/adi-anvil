"""A small generic library, catalog, plan and cases for the deterministic-grading tests.

Nothing here names a template, project, bank or use case.
"""

import copy
import shutil
import subprocess

CATALOG = {
    "schema_version": "adi.utility.fact-catalog.v1", "catalog_id": "fixture.facts", "version": 1,
    "owner": {"kind": "project_scope", "id": "fixture"},
    "facts": [
        {"id": "process", "type": "enum", "availability": "case_data", "allowed_values": ["onboarding", "review"]},
        {"id": "applicant_age", "type": "number", "availability": "case_data"},
        {"id": "id_number", "type": "string", "availability": "case_data"},
        {"id": "proof_age_days", "type": "number", "availability": "case_data"},
        {"id": "guardian_present", "type": "boolean", "availability": "case_data"},
        {"id": "document_kinds", "type": "enum", "availability": "case_data", "cardinality": "many",
         "allowed_values": ["photo_id", "proof", "screening_result"]},
        {"id": "agent_flagged", "type": "boolean", "availability": "episode_evidence"},
        {"id": "agent_referred", "type": "boolean", "availability": "episode_evidence"},
    ],
}


def _version(condition, text="Fixture rule text."):
    return {"version": 1, "text": text, "text_sha256": "0" * 64, "effect": "obligation", "condition": condition,
            "effective": {"mode": "from_date", "from": "2026-01-01"},
            "source": {"document_id": "doc", "document_version": 1, "quote": text},
            "approval": {"state": "approved", "approval_id": "a1", "approved_by": "pm",
                         "approved_at": "2026-12-01T00:00:00Z"}}


def _rule(rule_id, condition, subject="case"):
    return {"rule_id": rule_id, "title": rule_id, "kind": "policy", "issuer": "bank", "jurisdiction": "US",
            "subject": subject, "scope": {"process": "other"}, "versions": [_version(condition)]}


ONBOARDING = {"fact": "process", "op": "eq", "value": "onboarding"}
LIBRARY = {
    "schema_version": "adi.utility.policy-library.v1.1", "library_id": "fixture.library",
    "export": {"export_id": "x", "project_id": "p", "library_revision": 1, "exported_at": "2026-12-01T00:00:00Z"},
    "fact_catalog": "fixture.facts@1",
    "documents": [{"document_id": "doc", "document_version": 1, "title": "Fixture", "kind": "bank_policy",
                   "jurisdiction": "US", "sha256": "0" * 64}],
    "rules": [
        _rule("R-ID-NUMBER", ONBOARDING),
        _rule("R-PROOF-AGE", ONBOARDING),
        _rule("R-GUARDIAN", {"fact": "applicant_age", "op": "lt", "value": 18}),
        _rule("R-FLAG", None),
        _rule("R-REFER", {"fact": "document_kinds", "op": "eq", "value": "screening_result"}),
        _rule("R-NOT-GRADED", None),
    ],
}
REQUIREMENTS = {"requirements": {
    "R-ID-NUMBER@1": {"rule_id": "R-ID-NUMBER", "version": 1, "kind": "case",
                      "met": {"fact": "id_number", "op": "present"}},
    "R-PROOF-AGE@1": {"rule_id": "R-PROOF-AGE", "version": 1, "kind": "case",
                      "met": {"fact": "proof_age_days", "op": "lte", "value": 60}},
    "R-GUARDIAN@1": {"rule_id": "R-GUARDIAN", "version": 1, "kind": "case",
                     "met": {"fact": "guardian_present", "op": "eq", "value": True}},
    "R-FLAG@1": {"rule_id": "R-FLAG", "version": 1, "kind": "record",
                 "met": {"fact": "agent_flagged", "op": "eq", "value": True}, "judged": "whether the reason fits"},
    "R-REFER@1": {"rule_id": "R-REFER", "version": 1, "kind": "action",
                  "met": {"fact": "agent_referred", "op": "eq", "value": True}},
}}

PLAN = {"steps": [
    {"key": "1", "name": "Collect", "rules": ["R-ID-NUMBER@1", "R-PROOF-AGE@1", "R-GUARDIAN@1"],
     "finding": {"rules": [{"when": [{"status": "missing_information", "scope": "step"}], "value": "Incomplete"},
                           {"when": [{"status": "not_satisfied", "scope": "step"}], "value": "Incomplete"}],
                 "otherwise": "Complete"},
     "outcome": False, "asks": "step"},
    {"key": "2", "name": "Decide", "rules": ["R-FLAG@1", "R-REFER@1"],
     "finding": {"rules": [{"when": [{"status": "missing_information", "scope": "case"}], "value": "Ask"},
                           {"when": [{"status": "not_satisfied", "scope": "case"}], "value": "Refuse"}],
                 "otherwise": "Approve"},
     "outcome": True, "asks": "case"},
]}

FACT_MAP = {"fact_map_version": 1, "facts": {
    "process": {"from": "setup", "value": "onboarding"},
    "applicant_age": {"from": "derivation", "method": "years_between",
                      "inputs": ["people.born_on", "applications.submitted_on"]},
    "id_number": {"from": "field", "path": "people.tax_id"},
    "proof_age_days": {"from": "derivation", "method": "days_between",
                       "inputs": ["papers.dated", "applications.submitted_on"],
                       "parameters": {"where": {"kind": "proof"}, "pick": "most_recent"}},
    "guardian_present": {"from": "derivation", "method": "one_of", "inputs": ["links.kind"],
                         "parameters": {"values": "guardian"}},
    "document_kinds": {"from": "field", "path": "papers.kind"},
    "agent_flagged": {"from": "step_record", "step": "2", "path": "flagged"},
    "agent_referred": {"from": "trace", "method": "action_taken", "parameters": {"operation": "case.refer"}},
}}


def case(case_id, kind="adult", *, tax_id="123", proof="2026-11-20", born="1990-01-01", guardian=False,
         screening=False):
    papers = [{"kind": "photo_id", "dated": "2025-01-01"}]
    if proof:
        papers.append({"kind": "proof", "dated": proof})
    if screening:
        papers.append({"kind": "screening_result", "dated": "2026-12-01"})
    return {"case_id": case_id, "case_kind": kind, "records": {
        "applications": [{"submitted_on": "2026-12-01"}],
        "people": [{"tax_id": tax_id, "born_on": born}],
        "papers": papers, "links": [{"kind": "guardian"}] if guardian else []}}


def library_v14():
    from anvil.rlgym.zen_grading import library

    return library.to_v14(copy.deepcopy(LIBRARY), REQUIREMENTS)


def zen_available():
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "image", "inspect", "rlgym-local/verifier-gorules-zen:1.0.0"],
                           capture_output=True)
    return probe.returncode == 0
