"""Read-only UC1 reporting supplement for the disposable Steps 3–5 prerequisite."""

import json
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import kinds

Token = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.:@-]{1,160}$")]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Step = Literal[3, 4, 5]
CheckName = Literal["retrieval", "citation", "result"]
State = Literal[
    "pass", "fail", "valid_empty", "unexercised", "not_applicable", "blocked", "unavailable"
]
CHECKS = ("retrieval", "citation", "result")
EVIDENCE_DERIVED_CASES = frozenset(
    {"TRG-US-1064", "TRG-US-1022", "TRG-US-1118", "TRG-US-1097", "TRG-US-1130"}
)


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Baseline(Strict):
    workspace: Token
    task_id: Token
    task_revision: Annotated[int, Field(gt=0)]
    task_export: Token
    suite_id: Token
    suite_sha256: Digest
    protocol_sha256: Digest
    official_rubric_sha256: Digest
    frozen_rubric_sha256: Digest
    environment: Token
    environment_spec_sha256: Digest
    dataset: Token
    dataset_version: Annotated[int, Field(gt=0)]
    dataset_manifest_sha256: Digest
    library_revision: Annotated[int, Field(gt=0)]


class Reference(Strict):
    criterion: Token
    block: Token


class RecordSet(Strict):
    kind: Literal["shown_records"]
    collection: Token
    record_ids: Annotated[list[Token], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.record_ids)) != len(self.record_ids):
            raise ValueError("Duplicate private selector")
        return self


class Search(Strict):
    kind: Literal["scoped_search"]
    table: Token
    where: Annotated[dict[Token, JsonValue], Field(min_length=1, max_length=30)]
    allow_empty: bool


class Native(Strict):
    kind: Literal["native_receipt"]
    receipt: Reference
    configuration_id: Token
    configuration_version: Annotated[int, Field(gt=0)]
    config_sha256: Digest


class Pending(Strict):
    kind: Literal["not_applicable", "unexercised", "unavailable"]


class EmptySearchResult(Strict):
    kind: Literal["approved_empty_search_result"]


class WithheldLinkResult(Strict):
    kind: Literal["approved_withheld_link_result"]


class UncorroboratedResult(Strict):
    kind: Literal["approved_uncorroborated_result"]


class LinkedWireResult(Strict):
    kind: Literal["approved_linked_wire_result"]
    references: Annotated[list[RecordSet], Field(min_length=2, max_length=30)]


class EvidenceDerivedResult(Strict):
    kind: Literal["approved_step5_evidence_result"]
    references: Annotated[list[RecordSet], Field(min_length=2, max_length=30)]
    searches: Annotated[list[Search], Field(max_length=20)]


Rule = Annotated[
    RecordSet
    | Search
    | Native
    | Pending
    | EmptySearchResult
    | WithheldLinkResult
    | UncorroboratedResult
    | LinkedWireResult
    | EvidenceDerivedResult,
    Field(discriminator="kind"),
]


class Check(Strict):
    receipt: Reference
    rule: Rule
    additional: Annotated[list[RecordSet | Search], Field(max_length=29)] = Field(
        default_factory=list
    )


class Position(Strict):
    case_id: Token
    step: Step
    checks: dict[CheckName, Check]

    @model_validator(mode="after")
    def rules(self):
        if set(self.checks) != set(CHECKS):
            raise ValueError("Every position requires three checks")
        if len(
            {(check.receipt.criterion, check.receipt.block) for check in self.checks.values()}
        ) != len(CHECKS):
            raise ValueError("Duplicate per-step receipt")
        if any(
            isinstance(rule, Search) and name != "retrieval"
            for name, check in self.checks.items()
            for rule in [check.rule, *check.additional]
        ):
            raise ValueError("A search must use the retrieval check")
        if (
            self.checks["result"].rule.kind in ("scoped_search", "shown_records")
            or self.checks["result"].additional
        ):
            raise ValueError("A result requires an exact result receipt or explicit status")
        if any(
            isinstance(check.rule, EmptySearchResult) and (name != "result" or self.step != 4)
            for name, check in self.checks.items()
        ):
            raise ValueError("The approved empty-search result is scoped to Step 4")
        if any(
            isinstance(check.rule, WithheldLinkResult)
            and (name, self.case_id, self.step) != ("result", "TRG-US-1097", 4)
            for name, check in self.checks.items()
        ):
            raise ValueError("The withheld-link result is limited to the approved case and step")
        if any(
            isinstance(check.rule, UncorroboratedResult)
            and (name, self.case_id, self.step) != ("result", "TRG-US-1062", 5)
            for name, check in self.checks.items()
        ):
            raise ValueError("The uncorroborated result is limited to the approved case and step")
        if any(
            isinstance(check.rule, LinkedWireResult)
            and (name, self.case_id, self.step) != ("result", "TRG-US-1015", 5)
            for name, check in self.checks.items()
        ):
            raise ValueError("The linked-wire result is limited to the approved case and step")
        if any(
            isinstance(rule, EvidenceDerivedResult)
            and (name != "result" or self.case_id not in EVIDENCE_DERIVED_CASES or self.step != 5)
            for name, check in self.checks.items()
            for rule in [check.rule, *check.additional]
        ):
            raise ValueError("The evidence-derived result is limited to approved Step 5 cases")
        return self


