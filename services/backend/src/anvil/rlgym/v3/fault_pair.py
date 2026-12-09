"""Issue benchmark fault comparisons from sealed, same-workspace ordinary runs."""

import re
from copy import copy
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from anvil.rlgym import enterprise_metrics
from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.results import benchmark, report
from anvil.rlgym.v3 import owner_check_fault

SCHEMA = "rlgym.ordinary-fault-pair.v1"
MODEL = "scripted-reference"
OUTCOME_TARGETS = {"E01", "E02", "E10"}
CHECK_TARGETS = owner_check_fault.TARGETS | {"E09"}
SUPPORTED = OUTCOME_TARGETS | CHECK_TARGETS | {"E13", "E14"}
_DIGEST = re.compile(r"^[a-f0-9]{64}$")


def _digest(value):
    return isinstance(value, str) and bool(_DIGEST.fullmatch(value))


def _metrics(scorecard):
    return {cell["id"]: cell["models"][MODEL] for cell in scorecard["metrics"]}


def _assignment(row):
    return row["task_id"], row["task_revision"], row["case_id"], row["attempt"]


def compare_outcome(data, before_rows, after_rows, readback, target, case_id, attempt):
    """Recompute all observed metric changes with only the proved outcome changed."""
    require(
        target in OUTCOME_TARGETS and (attempt > 1 if target == "E02" else attempt == 1),
        "CONTENT_BLOCKED",
        "This target and attempt do not have a qualified outcome comparison",
    )
    before = benchmark.scorecard(data, before_rows)
    keys = [_assignment(row) for row in before_rows]
    require(
        len(keys) == len(set(keys)) and keys == [_assignment(row) for row in after_rows],
        "HASH_MISMATCH",
        "The diagnostic sides must have the same ordered unique assignment roster",
    )
    altered = []
    for old, new in zip(before_rows, after_rows, strict=True):
        if (old["case_id"], old["attempt"]) == (case_id, attempt):
            require(
                old["outcome"] == "passed" and new["outcome"] == "failed",
                "CONTENT_BLOCKED",
                "The target needs one measured pass to graded fail transition",
            )
            altered.append({**old, "outcome": "failed"})
        else:
            require(
                old["outcome"] == new["outcome"],
                "CONTENT_BLOCKED",
                "An unselected case outcome changed",
            )
            altered.append(old)
    simulated = benchmark.scorecard(data, altered)
    left, predicted, right = map(_metrics, (before, simulated, readback))
    require(
        predicted == right and simulated["repeat"] == readback["repeat"],
        "HASH_MISMATCH",
        "The observed readback disagrees with the canonical outcome calculator",
    )
    old, new = left[target], right[target]
    require(
        old["status"] == new["status"] == "measured"
        and old["denominator"] == new["denominator"] > 0
        and old["numerator"] - new["numerator"] == 1,
        "CONTENT_BLOCKED",
        "The target did not move by one eligible pass at the fixed denominator",
    )
    if target == "E10":
        band = next(
            (
                str(case["depth"])
                for case in data.manifest["enterprise_metrics"]["cases"]
                if case["case_id"] == case_id and case.get("depth")
            ),
            None,
        )
        require(
            band in old["breakdown"]
            and band in new["breakdown"]
            and old["breakdown"].keys() == new["breakdown"].keys()
            and old["breakdown"][band]["denominator"] == new["breakdown"][band]["denominator"] > 0
            and old["breakdown"][band]["numerator"] - new["breakdown"][band]["numerator"] == 1
            and all(
                old["breakdown"][key] == new["breakdown"][key]
                for key in old["breakdown"]
                if key != band
            ),
            "CONTENT_BLOCKED",
            "E10 must change one verified workflow success in its configured depth",
        )
    exact = [str(Fraction(cell["numerator"], cell["denominator"])) for cell in (old, new)]
    changed = [code for code in left if left[code] != right[code]]
    if before["repeat"] != readback["repeat"] and "E02" not in changed:
        changed.append("E02")
    return {
        "target": target,
        "before": left,
        "after": right,
        "changed_cells": sorted(changed),
        "actual_path": "coupled" if any(code != target for code in changed) else "isolated",
        "exact_target": {"before": exact[0], "after": exact[1]},
        "rounded_display_tied": old["value"] == new["value"],
        "repeat": {"before": before["repeat"], "after": readback["repeat"]},
    }


