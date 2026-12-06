"""Evidence-derived Step 5 checks over complete, model-visible sealed reads."""

from datetime import date
from decimal import Decimal, InvalidOperation

from anvil.rlgym.results.step_evidence import _records, _status


def _date(value):
    return date.fromisoformat(value[:10])


def _amount(value):
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("Nonfinite amount")
    return number


def _index(calls, case_id):
    pages = [
        call
        for call in calls
        if call["tool"] == "evidence.list"
        and call["filters"] == {"case_id": case_id}
        and type(call["args"].get("page")) is int
    ]
    if (
        not pages
        or [p["page"] for p in pages] != list(range(1, len(pages) + 1))
        or any(
            page["has_more"] != (index < len(pages)) or page["row_count"] != len(_records(page))
            for index, page in enumerate(pages, 1)
        )
    ):
        raise ValueError("Incomplete permitted evidence index")
    records = [row for page in pages for row in _records(page)]
    ids = {row["evidence_id"] for row in records}
    if len(ids) != len(records):
        raise ValueError("Nonunique evidence index")
    return ids, {p["sequence"] for p in pages}


def _rows(calls, name, identifier, expected, operation=None, table=None):
    observed, pointers = {}, set()
    for call in calls:
        if (operation and call["tool"] != operation) or (table and table not in call["tables"]):
            continue
        for row in _records(call):
            if (
                not isinstance(row, dict)
                or (key := row.get(identifier)) not in expected
                or key not in call["shown_ids"]
            ):
                continue
            if key in observed and row != observed[key]:
                # Screen summaries and full reads are different fields. Repeated full proofs must agree.
                raise ValueError(f"Conflicting {name} read")
            observed[key] = row
            pointers.add(call["sequence"])
    if observed.keys() != expected:
        raise ValueError(f"Incomplete {name} read")
    return observed, pointers


def _case_anchor(calls, case_id):
    cases, seqs = _rows(calls, "case", "case_id", {case_id}, "case.read")
    case = cases[case_id]
    (aid,) = case["alert_ids"]
    alerts, alert_seqs = _rows(calls, "alert", "alert_id", {aid}, "alert.read")
    return case, alerts[aid], seqs | alert_seqs


def _cash(case, ledger, docs, calls, expected):
    pos = [row for row in docs if row["kind"] == "sales_record" and row["verified"] is True]
    slips = [row for row in docs if row["kind"] == "deposit_slip" and row["verified"] is True]
    slip_links = {item for row in slips for item in row["links"]["transaction_ids"]}
    assigned_cash = {
        key
        for key, row in ledger.items()
        if (row["status"], row["credit_debit"], row["rail"], row["currency"])
        == ("BOOK", "CRDT", "cash", "USD")
    }
    eligible = {
        key
        for key in assigned_cash
        if not (ledger[key].get("duplicate_of") or ledger[key].get("reversal_of"))
    }
    linked_accounts = {ledger[tx]["account_id"] for tx in expected}
    _, pointers = _rows(calls, "account", "account_id", linked_accounts, "account.read")
    held = set()
    for call in calls:
        if call["tool"] != "data.query" or "roles" not in call["tables"]:
            continue
        for row in _records(call):
            if (
                row["context_type"] == "account"
                and row["party_id"] == case["subject_party_id"]
                and row["role"] in {"holder", "account_holder", "owner", "primary"}
            ):
                held.add(row["context_id"])
                pointers.add(call["sequence"])
    if not linked_accounts <= held:
        raise ValueError("Account holder proof missing")
    matched = set()
    for document in pos:
        ids = set(document["links"]["transaction_ids"])
        if (
            not ids
            or not ids <= eligible & slip_links
            or matched & ids
            or sum(_amount(ledger[x]["amount"]) for x in ids)
            != _amount(document["links"]["cash_takings_usd"])
            or any(_date(ledger[x]["booking_date"]) != _date(document["dated_on"]) for x in ids)
        ):
            raise ValueError("Unverified POS deposit join")
        matched.update(ids)
    if matched != expected:
        raise ValueError("POS scope differs from approved references")
    return matched, assigned_cash, pointers, "verified_pos_support_for_assigned_cash_postings"


def _prior_note(case, ledger, docs, calls, expected):
    (note,) = docs
    relations = [
        call
        for call in calls
        if call["tool"] == "case_relations.list"
        and call["filters"] == {"case_id": case["case_id"]}
        and not call["has_more"]
        and call["row_count"] == 1
    ]
    if len(relations) != 1 or (note["kind"], note["verified"]) != ("case_note", True):
        raise ValueError("Prior note provenance incomplete")
    (relation,) = _records(relations[0])
    if (
        note["links"]["related_case_id"] != relation["related_case_id"]
        or set(note["links"]["transaction_ids"]) != expected
    ):
        raise ValueError("Prior note scope mismatch")
    first, last = (_date(relation[key]) for key in ("covered_period_start", "covered_period_end"))
    eligible = {key for key, row in ledger.items() if row["status"] == "BOOK"}
    matched = {
        key for key in eligible & expected if first <= _date(ledger[key]["booking_date"]) <= last
    }
    return (
        matched,
        eligible,
        {relations[0]["sequence"]},
        "verified_note_scope_independent_attribution_open",
    )


def _payment_match(tx, row):
    return (
        tx["remittance_info"] == row["memo"]
        and tx["counterparty_name"] == row["paid_by"]
        and _date(tx["booking_date"]) == _date(row["received_on"])
        and _amount(tx["amount"]) == _amount(row["amount_usd"])
    )


