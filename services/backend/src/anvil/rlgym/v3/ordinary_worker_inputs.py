"""Resolve only admitted, private ordinary grading inputs before live dispatch."""

from dataclasses import dataclass, field
from functools import lru_cache

from pydantic import ValidationError

from anvil.rlgym import integrations
from anvil.rlgym.catalog.evaluators import execution_capabilities
from anvil.rlgym.common import GymError, require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.runs import content
from anvil.rlgym.scoring import kinds
from anvil.rlgym.v3 import (
    case_manifest,
    compiled_bundle,
    live_review,
    narrative_rubric,
    ordinary_grader,
    ordinary_query_replays,
    owner_paid,
)
from anvil.rlgym.v3.governed_run import fixture_approved, proposed_model


def active_compiled(c, ws, manifest, data):
    template = manifest["template"]
    compiled = c.execute(
        """SELECT receipt,bundle_sha256,envelope,artifacts FROM catalog.compiled_bundles
           WHERE workspace_id=%s AND template_id=%s AND version=%s AND bundle_sha256=%s""",
        (ws, template["id"], template["version"], manifest["bundle_sha256"]),
    ).fetchone()
    require(compiled, "CONTENT_BLOCKED", "The exact admitted compiled activation is missing")
    tables = compiled_bundle.review_tables(compiled)
    digest = data["artifact_sha256"]
    artifact = data["artifact"]
    require(
        compiled["receipt"]["state"] == "active"
        and compiled["bundle_sha256"] == manifest["bundle_sha256"]
        and compiled["envelope"]["pddl_domain"]["sha256"] == digest == jcs_sha256(artifact)
        and compiled["artifacts"].get(digest) == artifact
        and not any(
            fixture_approved(doc) or proposed_model(doc)
            for doc in (compiled["receipt"], tables, artifact)
        )
        and "fixture_replay" not in tables,
        "CONTENT_BLOCKED",
        "The exact compiled activation is not active ordinary grading authority",
    )
    return compiled, tables


@dataclass(frozen=True)
class Material:
    binding: dict
    case: case_manifest.Case
    compiled: dict
    artifact: dict
    protected: dict
    truth: dict
    problem: dict
    reset: list
    snapshots: dict
    review: live_review.QualifiedReview | None = None
    verifiers: dict = field(default_factory=dict)
    actor_procedure: dict | None = None

    def grade(
        self,
        trace,
        outputs,
        recorder,
        *,
        review_observation=None,
        proposal_offered_ids=None,
        terminal=None,
    ):
        require(
            bool(self.actor_procedure) == (proposal_offered_ids is not None),
            "HASH_MISMATCH",
            "The recorded public plan catalog does not match the admitted procedure",
        )
        return ordinary_grader.grade(
            compiled=self.compiled,
            protected=self.protected,
            protected_sha256=self.case.compile_inputs_digest,
            case_truth=self.truth,
            trace=trace,
            outputs=outputs,
            execution=recorder.execution(
                trace, self.compiled["envelope"]["pddl_domain"], self.problem
            ),
            manifests=self.verifiers,
            load_snapshot=self.snapshots.get,
            review_observation=review_observation,
            handoff_scope=self.review,
            proposal_offered_ids=proposal_offered_ids,
            **({"terminal": terminal} if terminal else {}),
        )


def _private_case(data, case_id, bundle):
    try:
        case = case_manifest.Case.model_validate(data["cases"].get(case_id))
    except ValidationError:
        raise GymError(
            "CONTENT_BLOCKED", "The admitted private case pin is missing or malformed"
        ) from None
    record = data.get("compile_inputs_by_case", {}).get(case_id, {})
    digest = case.compile_inputs_digest
    require(
        digest and record.get("sha256") == digest and record.get("document"),
        "CONTENT_BLOCKED",
        "Missing protected compile inputs for the ordinary case",
    )
    document = record["document"]
    try:
        typed = case_manifest.CaseCompileInputs.model_validate(document)
    except ValidationError:
        raise GymError("CONTENT_BLOCKED", "Protected compile inputs are malformed") from None
    truth = data["truth"].get(case_id)
    problem = data["planning_problems"].get(case_id)
    require(
        case.case_id == typed.case_id == case_id
        and not case.fixture_parameters
        and case.split in {"eval", "held_out"}
        and isinstance(truth, dict)
        and isinstance(problem, dict)
        and typed.bundle_sha256 == bundle
        and typed.case_truth_sha256 == case.truth_digest == jcs_sha256(truth)
        and truth.get("case_id") == case_id
        and (truth.get("coverage_row_id"), truth.get("seed_id"), truth.get("split"))
        == (case.coverage_row_id, case.seed_id, case.split)
        and typed.compile_inputs.row_type == case.application_type
        and jcs_sha256(document) == digest
        and jcs_sha256(problem) == case.planning_problem_digest,
        "HASH_MISMATCH",
        "Private grading inputs differ from the admitted case, truth, plan or bundle",
    )
    return case, document, truth, problem