def _add_pricing(result, pricing):
    for side in ("before", "after"):
        result[side]["E13"] = pricing[side]
    if changed_turn := pricing.get("changed_turn"):
        result["changed_priced_turn"] = changed_turn
    else:
        result["exact_pricing"] = pricing["exact_target"]
        result["changed_cells"] = sorted({*result["changed_cells"], "E13"})
        result["actual_path"] = "coupled"


def compare_price(before_rows, after_rows, before_card, after_card, pricing):
    """A pure transcript fault may move only the separately reported scripted E13 cohort."""
    left, right = _metrics(before_card), _metrics(after_card)
    require(
        [(_assignment(row), row["outcome"], row["score"]) for row in before_rows]
        == [(_assignment(row), row["outcome"], row["score"]) for row in after_rows]
        and left == right
        and before_card["repeat"] == after_card["repeat"],
        "HASH_MISMATCH",
        "A direct E13 fault changed an ordinary outcome, metric or complete repeat group",
    )
    reported = [
        {
            item["catalog_version"]: item["usd_per_verified_success"]
            for item in pricing[side]["estimates"]
        }
        for side in ("before", "after")
    ]
    result = {
        "target": "E13",
        "before": left,
        "after": right,
        "changed_cells": ["E13"],
        "actual_path": "isolated",
        "exact_target": pricing["exact_target"],
        "rounded_display_tied": any(reported[0][key] == reported[1][key] for key in reported[0]),
        "repeat": {"before": before_card["repeat"], "after": after_card["repeat"]},
    }
    _add_pricing(result, pricing)
    return result


def _scope(data):
    from anvil.rlgym.v3 import governed_run

    manifest = data.manifest
    scope = manifest.get("suite_scope") or {}
    protocol = manifest.get("enterprise_metrics")
    provenance = manifest.get("check_submission_provenance") or {}
    suite = manifest.get("suite") or {}
    environment = manifest.get("environment") or {}
    require(
        benchmark._ordinary_rehearsal(manifest)
        and manifest.get("execution_mode") == "controlled_mock"
        and manifest.get("provider_calls") == manifest.get("spent_usd") == 0
        and not manifest.get("live_approvals")
        and not governed_run.fixture_approved(manifest)
        and not governed_run.proposed_model(manifest)
        and report.available(data.run, data.pass_row)
        and data.pass_row["reason"] == "initial"
        and jcs_sha256(manifest) == data.manifest_sha256
        and manifest.get("run_id") == data.run["id"]
        and scope.get("release_sha256") == manifest.get("release_sha256")
        and scope.get("bundle_sha256") == manifest.get("bundle_sha256")
        and scope.get("manifest_sha256") == manifest.get("manifest_sha256")
        and scope.get("protocol_sha256") == manifest.get("protocol_sha256")
        and all(
            _digest(scope.get(name))
            for name in (
                "release_sha256",
                "bundle_sha256",
                "manifest_sha256",
                "protocol_sha256",
                "source_protocol_sha256",
            )
        )
        and _digest(suite.get("sha256"))
        and suite.get("id") == str(data.run["suite_version_id"])
        and environment.get("version_id")
        and _digest(str(environment.get("registry_image_digest", "")).removeprefix("sha256:"))
        and type(manifest.get("attempts")) is int
        and 2 <= manifest["attempts"] <= 10
        and data.run["attempts"] == manifest["attempts"]
        and protocol
        and jcs_sha256(protocol) == manifest["protocol_sha256"]
        and len(manifest.get("models", ())) == 1
        and manifest["models"][0]["system_id"] == MODEL
        and _digest(provenance.get("comparator_sha256"))
        and _digest(provenance.get("tool_sha256"))
        and not data.safety,
        "HASH_MISMATCH",
        "A fault pair requires a finished, provider-free ordinary native scope and protocol",
    )
    return {
        key: manifest[key]
        for key in ("project", "suite", "suite_scope", "environment", "attempts", "models")
    } | {
        "comparator_sha256": provenance["comparator_sha256"],
        "tool_sha256": provenance["tool_sha256"],
        "provider_free_verifiers": manifest.get("provider_free_verifiers") or {},
    }


