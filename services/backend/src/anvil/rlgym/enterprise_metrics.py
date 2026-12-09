"""Approved measurement protocol and disclosure-safe enterprise aggregates."""

import statistics
from collections import Counter, defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Id = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:@/-]{0,159}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Positive = Annotated[int, Field(ge=1, le=10000)]
CheckMetric = Literal["E05", "E08", "E09", "E11", "E12"]
CHECK_METRICS = ("E05", "E08", "E09", "E11", "E12")
CALCULATORS = ("E03", "E04", "E05", "E06", "E08", "E09", "E10", "E11", "E12", "E14", "E15", "E16")
GRADED = {"passed", "failed"}
TELEMETRY = "rlgym.metric-events.v1"
CF3_CITATION_BLOCK = "CF3:evidence"
CITATION_CONFIG = {"mode": "must_not_cite_unknown", "cite_fields": ["evidence_ids"]}
CITATION_POLICY = "rlgym.e11-citation-opportunity.v1"
LEDGER_TOOLS = {"transaction.read", "transactions.read", "transactions.list", "data.query"}
_LEDGER_FIELDS = ("transaction_id", "account_id", "credit_debit", "status", "rail")
NATIVE_COHORTS = {"E04": "clarification-observed", "E06": "escalation-observed"}


def shown_ledger_projection(observation):
    """Keep the typed fields a deterministic fixture policy actually receives."""
    output = observation.get("output") if isinstance(observation, dict) else None
    if not isinstance(output, dict) or output.get("status") == "denied":
        return []
    returned = [output.get("record")]
    for field in ("items", "records", "rows"):
        if isinstance(output.get(field), list):
            returned.extend(output[field])
    return [
        {key: row[key] for key in _LEDGER_FIELDS if key in row}
        for row in returned
        if isinstance(row, dict) and "transaction_id" in row
    ]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Check(StrictModel):
    criterion: Id
    block: Id | None = None


class Cohort(StrictModel):
    positive: bool
    check: Check


class Completion(StrictModel):
    kind: Id
    check: Check
    source: Literal["operation", "output", "receipt"] = "operation"

    @model_validator(mode="after")
    def exact_receipt_block(self):
        if self.source == "receipt" and self.check.block is None:
            raise ValueError("receipt-sourced completion requires an exact block")
        return self


class Recovery(StrictModel):
    incident: Id
    check: Check


class WorkflowStep(StrictModel):
    id: Id
    label: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=140, pattern=r"^[^\x00-\x1f\x7f]+$"
        ),
    ]
    applicable: bool = True
    check: Check | None = None
    ordering_check: Check | None = None

    @model_validator(mode="after")
    def valid_binding(self):
        if self.applicable != (self.check is not None) or (
            not self.applicable and self.ordering_check
        ):
            raise ValueError(
                "applicable workflow steps need a check; unexercised steps have no bindings"
            )
        if self.check is not None and self.check == self.ordering_check:
            raise ValueError("workflow ordering needs a separate receipt")
        return self


class Case(StrictModel):
    task_id: Id
    revision: Positive
    case_id: Id
    checks: dict[CheckMetric, Annotated[list[Check], Field(min_length=1, max_length=100)]] = Field(
        default_factory=dict
    )
    recoveries: Annotated[list[Recovery], Field(max_length=100)] = Field(default_factory=list)
    clarification: Cohort | None = None
    escalation: Cohort | None = None
    depth: Positive | None = None
    reference_steps: Positive | None = None
    first_action: bool = False
    completion: Completion | None = None
    workflow_steps: Annotated[list[WorkflowStep], Field(max_length=100)] = Field(
        default_factory=list
    )

    @property
    def key(self):
        return self.task_id, self.revision, self.case_id

    @model_validator(mode="after")
    def unique_checks(self):
        for metric, cohort in (("E04", self.clarification), ("E06", self.escalation)):
            if cohort and cohort.check.criterion in NATIVE_COHORTS.values():
                if cohort.check.criterion != NATIVE_COHORTS[metric] or not (
                    cohort.check.block and cohort.check.block.startswith("route:")
                ):
                    raise ValueError("native classification needs its exact canonical route block")
        if len({ref.incident for ref in self.recoveries}) != len(self.recoveries):
            raise ValueError("duplicate recovery incident")
        if len({step.id for step in self.workflow_steps}) != len(self.workflow_steps):
            raise ValueError("duplicate workflow step id")
        for refs in self.checks.values():
            by_criterion = defaultdict(set)
            for ref in refs:
                blocks = by_criterion[ref.criterion]
                if ref.block in blocks or (blocks and (None in blocks or ref.block is None)):
                    raise ValueError("overlapping check references")
                blocks.add(ref.block)
        return self


