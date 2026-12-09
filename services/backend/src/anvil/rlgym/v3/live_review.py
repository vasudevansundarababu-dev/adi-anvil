"""Exercise the signed native reviewer with only the live actor's observed evidence."""

from dataclasses import dataclass

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.v3 import ordinary_review, scoped_record_query
from anvil.rlgym.v3.environment_actions import _MISSING, _result_value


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

    def prepare_submission(self, references):
        if self.submitted or not all(
            self.queries.get(action) == receipt
            for action, receipt in self.scope.required_queries.items()
        ):
            return False
        selected = {}
        for ref in references:
            if isinstance(ref, str):
                matches = [key for key in self.observed if key[1] == ref]
                key = matches[0] if len(matches) == 1 else None
            else:
                key = (ref["collection"], ref["record_id"])
            digest, sequence = self.observed.get(key, ("", None))
            if not digest or key in selected:
                return False
            selected[key] = (digest, sequence)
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
