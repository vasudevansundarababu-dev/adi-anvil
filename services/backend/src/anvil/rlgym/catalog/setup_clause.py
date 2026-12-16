"""The text of a confirmed Setup clause, with its sub-clauses (D-106).

A Setup rule names a document and one clause in it (a number such as "1" or "4.2", or a heading). A clause's own
text is often only its title or a lead-in ("... must obtain at least:"); the rule itself sits in the sections under it.
So a clause brings its sub-clauses with it:

- named by number N: every later section numbered N.<something> (1 -> 1.1, 1.2, 1.2.1 ...);
- named by heading: the sections after it that have no heading of their own, up to the next heading; numbered ones
  only while they run 1, 2, 3 ... (a list under the heading), since a number like 10 after "9. Receipt Rule" is a
  sibling clause.

A clause with no sub-clauses keeps exactly its own text. Authoring's rule-source check builds the same text
(apps/api/src/routes/rule-studio.ts, clauseText); keep the two in step.
"""


def _norm(text):
    return " ".join((text or "").split()).casefold()


def find(value):
    """(rows, index, how) for the one section the Setup value names; index is None if not exactly one.

    how is "number", "heading" or "phrase" (a document with no numbers or headings, named by a quoted phrase).
    """
    if not isinstance(value, dict) or not value.get("section_or_clause") or not isinstance(value.get("document"), dict):
        return [], None, None
    clause = value["section_or_clause"].strip()
    rows = [row for row in value["document"].get("sections") or [] if isinstance(row, dict)]
    hits, how = [i for i, row in enumerate(rows) if row.get("number") == clause], "number"
    if not hits:
        hits, how = [i for i, row in enumerate(rows) if (row.get("heading") or "").casefold() == clause.casefold()], "heading"
    if not hits and not any(row.get("number") or row.get("heading") for row in rows):
        phrase = _norm(clause)
        if len(phrase) >= 12 and any(phrase in _norm(row.get("text")) for row in rows):
            return rows, -1, "phrase"
    return rows, (hits[0] if len(hits) == 1 else None), how


def _children(rows, index, how):
    if how == "number":
        prefix = rows[index]["number"] + "."
        return [row for row in rows[index + 1:] if (row.get("number") or "").startswith(prefix)]
    out, expected = [], 1
    for row in rows[index + 1:]:
        if row.get("heading"):
            break
        if row.get("number"):
            # A list under the heading starts again at 1; any other number is a sibling clause, not part of this one.
            if row["number"] != str(expected):
                break
            expected += 1
        out.append(row)
    return out


def clause_text(value):
    """The clause's text with its sub-clauses, or None when the clause can't be found uniquely."""
    rows, index, how = find(value)
    if index is None:
        return None
    if how == "phrase":
        return value["section_or_clause"].strip()
    parts = [rows[index].get("text") or ""]
    for row in _children(rows, index, how):
        text = row.get("text") or ""
        parts.append(f"{row['number']}. {text}" if row.get("number") else text)
    return "\n".join(parts) if len(parts) > 1 else parts[0]