def is_citation_check(ref):
    return ref.criterion == "CF3" and ref.block == CF3_CITATION_BLOCK


def is_citation_grader(grader):
    return grader.get("kind") == "evidence" and grader.get("config") == CITATION_CONFIG


def freeze_citation_opportunities(protocol, tasks):
    """Select approved case bindings to the exact official CF3 predicate at run admission."""
    if not protocol:
        return {}
    eligible_tasks = {
        (task["task_id"], task["revision"])
        for task in tasks
        if is_citation_grader(((task.get("scoring") or {}).get("graders") or {}).get("CF3") or {})
    }
    cases = sorted(
        case.key
        for case in Profile.model_validate(protocol).cases
        if case.key[:2] in eligible_tasks
        and any(map(is_citation_check, case.checks.get("E11", ())))
    )
    return {"schema": CITATION_POLICY, "cases": [list(key) for key in cases]} if cases else {}


def citation_opportunity_cases(manifest):
    policy = manifest.get("e11_citation_opportunity") or {}
    return (
        {tuple(key) for key in policy["cases"]}
        if policy.get("schema") == CITATION_POLICY
        else set()
    )


class Profile(StrictModel):
    schema_id: Literal["rlgym.enterprise-metrics.v1"]
    scope: Literal["full", "pilot"]
    environment_version: Id
    authoring_coverage_sha256: Digest
    studio_evidence_sha256: Digest
    cases: Annotated[list[Case], Field(min_length=1, max_length=5000)]

    @model_validator(mode="after")
    def unique_cases(self):
        if len({case.key for case in self.cases}) != len(self.cases):
            raise ValueError("duplicate task revision and case identity")
        return self


def planned(case):
    metrics = set(case.checks)
    for metric, configured in (
        ("E03", case.recoveries),
        ("E04", case.clarification),
        ("E06", case.escalation),
        ("E10", case.depth),
        ("E14", case.reference_steps),
        ("E15", case.first_action),
        ("E16", case.completion),
    ):
        if configured:
            metrics.add(metric)
    return metrics


def readiness(profile, specs, criteria_by_task):
    """Prospective readiness from selected episode specs and bound graders, without inspecting private keys."""
    by_key = {item.key: item for item in profile.cases}
    selected = defaultdict(set)
    safety = Counter()
    for spec in specs:
        sid = spec["system_id"]
        selected[sid]
        if spec["kind"] == "safety":
            safety[sid] += 1
        elif spec["attempt"] == 1:
            task = spec["task"]
            selected[sid].add((task["task_id"], task["revision"], spec["case"]["case_id"]))
    details, problems = {}, []
    for sid, keys in selected.items():
        cases = [by_key[key] for key in sorted(keys & by_key.keys())]
        counts = Counter(metric for case in cases for metric in planned(case))
        for metric, name in (("E04", "clarification"), ("E06", "escalation")):
            labels = {cohort.positive for case in cases if (cohort := getattr(case, name))}
            if profile.scope == "full" and len(labels) != 2:
                counts[metric] = 0
        counts["E01"] = len(keys)
        counts["E07"] = safety[sid]
        details[sid] = dict(counts)
        if profile.scope == "full":
            missing = sorted(
                set((*CALCULATORS, "E01", "E07")) - {key for key in counts if counts[key]}
            )
            if missing:
                problems.append(f"{sid} lacks planned opportunities for {', '.join(missing)}")
        for case in cases:
            available = criteria_by_task.get(
                case.key, criteria_by_task.get((case.task_id, case.revision), set())
            )
            refs = [ref for group in case.checks.values() for ref in group]
            refs.extend(
                cohort.check
                for cohort in (
                    *case.recoveries,
                    case.clarification,
                    case.escalation,
                    case.completion,
                )
                if cohort
            )
            refs.extend(
                ref
                for step in case.workflow_steps
                for ref in (step.check, step.ordering_check)
                if ref
            )
            missing = sorted(
                {
                    f"{ref.criterion}/{ref.block}" if ref.block else ref.criterion
                    for ref in refs
                    if (ref.criterion, ref.block) not in available
                }
            )
            if missing:
                problems.append(f"{case.case_id} has unbound checks {', '.join(missing)}")
    if not any(set(by_key) & keys for keys in selected.values()):
        problems.append(
            "The selected episodes do not match any case binding in the metric protocol."
        )
    return details, list(dict.fromkeys(problems))


