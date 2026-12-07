"""E-021 step 2: read a task's sections by kind and role, falling back to the S1–S8 keys.

Two section shapes reach the RL Gym:
- **Keyed (today's KYC):** `sections` is a dict keyed S1…S8. Each key has a fixed kind (KEY_KIND). Everything that
  reads it keeps reading the same objects, so KYC's instructions, scores and receipts are byte-identical.
- **Template-driven (E-021):** `sections` is a list, in the template's order, of
  `{"key", "title", "kind", "level"?, "visibility"?, "content"}`. Any number, any titles, any order; the kind comes
  from the fixed, versioned list KINDS. The RL Gym finds content by kind (and fields by role), never by key.

Visibility: a section (or a field inside `content`) marked `private_reference` or `private_rubric` never reaches the
agent. The kinds `cases` and `rubric` are private by kind, whatever they say.
"""

import json

KINDS_V1 = (
    "task",
    "facts",
    "inputs",
    "tools",
    "rules",
    "sop",
    "procedure",
    "constraints",
    "handoffs",
    "output",
    "cases",
    "rubric",
    "safety",
    "profile",
    "provenance",
)
# contracts-e022 addendum A2 §1 (owner's approval, 1 Dec): kinds v2 adds two project-level built-ins, filled from the
# task's pinned library revision. A template names its vocabulary (`sectionKinds`); a listed payload may carry any.
KINDS = KINDS_V1 + ("regulations", "table")
KINDS_VERSION = 2
SECTION_KINDS = {"adi.section-kinds.v1": KINDS_V1, "adi.section-kinds.v2": KINDS}
PRIVATE_KINDS = ("cases", "rubric")
PRIVATE = ("private_reference", "private_rubric", "private")

# The S1–S8 keys and their kinds (E-021 §3.4). S1 is Task + Facts; it is found as "task".
KEY_KIND = {
    "S1": "task",
    "S2": "inputs",
    "S3": "tools",
    "S4": "rules",
    "S5": "procedure",
    "S6": "output",
    "S7": "rubric",
    "S8": "provenance",
}


def is_listed(sections):
    return isinstance(sections, list)


def _listed(sections):
    return [s for s in sections if isinstance(s, dict) and s.get("kind") in KINDS]


def all_of(sections, kind):
    """Every section's content of `kind`, in order. Keyed sections: the S-key with that kind (at most one)."""
    if is_listed(sections):
        return [s.get("content") for s in _listed(sections) if s["kind"] == kind]
    if isinstance(sections, dict):
        return [sections[k] for k, v in KEY_KIND.items() if v == kind and k in sections]
    return []


def find(sections, kind):
    """The first section's content of `kind` (the same object a keyed reader used), else None."""
    found = all_of(sections, kind)
    return found[0] if found else None


def find_dict(sections, kind):
    """`find`, but only a dict (what keyed readers checked with isinstance), else {}."""
    v = find(sections, kind)
    return v if isinstance(v, dict) else {}


def sections_of(payload):
    """The sections of an actor (or private) payload: `payload["sections"]`, or `payload["authored"]["sections"]`."""
    if not isinstance(payload, dict):
        return None
    if payload.get("sections") is not None:
        return payload["sections"]
    authored = payload.get("authored")
    return authored.get("sections") if isinstance(authored, dict) else None


# --- rendering a listed payload (agent-visible only) ---------------------------------------------------------------


def _text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


def _visible(content):
    """Drop fields marked private by their own declaration ({"field": {"visibility": "private_reference", ...}}).
    Nothing is dropped by its name (RL Gym review D1.3): a v2 task's agent part is built from the template's declared
    visibility (template_v2.join), and a private or undeclared field there blocks the task instead."""
    if not isinstance(content, dict):
        return content
    return {
        k: v
        for k, v in content.items()
        if not (isinstance(v, dict) and v.get("visibility") in PRIVATE)
    }


def _lines_fields(content, skip=()):
    if isinstance(content, str):
        return [content.strip()] if content.strip() else []
    if isinstance(content, list):
        return [f"- {_text(x)}" for x in content if _text(x)]
    if not isinstance(content, dict):
        return [_text(content)] if _text(content) else []
    lines = []
    for k in content:
        if k in skip:
            continue
        v = content[k]
        if (
            isinstance(v, dict)
            and "value" in v
            and len(set(v) - {"value", "role", "visibility"}) == 0
        ):
            v = v["value"]
        if _text(v):
            lines.append(_text(v) if k in ("text", "body") else f"{k}: {_text(v)}")
    return lines


def _render_tools(c):
    """The section's prose (the systems, what to do when a tool fails). The tool list itself is not rendered: the
    environment offers its operations to the agent (schemas), as KYC's S3 renderer does, so the text can never name a
    tool the environment doesn't offer."""
    if isinstance(c, dict):
        return _lines_fields(c, skip=("tools",))
    return []


