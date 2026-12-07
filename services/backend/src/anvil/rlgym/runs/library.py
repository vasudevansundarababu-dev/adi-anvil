"""KYC Judgment v1 (C1 policy-library.v1, C2 registry-case.v2, C3 scenario-event.v1): which rules apply to a case.

From the PM-approved conditions (§13: computed, never stated) over the case's facts:
- the version in force: the latest `from_date` version on or before the case's submission date; a `scenario_only`
  version only once a C3 event published it before the decision's call sequence (the episode clock is the sequence);
- a rule with `subject: party` is evaluated once per party over that party's facts plus the case's facts and applies
  when it applies to any party (its party ids are listed); `subject: case` once, over case facts;
- derived facts (`us_person`) are computed per party from the definition in force, never read from case data;
- a version whose `effect` is `withdrawn` applies nothing; a condition of null always applies;
- a fact the condition needs and the case lacks leaves the rule Unresolved, never guessed.
Pure: no database, no Studio call. The library and the case come from the scorer-audience registry (RL Gym review B1).
"""

import hashlib

from anvil.rlgym.runs import clauses


def text_sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def hash_problems(lib):
    """Versions whose text_sha256 isn't the SHA-256 of their text exactly as served (C1 rule identity)."""
    return [
        f"{r['rule_id']} v{v['version']}"
        for r in lib.get("rules") or []
        for v in r.get("versions") or []
        if text_sha(v.get("text") or "") != v.get("text_sha256")
    ]


# C1 additive (owner, 27 Nov 2026): a rule version may say what backs it. Optional; absent means "not stated" and the
# library reads exactly as before. Since C1 v1.1 (28 Nov 2026) it is an object {kind, by?, at?, clarification?} with
# no other fields; `by` is the expert's id. It is for the scorer only: the agent never sees the object, the id, the
# time or the clarification. An expert backing is shown as one phrase, a document quote by its kind.
BACKINGS = ("document_quote", "expert_confirmed", "expert_clarified")
BACKING_FIELDS = ("kind", "by", "at", "clarification")
EXPERT_BACKING_LABEL = "Confirmed by the bank expert"
# Keys that could name the expert, dropped from the agent's copy of an expert-backed record (the evidence keeps them).
EXPERT_NAME_KEYS = (
    "expert",
    "expert_id",
    "expert_name",
    "confirmed_by",
    "clarified_by",
    "backed_by",
    "backing_by",
    "backing_note",
)
# Dropped from the agent's view at any depth, backing or not: the 605fed3e library's approval block names the same
# person as the expert backing's `by` (28 Nov 2026). No environment has served it so far; this keeps it that way.
APPROVER_KEYS = ("approved_by", "approved_at")


def backing_kind(backing):
    """The kind of a valid C1 v1.1 backing object, else None."""
    if isinstance(backing, dict) and backing.get("kind") in BACKINGS:
        return backing["kind"]
    return None


def _backing_problem(b):
    """Why a stated backing is not a valid C1 v1.1 object, or None. Never quotes `by`, `at` or the clarification."""
    if not isinstance(b, dict):
        return f"not an object: {type(b).__name__}"
    if b.get("kind") is None:
        return "no kind"
    if b["kind"] not in BACKINGS:
        return f"unknown kind {str(b['kind'])[:40]!r}"
    extra = sorted(str(k) for k in b if k not in BACKING_FIELDS)
    if extra:
        return "unknown field " + ", ".join(repr(k[:40]) for k in extra)
    return None


def backing_problems(lib):
    """Versions whose `backing` is stated but is not a C1 v1.1 object of one of the three kinds. The bare-string form
    of 27 Nov is refused too (no stored library used it; checked 28 Nov 2026)."""
    out = []
    for r in lib.get("rules") or []:
        for v in r.get("versions") or []:
            if v.get("backing") is None:
                continue
            why = _backing_problem(v["backing"])
            if why:
                out.append(f"{r['rule_id']} v{v['version']} ({why})")
    return out


def _agent_backing(b):
    """(what the agent is shown for a backing, or _DROP; whether it changed). A string kind (27 Nov form) is read as
    its kind, so an environment that serves it still never shows an expert kind."""
    kind = b.get("kind") if isinstance(b, dict) else b if isinstance(b, str) else None
    if kind in ("expert_confirmed", "expert_clarified"):
        return EXPERT_BACKING_LABEL, True
    if kind == "document_quote":
        return "document_quote", b != "document_quote"
    return _DROP, True


_DROP = object()


def _agent_record(x):
    """(the record as the agent sees it, how many backings were changed). Walks every nested dict and list."""
    if isinstance(x, list):
        parts = [_agent_record(i) for i in x]
        return [p for p, _ in parts], sum(n for _, n in parts)
    if not isinstance(x, dict):
        return x, 0
    out, n = {}, 0
    has = "backing" in x and x["backing"] is not None
    shown, changed = _agent_backing(x["backing"]) if has else (None, False)
    expert = shown == EXPERT_BACKING_LABEL
    for k, v in x.items():
        if expert and k in EXPERT_NAME_KEYS:
            continue
        if k in APPROVER_KEYS:
            n += 1
            continue
        if has and k == "backing":
            n += changed
            if shown is not _DROP:
                out[k] = shown
            continue
        out[k], m = _agent_record(v)
        n += m
    return out, n