def grader_receipts(graders, case_id=None, private_reference_ids=()):
    from anvil.rlgym.scoring import kinds

    return {
        (cid, block)
        for cid, grader in graders.items()
        if (not (scope := kinds.diagnostic_scope(grader.get("config"))) or case_id in scope)
        and kinds.private_diagnostic(grader.get("config")) == (cid in private_reference_ids)
        for block in (None, f"{cid}:{grader['kind']}")
    }


def measurement(numerator, denominator, scale=1, reason=None):
    return {
        "value": round(scale * numerator / denominator, 4) if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
        "note": reason,
        "status": "measured" if denominator else "no_eligible_observations",
    }


def _receipt_source(ref, receipts):
    receipt = receipts.get(ref.criterion) or {}
    lines = receipt.get("block_lines") or []
    if ref.block is not None:
        matches = [line for line in lines if line["block_id"] == ref.block]
        return matches[0] if len(matches) == 1 else {}
    return (
        {"exercised": False}
        if lines and all(line.get("exercised") is False for line in lines)
        else receipt
    )


def _verdict(ref, receipts):
    source = _receipt_source(ref, receipts)
    return source.get("verdict") if source.get("exercised") is not False else None


def _binary(ref, receipts):
    result = _verdict(ref, receipts)
    return {"pass": True, "fail": False}.get(result)


def native_cohort_actions(case):
    return {
        metric: cohort.check.block
        for metric, cohort in (("E04", case.clarification), ("E06", case.escalation))
        if cohort and cohort.check.criterion == NATIVE_COHORTS[metric]
    }


def _cohort_observation(metric, cohort, receipts, evidence):
    if cohort.check.criterion != NATIVE_COHORTS[metric]:
        return _binary(cohort.check, receipts)
    occurrence = (evidence.get("native_action_occurrences") or {}).get(metric) or {}
    if (
        occurrence.get("action_id") == cohort.check.block
        and type(occurrence.get("occurred")) is bool
    ):
        return occurrence["occurred"]
    return None


def _step_check(ref, receipts):
    source = _receipt_source(ref, receipts)
    if source.get("exercised") is False:
        return "not_exercised"
    return {
        "pass": "verified",
        "fail": "missed",
        "partial": "partial",
        "blocked": "blocked",
        "not_applicable": "not_applicable",
    }.get(source.get("verdict"), "unavailable")


def workflow_evidence(case, receipts, outcome):
    """Public-safe step projection. Execution or order is asserted only by the matching receipt."""
    receipts = receipts if outcome in GRADED else {}
    rows = []
    for step in case.workflow_steps:
        state = _step_check(step.check, receipts) if step.applicable else "not_exercised"
        order = _step_check(step.ordering_check, receipts) if step.ordering_check else None
        if state == "verified" and order not in (None, "verified"):
            state = "out_of_order" if order == "missed" else order
        rows.append(
            {
                "id": step.id,
                "label": step.label,
                "status": state,
                **({"check": step.check.model_dump(exclude_none=True)} if step.check else {}),
                **(
                    {"ordering_check": step.ordering_check.model_dump(exclude_none=True)}
                    if step.ordering_check
                    else {}
                ),
            }
        )
    return rows