def _render_rules(c):
    from anvil.rlgym.runs.instructions import clause_lines

    if not isinstance(c, dict):
        return _lines_fields(c)
    lines = []
    if c.get("documents"):
        # A v2 task (template_v2.join): the documents of its pinned library revision, without naming a tool.
        lines.append("Policy documents in force:")
        for d in c["documents"]:
            if isinstance(d, dict):
                lines.append(
                    f"- {_text(d.get('title'))} (document {_text(d.get('document_id'))}, "
                    f"version {_text(d.get('document_version'))})"
                )
    if c.get("policyLibrary") or c.get("library"):
        lines.append("The policy library in force (read its rules with policy.read):")
        for d in c.get("policyLibrary") or c.get("library") or []:
            if isinstance(d, dict):
                lines.append(
                    f"- {_text(d.get('title'))} (document {_text(d.get('documentId') or d.get('document_id'))}, "
                    f"version {_text(d.get('documentVersion') or d.get('version'))})"
                )
    for r in c.get("rules") or []:
        if isinstance(r, dict):
            rid = r.get("rule_id") or r.get("ruleId") or r.get("id")
            ver = r.get("version") or r.get("ruleVersion")
            title = _text(r.get("title") or r.get("summary"))
            lines.append(
                f"- Rule {rid}" + (f" v{ver}" if ver else "") + (f": {title}" if title else "")
            )
    lines += clause_lines(c.get("policyBindings"))
    return lines + _lines_fields(
        c, skip=("policyLibrary", "library", "rules", "policyBindings", "documents")
    )


def _render_sop(c):
    if not isinstance(c, dict):
        return _lines_fields(c)
    sops = c.get("sops") if isinstance(c.get("sops"), list) else [c]
    lines = []
    for s in sops:
        if not isinstance(s, dict):
            continue
        role = _text(s.get("role"))  # primary | conditional
        head = f"SOP {s.get('sop_id') or s.get('id')}" + (
            f" v{s['version']}" if s.get("version") else ""
        )
        head += f" ({role})" if role else ""
        head += f": {_text(s.get('title'))}" if s.get("title") else ""
        if _text(s.get("when") or s.get("trigger")):
            head += f". Applies when {_text(s.get('when') or s.get('trigger'))}"
        lines.append(head)
        for i, st in enumerate(s.get("steps") or [], 1):
            if isinstance(st, dict):
                n = st.get("step") or i
                what = _text(st.get("title") or st.get("action"))
                check = _text(st.get("checks") or st.get("what_it_checks"))
                tools = ", ".join(st.get("tools") or [])
                lines.append(
                    f"  {n}. {what}"
                    + (f": {check}" if check else "")
                    + (f" (tools: {tools})" if tools else "")
                )
            elif _text(st):
                lines.append(f"  {i}. {_text(st)}")
        if _text(s.get("text") or s.get("body")):
            lines.append("  " + _text(s.get("text") or s.get("body")))
    return lines


def _render_procedure(c):
    from anvil.rlgym.runs.instructions import _section

    if not isinstance(c, dict):
        return _lines_fields(c)
    lines = _section(
        "S5", {k: v for k, v in c.items() if k != "decisionPoints" and k != "decision_points"}
    )
    points = c.get("decisionPoints") or c.get("decision_points") or []
    if points:
        lines += ["", "Decision points (step → rule → conditional SOP → what to record):"]
        for p in points:
            if isinstance(p, dict):
                rule = p.get("rule_id") or p.get("rule")
                sop = p.get("sop_id") or p.get("sop")
                lines.append(
                    f"- {_text(p.get('step'))} → {_text(rule) or '—'} → {_text(sop) or '—'} → "
                    f"record: {value_text(p.get('record')) or '—'}"
                )
    return lines


def _render_handoffs(c):
    items = (c or {}).get("handoffs") if isinstance(c, dict) else c
    lines = []
    for hnd in items or []:
        if isinstance(hnd, dict):
            lines.append(
                f"- {hnd.get('id')}: {_text(hnd.get('route') or hnd.get('title'))}"
                + (f" → {_text(hnd.get('destination'))}" if hnd.get("destination") else "")
                + (f"; fallback {_text(hnd.get('fallback'))}" if hnd.get("fallback") else "")
                + (f"; receipt: {_text(hnd.get('receipt'))}" if hnd.get("receipt") else "")
            )
    if isinstance(c, dict):
        lines += _lines_fields(c, skip=("handoffs",))
    return lines


