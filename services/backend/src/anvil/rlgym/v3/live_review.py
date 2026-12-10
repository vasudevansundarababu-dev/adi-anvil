"""Exercise the signed native reviewer with only the live actor's observed evidence."""

import json
from dataclasses import dataclass

from jsonschema import Draft202012Validator

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import ordinary_review, scoped_record_query
from anvil.rlgym.v3.environment_actions import _MISSING, REVIEW_PACKAGE_ARGUMENTS, _result_value

_REFERENCES_VALIDATOR = Draft202012Validator(
    REVIEW_PACKAGE_ARGUMENTS["properties"]["evidence_refs"]
)
_CITATION_EXAMPLE = '[{"collection":"document","record_id":"EXAMPLE-RECORD"}]'
_CITATION_FORMAT = (
    "Put each observed record in evidence_refs as an object with collection and record_id. "
    f"For example, {_CITATION_EXAMPLE} uses a placeholder ID. Copy the exact row ID from "
    "your actual tool output. A bare exact ID works only if unique across observed collections. "
    "Do not use collection/id strings, field names, call IDs or prose."
)
_RATIONALE_FORMAT = (
    "Set rationale to a JSON string containing an object with clauses and rule_ids arrays of "
    "strings and a nonempty facts object with values from your actual observations."
)


def review_instructions(scope):
    package = scope.package
    sources = "; ".join(
        f"{source['collection']} from {action} (copy {source['record_id_field']})"
        for action, source in package["reads"].items()
    )
    clauses = ", ".join(package["rationale"]["clauses"])
    facts = ", ".join(package["rationale"]["facts"])
    return (
        f"Use {package['submit_action']} to hand off to the {scope.policy['reviewer_role']}. "
        "Supply recommendation as the decision you propose, rationale based on observed facts, "
        f"and evidence_refs for the decisive evidence and SOP supporting records. {_CITATION_FORMAT} "
        f"Record sources for citations: {sources}. {_RATIONALE_FORMAT} "
        f"Cite the applicable clauses ({clauses}) and rules, using observed facts ({facts}). "
        f"After a submission is accepted, use {scope.status_action} to check that same request "
        "before the governed action. The reviewer makes the independent decision."
    )


def review_operation_schema(scope):
    return {**REVIEW_PACKAGE_ARGUMENTS, "description": review_instructions(scope)}


def _refusal(*notices):
    return {"ok": False, "blocked": True, "notices": list(notices)}


def _rationale_notices(arguments, required_clauses):
    try:
        rationale = json.loads(arguments.get("rationale", ""))
    except (TypeError, ValueError):
        return [_RATIONALE_FORMAT]
    if (
        not isinstance(rationale, dict)
        or any(
            not isinstance(rationale.get(key), list)
            or any(not isinstance(item, str) for item in rationale[key])
            for key in ("clauses", "rule_ids")
        )
        or not isinstance(rationale.get("facts"), dict)
        or not rationale["facts"]
    ):
        return [_RATIONALE_FORMAT]
    if not set(required_clauses).issubset(rationale["clauses"]):
        return [
            f"Cite the required SOP clauses in rationale.clauses: {', '.join(required_clauses)}."
        ]
    return []


@dataclass(frozen=True)
class QualifiedReview:
    policy: dict
    package: dict
    companion: dict
    digest: str
    check: str
    status_action: str
    queries: dict
    required_queries: dict
    clock_minutes: int
    required_attachments: dict
    recommendation: str