def _evaluator_sources(
    compiled,
    tables,
    artifact,
    case,
    truth,
    protected,
    *,
    read_snapshot=None,
    owner_review=False,
    reset=None,
):
    envelope = compiled["envelope"]
    domain = artifact["domains"].get(case.application_type)
    require(
        domain and case.application_type in artifact["environment_action_bindings"]["by_type"],
        "CONTENT_BLOCKED",
        "The case has no verified compiled action domain and native action mapping",
    )
    checks = ordinary_grader._checks(tables, envelope, domain, truth)
    applicable = {
        row["check_id"]
        for row in truth["expected"]
        if row["applies"] and row.get("status") not in {"deferred", "not_applicable"}
    }
    cfg = {row["check_id"]: row for row in envelope["evaluator_configs"]}
    inputs = protected["compile_inputs"]
    review = (
        live_review.qualify(
            case=case,
            truth=truth,
            inputs=inputs,
            domain=domain,
            mapping=artifact["environment_action_bindings"]["by_type"][case.application_type],
            packages=artifact["environment_action_bindings"]
            .get("review_packages_by_type", {})
            .get(case.application_type, {}),
            tables=tables,
            reset=reset,
            load=lambda digest: integrations.studio_release_case_artifact("case-truth", digest),
        )
        if owner_review
        else None
    )
    require(
        applicable
        and all(
            (
                cfg[check["id"]]["kind"] in {"field_match", "query_result_equivalence"}
                and check["result_type"] != "human_review"
            )
            or (
                review is not None
                and review.check == f"check:{check['id']}"
                and cfg[check["id"]]["kind"] == "state"
                and check["result_type"] == "human_review"
                and check["reads_required"] == []
            )
            or (
                owner_review
                and cfg[check["id"]]["kind"] == "rule_engine"
                and check["result_type"] in {"rule_result", "decision"}
            )
            for check in checks
            if check["id"] in applicable
        )
        and not any(
            action["effect_class"] == "SET_REVIEW_STATUS"
            or (not owner_review and action["effect_class"] == "HUMAN_REVIEW")
            for action in domain["actions"].values()
        )
        and (
            owner_review
            or not any(
                "review_package" in action
                for action in artifact["environment_action_bindings"]["by_type"][
                    case.application_type
                ].values()
            )
        ),
        "CONTENT_BLOCKED",
        "This ordinary case needs an unsupported live evaluator or independently observed review",
    )
    require(
        all(
            path.get("kind") in kinds.IN_PROCESS
            for path in envelope["path_configs"]
            if path["check_id"] in applicable
        ),
        "CONTENT_BLOCKED",
        "An ordinary case requires an unsupported path evaluator",
    )
    rubrics = inputs.get("narrative_rubrics") or {}
    for check in checks:
        cid = check["id"]
        if cid in applicable and cfg[cid]["config"].get("compare") == narrative_rubric.COMPARE:
            require(
                narrative_rubric.qualified(rubrics.get(cid), set(check["clauses"])),
                "CONTENT_BLOCKED",
                "The ordinary narrative requires its exact protected rubric",
            )
    require(
        not inputs.get("missing_policy_facts"),
        "CONTENT_BLOCKED",
        "The ordinary live case has unresolved protected policy facts",
    )
    for ref in envelope.get("gozen_graphs", ()):
        require(
            jcs_sha256(compiled["artifacts"].get(ref["sha256"])) == ref["sha256"],
            "HASH_MISMATCH",
            "The ordinary policy graph differs from its compiled digest",
        )
    snapshots = {}

    @lru_cache(maxsize=None)
    def load(digest):
        item = (
            read_snapshot(digest)
            if read_snapshot is not None
            else integrations.studio_release_case_artifact("case-truth", digest)
        )
        snapshots[digest] = item
        return item

    _, invalid = ordinary_query_replays.prepare(
        inputs, artifact["environment_action_bindings"], envelope, truth, load
    )
    require(
        not invalid,
        "CONTENT_BLOCKED",
        "An ordinary query check lacks verified protected replay evidence",
        checks=invalid,
    )
    return snapshots, review