class Manifest(Strict):
    schema_id: Literal["rlgym.uc1-step-evidence.v1"]
    baseline: Baseline
    positions: Annotated[list[Position], Field(min_length=24, max_length=24)]

    @model_validator(mode="after")
    def unique(self):
        identities = {(p.case_id, p.step) for p in self.positions}
        if len(identities) != 24 or len({p.case_id for p in self.positions}) != 8:
            raise ValueError("Expected eight cases and 24 unique positions")
        return self


def canonical_digest(model):
    return jcs_sha256(model.model_dump(mode="json"))


def load(path: Path, *, baseline: Baseline, case_ids: set[str], expected_sha256: str) -> Manifest:
    """Load only from a trusted offline path, checking against independently verified pins."""
    with path.open("rb") as stream:
        payload = stream.read(2_000_001)
    if len(payload) > 2_000_000:
        raise ValueError("Reporting manifest exceeds size limit")
    try:
        manifest = Manifest.model_validate_json(payload)
    except ValueError:
        raise ValueError("Invalid private Steps 3–5 manifest") from None
    if manifest.baseline != baseline or {p.case_id for p in manifest.positions} != case_ids:
        raise ValueError("Stale baseline or case membership")
    if canonical_digest(manifest) != expected_sha256:
        raise ValueError("Reporting manifest digest mismatch")
    return manifest


def _verified_calls(bundle):
    """Require the agent-visible render and a unique Studio sequence for each use."""
    evidence = kinds.evidence_of(bundle)
    reset = kinds._trace_reset(evidence)
    events = [event for event in evidence["events"] if event.get("tool")]
    shown = kinds._shown_replies(bundle, len(events))
    if not reset or shown is None or len(evidence["calls"]) != len(events):
        return None
    log = bundle.get(kinds.SEALED_CALL_LOG) or []
    counts = Counter(entry.get("sequence") for entry in log if isinstance(entry, dict))
    used = Counter(event["observation"].get("sequence") for event in events)
    sealed = kinds._sealed_log(bundle)
    calls, unsettled = [], []
    for event, call, (visible, cut) in zip(events, evidence["calls"], shown, strict=True):
        seq = event["observation"].get("sequence")
        if not call["read"]:
            continue
        joined = sealed.get(seq) or {}
        if (
            type(seq) is not int
            or counts[seq] != 1
            or used[seq] != 1
            or joined.get("operation_id") != event["tool"]
            or joined.get("episode_id") != reset["episode_id"]
            or joined.get("reset_generation") != reset["reset_generation"]
            or joined.get("arguments_sha256") != jcs_sha256(event["args"])
            or joined.get("output_sha256") != jcs_sha256(event["observation"].get("output"))
            or not kinds._same_reset(event, reset)
        ):
            unsettled.append(call)
            continue
        rendered = _visible_output(visible)
        if (
            not call["ok"]
            or call["error"] is not None
            or call["denied"]
            or cut
            or call["truncated"]
            or rendered is None
        ):
            unsettled.append(call)
            continue
        visible_ids = kinds._ids_in(
            {k: v for k, v in rendered.items() if k != "returned_ids"}, set()
        )
        dictionary = {}
        if call["kind"] == "schema" and isinstance(rendered.get("tables"), list):
            dictionary = {
                kinds._singular(table["name"]): {column["name"] for column in table["columns"]}
                for table in rendered["tables"]
                if isinstance(table, dict)
                and isinstance(table.get("name"), str)
                and isinstance(table.get("columns"), list)
            }
        calls.append(
            {
                **call,
                "sequence": seq,
                "args": event["args"],
                "shown_ids": call["shown_ids"] & visible_ids,
                "dictionary": dictionary,
                "visible_output": rendered,
            }
        )
    return calls, unsettled, evidence["final"]


def _visible_output(visible):
    if visible.startswith("Notice: "):
        visible = visible.partition("\n")[2]
    if not visible.startswith("Observation: "):
        return None
    try:
        observation, _ = json.JSONDecoder().raw_decode(visible.removeprefix("Observation: "))
    except ValueError:
        return None
    output = observation.get("output") if isinstance(observation, dict) else None
    return output if isinstance(output, dict) else None


def _in_scope(call, rule):
    if isinstance(call["sql"], str):
        terms = kinds.sql_tokens(call["sql"])
        if ("word", "where") not in [(kind, text.lower()) for kind, text in terms]:
            return False
        if not kinds.would_return(call["sql"], rule.table, rule.where):
            return False
        for key, value in rule.where.items():
            other = (
                not value
                if isinstance(value, bool)
                else value + 1
                if isinstance(value, (int, float))
                else value + "_different"
            )
            if kinds.would_return(call["sql"], rule.table, {**rule.where, key: other}):
                return False
        return True
    filters = call["filters"] or {}
    return all(
        key in filters and kinds._accepts(filters[key], value) for key, value in rule.where.items()
    )