def _payments(case_id, ledger, docs, refs, searches):
    support = [doc for doc in docs if doc["evidence_id"] in refs and doc["verified"] is True]
    (reimb,) = [doc for doc in support if "received" in doc["links"]]
    (roster,) = [doc["links"]["travellers"] for doc in support if "travellers" in doc["links"]]
    reference = reimb["links"]["reference"]
    if (
        len(support) != 4
        or {doc["evidence_id"] for doc in support} != refs
        or any(doc["links"].get("reference") != reference for doc in support)
    ):
        raise ValueError("Current payment evidence does not share the approved reference")
    rows = reimb["links"]["received"]
    eligible = {
        key
        for key, row in ledger.items()
        if (row["status"], row["credit_debit"]) == ("BOOK", "CRDT")
    }
    matched, used = set(), set()
    for key in eligible:
        indices = [index for index, row in enumerate(rows) if _payment_match(ledger[key], row)]
        if len(indices) > 1 or used.intersection(indices):
            raise ValueError("Ambiguous reimbursement")
        if indices:
            (index,) = indices
            entry = rows[index]
            anchors = [
                item
                for item in roster
                if (item["name"], item["paid_by"], _amount(item["share_usd"]))
                == (entry["traveller"], entry["paid_by"], _amount(entry["amount_usd"]))
            ]
            if len(anchors) != 1:
                raise ValueError("Payment lacks unique roster anchor")
            used.add(index)
            matched.add(key)
    if len(used) != len(rows):
        raise ValueError("Unmatched reimbursement record")
    missing = eligible - matched
    where = {
        search.where["transaction_id"]: search.where
        for search in searches
        if search.allow_empty
        and search.table == "evidence_item"
        and search.where.get("case_id") == case_id
    }
    if missing != where.keys() or len(where) != len(searches):
        raise ValueError("Incomplete approved unmatched-payment search scope")
    independent = [doc for doc in docs if doc["evidence_id"] not in refs]
    for key in missing:
        tx, predicate = ledger[key], where[key]
        expected = {
            "case_id": case_id,
            "transaction_id": key,
            "payer": tx["counterparty_name"],
            "amount": tx["amount"],
            "booking_date": tx["booking_date"],
            "payment_reference": tx["remittance_info"],
        }
        if predicate != expected or any(
            key in doc["links"].get("transaction_ids", [])
            or any(_payment_match(tx, row) for row in doc["links"].get("received", []))
            for doc in independent
        ):
            raise ValueError("Unmatched-payment search needs review")
    return (
        matched,
        eligible,
        set(),
        "verified_payments_and_complete_unmatched_searches"
        if missing
        else "verified_current_payment_bundle",
    )


def project_result(case_id, rule, verified):
    result = {"result_source": "evidence_derived", **_status("blocked")}
    if not verified:
        return result
    calls, _, _ = verified
    try:
        refs = {ref.collection: set(ref.record_ids) for ref in rule.references}
        if len(refs) != len(rule.references):
            return result
        assigned, alert, sequences = _case_anchor(calls, case_id)
        ids = set(alert["triggering_transaction_ids"])
        if not ids or not refs["transaction"] <= ids:
            return result
        index_ids, index_pointers = _index(calls, case_id)
        docs_by_id, doc_pointers = _rows(
            calls, "evidence", "evidence_id", index_ids, "evidence.read"
        )
        docs = list(docs_by_id.values())
        if not refs.get("evidence_item", set()) <= index_ids or any(
            row["case_id"] != case_id for row in docs
        ):
            return result
        ledger, ledger_pointers = _rows(
            calls, "posting", "transaction_id", ids, "data.query", "transactions"
        )
        pointers = sequences | index_pointers | doc_pointers | ledger_pointers
        if case_id == "TRG-US-1064":
            matched, eligible, extra, finding = _cash(
                assigned, ledger, docs, calls, refs["transaction"]
            )
        elif case_id == "TRG-US-1097":
            matched, eligible, extra, finding = _prior_note(
                assigned, ledger, docs, calls, refs["transaction"]
            )
        elif case_id == "TRG-US-1022":
            (search,) = rule.searches
            if (
                docs
                or not search.allow_empty
                or search.table != "evidence_item"
                or search.where
                != {
                    "case_id": case_id,
                    "transaction_ids": search.where.get("transaction_ids"),
                    "requires_independent_purpose_evidence": True,
                }
                or set(search.where["transaction_ids"]) != ids
            ):
                return result
            profiles, extra = _rows(
                calls, "KYC profile", "profile_id", refs["kyc_profile"], "kyc_history.list"
            )
            if not any(
                row["party_id"] == assigned["subject_party_id"]
                and _date(row["effective_from"]) <= _date(alert["period_start"])
                and (
                    row.get("effective_to") is None
                    or _date(row["effective_to"]) >= _date(alert["period_end"])
                )
                for row in profiles.values()
            ):
                return result
            matched, eligible, finding = (
                set(),
                ids,
                "no_independent_purpose_evidence_in_complete_scope",
            )
        else:
            matched, eligible, extra, finding = _payments(
                case_id, ledger, docs, refs["evidence_item"], rule.searches
            )
        return {
            "result_source": "evidence_derived",
            "finding": finding,
            **_status(
                "pass",
                quantity=len(matched),
                denominator=len(eligible),
                pointers=sorted(pointers | extra),
            ),
        }
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError):
        return result
