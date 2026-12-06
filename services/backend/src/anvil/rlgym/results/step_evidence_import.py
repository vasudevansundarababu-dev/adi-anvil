"""Strict adapter for the isolated Authoring Steps 3–5 manifest and protected sidecar."""

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, JsonValue, TypeAdapter

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import step_evidence as step

SCHEMA = "adi.uc1.steps-3-5.reporting-manifest.v1"
SIDECAR = "adi.uc1.steps-3-5.protected-inputs.v1"
NAMESPACE = "uc1.steps-3-5.reporting.v1"


class ShownRecords(step.Strict):
    kind: Literal["shown_records"]
    collection: step.Token
    record_ids: Annotated[list[step.Token], Field(min_length=1, max_length=500)]


class ScopedSearch(step.Strict):
    kind: Literal["scoped_search"]
    collection: step.Token
    normalized_predicate: Annotated[dict[step.Token, JsonValue], Field(min_length=1, max_length=30)]
    allow_empty: bool


Selector = Annotated[ShownRecords | ScopedSearch, Field(discriminator="kind")]


class ProtectedRow(step.Strict):
    case_id: step.Token
    step: step.Step
    scope_key: Annotated[str, Field(pattern=r"^TRG-US-[0-9]+/s[345]$")]
    case_envelope_sha256: step.Digest
    selectors: Annotated[list[Selector], Field(min_length=1, max_length=30)]


class ProtectedInputs(step.Strict):
    schema_id: Literal["adi.uc1.steps-3-5.protected-inputs.v1"] = Field(alias="schema")
    mode: Literal["synthetic_test_only", "authorized_fixture_only"]
    reporting_manifest_sha256: step.Digest
    records: Annotated[list[ProtectedRow], Field(min_length=24, max_length=24)]


def _unique_object(fields):
    obj = dict(fields)
    if len(obj) != len(fields):
        raise ValueError("Repeated JSON property")
    return obj


def read(path: Path):
    with path.open("rb") as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Steps 3–5 input exceeds size limit")
    try:
        return json.loads(data, object_pairs_hook=_unique_object)
    except ValueError:
        raise ValueError("Invalid Steps 3–5 JSON") from None


def _fields(value, mandatory, optional=()):
    if (
        not isinstance(value, dict)
        or not set(mandatory) <= value.keys()
        or value.keys() - set(mandatory) - set(optional)
    ):
        raise ValueError("Unexpected Steps 3–5 fields")


def _scope(case, number):
    return f"{case}/s{number}"


def _receipt(value, name, number):
    base = {"namespace", "diagnostic_id", "block_id", "state"}
    if value.get("namespace") == NAMESPACE:
        _fields(value, base)
        diag = f"diag-s{number}-{name}"
        if (value["diagnostic_id"], value["block_id"], value["state"]) != (
            diag,
            f"{diag}:{name}",
            "awaiting_fixture_qualification",
        ):
            raise ValueError("Unexpected step receipt identity")
        return step.Reference(criterion=diag, block=value["block_id"])
    _fields(
        value,
        base
        | {
            "scope",
            "block",
            "criterion",
            "protected_kind",
            "configuration_id",
            "version",
            "config_sha256",
        },
    )
    if (
        name != "result"
        or value["namespace"] != "official_native_diagnostics"
        or value["state"] != "verified_binding"
        or value["criterion"] != value["diagnostic_id"]
        or value["block"] != value["block_id"]
    ):
        raise ValueError("Unexpected native result receipt")
    return step.Reference(criterion=value["criterion"], block=value["block"])


def _protected(value, expected_digest, manifest_digest, expected_cases, *, synthetic):
    if jcs_sha256(value) != expected_digest:
        raise ValueError("Protected sidecar digest mismatch")
    try:
        sidecar = ProtectedInputs.model_validate(value)
    except ValueError:
        raise ValueError("Invalid protected Steps 3–5 input types") from None
    if sidecar.reporting_manifest_sha256 != manifest_digest:
        raise ValueError("Protected sidecar points to a different manifest")
    if (sidecar.mode == "synthetic_test_only") != synthetic:
        raise ValueError("Unexpected fixture mode")
    records = {}
    for row in sidecar.records:
        key = (row.case_id, row.step)
        if (
            key in records
            or row.scope_key != _scope(*key)
            or expected_cases.get(row.case_id) != row.case_envelope_sha256
        ):
            raise ValueError("Duplicate, foreign or stale protected row")
        records[key] = row
    if set(records) != {(case, number) for case in expected_cases for number in (3, 4, 5)}:
        raise ValueError("Protected rows do not match the signed panel")
    return records


