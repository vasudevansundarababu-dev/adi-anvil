"""Capture model-stated reasons next to the step results in the episode."""

STEP_REASON_MAX_CHARACTERS = 600


def seal(transcript):
    reasons = {}
    for step, reason in transcript.get("reasons", {}).items():
        if isinstance(reason, str) and reason.strip():
            text = reason.strip()
            reasons[step] = {
                "text": text[:STEP_REASON_MAX_CHARACTERS],
                "shortened": len(text) > STEP_REASON_MAX_CHARACTERS,
            }
    transcript["reasons"] = reasons
    transcript.setdefault("efficiency", {}).update(
        reason_characters=sum(len(reason["text"]) for reason in reasons.values()),
        shortened_reasons=sum(reason["shortened"] for reason in reasons.values()),
    )