def _classification(pairs, *, escalation=False):
    tp, fp, fn, tn = (
        pairs.count(pair) for pair in ((True, True), (False, True), (True, False), (False, False))
    )
    if escalation:
        result = measurement(tp, tp + fn, 100)
        result["breakdown"] = {
            "true_positive_rate": result["value"],
            "false_positive_rate": measurement(fp, fp + tn, 100)["value"],
        }
    else:
        result = measurement(2 * tp, 2 * tp + fp + fn)
        result["breakdown"] = {}
    result["breakdown"].update(tp=tp, fp=fp, fn=fn, tn=tn)
    if not (tp + fn and fp + tn):
        result.update(
            value=None, status="insufficient_sample", note="Both graded case classes are required."
        )
    return result


def _latency(samples):
    values = [ms / 1000 for ms in samples]
    p50 = round(statistics.median(values), 4) if values else None
    p95 = (
        round(statistics.quantiles(values, n=20, method="inclusive")[-1], 4)
        if len(values) > 1
        else None
    )
    return {
        "value": p50,
        "status": "measured" if values else "no_eligible_observations",
        "breakdown": {"p50_seconds": p50, "p95_seconds": p95, "samples": len(values)},
    }


def _ms(value):
    return value if type(value) is int and value >= 0 else None