def agent_view(x):
    """(x as the agent may see it, changed count): every backing, at any depth, reduced to EXPERT_BACKING_LABEL or
    "document_quote" (anything else dropped), the keys that could name an expert dropped beside an expert backing,
    and approved_by / approved_at dropped everywhere. x itself is never changed; with nothing to change, x is
    returned as is."""
    shown, n = _agent_record(x)
    return (shown, n) if n else (x, 0)


def for_agent(obs, tool):
    """(the observation the agent is shown, changed count), for every tool and for errors too: Studio says only
    policy.read could carry rules and it never serves backing, but RL Gym does not rely on that. Only the agent's copy
    is changed: the environment's own record (the evidence) keeps the backing exactly as served."""
    return agent_view(obs)


def _rule(lib, rule_id):
    return next((r for r in lib.get("rules") or [] if r.get("rule_id") == rule_id), None)


def in_force(lib, rule_id, case, fired=None, as_of_sequence=None, submitted_at=None):
    rule = _rule(lib, rule_id)
    if not rule:
        return None
    day = str(submitted_at or case.get("submitted_at") or "")[:10]
    current = None
    for v in rule.get("versions") or []:
        eff = v.get("effective") or {}
        if eff.get("mode") == "from_date" and (not day or str(eff.get("from"))[:10] <= day):
            current = v
    for f in sorted(fired or [], key=lambda x: x.get("published_at_sequence") or 0):
        if f.get("rule_id") != rule_id:
            continue
        if as_of_sequence is not None and (f.get("published_at_sequence") or 0) >= as_of_sequence:
            continue
        current = next(
            (v for v in rule.get("versions") or [] if v.get("version") == f.get("to_version")),
            current,
        )
    return current


def facts_in_definition(lib, derived_id):
    """The catalog facts a derived fact's definition reads (owner Option A: us_person reads citizenship only)."""
    d = next((x for x in lib.get("derived_facts") or [] if x.get("id") == derived_id), None)
    return clauses.facts_in(d.get("definition")) if d else set()


def _derived(lib, facts, case, fired, as_of_sequence, submitted_at):
    out = {}
    for d in lib.get("derived_facts") or []:
        definition = d.get("definition")
        by = d.get("defined_by") or {}
        if by.get("rule_id"):
            v = in_force(lib, by["rule_id"], case, fired, as_of_sequence, submitted_at)
            if v and v.get("effect") == "withdrawn":
                continue
        value, _ = clauses.evaluate(definition, facts)
        out[d["id"]] = value
    return out


def applicable(lib, case, fired=None, as_of_sequence=None, submitted_at=None):
    """{"applies": [{rule_id, version, text_sha256, subject, party_ids, backing?}], "unresolved": [{rule_id, version,
    party_id, missing}]}. `backing` (its kind) only when the version states one."""
    case_facts = dict(case.get("facts") or {})
    parties = [
        {"party_id": p.get("party_id"), "facts": {**case_facts, **(p.get("facts") or {})}}
        for p in case.get("parties") or []
    ]
    for p in parties:
        p["facts"].update(
            {
                k: v
                for k, v in _derived(
                    lib, p["facts"], case, fired, as_of_sequence, submitted_at
                ).items()
                if v is not None
            }
        )
    applies, unresolved = [], []
    for rule in lib.get("rules") or []:
        v = in_force(lib, rule["rule_id"], case, fired, as_of_sequence, submitted_at)
        if not v or v.get("effect") == "withdrawn":
            continue
        cond = v.get("condition")
        entry = {
            "rule_id": rule["rule_id"],
            "version": v["version"],
            "text_sha256": v.get("text_sha256"),
            "subject": rule.get("subject", "case"),
            "party_ids": [],
        }
        if backing_kind(v.get("backing")):
            # Scorer only, and the kind only (never `by`, `at` or the clarification): only when the library states
            # it, so results from a library without backing keep their exact shape.
            entry["backing"] = backing_kind(v["backing"])
        if rule.get("subject") == "party" and parties:
            hit = False
            for p in parties:
                ok, trace = clauses.evaluate(cond, p["facts"])
                if ok:
                    hit = True
                    entry["party_ids"].append(p["party_id"])
                elif ok is None:
                    unresolved.append(
                        {
                            "rule_id": rule["rule_id"],
                            "version": v["version"],
                            "party_id": p["party_id"],
                            "missing": trace["missing"],
                        }
                    )
            if hit:
                applies.append(entry)
        else:
            ok, trace = clauses.evaluate(cond, case_facts)
            if ok:
                applies.append(entry)
            elif ok is None:
                unresolved.append(
                    {
                        "rule_id": rule["rule_id"],
                        "version": v["version"],
                        "party_id": None,
                        "missing": trace["missing"],
                    }
                )
    return {"applies": applies, "unresolved": unresolved}