def qualification_digest(inputs, scope, bundle_sha256, registry_sha256):
    return jcs_sha256(
        {
            "schema": "rlgym.ordinary-worker-suite.v1",
            "inputs_sha256": jcs_sha256(inputs),
            "scope_sha256": jcs_sha256(scope),
            "bundle_sha256": bundle_sha256,
            "registry_sha256": registry_sha256,
        }
    )


def preflight_suite(inputs, scope, compiled, registry_sha256, *, owner_review=False):
    """Validate all selected private grants before the live run can be admitted."""
    order = [row["case_id"] for row in (scope or {}).get("cases", ())]
    bundle = compiled["bundle_sha256"]
    mapping = inputs["artifact"]["environment_action_bindings"]
    tables = compiled_bundle.review_tables(compiled)
    require(
        order
        and len(order) == len(set(order))
        and set(order) == set(inputs["cases"])
        and scope.get("bundle_sha256") == bundle
        and compiled["receipt"]["state"] == "active"
        and compiled["envelope"]["pddl_domain"]["sha256"]
        == inputs["artifact_sha256"]
        == jcs_sha256(inputs["artifact"])
        and compiled["artifacts"].get(inputs["artifact_sha256"]) == inputs["artifact"]
        and (tables.get("dry_run") or {}).get("synthetic_control") is False
        and "fixture_replay" not in tables
        and not any(
            fixture_approved(item) or proposed_model(item)
            for item in (compiled["receipt"], tables, inputs["artifact"])
        )
        and mapping.get("status") == "verified",
        "CONTENT_BLOCKED",
        "The complete ordered suite needs verified ordinary compiled grading authority",
    )
    execution_capabilities(registry_sha256)
    if owner_review:
        owner_paid.rule_verifiers()

    @lru_cache(maxsize=None)
    def read_snapshot(digest):
        return integrations.studio_release_case_artifact("case-truth", digest)

    for case_id in order:
        case, protected, truth, _ = _private_case(inputs, case_id, bundle)
        reset = _verified_reset(inputs, case, mapping)
        _evaluator_sources(
            compiled,
            tables,
            inputs["artifact"],
            case,
            truth,
            protected,
            read_snapshot=read_snapshot,
            owner_review=owner_review,
            reset=reset,
        )
    return qualification_digest(inputs, scope, bundle, registry_sha256)


def _verified_reset(inputs, case, mapping):
    reset = inputs["reset_by_case"].get(case.case_id)
    require(
        reset
        and all(
            reset[1].get(key)
            == reset[0].get(key, {}).get("sha256")
            == content.content_sha256(reset[0][key]["body"], requested_type)
            == digest
            for key, requested_type, digest in (
                ("case", "dataset_case", case.reset_digest),
                ("environment_spec", "environment_spec", mapping["spec_sha256"]),
            )
        ),
        "HASH_MISMATCH",
        "The simulator reset does not match the admitted case and environment",
    )
    return reset