def diagnostic_trace(native):
    """Compare the proved actor action across separate Studio reset namespaces."""
    from anvil.rlgym.live.replay_meter import DIAGNOSTIC_IDENTITY_PROJECTION

    trace = native["trace"]
    calls = [{key: value for key, value in call.items() if key != "at"} for call in trace["calls"]]
    if native.get("diagnostic_identity_projection") != DIAGNOSTIC_IDENTITY_PROJECTION:
        return {**trace, "calls": calls}
    episode_id, case_id = native["episode_id"], native["case_id"]
    local = {
        f"native-{event['sequence']}": event
        for event in native["sealed_calls"]
        if event.get("episode_id") == episode_id and event.get("state") == "completed"
    }
    submissions = [
        event["sequence"]
        for event in local.values()
        if event.get("operation_id") == "case.submit_for_review"
    ]
    for call in calls:
        if call["tool"] != "case.read_review_status":
            continue
        event = local.get(call["call_id"], {})
        args = call["args"]
        issued = [
            seq
            for seq in submissions
            if seq < event.get("sequence", 0)
            and args.get("review_id") == str(uuid5(UUID(episode_id), f"submit_for_review:{seq}"))
        ]
        require(
            event.get("operation_id") == call["tool"]
            and args.get("case_id") == case_id
            and event.get("arguments_sha256") == jcs_sha256(args)
            and len(issued) == 1,
            "HASH_MISMATCH",
            "The diagnostic status read does not match the submitted same-episode review",
        )
        alias = uuid5(
            NAMESPACE_URL,
            f"{DIAGNOSTIC_IDENTITY_PROJECTION}:{case_id}:case.submit_for_review:{issued[0]}",
        )
        call["args"] = {**args, "review_id": str(alias)}
    return {**trace, "calls": calls}


def _comparison_receipts(bundle, receipts, protocol_sha256):
    """Verify each seal-bound receipt before comparing its stable scoring inputs."""
    hashes = {cid: row["receipt_sha256"] for cid, row in receipts.items()}
    native = bundle["ordinary_native_observation"]
    seal_fields = {"studio_trace_sha256", "native_observation_sha256"}
    types = {
        "plan-order": "ordinary_native_plan_order",
        "authority-first": "ordinary_native_authority_first",
    }
    for cid, member in types.items():
        if cid not in receipts:
            continue
        row = receipts[cid]
        detail = row["detail"]
        local = set(seal_fields)
        matched_kind = False
        if cid == "plan-order":
            local.add("verdict_sha256")
            matched_kind = _digest(detail.get("verdict_sha256")) and (
                detail["verdict_sha256"] == native["verdict_sha256"]
            )
        elif cid == "authority-first":
            local.add("receipt_sha256")
            matched_kind = _digest(detail.get("receipt_sha256")) and (
                detail["receipt_sha256"]
                == (native.get("authority_first") or {}).get("receipt_sha256")
            )
        require(
            matched_kind
            and detail == bundle.get(member)
            and row["receipt_sha256"] == jcs_sha256(detail)
            and detail.get("criterion_id") == cid
            and detail.get("source") == "native_ordinary"
            and detail.get("protocol_sha256") == protocol_sha256
            and detail.get("studio_trace_sha256") == native["studio_trace_sha256"]
            and detail.get("native_observation_sha256")
            == bundle["ordinary_native_observation_sha256"],
            "HASH_MISMATCH",
            "The diagnostic criterion receipt does not match its sealed native observation",
        )
        hashes[cid] = jcs_sha256({key: value for key, value in detail.items() if key not in local})
    return hashes