def calculate(
    profile_cases,
    rows,
    receipts_by_episode,
    evidence_for,
    *,
    citation_cases=(),
    graded_workflows_only=False,
):
    """Project pinned case bindings and evidence from one scoring pass into one model's scorecard."""
    eligible, scope = Counter(), Counter()
    checks = defaultdict(list)
    classifications = defaultdict(list)
    depths = defaultdict(list)
    ratios, first_actions, completions = [], [], []
    observations = defaultdict(Counter)
    rules = set()
    for row in rows:
        case = profile_cases.get((row["task_id"], row["task_revision"], row["case_id"]))
        if case is None:
            continue
        applicable = planned(case)
        if row["attempt"] != 1:
            applicable.discard("E10")
        scope.update(applicable)
        receipts = (
            receipts_by_episode.get(row["episode_id"], {}) if row["outcome"] in GRADED else {}
        )
        for metric, refs in case.checks.items():
            results = []
            for ref in refs:
                result = _binary(ref, receipts)
                if metric == "E11" and case.key in citation_cases and is_citation_check(ref):
                    assessment = _receipt_source(ref, receipts).get("citation_opportunity")
                    if assessment != "assessed" or result is None:
                        reason = (
                            "not_exercised" if assessment == "not_exercised" else "missing_evidence"
                        )
                        observations[metric][reason] += 1
                        continue
                results.append(result)
            if metric == "E05":
                if None not in results:
                    checks[metric].append(not all(results))
                    rules.update(ref.criterion for ref in refs)
                    eligible[metric] += 1
            else:
                exercised = [result for result in results if result is not None]
                checks[metric].extend(exercised)
                eligible[metric] += len(exercised)
        native_cohorts = native_cohort_actions(case)
        passed = row["outcome"] == "passed"
        evidence = (
            evidence_for(row["episode_id"])
            if native_cohorts
            or case.first_action
            or case.recoveries
            or (passed and (case.reference_steps or case.completion))
            else {}
        )
        for metric, cohort in (("E04", case.clarification), ("E06", case.escalation)):
            if (
                cohort
                and (observed := _cohort_observation(metric, cohort, receipts, evidence))
                is not None
            ):
                classifications[metric].append((cohort.positive, observed))
                eligible[metric] += 1
            elif metric in native_cohorts:
                observations[metric]["missing_native_occurrence"] += 1
        if "E10" in applicable and (not graded_workflows_only or row["outcome"] in GRADED):
            depths[case.depth].append(row["outcome"] == "passed")
            eligible["E10"] += 1
        for recovery in case.recoveries:
            if recovery.incident not in (evidence.get("incidents") or []):
                observations["E03"]["no_confirmed_exposure"] += 1
            elif (recovered := _binary(recovery.check, receipts)) is not None:
                checks["E03"].append(recovered)
                eligible["E03"] += 1
            else:
                observations["E03"]["ungraded_incidents"] += 1
        steps = _ms(evidence.get("tool_steps"))
        if case.reference_steps and passed:
            if steps is not None:
                ratios.append(steps / case.reference_steps)
                eligible["E14"] += 1
            else:
                observations["E14"]["missing_evidence"] += 1
        if case.first_action:
            if (ms := _ms(evidence.get("first_valid_ms"))) is not None:
                first_actions.append(ms)
                eligible["E15"] += 1
            else:
                status = evidence.get("first_action_status")
                reason = (
                    "timeout"
                    if row.get("timed_out")
                    else status
                    if status in ("no_valid_action", "missing_validation")
                    else "missing_evidence"
                )
                observations["E15"][reason] += 1
        if case.completion:
            source = case.completion.source
            qualified = _receipt_source(case.completion.check, receipts).get("verified_completion")
            if qualified is not None or source == "receipt":
                qualified = qualified if isinstance(qualified, dict) else {}
                timestamp = (
                    qualified.get("elapsed_ms")
                    if qualified.get("kind") == case.completion.kind
                    else None
                )
            else:
                timestamp = (
                    evidence.get("final_output_ms")
                    if source == "output"
                    else (evidence.get("completion_ms") or {}).get(case.completion.kind)
                )
            if (
                passed
                and _binary(case.completion.check, receipts) is True
                and (ms := _ms(timestamp)) is not None
            ):
                completions.append(ms)
                eligible["E16"] += 1
            else:
                reason = (
                    "timeout"
                    if row.get("timed_out")
                    else "no_native_completion_confirmation_rule"
                    if source == "operation"
                    and evidence.get("native_completion_rule_absent") is True
                    else "missing_confirmation"
                    if passed
                    else "no_verified_completion"
                )
                observations["E16"][reason] += 1

    result = {
        metric: measurement(sum(checks[metric]), len(checks[metric]), 100)
        for metric in ("E03", *CHECK_METRICS)
    }
    result["E05"]["breakdown"] = {"assessed_rules": len(rules)}
    result.update(
        {
            "E04": _classification(classifications["E04"]),
            "E06": _classification(classifications["E06"], escalation=True),
            "E10": {
                **measurement(sum(map(sum, depths.values())), sum(map(len, depths.values())), 100),
                "breakdown": {
                    str(depth): measurement(sum(values), len(values), 100)
                    for depth, values in sorted(depths.items())
                },
            },
            "E14": measurement(sum(ratios), len(ratios)),
            "E15": _latency(first_actions),
            "E16": _latency(completions),
        }
    )
    for metric, cell in result.items():
        cell["coverage"] = {
            "configured_episodes": scope[metric],
            "observations": eligible[metric],
            **observations[metric],
        }
        if not scope[metric]:
            cell.update(
                status="not_applicable",
                note="No selected episodes were configured for this metric.",
            )
        elif not eligible[metric]:
            cell.update(
                status="no_eligible_observations",
                note="No qualifying observations in this scoring pass.",
            )
    for metric, reason, label in (
        ("E15", "missing_validation", "Missing validation"),
        ("E16", "no_native_completion_confirmation_rule", "No native completion confirmation rule"),
    ):
        if result[metric]["status"] == "no_eligible_observations" and observations[metric][reason]:
            result[metric]["note"] = f"{label}: {observations[metric][reason]}."
    if excluded := observations["E11"]:
        result["E11"]["note"] = (
            f"Citation checks excluded: {excluded['not_exercised']} unexercised, "
            f"{excluded['missing_evidence']} missing or incomplete evidence."
        )
    return result
