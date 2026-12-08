"""Evaluate an A-133 narrative as data against a protected required-elements rubric."""

import re
from decimal import Decimal
from math import isfinite
from unicodedata import normalize

from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import kinds

NORMALIZATION = "unicode_nfkc_casefold_v1"
QUALITY = "not graded in pilot (no qualified judge)"
COMPARE = "required_elements"
_SHA = re.compile(r"^[a-f0-9]{64}$")
_NUMBER = re.compile(r"(?<![\w.\-])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![\w\-]|[.,]\d)")


def qualified(receipt, clauses):
    if (
        not isinstance(receipt, dict)
        or receipt.get("normalization") != NORMALIZATION
        or receipt.get("gaps")
        or set(receipt) - {"normalization", "elements", "gaps", "receipt_sha256"}
        or receipt.get("receipt_sha256")
        != jcs_sha256({key: value for key, value in receipt.items() if key != "receipt_sha256"})
    ):
        return False
    elements = receipt.get("elements")
    if not isinstance(elements, list) or not elements:
        return False
    seen = set()
    for row in elements:
        if not isinstance(row, dict):
            return False
        cid, comparison, value = row.get("id"), row.get("comparison"), row.get("value")
        digest, locator = row.get("source_sha256"), row.get("source_locator")
        if (
            not isinstance(cid, str)
            or not cid
            or cid in seen
            or not isinstance(row.get("clause_id"), str)
            or row["clause_id"] not in clauses
            or not isinstance(digest, str)
            or not _SHA.fullmatch(digest)
            or not isinstance(locator, str)
            or not locator.strip()
            or not isinstance(comparison, str)
            or comparison not in {"exact", "numeric_tolerance", "set"}
            or not _valid_value(value)
            or (comparison == "set" and not isinstance(value, list))
            or (
                comparison == "numeric_tolerance"
                and (
                    not _number(value) or not _number(row.get("tolerance")) or row["tolerance"] < 0
                )
            )
        ):
            return False
        seen.add(cid)
    return True


def _number(value):
    return (type(value) is int and abs(value) <= 2**53 - 1) or (
        type(value) is float and isfinite(value)
    )


def _scalar(value):
    return _number(value) or (isinstance(value, str) and bool(value.strip()))


def _valid_value(value):
    return _scalar(value) or (
        isinstance(value, list) and bool(value) and all(_scalar(x) for x in value)
    )


def _same_type(actual, expected):
    if _number(expected):
        return _number(actual)
    if isinstance(expected, list):
        return isinstance(actual, list) and all(_scalar(x) for x in actual)
    return isinstance(actual, str)


def _fold(text):
    return " ".join(normalize("NFKC", text).casefold().split())


def _mentioned(value, narrative):
    if isinstance(value, list):
        return bool(value) and all(_mentioned(item, narrative) for item in value)
    if _number(value):
        return any(
            Decimal(part.replace(",", "")) == Decimal(str(value))
            for part in _NUMBER.findall(narrative)
        )
    if not isinstance(value, str) or not value.strip():
        return False
    return bool(re.search(r"(?<!\w)" + re.escape(_fold(value)) + r"(?!\w)", narrative))


def grade(receipt, output, *, clauses):
    if not qualified(receipt, clauses):
        return {"verdict": "blocked", "elements": [], "narrative_quality": QUALITY}
    value = output if isinstance(output, dict) and set(output) == {"text", "elements"} else {}
    text, submitted = value.get("text"), value.get("elements")
    narrative = _fold(text) if isinstance(text, str) else ""
    submitted = submitted if isinstance(submitted, dict) else {}
    results = []
    for element in receipt["elements"]:
        eid, wanted = element["id"], element["value"]
        present = eid in submitted
        actual = submitted.get(eid)
        comparison = element["comparison"]
        how = "numeric" if comparison == "numeric_tolerance" else comparison
        matches = _same_type(actual, wanted) and kinds._compare(how, actual, wanted, element)
        results.append(
            {
                "element_id": eid,
                "clause_id": element["clause_id"],
                "value": ("pass" if matches else "fail") if present else "missing",
                "presence": ("pass" if _mentioned(actual, narrative) else "fail")
                if present
                else "not_evaluated",
            }
        )
    passed = all(item["value"] == item["presence"] == "pass" for item in results)
    return {
        "verdict": "pass" if passed else "fail",
        "elements": results,
        "narrative_quality": QUALITY,
    }
