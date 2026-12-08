"""Verify the protected A202 H02-only exclusion and its disclosure-safe report projection."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from anvil.rlgym.common import require
from anvil.rlgym.plugins.contract import jcs_sha256

CHECK = "h02-recipient-acceptance"
SOURCE = "b6dd6179950ca4ff7757d934bd390503f74af53a344f76b203dc9c52d9cd8ec9"
LOCATOR = "INV-01 step 5, normalized characters [1745,1899)"
ROUTE = "send_filing_review"
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["studio.h02-acceptance-exclusion.v1"]
    case_id: Annotated[str, StringConstraints(min_length=1)]
    check_id: Literal["h02-recipient-acceptance"]
    clause_id: Literal["INV-01"]
    source_sha256: Digest
    source_locator: str
    status: Literal["EXCLUDED"]
    reason: Literal["recipient_authority_unissued"]
    authority: Literal["A202"]
    receipt_sha256: Digest


def _source_matches(value, case_id):
    try:
        receipt = Receipt.model_validate(value)
    except ValidationError:
        return False
    return (
        receipt.case_id == case_id
        and receipt.source_sha256 == SOURCE
        and receipt.source_locator == LOCATOR
        and jcs_sha256(receipt.model_dump(exclude={"receipt_sha256"})) == receipt.receipt_sha256
    )


def verified(receipt, family, truth):
    """Consume only from an issuer-pinned ordinary compile companion after hash verification."""
    if receipt is None:
        return ()
    require(
        family == "aml-uc2"
        and truth["decision"] == ROUTE
        and f"route:{ROUTE}" in truth["valid_plan"]["steps"]
        and _source_matches(receipt, truth["case_id"])
        and all(row["check_id"] != CHECK for row in truth["expected"]),
        "CONTENT_BLOCKED",
        "The H02 exclusion does not match its eligible case, source, or separate check scope",
    )
    return (receipt,)


def report_rows(sealed, verdict, episode_id, case_id, manifest_sha):
    """Project a genuine exclusion independently of the case-level scoring disposition."""
    scope = sealed.get("governed_check_exclusions") or {}
    checks = scope.get("checks")
    if not (
        sealed.get("episode_id") == episode_id
        and sealed.get("manifest_sha256") == manifest_sha
        and scope.get("verdict_sha256") == jcs_sha256(verdict)
        and isinstance(checks, list)
        and len(checks) == 1
        and _source_matches(checks[0], case_id)
        and all(row["check_id"] != CHECK for row in verdict["checks"])
    ):
        return []
    return [{key: checks[0][key] for key in ("check_id", "status", "reason")}]