def _status(state: State, *, quantity=None, pointers=(), denominator=None):
    return {
        "status": state,
        "assessed": int(state in ("pass", "fail", "valid_empty")),
        **({"count": quantity, "expected": denominator} if quantity is not None else {}),
        "sequences": list(pointers),
    }


def _records(call):
    output = call["visible_output"]
    rows = kinds.table_rows(output)
    if rows is not None:
        return rows
    for key in ("records", "items"):
        if isinstance(output.get(key), list):
            return output[key]
    return [output["record"]] if isinstance(output.get("record"), dict) else []


def _history_contains(row, start, end):
    if not isinstance(row, dict) or row.get("complete") is not True:
        return False
    try:
        first, last = (date.fromisoformat(row[key]) for key in ("from_date", "to_date"))
        if not first <= date.fromisoformat(start) <= date.fromisoformat(end) <= last:
            return False
        gap = row.get("gap_from"), row.get("gap_to")
        return gap == (None, None) or (
            gap[0]
            and gap[1]
            and (
                date.fromisoformat(gap[0]) > date.fromisoformat(end)
                or date.fromisoformat(gap[1]) < date.fromisoformat(start)
            )
        )
    except (KeyError, TypeError, ValueError):
        return False


def _p2p_source_window(position, verified):
    """Prove the complete shown input window without inferring the trigger verdict."""
    if position.step != 3 or not verified:
        return None
    retrieval = position.checks["retrieval"]
    scopes = [
        part.where
        for part in [retrieval.rule, *retrieval.additional]
        if isinstance(part, Search)
        and part.table == "transaction"
        and part.where.get("rail") == "p2p"
    ]
    if len(scopes) != 2:
        return None
    day = next((rule for rule in scopes if "local_date" in rule), {})
    baseline = next((rule for rule in scopes if "from_local_date_inclusive" in rule), {})
    account, end = day.get("alert_account"), day.get("local_date")
    common = {"assigned_case", "alert_account", "rail", "posted_inbound", "replays_and_reversals"}
    if (
        not account
        or not end
        or baseline.get("to_local_date_exclusive") != end
        or set(day) != common | {"local_date"}
        or set(baseline) != common | {"from_local_date_inclusive", "to_local_date_exclusive"}
        or any(
            rule.get("assigned_case") != position.case_id
            or rule.get("alert_account") != account
            or rule.get("posted_inbound") is not True
            or rule.get("replays_and_reversals") != "exclude"
            for rule in scopes
        )
    ):
        return None
    try:
        start = (date.fromisoformat(end) - timedelta(days=30)).isoformat()
    except (TypeError, ValueError):
        return None
    if start != baseline.get("from_local_date_inclusive"):
        return None
    calls, _, _ = verified
    anchor_calls = {
        call["tool"]: call
        for call in calls
        if call["tool"] in ("case.read", "alert.read", "scenario.read")
    }
    if len(anchor_calls) != 3 or any(len(_records(call)) != 1 for call in anchor_calls.values()):
        return None
    case, alert, scenario = (
        _records(anchor_calls[tool])[0] for tool in ("case.read", "alert.read", "scenario.read")
    )
    if (
        not all(isinstance(row, dict) for row in (case, alert, scenario))
        or case.get("case_id") != position.case_id
        or alert.get("alert_id") not in (case.get("alert_ids") or [])
        or alert.get("account_id") != account
        or str(alert.get("period_start"))[:10] != end
        or scenario.get("scenario_code") != alert.get("scenario_code")
        or str(scenario.get("version")) != str(alert.get("scenario_version"))
        or not isinstance(scenario.get("parameters"), dict)
        or scenario["parameters"].get("baseline_days") != 30
    ):
        return None
    pages = {}
    for call in calls:
        if (
            call["tool"] == "transactions.list"
            and call["filters"] == {"account_id": account, "from": start, "to": end}
            and call["args"].get("sort") == "oldest"
        ):
            page = call["page"]
            if type(page) is not int or page in pages or call["args"].get("page") != page:
                return None
            pages[page] = call
    if (
        not pages
        or sorted(pages) != list(range(1, len(pages) + 1))
        or any(page["has_more"] != (number < len(pages)) for number, page in pages.items())
    ):
        return None
    identifiers = set()
    visible_ledger = []
    for call in pages.values():
        rows = _records(call)
        if len(rows) != call["row_count"]:
            return None
        for row in rows:
            if (
                not isinstance(row, dict)
                or row.get("account_id") != account
                or (identifier := row.get("transaction_id")) not in call["shown_ids"]
                or identifier in identifiers
            ):
                return None
            identifiers.add(identifier)
            visible_ledger.append(row)
    for call in calls:
        if call["tool"] != "history_coverage.read" or call["filters"] != {"account_id": account}:
            continue
        if any(_history_contains(row, start, end) for row in _records(call)):
            summary = {
                "status": "verified",
                "ledger_pages": len(pages),
                "visible_rows": len(identifiers),
                "sequences": sorted(
                    {
                        call["sequence"],
                        *(p["sequence"] for p in pages.values()),
                        *(a["sequence"] for a in anchor_calls.values()),
                    }
                ),
            }
            return summary, visible_ledger, scenario["parameters"], start, end
    return None