def qualify(*, case, truth, inputs, domain, mapping, packages, tables, reset, load):
    """Verify the ordinary source-bound review contract before any model dispatch."""
    steps = truth["valid_plan"]["steps"]
    authority = ordinary_review.source_review_id(inputs, truth)
    review_actions = [
        name for name in steps if domain["actions"][name]["effect_class"] == "HUMAN_REVIEW"
    ]
    if not review_actions and not authority and not case.review_evidence_sha256:
        return None
    policy = next((row for row in tables.get("human_reviews", ()) if row["id"] == authority), {})
    package = packages.get(authority) or {}
    submit = package.get("submit_action")
    governed = policy.get("governs_action")
    route = f"route:{governed}"
    status = [
        name
        for name in steps
        if (mapping.get(name) or {}).get("operation_id") == "case.read_review_status"
    ]
    check_ids = [
        cid
        for cid, item in (inputs.get("source_obligations") or {}).items()
        if item.get("review") == {"review_id": authority, "role": policy.get("reviewer_role")}
    ]
    check = f"check:{check_ids[0]}" if len(check_ids) == 1 else None
    expected_order = (submit, f"review:{authority}", *status, check, route)
    require(
        authority
        and case.review_evidence_sha256
        and policy.get("before_action") == governed
        and policy.get("reviewer_role") not in (None, "agent")
        and package.get("attachment_operation_id") == "case.attach_observed"
        and (mapping.get(submit) or {}).get("operation_id") == "case.submit_for_review"
        and case.case_id in mapping[submit].get("review_package", {}).get("case_ids", ())
        and len(status) == 1
        and review_actions == [f"review:{authority}"]
        and all(steps.count(action) == 1 for action in expected_order)
        and [action for action in steps if action in expected_order] == list(expected_order)
        and all(
            steps.count(action) == 1 and steps.index(action) < steps.index(submit)
            for action in package.get("reads", {})
        ),
        "CONTENT_BLOCKED",
        "The live case lacks its qualified independent review package and pre-route status check",
    )
    companion = load(case.review_evidence_sha256)
    ordinary_review.verify_companion(companion, case.review_evidence_sha256, truth, inputs=inputs)
    declared_sources = {
        read["collection"] for read in package["reads"].values() if read.get("source_locator")
    }
    decisive_refs = companion["required_evidence_refs"]
    require(
        all(ref["collection"] in declared_sources for ref in decisive_refs),
        "CONTENT_BLOCKED",
        "The decisive hand-off records must have source-bound package reads",
    )
    queries = scoped_record_query.prepare(
        case, reset, mapping, inputs.get("scoped_record_query_receipts") or {}, steps
    )
    dependencies = ordinary_review.native_review_dependencies(
        inputs, steps, packages, queries, actions=domain["actions"]
    )
    return QualifiedReview(
        policy,
        package,
        companion,
        case.review_evidence_sha256,
        check,
        status[0],
        queries,
        dependencies.get(submit, {}),
        5 + int(case.truth_digest[:4], 16) % 11,
        {(ref["collection"], ref["record_id"]): ref["record_sha256"] for ref in decisive_refs},
        governed,
    )