def _rules(selectors, name, ref, native):
    if name == "result":
        return (
            [
                step.Native(
                    kind="native_receipt",
                    receipt=ref,
                    configuration_id=native["configuration_id"],
                    configuration_version=native["version"],
                    config_sha256=native["config_sha256"],
                )
            ]
            if native
            else [step.Pending(kind="unavailable")]
        )
    rules = [
        step.RecordSet(
            kind="shown_records", collection=selector.collection, record_ids=selector.record_ids
        )
        for selector in selectors
        if isinstance(selector, ShownRecords)
    ]
    if name == "retrieval":
        rules.extend(
            step.Search(
                kind="scoped_search",
                table=selector.collection,
                where=selector.normalized_predicate,
                allow_empty=selector.allow_empty,
            )
            for selector in selectors
            if isinstance(selector, ScopedSearch)
        )
    return rules or [step.Pending(kind="unavailable")]


def compile_manifest(
    public,
    private,
    *,
    expected_baseline,
    expected_cases,
    frozen_rubric_sha256,
    public_sha256,
    private_sha256,
    synthetic=False,
):
    """Validate the producer contract against separately read-back pins and compile a private report projection."""
    _fields(
        public,
        {
            "schema",
            "mode",
            "baseline",
            "scope",
            "source_pins",
            "protected_channel",
            "rows",
            "summary",
        },
    )
    if (public["schema"], public["mode"], public["protected_channel"].get("schema")) != (
        SCHEMA,
        "isolated_reporting_only",
        SIDECAR,
    ):
        raise ValueError("Unknown Steps 3–5 reporting contract")
    if public["baseline"] != expected_baseline or jcs_sha256(public) != public_sha256:
        raise ValueError("Stale reporting baseline or manifest digest")
    scope = public["scope"]
    if scope != {
        "order": list(expected_cases),
        "steps": [3, 4, 5],
        "dimensions": list(step.CHECKS),
    }:
        raise ValueError("Unexpected reporting scope")
    pins = _protected(private, private_sha256, public_sha256, expected_cases, synthetic=synthetic)
    ids, positions = set(), []
    for row in public["rows"]:
        _fields(
            row,
            {
                "case_id",
                "step",
                "source",
                "purpose",
                "selector_descriptor",
                "checks",
                "reporting_only",
            },
        )
        key = row["case_id"], TypeAdapter(step.Step).validate_python(row["step"], strict=True)
        if key not in pins or key in ids or row["reporting_only"] is not True:
            raise ValueError("Unknown, duplicate or non-reporting position")
        ids.add(key)
        descriptor = row["selector_descriptor"]
        _fields(
            descriptor,
            {"selector_kind", "collections", "source"},
            {
                "anchor",
                "completion",
                "duplicate_branch",
                "excluded",
                "independent_search",
                "result_inputs",
                "scope_bindings",
                "strategy",
                "valid_empty",
            },
        )
        _fields(row["checks"], step.CHECKS)
        checks = {}
        for name, check in row["checks"].items():
            _fields(
                check,
                {"applicability", "receipt", "protected_ref"},
                {"supplemental_native_receipt"},
            )
            if check["applicability"] != (
                "conditional_on_eligible_shown_record" if name == "citation" else "applicable"
            ):
                raise ValueError("Unexpected step applicability")
            if check["protected_ref"] != {
                "scope_key": _scope(*key),
                "input_kind": descriptor["selector_kind"],
            }:
                raise ValueError("Mismatched protected reference scope")
            if "supplemental_native_receipt" in check:
                supplemental = check["supplemental_native_receipt"]
                _fields(
                    supplemental,
                    {
                        "scope",
                        "block",
                        "criterion",
                        "protected_kind",
                        "configuration_id",
                        "version",
                        "config_sha256",
                    },
                )
                if (
                    (key, name) != (("TRG-US-1007", 3), "result")
                    or supplemental["block"] != "diag-exact-credit-count:field_match"
                    or supplemental["scope"] != "narrow_exact_integer_only"
                ):
                    raise ValueError("Unexpected supplemental native result scope")
            if not {selector.collection for selector in pins[key].selectors} <= set(
                descriptor["collections"]
            ):
                raise ValueError("Protected reference uses unexpected collection")
            ref = _receipt(check["receipt"], name, key[1])
            native = check["receipt"]["namespace"] != NAMESPACE
            if native and (
                key != ("TRG-US-1007", 5) or ref.block != "diag-grounded-credit:evidence"
            ):
                raise ValueError("Unexpected reuse of a native reporting receipt")
            rules = _rules(pins[key].selectors, name, ref, check["receipt"] if native else None)
            if (
                name == "result"
                and key[1] == 4
                and descriptor.get("valid_empty") is True
                and descriptor.get("duplicate_branch")
                == "inapplicable_no_candidate_in_pinned_fixture"
                and all(isinstance(s, ScopedSearch) and s.allow_empty for s in pins[key].selectors)
            ):
                rules = [step.EmptySearchResult(kind="approved_empty_search_result")]
            if (
                name == "result"
                and key == ("TRG-US-1097", 4)
                and descriptor.get("duplicate_branch")
                == "applicable_compare_identity_ownership_and_coverage"
                and any(
                    isinstance(s, ScopedSearch) and s.collection == "party" and s.allow_empty
                    for s in pins[key].selectors
                )
            ):
                rules = [step.WithheldLinkResult(kind="approved_withheld_link_result")]
            if (
                name == "result"
                and key == ("TRG-US-1062", 5)
                and descriptor.get("independent_search", {}).get("valid_empty") is True
                and any(
                    isinstance(s, ScopedSearch)
                    and s.normalized_predicate.get("requires_independent_source") is True
                    for s in pins[key].selectors
                )
            ):
                rules = [step.UncorroboratedResult(kind="approved_uncorroborated_result")]
            if name == "result" and key == ("TRG-US-1015", 5):
                references = [
                    step.RecordSet(
                        kind="shown_records", collection=s.collection, record_ids=s.record_ids
                    )
                    for s in pins[key].selectors
                    if isinstance(s, ShownRecords)
                ]
                if {ref.collection for ref in references} == {"evidence_item", "transaction"}:
                    rules = [
                        step.LinkedWireResult(
                            kind="approved_linked_wire_result", references=references
                        )
                    ]
            if name == "result" and key[1] == 5 and key[0] in step.EVIDENCE_DERIVED_CASES:
                references = [
                    step.RecordSet(
                        kind="shown_records", collection=s.collection, record_ids=s.record_ids
                    )
                    for s in pins[key].selectors
                    if isinstance(s, ShownRecords)
                ]
                searches = [
                    step.Search(
                        kind="scoped_search",
                        table=s.collection,
                        where=s.normalized_predicate,
                        allow_empty=s.allow_empty,
                    )
                    for s in pins[key].selectors
                    if isinstance(s, ScopedSearch)
                ]
                expected_collection = "kyc_profile" if key[0] == "TRG-US-1022" else "evidence_item"
                if {s.collection for s in references} == {expected_collection, "transaction"}:
                    rules = [
                        step.EvidenceDerivedResult(
                            kind="approved_step5_evidence_result",
                            references=references,
                            searches=searches,
                        )
                    ]
            checks[name] = step.Check(receipt=ref, rule=rules[0], additional=rules[1:])
        if key == ("TRG-US-1007", 5) and "intake_referral_authentication" not in descriptor.get(
            "excluded", []
        ):
            raise ValueError("Missing intake-only exclusion")
        if (
            key == ("TRG-US-1062", 5)
            and descriptor.get("independent_search", {}).get("valid_empty") is not True
        ):
            raise ValueError("Missing approved independent support scope")
        positions.append(step.Position(case_id=key[0], step=key[1], checks=checks))
    if ids != set(pins):
        raise ValueError("Missing reporting positions")
    b = expected_baseline
    return step.Manifest(
        schema_id="rlgym.uc1-step-evidence.v1",
        positions=positions,
        baseline=step.Baseline(
            workspace=b["workspace"],
            task_id=b["task_id"],
            task_revision=b["task_revision"],
            task_export=b["export_id"],
            suite_id=b["suite_id"],
            suite_sha256=b["suite_sha256"],
            protocol_sha256=b["protocol_sha256"],
            official_rubric_sha256=b["official_rubric_sha256"],
            environment=b["environment"]["id"],
            frozen_rubric_sha256=frozen_rubric_sha256,
            environment_spec_sha256=b["environment"]["spec_sha256"],
            dataset=b["dataset"]["content_id"],
            dataset_version=int(b["dataset"]["version"]),
            dataset_manifest_sha256=b["dataset"]["sha256"],
            library_revision=b["library_revision"],
        ),
    )