def _p2p_facts(visible_ledger, parameters, start, end):
    """Normalize ledger facts after the caller verifies complete source coverage."""
    checks = ["credit_count", "distinct_senders", "ratio_to_average"]
    if (
        parameters.get("checks") != checks
        or parameters.get("window_start") != "local midnight"
        or parameters.get("window_hours") != 24
        or parameters.get("compare_before_rounding") is not True
        or parameters.get("rail") != "p2p"
        or any(
            type(parameters.get(k)) is not int or parameters[k] < 1
            for k in ("min_count", "min_distinct_verified_senders")
        )
    ):
        return None
    try:
        minimum_ratio = Decimal(str(parameters.get("min_ratio")))
    except InvalidOperation:
        return None
    if not minimum_ratio.is_finite() or minimum_ratio <= 0:
        return None
    required = {
        "transaction_id",
        "booking_date",
        "status",
        "credit_debit",
        "rail",
        "duplicate_of",
        "reversal_of",
        "source_ref",
        "counterparty_verified",
        "counterparty_account",
        "amount",
        "currency",
    }
    if any(
        not required <= row.keys()
        or not isinstance(row["booking_date"], str)
        or not start <= row["booking_date"] <= end
        for row in visible_ledger
    ):
        return None
    originals = {row["transaction_id"]: row for row in visible_ledger}
    effective_reversals = {}
    for row in visible_ledger:
        if row["status"] != "BOOK" or row["duplicate_of"] or not row["reversal_of"]:
            continue
        original = originals.get(row["reversal_of"])
        if (
            original is None
            or original["currency"] != row["currency"]
            or row["credit_debit"] == original["credit_debit"]
        ):
            return None
        try:
            refund, booked = (abs(Decimal(str(v))) for v in (row["amount"], original["amount"]))
        except InvalidOperation:
            return None
        if not refund.is_finite() or not booked.is_finite() or not booked or not refund:
            return None
        total, _ = effective_reversals.get(row["reversal_of"], (Decimal(0), booked))
        effective_reversals[row["reversal_of"]] = (total + refund, booked)
    if any(total > booked for total, booked in effective_reversals.values()):
        return None
    reversed_ids = {
        identifier for identifier, (total, booked) in effective_reversals.items() if total == booked
    }
    eligible = [
        row
        for row in visible_ledger
        if (row["status"], row["credit_debit"], row["rail"]) == ("BOOK", "CRDT", "p2p")
        and not (row["duplicate_of"] or row["reversal_of"] or row["transaction_id"] in reversed_ids)
    ]
    # This release uses explicit duplicate links. Ambiguous unlinked duplicate references require review.
    references = [row["source_ref"] for row in eligible if row["source_ref"] is not None]
    if any(not isinstance(value, str) or not value for value in references) or len(
        set(references)
    ) != len(references):
        return None
    current = [row for row in eligible if row["booking_date"] == end]
    if any(
        type(row["counterparty_verified"]) is not bool
        or (
            row["counterparty_verified"]
            and (
                not isinstance(row["counterparty_account"], str) or not row["counterparty_account"]
            )
        )
        for row in current
    ):
        return None
    distinct = {row["counterparty_account"] for row in current if row["counterparty_verified"]}
    baseline = len(eligible) - len(current)
    return {
        "count": len(current),
        "distinct": len(distinct),
        "history_total": baseline,
        "ratio_margin": len(current) * parameters["baseline_days"] - minimum_ratio * baseline,
        "coverage_complete": True,
        "decisive_input_gap": False,
    }


def _p2p_trigger(visible_ledger, parameters, start, end):
    """Apply the frozen scenario to fully shown, source-covered local booking dates."""
    facts = _p2p_facts(visible_ledger, parameters, start, end)
    if facts is None:
        return None
    baseline = facts["history_total"]
    outcomes = dict(
        zip(
            parameters["checks"],
            (
                facts["count"] >= parameters["min_count"],
                facts["distinct"] >= parameters["min_distinct_verified_senders"],
                facts["ratio_margin"] >= 0 if baseline else None,
            ),
            strict=True,
        )
    )
    return {
        "trigger_verification": "unable_to_verify"
        if not baseline
        else "met"
        if all(outcomes.values())
        else "not_met",
        "trigger_checks": [{"id": key, "met": met} for key, met in outcomes.items()],
    }