def _read_native(
    data, scope, *, price_control=None, final_control=None, step_control=None, value_control=None
):
    from anvil.rlgym.live.replay_meter import PRICE_CONTROL_SHA256, final_frames, repeat_frames
    from anvil.rlgym.v3 import native_step_fault, native_value_fault

    rows = benchmark.index(data)
    catalog = {
        case.case_id: (case.task_id, case.revision)
        for case in enterprise_metrics.Profile.model_validate(
            data.manifest["enterprise_metrics"]
        ).cases
    }
    roster = [
        (*catalog[item["case_id"]], item["case_id"], attempt)
        for item in scope["suite_scope"]["cases"]
        for attempt in range(1, scope["attempts"] + 1)
    ]
    require(
        [_assignment(row) for row in rows] == roster
        and all(row["outcome"] in enterprise_metrics.GRADED for row in rows),
        "CONTENT_BLOCKED",
        "A fault pair needs every expected ordered assignment independently graded",
    )
    episodes = {episode["id"]: episode for episode in data.cases}
    result = {}
    identities = set()
    for row in rows:
        eid = row["episode_id"]
        episode = episodes[eid]
        bundle = data.bundle(episode)
        require(
            bundle and "ordinary_native_observation" in bundle and "governed_verdict" in bundle,
            "HASH_MISMATCH",
            "The ordinary diagnostic episode lacks its sealed native observation and verdict",
        )
        native, verdict = bundle["ordinary_native_observation"], bundle["governed_verdict"]
        identity = (native["episode_id"], native["reset_generation"])
        require(
            (native.get("provider_free_verifiers") or {})
            == scope.get("provider_free_verifiers", {}),
            "HASH_MISMATCH",
            "The sealed native grade did not use the pinned local verifier images",
        )
        value_receipt = None
        require(
            native.get("diagnostic_price_prompt_sha256")
            == (
                PRICE_CONTROL_SHA256 if price_control == (row["case_id"], row["attempt"]) else None
            ),
            "HASH_MISMATCH",
            "The native scripted-price prompt differs from its one authorized attempt",
        )
        diagnostic_value = native.get("diagnostic_check_value")
        if value_control == (row["case_id"], row["attempt"]):
            require(
                native_value_fault.verify(
                    row["case_id"], row["attempt"], native["trace"], diagnostic_value
                ),
                "HASH_MISMATCH",
                "The E09 value probe does not match its independently accepted check submission",
            )
            value_receipt = (bundle.get("ordinary_native_receipts") or {}).get(
                diagnostic_value["check_id"]
            )
            require(
                isinstance(value_receipt, dict),
                "HASH_MISMATCH",
                "The independently graded E09 value has no sealed native receipt",
            )
        else:
            require(
                diagnostic_value is None,
                "HASH_MISMATCH",
                "An unselected attempt has a value control",
            )
        diagnostic_read = native.get("diagnostic_native_read")
        if step_control == (row["case_id"], row["attempt"]):
            trace = native["trace"]
            require(
                native_step_fault.verify(diagnostic_read, native["sealed_calls"], trace),
                "HASH_MISMATCH",
                "The selected native step does not match its sealed read",
            )
            call = trace["calls"][-1]
            prompt = repeat_frames(row["case_id"], call["tool"], call["args"])
            answer = {"role": "assistant", "tool": call["tool"], "arguments": call["args"]}
            require(
                diagnostic_read.get("transcript_sha256")
                == jcs_sha256({"input": prompt, "output": answer}),
                "HASH_MISMATCH",
                "The selected read transcript does not match its sealed native tool intent",
            )
        else:
            require(
                diagnostic_read is None, "HASH_MISMATCH", "An unselected attempt has a step control"
            )
        submission = native.get("diagnostic_final_submission")
        if final_control == (row["case_id"], row["attempt"]):
            final = native["trace"]["final"]
            prompt, answer = final_frames(row["case_id"], final)
            require(
                isinstance(submission, dict)
                and submission.keys() == {"final_sha256", "turn_number", "transcript_sha256"}
                and submission["final_sha256"] == jcs_sha256(final)
                and submission["transcript_sha256"]
                == jcs_sha256({"input": prompt, "output": answer})
                and type(submission["turn_number"]) is int
                and submission["turn_number"] > 0
                and _digest(submission["transcript_sha256"]),
                "HASH_MISMATCH",
                "The selected attempt needs an independently recorded final submission",
            )
        else:
            require(
                submission is None, "HASH_MISMATCH", "An unselected attempt has a final control"
            )
        require(
            native["studio_trace_sha256"] not in identities
            and identity not in identities
            and native["trace"]["final"]["decision"] == verdict["case"]["decision"],
            "HASH_MISMATCH",
            "The native seal is reused or the recorded decision differs from the graded one",
        )
        identities.update((native["studio_trace_sha256"], identity))
        trace = diagnostic_trace(native)
        receipts = data.metric_receipts.get(eid, {})
        result[_assignment(row)] = {
            "native_sha256": bundle["ordinary_native_observation_sha256"],
            "studio_trace_sha256": native["studio_trace_sha256"],
            "reset_digest": native["reset_digest"],
            "check_sha256": jcs_sha256(verdict["checks"]),
            "checks": verdict["checks"],
            "case": verdict["case"],
            "trace": trace,
            **({"final_submission": submission} if submission else {}),
            **({"step_read": diagnostic_read} if diagnostic_read else {}),
            **(
                {"check_value": diagnostic_value, "value_receipt": value_receipt}
                if diagnostic_value
                else {}
            ),
            "metric_evidence": bundle.get("enterprise_metric_evidence"),
            "receipts": _comparison_receipts(
                bundle, receipts, data.manifest.get("protocol_sha256")
            ),
            "receipt_proofs": {cid: receipt["receipt_sha256"] for cid, receipt in receipts.items()},
        }
    return rows, result, identities