def resolve(c, ws, episode, manifest, environment, inputs, binding):
    admitted = c.execute(
        """SELECT m.manifest_sha256,r.project_id,r.suite_version_id,r.execution_mode
           FROM runs.run_manifests m JOIN runs.runs r
             ON (r.id,r.workspace_id)=(m.run_id,m.workspace_id)
           WHERE m.workspace_id=%s AND m.run_id=%s""",
        (ws, episode["run_id"]),
    ).fetchone()
    pins = manifest["governed_v3"]
    scope = manifest.get("suite_scope") or {}
    require(
        admitted
        and admitted["manifest_sha256"] == jcs_sha256(manifest)
        and admitted["execution_mode"] == manifest["execution_mode"] == "live"
        and admitted["project_id"] == manifest["project"]["id"]
        and str(admitted["suite_version_id"]) == manifest["suite"]["id"]
        and manifest["run_id"] == episode["run_id"]
        and {key: value for key, value in binding.items() if key not in {"model", "attempt"}}
        == manifest["effective_binding"]
        and scope.get("bundle_sha256")
        == binding["template"]["bundle_sha256"]
        == manifest["bundle_sha256"]
        and scope.get("release_sha256") == binding["release_sha256"] == pins["release_sha256"]
        and scope.get("manifest_sha256") == binding["manifest_sha256"] == pins["manifest_sha256"]
        and scope.get("protocol_sha256") == jcs_sha256(manifest.get("enterprise_metrics"))
        and [row["case_id"] for row in scope["cases"]] == manifest["data_plan"]["case_ids"]
        and episode["case_id"] in manifest["data_plan"]["case_ids"],
        "HASH_MISMATCH",
        "The live worker scope differs from the exact admitted run and suite",
    )
    registry = execution_capabilities(pins["evaluator_registry_sha256"])
    compiled, tables = active_compiled(c, ws, manifest, inputs)
    require(
        pins.get("case_preflight_sha256")
        == qualification_digest(
            inputs, scope, compiled["bundle_sha256"], pins["evaluator_registry_sha256"]
        ),
        "CONTENT_BLOCKED",
        "The live run has no verified whole-suite grading admission",
    )
    require(
        (tables.get("dry_run") or {}).get("synthetic_control") is False,
        "CONTENT_BLOCKED",
        "Ordinary live grading needs non-fixture compiled control declarations",
    )
    configured = {
        row["check_id"]: row["kind_version"] for row in compiled["envelope"]["evaluator_configs"]
    }
    template = compiled["envelope"]["template"]
    majors = {row["kind"]: row["major_version"] for row in registry["evaluator_kinds"]}
    require(
        template["key"] == binding["template"]["key"]
        and str(template["version"]) == str(binding["template"]["version"])
        and configured == binding["evaluator_versions"]
        and all(
            row["kind_version"] == majors.get(row["kind"])
            for row in compiled["envelope"]["evaluator_configs"]
        ),
        "CONTENT_BLOCKED",
        "The ordinary evaluator versions differ from the admitted registry",
    )
    mapping = inputs["artifact"]["environment_action_bindings"]
    env = binding["environment"]
    require(
        environment
        and environment["state"] == "qualified"
        and mapping["status"] == "verified"
        and env["version"] == environment["id"] == mapping["environment_version_id"]
        and env["image_digest"]
        == environment["image_digest"]
        == manifest["environment"]["registry_image_digest"]
        and env["seed_snapshot_sha256"] == environment["seed_sha256"] == mapping["dataset_sha256"]
        and environment["spec_sha256"]
        == mapping["spec_sha256"]
        == manifest["content"]["environment_spec"]["sha256"],
        "HASH_MISMATCH",
        "The selected native simulator differs from the exact admitted environment",
    )
    case_id = episode["case_id"]
    case, protected, truth, problem = _private_case(inputs, case_id, compiled["bundle_sha256"])
    reset = _verified_reset(inputs, case, mapping)
    owner_review = owner_paid.is_live_scope(ws, manifest)
    verifiers = owner_paid.rule_verifiers() if owner_review else {}
    snapshots, review = _evaluator_sources(
        compiled,
        tables,
        inputs["artifact"],
        case,
        truth,
        protected,
        owner_review=owner_review,
        reset=reset,
    )
    procedures = inputs.get("actor_procedures") or {}
    actor_procedure = procedures.get(str(episode.get("task_import_id")))
    require(
        not procedures or (owner_review and isinstance(actor_procedure, dict)),
        "HASH_MISMATCH",
        "The sealed analyst procedure does not match the admitted task",
    )
    return Material(
        binding,
        case,
        compiled,
        inputs["artifact"],
        protected,
        truth,
        problem,
        reset,
        snapshots,
        review,
        verifiers,
        actor_procedure,
    )