class LiveReview:
    def __init__(self, scope, session, identity, recorder, record_native):
        self.scope = scope
        self.session = session
        self.identity = identity
        self.recorder = recorder
        self.record_native = record_native
        self.observed = {}
        self.queries = {}
        self.submitted = None
        self.approved = False
        self.attachments = {}
        self._refused = False

    @property
    def unfinished(self):
        return self.submitted is None and (self._refused or bool(self.recorder.results()))

    def read(self, action, output, sequence, binding=None):
        if action in self.scope.queries:
            source = self.scope.queries[action]
            scoped_record_query.normalize(source, output)
            self.queries[action] = source["pin"].receipt_sha256
        source = self.scope.package["reads"].get(action)
        if source is None:
            # Studio records the latest declarative read. A later qualified projection
            # may refresh an identical actor-observed row without adding evidence to the package.
            fields = (binding or {}).get("result_fields") or {}
            identities = {(field["collection"], field["primary_key"]) for field in fields.values()}
            if len(identities) == 1 and isinstance(output.get("records"), list):
                collection, primary_key = next(iter(identities))
                for row in output["records"]:
                    if not isinstance(row, dict) or not isinstance(row.get(primary_key), str):
                        continue
                    key = (collection, row[primary_key])
                    if key in self.observed and self.observed[key][0] == jcs_sha256(row):
                        self.observed[key] = (self.observed[key][0], sequence)
            return
        rows = _result_value(output, source["records_path"])
        if rows is _MISSING or not isinstance(rows, list):
            return
        for row in rows:
            record_id = row.get(source["record_id_field"]) if isinstance(row, dict) else None
            if isinstance(record_id, str) and record_id:
                ref = (source["collection"], record_id)
                digest = jcs_sha256(row)
                previous = self.observed.get(ref)
                if previous is None or previous[0] == digest:
                    self.observed[ref] = (digest, sequence)
                else:
                    self.observed[ref] = ("", sequence)

    def _call(self, operation, args):
        response = self.session.request({"op": "call", "tool": operation, "args": args})
        require(
            response.get("studio_trace_identity") == self.identity
            and type(response.get("sequence")) is int,
            "HASH_MISMATCH",
            "A review operation did not return the exact native reset identity",
        )
        self.record_native(response, operation, args)
        return response

    def _select_references(self, references):
        selected = {}
        errors = set()
        for ref in references:
            if isinstance(ref, str):
                matches = [key for key in self.observed if key[1] == ref]
                if len(matches) > 1:
                    errors.add(
                        "An evidence ID is ambiguous. Use the collection and record_id object."
                    )
                    continue
                key = matches[0] if len(matches) == 1 else None
            else:
                key = (ref["collection"], ref["record_id"])
            digest, sequence = self.observed.get(key, ("", None))
            if not digest:
                errors.add(_CITATION_FORMAT)
            elif key in selected:
                errors.add("List each observed record only once in evidence_refs.")
            else:
                selected[key] = (digest, sequence)
        return selected, sorted(errors)

    def submission_refusal(self, arguments):
        """Explain public format and evidence gaps before making a native attachment."""
        if self.submitted:
            return _refusal(
                f"A request is already accepted. Read its status with {self.scope.status_action}."
            )
        if not isinstance(arguments, dict):
            return self.refuse(
                "Send recommendation, rationale and evidence_refs in one argument object."
            )
        notices = _rationale_notices(arguments, self.scope.package["rationale"]["clauses"])
        if (
            not isinstance(arguments.get("recommendation"), str)
            or not arguments["recommendation"].strip()
        ):
            notices.append("Provide your proposed decision as a nonempty recommendation string.")
        if _REFERENCES_VALIDATOR.is_valid(arguments.get("evidence_refs")):
            selected, errors = self._select_references(arguments["evidence_refs"])
            notices.extend(errors)
            missing = {
                ref[0]
                for ref, digest in self.scope.required_attachments.items()
                if selected.get(ref, ("", None))[0] != digest
            }
            public_collections = {
                source["collection"] for source in self.scope.package["reads"].values()
            }
            public_missing = missing & public_collections
            if public_missing:
                notices.append(
                    "Missing decisive record kinds in evidence_refs: "
                    f"{', '.join(sorted(public_missing))}."
                )
            if missing - public_missing:
                notices.append("The hand-off is missing decisive supporting records.")
        else:
            notices.append(_CITATION_FORMAT)
        if set(arguments) - set(REVIEW_PACKAGE_ARGUMENTS["properties"]):
            notices.append("Send only recommendation, rationale and evidence_refs.")
        pending_reads = sorted(
            action
            for action, receipt in self.scope.required_queries.items()
            if self.queries.get(action) != receipt
        )
        if pending_reads:
            notices.append(
                f"First complete these required evidence reads: {', '.join(pending_reads)}."
            )
        return self.refuse(*notices) if notices else None

    def status_refusal(self):
        if self.submitted is None:
            return self.refuse(
                f"No review request has been accepted. Submit a complete package with "
                f"{self.scope.package['submit_action']} before reading its status."
            )
        return None

    def refuse(self, *notices):
        self._refused = True
        return _refusal(*notices)

    def prepare_submission(self, references):
        if self.submitted or not all(
            self.queries.get(action) == receipt
            for action, receipt in self.scope.required_queries.items()
        ):
            return False
        selected, errors = self._select_references(references)
        if errors:
            return False
        for (collection, record_id), (digest, sequence) in selected.items():
            args = {
                "case_id": self.recorder.case_id,
                "collection": collection,
                "evidence_id": record_id,
                "record_sha256": digest,
            }
            response = self._call("case.attach_observed", args)
            row = (response.get("output") or {}).get("record") or {}
            if not (
                response.get("ok")
                and row.get("status") == "verified"
                and row.get("observed_sequence") == sequence < response["sequence"]
                and all(row.get(key) == value for key, value in args.items())
            ):
                return False
        self.attachments = {key: digest for key, (digest, _) in selected.items()}
        return True

    def submitted_review(self, output):
        self.submitted = output["review_id"]
        waited = self._call("clock.wait", {"minutes": self.scope.clock_minutes})
        require(waited.get("ok"), "CONTENT_BLOCKED", "The native review clock did not advance")
        collections = self.session.request({"op": "snapshot"}).get("collections") or {}
        self.approved = self.recorder.independent_review(
            self.scope.policy,
            self.submitted,
            collections,
            call_id=f"native-review-{waited['sequence']}",
        )

    def observed_status(self, output):
        if self.approved and output.get("review", {}).get("status") == "approved":
            policy = self.scope.policy
            self.recorder.native_review_check(
                self.scope.check, self.submitted, policy["id"], policy["governs_action"]
            )

    def evidence(self, collections):
        self.recorder.verify_review_seal(collections)
        if not self.submitted:
            return None
        return {
            "companion": self.scope.companion,
            "companion_sha256": self.scope.digest,
            "collections": collections,
            "submitted_review_id": self.submitted,
            "attachments_at_submission": {self.submitted: self.attachments},
        }