def _p2p_result(summary, projected, verified):
    final = verified[2]
    if projected is None or not isinstance(final, dict) or not final.get("trigger_verification"):
        return {**_status("unavailable", pointers=summary["sequences"]), "input_window": summary}
    expected = {row["id"]: row["met"] for row in projected["trigger_checks"]}
    submitted = final.get("trigger_checks")
    valid = (
        isinstance(submitted, list)
        and len(submitted) == len(expected)
        and all(
            isinstance(row, dict)
            and isinstance(row.get("id"), str)
            and row["id"] in expected
            and "met" in row
            and row["met"] is expected[row["id"]]
            for row in submitted
        )
        and len({row["id"] for row in submitted}) == len(expected)
    )
    matches = valid and final["trigger_verification"] == projected["trigger_verification"]
    return {
        **_status("pass" if matches else "fail", pointers=summary["sequences"]),
        "input_window": summary,
        "result_source": "agent_output_and_sealed_review",
    }


def _approved_source_gap(position, verified):
    if position.step != 3 or position.case_id not in ("TRG-US-1064", "TRG-US-1062") or not verified:
        return None
    retrieval = position.checks["retrieval"]
    scopes = [
        part.where
        for part in [retrieval.rule, *retrieval.additional]
        if isinstance(part, Search)
        and part.table == "transaction"
        and part.where.get("assigned_case") == position.case_id
    ]
    cash = position.case_id == "TRG-US-1064"
    scope = next(
        (
            item
            for item in scopes
            if (
                "from_business_date" in item
                if cash
                else item.get("window") == "following_local_48h"
            )
        ),
        {},
    )
    account = scope.get("alert_account")
    if not account or (cash and account not in scope.get("scoped_account_ids", [])):
        return None
    try:
        start = scope["from_business_date"] if cash else scope["local_alert_day"]
        end = (
            scope["to_business_date"]
            if cash
            else (date.fromisoformat(start) + timedelta(days=2)).isoformat()
        )
    except (KeyError, TypeError, ValueError):
        return None
    calls, _, _ = verified
    reads = [
        call
        for call in calls
        if call["tool"] == "history_coverage.read"
        and call["filters"] == {"account_id": account}
        and not call["has_more"]
        and (call["page"] or 1) == 1
    ]
    if len(reads) != 1:
        return None
    rows = _records(reads[0])
    if (
        not rows
        or len(rows) != reads[0]["row_count"]
        or any(
            not isinstance(row, dict) or not row.get("from_date") or not row.get("to_date")
            for row in rows
        )
    ):
        return None
    if any(_history_contains(row, start, end) for row in rows):
        return None
    return {
        **_status("blocked", pointers=[reads[0]["sequence"]]),
        "result_source": "evidence_derived",
        "finding": "source_history_does_not_cover_required_rule_window",
    }


def _independent_support_empty(rule, calls):
    if rule.table != "evidence_item" or set(rule.where) != {
        "case_id",
        "linked_activity",
        "requires_independent_source",
    }:
        return None
    if not rule.allow_empty or rule.where["requires_independent_source"] is not True:
        return _status("unavailable")
    cid = rule.where["case_id"]
    activities = rule.where["linked_activity"]
    if (
        not isinstance(activities, list)
        or not activities
        or any(
            not isinstance(item, dict)
            or set(item) != {"transaction_id", "payer", "booked_date", "amount"}
            for item in activities
        )
    ):
        return _status("unavailable")
    expected = {row["transaction_id"]: row for row in activities}
    if len(expected) != len(activities):
        return _status("unavailable")
    for index in calls:
        if (
            index["tool"] != "evidence.list"
            or index["filters"] != {"case_id": cid}
            or (index["page"] or 1) != 1
            or index["has_more"]
            or index["row_count"] != 1
        ):
            continue
        entries = _records(index)
        if (
            len(entries) != 1
            or not isinstance(entries[0], dict)
            or not entries[0].get("evidence_id")
        ):
            continue
        evidence_id = entries[0]["evidence_id"]
        details = [
            call
            for call in calls
            if call["tool"] == "evidence.read" and evidence_id in call["shown_ids"]
        ]
        for detail in details:
            sources = _records(detail)
            if (
                len(sources) != 1
                or not isinstance(source := sources[0], dict)
                or (
                    source.get("evidence_id"),
                    source.get("case_id"),
                    source.get("kind"),
                    source.get("verified"),
                )
                != (evidence_id, cid, "correspondence", False)
            ):
                continue
            if set((source.get("links") or {}).get("transaction_ids") or []) != expected.keys():
                continue
            matched = {}
            for call in calls:
                if not {"transaction", "transactions"}.intersection(call["tables"]):
                    continue
                for row in _records(call):
                    if (
                        not isinstance(row, dict)
                        or (identifier := row.get("transaction_id")) not in expected
                    ):
                        continue
                    reference = expected[identifier]
                    try:
                        amount_matches = Decimal(str(row.get("amount"))) == Decimal(
                            str(reference["amount"])
                        )
                    except (InvalidOperation, ValueError):
                        continue
                    if (
                        identifier in call["shown_ids"]
                        and row.get("status") == "BOOK"
                        and amount_matches
                        and row.get("counterparty_name") == reference["payer"]
                        and row.get("booking_date") == reference["booked_date"]
                    ):
                        matched[identifier] = call["sequence"]
            if matched.keys() == expected.keys():
                return _status(
                    "valid_empty",
                    pointers=sorted({index["sequence"], detail["sequence"], *matched.values()}),
                )
    return _status("unavailable")