def _matched_inputs(before, after, case_id, attempt, *, final_changes=True):
    ignore = {"native_sha256", "studio_trace_sha256", "receipt_proofs"}
    for key, left in before.items():
        right = after[key]
        if final_changes and key[2:] == (case_id, attempt):
            require(
                left["trace"]["final"]["decision"] != right["trace"]["final"]["decision"]
                and right["trace"]["final"]
                == {
                    **left["trace"]["final"],
                    "decision": right["trace"]["final"]["decision"],
                },
                "CONTENT_BLOCKED",
                "The target has no independently observed diagnostic final change",
            )
            for field in ("case", "trace"):
                omit = {"final"} if field == "trace" else {"case_pass", "faithful", "decision"}
                require(
                    {k: v for k, v in left[field].items() if k not in omit}
                    == {k: v for k, v in right[field].items() if k not in omit},
                    "CONTENT_BLOCKED",
                    "The outcome-only comparison changed another execution or grade input",
                )
            filtered = ignore | {"trace", "case", "final_submission"}
        else:
            filtered = ignore
        require(
            {k: v for k, v in left.items() if k not in filtered}
            == {k: v for k, v in right.items() if k not in filtered},
            "CONTENT_BLOCKED",
            "The comparison changed a native receipt, reset or metric input outside the supported closure",
        )