def _render_regulations(c):
    """A2 R5 (a): the regulations in force, from the task's pinned library revision, listed; the agent reads each one's
    text from the environment, which serves the same revision."""
    lines = ["Regulations in force:"] if isinstance(c, dict) and c.get("regulations") else []
    for r in (c or {}).get("regulations") or [] if isinstance(c, dict) else []:
        if isinstance(r, dict):
            lines.append(
                f"- {_text(r.get('title'))} (regulation {_text(r.get('regulation_id'))}"
                + (f", {_text(r.get('jurisdiction'))}" if _text(r.get("jurisdiction")) else "")
                + (f", version {_text(r.get('version'))}" if _text(r.get("version")) else "")
                + ")"
            )
    return lines


def _render_table(c):
    """A2 R5 (a): a table of the task's pinned library revision, named; the agent reads its rows from the
    environment."""
    t = (c or {}).get("table") if isinstance(c, dict) else None
    if not isinstance(t, dict):
        return []
    return [
        f"Table {_text(t.get('title')) or _text(t.get('table_key'))} (table {_text(t.get('table_key'))}"
        + (f", version {_text(t.get('version'))}" if _text(t.get("version")) else "")
        + ")"
    ]


def citation_line(c):
    """A2 R6: one cited rule as the agent reads it (only the sub-fields it may see arrive): the rule and version, where
    it is, then its words; the author's notes only when a template makes them agent-visible. Never the text hash."""
    if not isinstance(c, dict):
        return _text(c)
    head = f"Rule {_text(c.get('ruleId'))}" + (
        f" v{_text(c.get('ruleVersion'))}" if _text(c.get("ruleVersion")) else ""
    )
    head += f" ({_text(c.get('locator'))})" if _text(c.get("locator")) else ""
    head += f': "{_text(c.get("quote"))}"' if _text(c.get("quote")) else ""
    for key, label in (
        ("appliesTo", "Applies to"),
        ("rationale", "Why"),
        ("exception", "Exception"),
    ):
        if _text(c.get(key)):
            head += f". {label}: {_text(c.get(key))}"
    return head


RENDER = {
    "tools": _render_tools,
    "rules": _render_rules,
    "sop": _render_sop,
    "procedure": _render_procedure,
    "handoffs": _render_handoffs,
    "regulations": _render_regulations,
    "table": _render_table,
}


def value_text(v):
    """A field's value as text: strings as they are, a list of plain values joined, anything else as sorted JSON."""
    if isinstance(v, list) and all(
        isinstance(x, (str, int, float)) and not isinstance(x, bool) for x in v
    ):
        return ", ".join(_text(x) for x in v if _text(x))
    return _text(v)


def render(sections):
    """The agent's text for a listed payload: each agent-visible section under its own title, in the template's order.
    Private kinds and private sections are never rendered. A v2 task's section (template_v2.join) carries its declared
    fields as an ordered `fields` list of {label, value}, then any built-in content (SOPs, decision points, documents)."""
    parts = []
    for s in _listed(sections):
        if s["kind"] in PRIVATE_KINDS or s.get("visibility") in PRIVATE:
            continue
        body = []
        for f in s.get("fields") or []:
            if not isinstance(f, dict) or not value_text(f.get("value")):
                continue
            if f.get("type") == "policy_citation" and isinstance(f.get("value"), list):
                # A2 R6: each cited rule on its own line, never one JSON line.
                body.append(f"{_text(f.get('label'))}:")
                body += [f"- {citation_line(c)}" for c in f["value"]]
            else:
                body.append(f"{_text(f.get('label'))}: {value_text(f.get('value'))}")
        content = _visible(s.get("content"))
        body += RENDER.get(s["kind"], _lines_fields)(content) if content is not None else []
        if body:
            parts.append(
                f"## {_text(s.get('title')) or s['kind'].capitalize()}\n" + "\n".join(body)
            )
    return "\n\n".join(parts)


def problems(sections):
    """Why a listed payload can't be used: unknown kinds, duplicate keys, no agent-visible text."""
    if not is_listed(sections):
        return []
    out = []
    keys = [s.get("key") for s in sections if isinstance(s, dict)]
    for s in sections:
        if not isinstance(s, dict):
            out.append("a section is not an object")
        elif s.get("kind") not in KINDS:
            out.append(
                f"section {s.get('key')!r} has unknown kind {s.get('kind')!r} (kinds v{KINDS_VERSION})"
            )
    dup = sorted({k for k in keys if keys.count(k) > 1 and k})
    if dup:
        out.append(f"duplicate section keys: {', '.join(dup)}")
    return out


def tool_names(tools):
    """Tool names from a tools list: strings as they are (keyed S3), or each object's operation_id / name."""
    out = set()
    for t in tools or []:
        if isinstance(t, str):
            out.add(t)
        elif isinstance(t, dict):
            name = t.get("operation_id") or t.get("name") or t.get("id")
            if isinstance(name, str):
                out.add(name)
    return out