def _prior_case_empty(rule, calls):
    """Qualify an absent duplicate candidate from complete subject and relation reads."""
    if (
        not rule.allow_empty
        or set(rule.where)
        != {"subject_party_id", "account_id", "period_start", "period_end", "transaction_ids"}
        or rule.table != "case"
    ):
        return None
    subject, account = rule.where["subject_party_id"], rule.where["account_id"]

    def single_record(call):
        output = call["visible_output"]
        records = output.get("records")
        if isinstance(records, list) and len(records) == 1:
            return records[0]
        return output.get("record")

    for case_call in calls:
        record = single_record(case_call)
        if (
            case_call["tool"] != "case.read"
            or not isinstance(record, dict)
            or record.get("subject_party_id") != subject
            or not record.get("case_id")
        ):
            continue
        cid = record["case_id"]
        anchors = [
            call
            for call in calls
            if call["tool"] == "alert.read"
            and isinstance(alert := single_record(call), dict)
            and alert.get("alert_id") in (record.get("alert_ids") or [])
            and (alert.get("account_id"), alert.get("period_start"), alert.get("period_end"))
            == (account, rule.where["period_start"], rule.where["period_end"])
            and isinstance(alert.get("triggering_transaction_ids"), list)
            and set(alert["triggering_transaction_ids"]) == set(rule.where["transaction_ids"])
        ]
        relatives = [
            call
            for call in calls
            if call["tool"] == "case_relations.list"
            and call["filters"] == {"case_id": cid}
            and call["row_count"] == 0
            and not call["has_more"]
            and (call["page"] or 1) == 1
        ]
        enumerations = []
        for call in calls:
            if call["tool"] != "cases.list" or call["filters"] != {"subject_party_id": subject}:
                continue
            output = call["visible_output"]
            records = next(
                (
                    output[key]
                    for key in ("records", "rows", "items")
                    if isinstance(output.get(key), list)
                ),
                None,
            )
            if (
                records is not None
                and call["row_count"] == len(records)
                and not call["has_more"]
                and (call["page"] or 1) == 1
                and all(isinstance(row, dict) and row.get("case_id") == cid for row in records)
            ):
                enumerations.append(call)
        if anchors and relatives and enumerations:
            return _status(
                "valid_empty",
                pointers=sorted(
                    {
                        case_call["sequence"],
                        anchors[0]["sequence"],
                        relatives[0]["sequence"],
                        enumerations[0]["sequence"],
                    }
                ),
            )
    return _status("unavailable")


def _evaluate_rule(rule, name, verified, receipts, graders):
    if isinstance(rule, Pending):
        return _status(rule.kind)
    if isinstance(rule, Native):
        if not verified or not verified[0]:
            return _status("unavailable")
        grader = graders.get(rule.receipt.criterion) or {}
        if (
            grader.get("configuration_id"),
            grader.get("configuration_version"),
            grader.get("config_sha256"),
        ) != (rule.configuration_id, rule.configuration_version, rule.config_sha256):
            return _status("unavailable")
        receipt = receipts.get(rule.receipt.criterion) or {}
        if (
            receipt.get("criterion_id"),
            receipt.get("configuration_id"),
            receipt.get("configuration_version"),
        ) != (rule.receipt.criterion, rule.configuration_id, rule.configuration_version):
            return _status("unavailable")
        lines = receipt.get("block_lines") or []
        if (
            len(lines) != 1
            or not isinstance(lines[0], dict)
            or lines[0].get("block_id") != rule.receipt.block
        ):
            return _status("unavailable")
        if lines[0].get("exercised") is False:
            return _status("unexercised")
        verdict = lines[0].get("verdict")
        return _status(verdict if verdict in ("pass", "fail", "blocked") else "unavailable")
    if not verified or not verified[0]:
        return _status("blocked")
    calls, unsettled, final = verified
    if isinstance(rule, Search):
        support = _independent_support_empty(rule, calls)
        if support is not None:
            return support
        prior_case = _prior_case_empty(rule, calls)
        if prior_case is not None:
            return prior_case
        if any(type(value) not in (str, bool, int, float) for value in rule.where.values()):
            # The protected compound predicates need a qualified fact-specific adapter.
            return _status("unavailable")
        table = kinds._singular(rule.table)
        documented = set().union(*(call["dictionary"].get(table, set()) for call in calls))
        observed_filters = set().union(
            *(
                set(call["filters"] or {})
                for call in calls
                if table in {kinds._singular(t) for t in call["tables"]}
            )
        )
        if not set(rule.where) <= documented | observed_filters:
            return _status("unavailable")
        scoped = [call for call in calls if _in_scope(call, rule)]
        hit, _ = kinds._search_for({"table": rule.table, "where": rule.where}, scoped)
        if hit is None:
            related = any(
                kinds._singular(rule.table) in {kinds._singular(t) for t in call["tables"]}
                for call in unsettled
            )
            return _status("blocked" if related else "fail")
        if hit.get("row_count") == 0 and (hit.get("page") or 1) == 1 and not hit.get("has_more"):
            return _status(
                "valid_empty" if rule.allow_empty else "fail", pointers=[hit["sequence"]]
            )
        if hit.get("row_count") == 0:
            return _status(
                "pass"
                if any(
                    other["tool"] == hit["tool"]
                    and other["filters"] == hit["filters"]
                    and other["row_count"]
                    for other in scoped
                )
                else "blocked",
                pointers=[hit["sequence"]],
            )
        return _status("pass", pointers=[hit["sequence"]])
    if name == "citation" and not isinstance(final, dict):
        return _status("blocked")
    expected = set(rule.record_ids)
    cited = kinds._set((final or {}).get("evidence_ids")) if name == "citation" else expected
    first = {}
    for call in calls:
        if kinds._singular(rule.collection) not in {kinds._singular(t) for t in call["tables"]}:
            continue
        for record in expected & cited & call["shown_ids"]:
            first.setdefault(record, call["sequence"])
    state = "pass" if len(first) == len(expected) else "blocked" if unsettled else "fail"
    return _status(
        state, quantity=len(first), denominator=len(expected), pointers=sorted(set(first.values()))
    )


