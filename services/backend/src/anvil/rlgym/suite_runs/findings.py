"""Key findings, written by the in-app model from the report's own figures, with the five approved safeguards:

1. Figures only: the model is given the report's figures and nothing else (no case, no transcript, no answer).
2. Every number checked: a finding with any number that is not one of the figures is left out, with the reason.
3. Each finding opens its evidence: a finding must name the figure it rests on; it links to that tab.
4. Labelled and stored: the findings carry who wrote them and how they were checked, and are stored in the report.
5. Progress and plain errors: each stage is recorded; a failure says what happened in plain words, and the report
   is still produced without findings.
"""

import re

SYSTEM = (
    "You write the key findings of a benchmark report for a bank. Use only the figures given. Write at most five "
    "findings, each one plain sentence. Every number you write must be one of the figures, exactly as given. Each "
    "finding names the one figure it rests on by its key. Never give advice, never name a model maker, never guess. "
    'Answer with JSON: {"findings": [{"text": "...", "evidence": "<figure key>"}]}'
)
LABEL = "Written by the in-app model from this report's figures only; every number checked against the tables."
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def figure_table(view):
    """The flat figures the writer may use: key -> {value, tab}. Built only from the report's own numbers."""
    out = {}
    head = view["headline"]["automatic"]
    for key, value in head.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            out[f"headline.{key}"] = {"value": value, "opens": "headline"}
    for tab in view["tabs"]:
        for key, value in tab.get("figures", {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[f"{tab['id']}.{key}"] = {"value": value, "opens": tab["id"]}
    return out


def _allowed_numbers(table):
    numbers = set()
    for entry in table.values():
        value = entry["value"]
        numbers.add(_norm(value))
    return numbers


def _norm(value):
    number = float(value)
    return str(int(number)) if number == int(number) else f"{number:g}"


def check(items, table):
    """Keep only findings whose every number is a figure and whose evidence is a figure key."""
    allowed, kept, dropped = _allowed_numbers(table), [], []
    for item in items if isinstance(items, list) else []:
        text = item.get("text") if isinstance(item, dict) else None
        evidence = item.get("evidence") if isinstance(item, dict) else None
        if not isinstance(text, str) or not text.strip():
            dropped.append({"text": text, "why": "Empty finding."})
            continue
        if evidence not in table:
            dropped.append({"text": text, "why": "It does not name a figure it rests on."})
            continue
        stray = [n for n in NUMBER.findall(text) if _norm(n) not in allowed]
        if stray:
            dropped.append(
                {"text": text, "why": f"A number is not in the tables: {', '.join(stray)}."}
            )
            continue
        kept.append({"text": text.strip(), "evidence": evidence, "opens": table[evidence]["opens"]})
    return kept[:5], dropped


def default_writer():
    from anvil.rlgym.scoring.custom_drafting import drafters

    model = next(iter(drafters().values()))
    return model.name(), model.complete


def write(view, writer=None):
    """Return the stored findings block. `writer` is (name, complete); tests give a fixed reply."""
    progress = ["Gathering the report's figures"]
    table = figure_table(view)
    try:
        name, complete = writer or default_writer()
        progress.append(f"Asking {name}")
        reply = complete(
            SYSTEM,
            "Figures (key: value):\n"
            + "\n".join(f"{key}: {entry['value']}" for key, entry in sorted(table.items())),
        )
        progress.append("Checking every number against the tables")
        kept, dropped = check((reply or {}).get("findings"), table)
        progress.append("Done")
        return {
            "state": "written",
            "writer": name,
            "label": LABEL,
            "items": kept,
            "left_out": dropped,
            "progress": progress,
            "error": None,
        }
    except Exception as failure:  # noqa: BLE001 - every failure becomes a plain message; the report still stands
        message = getattr(failure, "message", None) or "The in-app model could not be reached."
        progress.append("Stopped")
        return {
            "state": "failed",
            "writer": None,
            "label": LABEL,
            "items": [],
            "left_out": [],
            "progress": progress,
            "error": f"Key findings could not be written: {message}",
        }