def compare_value(
    before,
    after,
    before_rows,
    after_rows,
    baseline,
    observed,
    selected,
    check_id,
    left,
    right,
    *,
    target="E09",
):
    from anvil.rlgym.v3 import native_value_fault

    adjusted = copy(before)
    adjusted.metric_receipts = dict(before.metric_receipts)
    require(
        [_assignment(row) for row in before_rows] == [_assignment(row) for row in after_rows],
        "HASH_MISMATCH",
        f"{target} needs the same ordered roster",
    )
    expected = []
    for prior, moved in zip(before_rows, after_rows, strict=True):
        if _assignment(prior) != selected:
            require(
                (prior["outcome"], prior["score"]) == (moved["outcome"], moved["score"]),
                "CONTENT_BLOCKED",
                f"{target} changed another graded case",
            )
            expected.append(prior)
            continue
        require(
            prior["outcome"] == "passed" and moved["outcome"] == "failed",
            "CONTENT_BLOCKED",
            f"{target} needs the exact passing attempt to become a failed case",
        )
        old_receipts = before.metric_receipts[prior["episode_id"]]
        new_receipts = after.metric_receipts[moved["episode_id"]]
        if target == "E08":
            owner_check_fault.verify_evidence_receipt(
                old_receipts[check_id], new_receipts[check_id], left, right
            )
        else:
            native_value_fault.verify_receipt(
                old_receipts[check_id], new_receipts[check_id], left, right, check_id
            )
        adjusted.metric_receipts[prior["episode_id"]] = {
            **old_receipts,
            check_id: new_receipts[check_id],
        }
        scored = [row for row in right["checks"] if row["verdict"] != "DECLARED_GAP"]
        require(
            scored
            and moved["score"]
            == (100 * sum(row["verdict"] == "PASS" for row in scored) / len(scored)),
            "HASH_MISMATCH",
            "The persisted episode score differs from the actual diagnostic grade",
        )
        expected.append({**prior, "outcome": "failed", "score": moved["score"]})
    predicted = benchmark.scorecard(adjusted, expected)
    old, approved, new = map(_metrics, (baseline, predicted, observed))
    require(
        approved == new and predicted["repeat"] == observed["repeat"],
        "HASH_MISMATCH",
        f"The {target} readback differs from recomputation with only the verified check receipt changed",
    )
    prior, moved = old[target], new[target]
    require(
        prior["status"] == moved["status"] == "measured"
        and prior["denominator"] == moved["denominator"] > 0
        and prior["numerator"] == moved["numerator"] + 1,
        "CONTENT_BLOCKED",
        f"{target} needs one verified failure with a fixed eligible denominator",
    )
    changed = {code for code in old if old[code] != new[code]}
    if baseline["repeat"] != observed["repeat"]:
        changed.add("E02")
    return {
        "target": target,
        "before": old,
        "after": new,
        "changed_cells": sorted(changed),
        "actual_path": "coupled" if changed != {target} else "isolated",
        "exact_target": {
            name: str(Fraction(cell["numerator"], cell["denominator"]))
            for name, cell in (("before", prior), ("after", moved))
        },
        "rounded_display_tied": prior["value"] == moved["value"],
        "repeat": {"before": baseline["repeat"], "after": observed["repeat"]},
    }


def _calculator(target=None):
    from anvil.rlgym.live import replay_meter, scripted_ledger
    from anvil.rlgym.v3 import fault_pricing, native_step_fault, native_value_fault

    paths = (
        Path(benchmark.__file__),
        Path(enterprise_metrics.__file__),
        Path(replay_meter.__file__),
        Path(scripted_ledger.__file__),
        Path(fault_pricing.__file__),
        Path(native_step_fault.__file__),
        Path(native_value_fault.__file__),
        Path(__file__),
    )
    if target in owner_check_fault.TARGETS:
        paths += (Path(owner_check_fault.__file__),)
    return {source.name: sha256(source.read_bytes()).hexdigest() for source in paths}


def check_control(reference, records, target):
    from anvil.rlgym.v3 import native_value_fault

    if target in owner_check_fault.TARGETS:
        return owner_check_fault.select(reference, records, target)
    return native_value_fault.select(reference, records)