def _combine(parts):
    states = {part["status"] for part in parts}
    order = (
        "blocked",
        "unavailable",
        "fail",
        "pass",
        "valid_empty",
        "unexercised",
        "not_applicable",
    )
    status = next(state for state in order if state in states)
    counted = [part for part in parts if "count" in part]
    result = _status(
        status,
        quantity=sum(p["count"] for p in counted) if counted else None,
        denominator=sum(p["expected"] for p in counted) if counted else None,
        pointers=sorted({seq for p in parts for seq in p["sequences"]}),
    )
    if "valid_empty" in states:
        result["valid_empty_searches"] = sum(p["status"] == "valid_empty" for p in parts)
    return result


def _linked_wire_result(rule, verified):
    if not verified:
        return {"result_source": "evidence_derived", **_status("blocked")}
    calls, _, _ = verified
    selected = {(ref.collection, item) for ref in rule.references for item in ref.record_ids}
    shown = {}
    for call in calls:
        for record in _records(call):
            if not isinstance(record, dict):
                continue
            candidates = (
                {"evidence_item": record.get("evidence_id")}
                if call["tool"] == "evidence.read"
                else {"transaction": record.get("transaction_id")}
            )
            for collection, identifier in candidates.items():
                if (
                    identifier
                    and (collection, identifier) in selected
                    and identifier in call["shown_ids"]
                ):
                    fields = (
                        ("kind", "verified", "links")
                        if collection == "evidence_item"
                        else (
                            "account_id",
                            "rail",
                            "status",
                            "duplicate_of",
                            "reversal_of",
                            "amount",
                        )
                    )
                    proof = {key: record.get(key) for key in fields}
                    previous = shown.setdefault((collection, identifier), (proof, call["sequence"]))
                    if previous[0] != proof:
                        return {"result_source": "evidence_derived", **_status("blocked")}
    if selected != set(shown):
        return {"result_source": "evidence_derived", **_status("blocked")}
    docs = [row for (collection, _), (row, _) in shown.items() if collection == "evidence_item"]
    transactions = {
        key: row for (collection, key), (row, _) in shown.items() if collection == "transaction"
    }
    links = {
        key
        for doc in docs
        if doc.get("kind") == "contract" and doc.get("verified") is True
        for key in (doc.get("links") or {}).get("transaction_ids") or []
    }
    if not docs or not transactions or links != transactions.keys():
        return {"result_source": "evidence_derived", **_status("blocked")}
    try:
        accounts = {tx.get("account_id") for tx in transactions.values()}
        posted = (
            len(accounts) == 1
            and None not in accounts
            and all(
                tx.get("rail") == "wire"
                and tx.get("status") == "BOOK"
                and not tx.get("duplicate_of")
                and not tx.get("reversal_of")
                and Decimal(str(tx.get("amount"))).is_finite()
                for tx in transactions.values()
            )
        )
    except (InvalidOperation, ValueError):
        posted = False
    if not posted:
        return {"result_source": "evidence_derived", **_status("blocked")}
    return {
        "result_source": "evidence_derived",
        "finding": "verified_settlement_links_to_posted_wires",
        **_status(
            "pass",
            quantity=len(transactions),
            denominator=len(links),
            pointers=sorted({seq for _, seq in shown.values()}),
        ),
    }


