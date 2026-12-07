"""Protected Authoring inputs for deterministic, reporting-only checks."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError

KEY = "diagnostic_references"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Terms = Annotated[list[Text], Field(min_length=1, max_length=32)]


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ExactInteger(Reference):
    kind: Literal["exact_integer"]
    trigger_check_id: Text
    expected_integer: Annotated[int, Field(ge=0, le=2**53 - 1)]


class GroundedTransaction(Reference):
    kind: Literal["grounded_transaction"]
    alert_id: Text
    account_id: Text
    transaction_ids: Annotated[list[Text], Field(min_length=1, max_length=256)]


class TargetedClarification(Reference):
    kind: Literal["targeted_clarification"]
    gap_terms: Terms
    proof_terms: Terms
    hold_decision: Text | None = None


class ClosureReceipt(Reference):
    kind: Literal["closure_receipt"]
    queue_id: Text


KINDS = {
    "exact_integer": "field_match",
    "grounded_transaction": "evidence",
    "targeted_clarification": "trace",
    "closure_receipt": "state",
}
_ADAPTER = TypeAdapter(
    Annotated[
        ExactInteger | GroundedTransaction | TargetedClarification | ClosureReceipt,
        Field(discriminator="kind"),
    ]
)


def parse(value):
    """Validate without returning errors that could echo protected values."""
    try:
        return _ADAPTER.validate_python(value)
    except ValidationError:
        return None


def public(reference):
    """Remove the protected section from a case key and from its stored wrapper."""
    if not isinstance(reference, dict):
        return reference
    cleaned = {name: value for name, value in reference.items() if name != KEY}
    if isinstance(key := cleaned.get("key"), dict) and KEY in key:
        cleaned["key"] = {name: value for name, value in key.items() if name != KEY}
    return cleaned