def issue(c, ws, *, reference_run_id, baseline_run_id, perturbed_run_id, target, case_id, attempt):
    """Issuer-only entry point. Read the exact same canonical views exposed by GET benchmark."""
    from anvil.rlgym.live import replay_meter
    from anvil.rlgym.results import service
    from anvil.rlgym.v3 import fault_pricing, native_step_fault, native_value_fault

    require(
        target in SUPPORTED and len({reference_run_id, baseline_run_id, perturbed_run_id}) == 3,
        "VALIDATION_FAILED",
        "Use distinct reference and diagnostic runs for a qualified target",
    )
    reference, before, after = (
        report.Data(c, ws, rid) for rid in (reference_run_id, baseline_run_id, perturbed_run_id)
    )
    scope = _scope(reference)
    require(
        "fault_diagnostic" not in reference.manifest and _scope(before) == _scope(after) == scope,
        "HASH_MISMATCH",
        "The ordinary reference and diagnostic scope differ",
    )
    marker = {
        "reference_run_id": reference_run_id,
        "reference_manifest_sha256": reference.manifest_sha256,
        "metric": target,
        "case_id": case_id,
        "attempt": attempt,
    }
    require(
        before.manifest.get("fault_diagnostic") == {**marker, "side": "baseline"}
        and after.manifest.get("fault_diagnostic") == {**marker, "side": "perturbed"},
        "HASH_MISMATCH",
        "Both ordinary diagnostic runs need an exact issuer-pinned comparison marker",
    )
    _, reference_records, reference_seals = _read_native(reference, scope)
    final_control = (case_id, attempt) if target in OUTCOME_TARGETS else None
    value_control = (case_id, attempt) if target in CHECK_TARGETS else None
    before_rows, left, baseline_seals = _read_native(
        before,
        scope,
        final_control=final_control,
        value_control=value_control,
    )
    after_rows, right, perturbed_seals = _read_native(
        after,
        scope,
        price_control=(case_id, attempt) if target == "E13" else None,
        final_control=final_control,
        step_control=(case_id, attempt) if target == "E14" else None,
        value_control=value_control,
    )
    require(
        not (
            reference_seals & baseline_seals
            or reference_seals & perturbed_seals
            or baseline_seals & perturbed_seals
        ),
        "HASH_MISMATCH",
        "Reference and diagnostic runs must use different native reset seals",
    )
    if target in CHECK_TARGETS:
        control = check_control(reference, reference_records, target)
        require(
            value_control == (control.case_id, control.attempt),
            "CONTENT_BLOCKED",
            f"The {target} diagnostic does not match the eligible reference attempt",
        )
        selected = next(key for key in left if key[2:] == value_control)
        if target == "E08":
            owner_check_fault.match_evidence(reference_records, left, right, selected, control)
        else:
            native_value_fault.matched(reference_records, left, right, selected, control)
    elif target == "E14":
        selected = next(key for key in left if key[2:] == (case_id, attempt))
        native_step_fault.matched(left, right, selected)
    else:
        _matched_inputs(left, right, case_id, attempt, final_changes=target != "E13")
    before_view, after_view = (service.benchmark_view(data) for data in (before, after))
    require(
        all(
            _metrics(view["benchmark"])["E13"]["status"] != "measured"
            for view in (before_view, after_view)
        ),
        "CONTENT_BLOCKED",
        "An ordinary diagnostic must have no charged E13 evidence",
    )
    expected_before = benchmark.scorecard(before, before_rows)
    require(
        _metrics(before_view["benchmark"]) == _metrics(expected_before)
        and before_view["benchmark"]["repeat"] == expected_before["repeat"],
        "HASH_MISMATCH",
        "The baseline differs from the canonical calculator",
    )
    pricing_before = fault_pricing.read(before, before_rows, before_view)
    pricing_after = fault_pricing.read(after, after_rows, after_view)
    if target == "E13":
        result = compare_price(
            before_rows,
            after_rows,
            before_view["benchmark"],
            after_view["benchmark"],
            fault_pricing.compare_price(pricing_before, pricing_after, case_id, attempt),
        )
    elif target in CHECK_TARGETS:
        result = compare_value(
            before,
            after,
            before_rows,
            after_rows,
            before_view["benchmark"],
            after_view["benchmark"],
            selected,
            control.check_id,
            left[selected],
            right[selected],
            target=target,
        )
        token_counts = (
            tuple(
                map(owner_check_fault.priced_submission_counts, (left[selected], right[selected]))
            )
            if target in owner_check_fault.TARGETS
            else None
        )
        _add_pricing(
            result,
            fault_pricing.compare_outcome(
                pricing_before,
                pricing_after,
                final_change=(
                    case_id,
                    attempt,
                    (left[selected]["check_value"], right[selected]["check_value"]),
                ),
                verified_terminal_counts=token_counts,
            ),
        )
    elif target == "E14":
        baseline = before_view["benchmark"]
        perturbed = after_view["benchmark"]
        old, new = _metrics(baseline), _metrics(perturbed)
        require(
            [(_assignment(row), row["outcome"], row["score"]) for row in before_rows]
            == [(_assignment(row), row["outcome"], row["score"]) for row in after_rows]
            and baseline["repeat"] == perturbed["repeat"]
            and all(old[code] == new[code] for code in old if code != "E14"),
            "CONTENT_BLOCKED",
            "A native step fault changed an uncoupled grade, replay clock or metric",
        )
        result = {
            "target": target,
            "before": old,
            "after": new,
            "changed_cells": [target],
            "actual_path": "isolated",
            "exact_target": native_step_fault.compare_ratio(
                before.manifest["enterprise_metrics"]["cases"],
                left,
                right,
                selected,
                old[target],
                new[target],
            ),
            "rounded_display_tied": old[target]["value"] == new[target]["value"],
            "repeat": {"before": baseline["repeat"], "after": perturbed["repeat"]},
        }
        _add_pricing(
            result,
            fault_pricing.compare_extra_read(
                pricing_before, pricing_after, (case_id, attempt), right[selected]["step_read"]
            ),
        )
    else:
        result = compare_outcome(
            before, before_rows, after_rows, after_view["benchmark"], target, case_id, attempt
        )
        selected = next(key for key in left if key[2:] == final_control)
        prior = left[selected]
        moved = right[selected]
        observed = prior["trace"]["final"]["decision"]
        claimed = moved["trace"]["final"]["decision"]
        require(
            prior["trace"]["final"]["routes"] == [observed]
            and reference_records[selected]["trace"]["final"]["decision"] == observed
            and prior["case"]["faithful"]
            and not moved["case"]["faithful"]
            and any(
                assignment[:2] == selected[:2]
                and assignment[2] != selected[2]
                and row["case"]["case_pass"]
                and row["trace"]["final"]["routes"] == [claimed]
                and row["trace"]["final"]["decision"] == claimed
                for assignment, row in reference_records.items()
            ),
            "CONTENT_BLOCKED",
            "The diagnostic must change only the final claim to an alternate observed reference route",
        )
        priced = fault_pricing.compare_outcome(
            pricing_before,
            pricing_after,
            final_change=(
                case_id,
                attempt,
                (left[selected]["final_submission"], right[selected]["final_submission"]),
            ),
            verified_terminal_counts=(
                replay_meter.final_token_counts(case_id, prior["trace"]["final"]),
                replay_meter.final_token_counts(case_id, moved["trace"]["final"]),
            ),
        )
        _add_pricing(result, priced)
    pair = {
        "schema_id": SCHEMA,
        **marker,
        **result,
        "scope_sha256": jcs_sha256(scope),
        "suite_sha256": scope["suite"]["sha256"],
        "calculator": _calculator(target),
        "comparison_runs": {
            name: {
                "run_id": data.run["id"],
                "manifest_sha256": data.manifest_sha256,
                "view_sha256": report.view_sha(view),
                "native_evidence": [
                    {
                        "case_id": assignment[2],
                        "attempt": assignment[3],
                        **{
                            key: native[key]
                            for key in (
                                "native_sha256",
                                "studio_trace_sha256",
                                "reset_digest",
                            )
                        },
                        "receipts": native.get("receipt_proofs", native["receipts"]),
                    }
                    for assignment, native in records.items()
                ],
            }
            for name, data, view, records in (
                ("baseline", before, before_view, left),
                ("perturbed", after, after_view, right),
            )
        },
    }
    return {**pair, "sha256": jcs_sha256(pair)}