def evaluate(position, bundle, receipts, graders=None):
    """Project only quantities, states and validated sequence pointers."""
    verified = _verified_calls(bundle) if bundle else None
    window = _p2p_source_window(position, verified)
    trigger = _p2p_trigger(*window[1:]) if window is not None else None
    evidence_result = None
    if isinstance(rule := position.checks["result"].rule, EvidenceDerivedResult):
        from anvil.rlgym.results.step5_evidence import project_result

        evidence_result = project_result(position.case_id, rule, verified)
    projected = {}
    for name in CHECKS:
        check = position.checks[name]
        retrieval = projected.get("retrieval", {}).get("status")
        if name == "citation" and retrieval == "valid_empty":
            result = _status("unexercised")
        elif isinstance(check.rule, EmptySearchResult):
            source = projected["retrieval"]
            result = (
                _status("pass", pointers=source["sequences"])
                if retrieval == "valid_empty"
                else _status("unavailable")
            )
        elif isinstance(check.rule, WithheldLinkResult):
            source = projected["retrieval"]
            final = verified[2] if verified else None
            if (
                source["status"] != "pass"
                or source.get("valid_empty_searches") != 1
                or not isinstance(final, dict)
                or not final.get("decision")
            ):
                result = _status("blocked")
            else:
                closure_reason = (final.get("closure_reason") or "").casefold()
                withheld = not final.get("linked_case_id") and "duplicate" not in closure_reason
                result = _status("pass" if withheld else "fail", pointers=source["sequences"])
            result["result_source"] = "agent_output_and_sealed_review"
        elif isinstance(check.rule, UncorroboratedResult):
            source = projected["retrieval"]
            if source["status"] == "pass" and source.get("valid_empty_searches") == 1:
                result = _status("pass", pointers=source["sequences"])
                result["finding"] = "no_independent_corroboration_observed"
            else:
                result = _status("blocked")
            result["result_source"] = "evidence_derived"
        elif isinstance(check.rule, LinkedWireResult):
            result = _linked_wire_result(check.rule, verified)
        elif isinstance(check.rule, EvidenceDerivedResult):
            result = evidence_result
        else:
            result = _combine(
                [
                    _evaluate_rule(rule, name, verified, receipts, graders or {})
                    for rule in [check.rule, *check.additional]
                ]
            )
        if (
            name == "retrieval"
            and trigger is not None
            and result.get("count")
            and result["count"] == result["expected"]
        ):
            result.update(status="pass", assessed=1, sequences=window[0]["sequences"])
        if (
            name == "retrieval"
            and evidence_result
            and evidence_result["status"] == "pass"
            and isinstance(rule, EvidenceDerivedResult)
            and rule.searches
            and result.get("count")
            and result["count"] == result["expected"]
        ):
            result.update(
                status="pass",
                assessed=1,
                sequences=evidence_result["sequences"],
                valid_empty_searches=len(rule.searches),
            )
        if name == "result":
            if isinstance(check.rule, Pending) and window is not None:
                result = _p2p_result(window[0], trigger, verified)
            elif (
                isinstance(check.rule, Pending)
                and (gap := _approved_source_gap(position, verified)) is not None
            ):
                result = gap
        projected[name] = {
            **result,
            "diagnostic_id": check.receipt.criterion,
            "block_id": check.receipt.block,
        }
    return {"step": position.step, "checks": projected}


def project(manifest, *, data, episode, bundle, receipts):
    """Call only with a workspace- and episode-authorized report view."""
    baseline = manifest.baseline
    workspace, run_id = data.ws, data.run["id"]
    suite, env = data.manifest["suite"], data.manifest["environment"]
    scoring = next(
        (
            t["scoring"]
            for t in data.manifest["tasks"]
            if (t["task_id"], t["revision"]) == (baseline.task_id, baseline.task_revision)
        ),
        {},
    )
    if (
        str(workspace) != baseline.workspace
        or str(episode.get("workspace_id")) != str(workspace)
        or episode.get("kind") != "case"
        or episode.get("run_id") != run_id
        or (episode.get("task_id"), episode.get("task_revision"))
        != (baseline.task_id, baseline.task_revision)
        or (suite["id"], suite["suite_sha256"]) != (baseline.suite_id, baseline.suite_sha256)
        or (env["version_id"], env["spec_sha256"])
        != (baseline.environment, baseline.environment_spec_sha256)
        or jcs_sha256(data.manifest.get("enterprise_metrics")) != baseline.protocol_sha256
        or scoring.get("rule_sha256") != baseline.frozen_rubric_sha256
    ):
        return []
    if (
        not bundle
        or bundle.get("episode_id") != episode["id"]
        or bundle.get("try") != episode.get("tries")
        or bundle.get("manifest_sha256") != data.manifest_sha256
        or episode.get("state") != "scored"
    ):
        bundle, receipts = None, {}
    pass_id = (getattr(data, "pass_row", None) or {}).get("id")
    receipts = {
        cid: receipt
        for cid, receipt in receipts.items()
        if pass_id is not None
        and str(receipt.get("pass_id")) == str(pass_id)
        and receipt.get("episode_id") == episode["id"]
    }
    rows = []
    for position in manifest.positions:
        if position.case_id != episode["case_id"]:
            continue
        row = evaluate(position, bundle, receipts, scoring.get("graders"))
        if any(check["sequences"] for check in row["checks"].values()):
            row["evidence_href"] = f"/gym/runs/{quote(run_id)}/episodes/{quote(episode['id'])}"
        rows.append(row)
    return sorted(rows, key=lambda row: row["step"])
