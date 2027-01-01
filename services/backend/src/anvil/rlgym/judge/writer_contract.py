"""Calibration writer contract v2, mirrored in Authoring's calibration writer."""

import json
import re
from pathlib import Path

CONTRACT = json.loads(Path(__file__).with_name("writer-contract.json").read_text(encoding="utf-8"))
VERSION = CONTRACT["version"]
ATTEMPTS = CONTRACT["attempts"]
SYSTEM = " ".join(CONTRACT["system"])


def records_decisions(step, points):
    """Use a procedure declaration when available, else the step and the work its tests describe."""
    declared = step.get("records_decisions")
    if isinstance(declared, bool):
        return declared
    return any(re.search(CONTRACT["decisions_required"], text, re.I)
               for text in (step["name"], *(p["text"] for p in points)))


def writer_message(case, cover, omit):
    return (
        f"JUDGED STEP:\n{json.dumps(case.get('step'), ensure_ascii=False)}\n"
        f"RECORDS DECISIONS: {'yes' if case.get('records_decisions') else 'no'}\n"
        f"CASE FACTS:\n{json.dumps(case.get('facts', {}), sort_keys=True, default=str)}\n"
        f"RIGHT ANSWER:\n{json.dumps(case.get('right_answer'), sort_keys=True, default=str)}\n"
        "COVER (tests the work must pass):\n" + "\n".join(f"- {p['text']}" for p in cover)
        + "\nOMIT (tests the work must visibly fail):\n" + "\n".join(f"- {p['text']}" for p in omit)
    )


def _normalized(text):
    return " ".join(re.findall(r"[^\W_]+", text.lower()))


def refusal(text, points, decisions):
    """Return a safe reason without including the rejected output or the input."""
    if not isinstance(text, str) or not text.strip():
        return CONTRACT["empty_reason"]
    if len(text.encode("utf-16-le")) // 2 > CONTRACT["max_length"]:
        return CONTRACT["length_reason"]
    normalized = f" {_normalized(text)} "
    for point in points:
        test = _normalized(point["text"])
        if test and f" {test} " in normalized:
            return CONTRACT["copied_reason"]
    if re.search(CONTRACT["forbidden_language"], text, re.I | re.M):
        return CONTRACT["language_reason"]
    if decisions and not any(
        len(_normalized(line).split()) >= 2 and not re.search(CONTRACT["absent_decision"], line.strip(), re.I)
        for line in re.findall(CONTRACT["decision_line"], text, re.I | re.M)
    ):
        return CONTRACT["decision_reason"]
    return None
