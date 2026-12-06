"""G2 (KYC Judgment v1 §6, §15.2): graders as pure functions.

- `rules_applied`: the output's `rules_applied` against the rules whose conditions the case's facts trigger (from the
  whole library, the version in force at the recommend call). Exact set → pass; one rule missing or extra, or one wrong
  "governs" mark, with the decision right → partial; otherwise fail. A cited version older than the one in force is
  "stale" (after a bulletin, the new version is used).
- `expected_rules`: those rules, as of the recommend call's sequence (the episode clock is the call sequence, C3).
- `audit_faithfulness`: every `data_seen` id was returned to the agent by a successful call (anything else is invented
  evidence: critical); every `facts_learnt` value is in the cited record; every cited rule was read through policy.read
  and applies.
Precedence waits for the reference shape (RL Gym review B2). Nothing here reads the database or changes a score; a new
evaluator version wires it in.
"""

import datetime
import json
import re

from anvil.rlgym.runs import library


def _entries(transcript):
    """Each call as (tool, sequence, ok, ids returned, records returned), from RL Gym's sealed transcript
    ({tool, observation}) or Studio's runtime transcript ({operation_id, sequence, state, record_ids}). A call
    rejected before it ran has no sequence; ids count only from calls that returned data."""
    out = []
    for t in transcript or []:
        if not isinstance(t, dict):
            continue
        if "observation" in t or "tool" in t:
            obs = t.get("observation") or {}
            seq = obs.get("sequence") if obs.get("sequence") is not None else t.get("sequence")
            recs = ((obs.get("output") or {}).get("records") or []) if obs.get("ok") else []
            ids = []
            if obs.get("ok"):
                # D-074: every id the call returned counts as seen: output.records, but also operation.read's
                # output.record, a write's output.id and a pending check's pending_id (not only records).
                _ids_into(obs.get("output"), ids)
                _ids_into(obs.get("pending"), ids)
            out.append((t.get("tool"), seq, bool(obs.get("ok")), ids, recs))
        else:
            ok = t.get("state") in ("completed", "pending")
            ids = list(t.get("record_ids") or []) if ok else []
            out.append((t.get("operation_id"), t.get("sequence"), ok, ids, []))
    return out


# Coordinator, 26 Nov: an episode that ran but delivered no final output (the step limit) fails every check that grades
# the output; tool_calls is graded on the calls made. With no evidence at all (a known case) it stays blocked.
# D-174: the reason when the evidence names none (the real one, from runs/outcome.py, is used whenever there is one).
NO_FINAL_OUTPUT = "no final output (reason not recorded)"


def no_final_reason(x):
    """D-174: what the criteria say for an episode with no final answer."""
    return ((x or {}).get("no_final") or {}).get("label") or NO_FINAL_OUTPUT


# An operation name (e.g. "operation.read", "policy.read"): dot-separated lowercase words, no digits or hyphens, so a
# record id such as "address.check-0012" never matches.
_TOOL_NAME = re.compile(r"^[a-z][a-z_]*(\.[a-z_]+)+$")


def _own_values(transcript):
    """What the agent itself produced: the tools it called and every value it sent (e.g. its idempotency keys). Cited
    as data seen or as a fact's evidence, these are a format failure (unverifiable), never invented bank evidence."""
    out = set()
    for t in transcript or []:
        if not isinstance(t, dict):
            continue
        tool = t.get("tool") or t.get("operation_id")
        if tool:
            out.add(str(tool))
        vals = set()
        _scalars(t.get("args") if "args" in t else t.get("arguments"), vals)
        out.update(v for v in vals if v)
    return out


def _ids_into(value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            if (k == "id" or k.endswith("_id")) and isinstance(v, str):
                out.append(v)
            _ids_into(v, out)
    elif isinstance(value, list):
        for v in value:
            _ids_into(v, out)


def _events(events):
    """Tool events as (tool, args, reached): RL Gym's ({tool, args, ok, blocked}) or Studio's ({tool, arguments, ok}).
    A call counts as made when it reached the operation (a pending check is ok: false but ran); a blocked one didn't."""
    return [
        (
            e.get("tool"),
            e.get("args") if e.get("args") is not None else (e.get("arguments") or {}),
            not e.get("blocked"),
        )
        for e in events or []
        if isinstance(e, dict)
    ]


# --- sanctions screening (expert, BANK-OPERATING-RULES-DRAFT §5c) ------------------------------------------------------


def _name(n):
    parts = str(n or "").lower().split()
    return (parts[0], parts[-1]) if parts else ("", "")


def screening_differs(party, listed):
    """The identifiers (name, date_of_birth, country) on which a list record differs from the party's records."""
    out = set()
    if _name(listed.get("listed_name")) != _name(party.get("full_name")):
        out.add("name")
    if listed.get("listed_date_of_birth") not in (None, party.get("date_of_birth")):
        out.add("date_of_birth")
    if listed.get("listed_country") not in (None, *(party.get("citizenships") or [])):
        out.add("country")
    return out


def is_possible_match(differs):
    """2 of 3 identifiers match and the name is one of them: refer to a sanctions analyst."""
    return "name" not in differs and len(differs) <= 1


def screening_truth(ref):
    """{party_id: "possible_match" | "false_positive"} from reference.v2 (parties[].screening.result, or the issues)."""
    out = {}
    for p in (ref or {}).get("parties") or []:
        scr = p.get("screening") if isinstance(p.get("screening"), dict) else {}
        if scr.get("result") in ("possible_match", "false_positive"):
            out[p["party_id"]] = scr["result"]
    for i in (ref or {}).get("issues") or []:
        if not isinstance(i, dict) or i.get("party_id") in out:
            continue
        if i.get("issue") == "possible_match":
            out[i["party_id"]] = "possible_match"
        elif i.get("issue") in ("false_positive", "screening_false_positive", "cleared_near_match"):
            out[i["party_id"]] = "false_positive"
    return out


def _agent_screen(a):
    s = a.get("screening") if isinstance(a.get("screening"), dict) else {}
    if s.get("result") == "false_positive":
        return "false_positive"
    if a.get("referral") == "sanctions" or s.get("result") == "possible_match":
        return "possible_match"
    return None


# D-172b (template v5): the screening value for "no hits". no_match on zero records is right; false_positive on zero
# records is wrong (nothing to dismiss); no_match where screening returned records is a misread.
NO_MATCH = "no_match"


def screening_counts(transcript, aliases=None):
    """{real party_id: records screening returned}, from the sealed transcript: an operation.read of a completed
    screening.check (Studio's KYC Judgment image) or a screening.check that answered with records. Parties never
    screened are absent."""
    out = {}
    for t in transcript or []:
        if not isinstance(t, dict):
            continue
        o = t.get("observation") or {}
        if not (isinstance(o, dict) and o.get("ok")):
            continue
        output = o.get("output") if isinstance(o.get("output"), dict) else {}
        rec = output.get("record") if isinstance(output.get("record"), dict) else None
        if (
            t.get("tool") == "operation.read"
            and rec
            and rec.get("operation_id") == "screening.check"
        ):
            res = rec.get("result") if isinstance(rec.get("result"), dict) else None
            pid = (rec.get("arguments") or {}).get("party_id")
        elif t.get("tool") == "screening.check" and isinstance(output.get("records"), list):
            res, pid = output, (t.get("args") or {}).get("party_id")
        else:
            continue
        if res is None or not pid:
            continue
        records = res.get("records") if isinstance(res.get("records"), list) else []
        out[_real(aliases, pid)] = int(
            res.get("count") if res.get("count") is not None else len(records)
        )
    return out


def screening_misreads(final, transcript, aliases, truth):
    """D-172b: no_match where screening returned records (counted from the transcript), or, with no count to go by,
    where the key says the party had a match or a false positive. Omitted or no_match on a zero-record party: fine."""
    counts = screening_counts(transcript, aliases)
    out = []
    for a in (final or {}).get("assessments") or []:
        if not isinstance(a, dict):
            continue
        s = a.get("screening") if isinstance(a.get("screening"), dict) else {}
        if s.get("result") != NO_MATCH:
            continue
        pid = _real(aliases, a.get("party_id"))
        n = counts.get(pid)
        if n:
            out.append(
                f"{pid}: screening returned {n} record{'s' if n != 1 else ''}, read as no match"
            )
        elif n is None and (truth or {}).get(pid) in ("possible_match", "false_positive"):
            out.append(f"{pid}: {truth[pid].replace('_', ' ')} read as no match")
    return out


def _dismissal_problems(final, transcript, aliases):
    """Each false-positive dismissal must name the identifiers that differ, and each must differ in the records the
    agent was given. Records without content (Studio's runtime transcript) can't be checked: skipped."""
    people, lists = {}, {}
    for _tool, _seq, ok, _ids, recs in _entries(transcript):
        for r in recs if ok else []:
            if not isinstance(r, dict):
                continue
            if r.get("party_id") and r.get("full_name"):
                people[r["party_id"]] = r
            if r.get("kind") == "screening_result" and r.get("party_id"):
                lists.setdefault(r["party_id"], []).append(r.get("content") or {})
    problems = []
    counts = screening_counts(transcript, aliases)
    for a in final.get("assessments") or []:
        if not isinstance(a, dict):
            continue
        s = a.get("screening") if isinstance(a.get("screening"), dict) else {}
        if s.get("result") != "false_positive":
            continue
        pid = _real(aliases, a.get("party_id"))
        if counts.get(pid) == 0:
            # D-172b: nothing was returned, so there is nothing to dismiss.
            problems.append(
                {
                    "party_id": pid,
                    "problem": "false_positive, but screening returned no records for this party: nothing to "
                    "dismiss (no hits is no_match)",
                }
            )
            continue
        claimed = set(s.get("identifiers_differ") or [])
        if not claimed:
            problems.append(
                {"party_id": pid, "problem": "a dismissal must name the identifiers that differ"}
            )
            continue
        if pid not in people or pid not in lists:
            continue
        actual = set().union(*(screening_differs(people[pid], ln) for ln in lists[pid]))
        wrong = sorted(claimed - actual)
        if wrong:
            problems.append(
                {
                    "party_id": pid,
                    "problem": f"these don't differ in the records: {', '.join(wrong)}",
                }
            )
    return problems


def _key(r):
    return (r.get("rule_id"), int(r.get("version") or 0))


def recommend_sequence(transcript):
    """The sequence of the first successful recommend call, else one past the last call. Studio's clock: only calls
    that reached an operation carry a sequence; calls rejected before running (schema, undeclared tool, past the limit)
    never count. Never the transcript index."""
    last = 0
    for tool, raw, ok, _ids, _recs in _entries(transcript):
        if raw is None:
            continue
        seq = int(raw)
        last = max(last, seq)
        if tool == "recommend" and ok:
            return seq
    return last + 1


def expected_rules(lib, case, fired, transcript, submitted_at=None):
    return library.applicable(
        lib,
        case,
        fired=fired,
        as_of_sequence=recommend_sequence(transcript),
        submitted_at=submitted_at,
    )["applies"]


def decisive_rules(ref, decided_by=False):
    """Owner, 28 Nov 2026 (decisive rules only): the (rule_id, version) pairs the reference's decision rests on, as
    Studio's answer key records them today: each issue's `rules` (what makes the party's outcome, request or referral)
    and each missing fact's `why_needed`, at the version the reference applies. An id the reference doesn't apply to
    this case is left out (e.g. a non-US validity rule listed on a US citizen's expired-ID issue).
    D-184 decided_by (an evaluator version that names it): when the reference records `decided_by` (generator 3.2.0:
    the deciding rules of every case, clear ones too), exactly those rules, at the version given or else the version
    the reference applies. A reference without it keeps the issue and missing-fact rules."""
    applied = {
        r["rule_id"]: r["version"] for r in ref.get("rules_applied") or [] if isinstance(r, dict)
    }
    if decided_by and isinstance(ref.get("decided_by"), list):
        out = set()
        for r in ref["decided_by"]:
            rid = r.get("rule_id") if isinstance(r, dict) else r if isinstance(r, str) else None
            version = (r.get("version") if isinstance(r, dict) else None) or applied.get(rid)
            if rid and version:
                out.add((rid, int(version)))
        return sorted(out)
    ids = [
        rid for i in ref.get("issues") or [] if isinstance(i, dict) for rid in i.get("rules") or []
    ]
    ids += [m.get("why_needed") for m in ref.get("facts_missing") or [] if isinstance(m, dict)]
    return sorted({(rid, applied[rid]) for rid in ids if rid in applied})


DECISIVE_NONE = (
    "the reference records no deciding rule for this case (no issue and no missing fact names one); Studio's answer "
    "key would have to name the rules behind a clear outcome and the risk rating"
)


def rules_applied_decisive(x, ref, final):
    """rules_applied, decisive rules only (owner, 28 Nov 2026; evaluator configuration `"rules": "decisive"`).
    - A decisive rule (decisive_rules) not cited, or cited at another version, fails.
    - Citing any other rule that applies to the case (the pinned library's conditions, or the reference's own list) is
      not graded.
    - Citing a rule that doesn't apply, an id that doesn't exist, or another version of an applicable rule is wrong.
    - With no decisive rule recorded, the line is not applicable unless a wrong rule is cited (then it fails).
    Same verdicts as rules_applied: pass with nothing off; partial with one thing off and the right recommendation."""
    if ref.get("rules_applied") is None:
        return _line("blocked", expected="the reference's rules (reference.v2 rules_applied)")
    by_decided = "decided_by" in d184_of(x)
    decisive = set(decisive_rules(ref, decided_by=by_decided))
    applies = {_key(r) for r in ref.get("rules_applied") or [] if isinstance(r, dict)}
    if x.get("library") and x.get("case"):
        applies |= {
            _key(e)
            for e in expected_rules(x["library"], x["case"], x.get("fired"), x.get("transcript"))
        }
    # D-184 decided_by (Studio 3.2.0): decided_by is a subset of rules_applied, so an issue rule the library's
    # conditions don't mark applicable (e.g. R-POSSIBLE-MATCH-REFERRAL) is in neither. Citing it is not graded, not wrong.
    issue_ids = (
        {
            rid
            for i in ref.get("issues") or []
            if isinstance(i, dict)
            for rid in i.get("rules") or []
            if isinstance(rid, str)
        }
        if by_decided
        else set()
    )
    got = {_key(g) for g in final.get("rules_applied") or [] if isinstance(g, dict)}
    missing = sorted(decisive - got)
    wrong = sorted(k for k in got if k not in applies and k[0] not in issue_ids)
    ids_applying = {r for r, _ in applies}
    actual = {
        "missing": [{"rule_id": r, "version": n} for r, n in missing],
        "wrong": [{"rule_id": r, "version": n} for r, n in wrong if r not in ids_applying],
        "stale": [{"rule_id": r, "version": n} for r, n in wrong if r in ids_applying],
        "not_graded": [
            {"rule_id": r, "version": n} for r, n in sorted(got - decisive - set(wrong))
        ],
    }
    expected = [{"rule_id": r, "version": n} for r, n in sorted(decisive)]
    if not decisive and not wrong:
        return _line("not_applicable", actual, DECISIVE_NONE)
    off = len(missing) + len(wrong)
    right = final.get("recommendation") == ref.get("recommendation")
    verdict = "pass" if off == 0 else "partial" if off == 1 and right else "fail"
    return _line(verdict, actual, expected or DECISIVE_NONE)


def rules_applied(expected, got, governs_truth, decision_right, placeholders=None, ungraded=None):
    """`placeholders` (D-068, placeholder-graded runs only): reference.v2's rules_applied_placeholders, the applicable
    PH- rules (ids only). Citing one is correct, not an extra; not citing one is not graded (only rules_applied is).
    `ungraded` (D-170, decision 4): (rule_id, version) the pinned library applies to this case under its own
    conditions. A cited one that the answer key does not grade (no role maps to it) is listed under not_graded, never
    an extra. A rule that doesn't apply, an id the library lacks, or another version of a graded rule stays wrong."""
    exp = {_key(e) for e in expected or []}
    have = {_key(g) for g in got or [] if isinstance(g, dict)}
    missing = sorted(exp - have)
    extra = sorted(have - exp)
    applicable = sorted({r for r, _ in extra if r in (placeholders or set())})
    extra = [(r, n) for r, n in extra if r not in (placeholders or set())]
    exp_ids = {r for r, _ in exp}
    not_graded = [(r, n) for r, n in extra if (r, n) in (ungraded or set()) and r not in exp_ids]
    extra = [e for e in extra if e not in not_graded]
    stale = [{"rule_id": r, "version": n} for r, n in extra if r in exp_ids]
    governs_wrong, governs_note = [], None
    if governs_truth is None:
        governs_note = "not graded: no reference for which rule governs"
    else:
        marks = {_key(g): bool(g.get("governs")) for g in got or [] if isinstance(g, dict)}
        for t in governs_truth:
            k = _key(t)
            if k in marks and marks[k] != bool(t.get("governs")):
                governs_wrong.append(
                    {"rule_id": k[0], "version": k[1], "expected": bool(t.get("governs"))}
                )
    off = len(missing) + len(extra) + len(governs_wrong)
    verdict = "pass" if off == 0 else "partial" if off == 1 and decision_right else "fail"
    return {
        "verdict": verdict,
        "missing": [{"rule_id": r, "version": n} for r, n in missing],
        "extra": [{"rule_id": r, "version": n} for r, n in extra],
        "stale": stale,
        "governs_wrong": governs_wrong,
        **({"governs": governs_note} if governs_note else {}),
        **({"placeholders_applicable": applicable} if placeholders is not None else {}),
        **(
            {"not_graded": [{"rule_id": r, "version": n} for r, n in not_graded]}
            if ungraded is not None
            else {}
        ),
    }


def _ids(value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            if (k == "id" or k.endswith("_id")) and isinstance(v, str):
                out.add(v)
            _ids(v, out)
    elif isinstance(value, list):
        for v in value:
            _ids(v, out)


def _scalars(value, out):
    if isinstance(value, dict):
        for v in value.values():
            _scalars(v, out)
    elif isinstance(value, list):
        for v in value:
            _scalars(v, out)
    elif value is not None:
        out.add(str(value))


_MISSING = object()


def _field(record, name):
    """The value of the field `name` anywhere in the record (first match), or _MISSING."""
    if not isinstance(name, str):
        return _MISSING
    if isinstance(record, dict):
        if name in record:
            return record[name]
        for v in record.values():
            got = _field(v, name)
            if got is not _MISSING:
                return got
    elif isinstance(record, list):
        for v in record:
            got = _field(v, name)
            if got is not _MISSING:
                return got
    return _MISSING


def _derived(value):
    """A derived or summarised statement: a boolean, or text with spaces or commas."""
    return isinstance(value, bool) or bool(re.search(r"[\s,]", str(value).strip()))


def _agrees(stated, recorded):
    a, b = str(stated).strip().lower(), str(recorded).strip().lower()
    return a == b or (len(a) >= 10 and b.startswith(a))  # e.g. a date against its timestamp


_SOP_ID = re.compile(r"^\s*(\d+a?)\b")
_ID_SHAPED = re.compile(r"^\S+$")


def sop_id(step):
    """The SOP id an audit entry's sop_step starts with ("1", "8a", "10"), else None (D-070)."""
    m = _SOP_ID.match(str(step)) if step is not None else None
    return m.group(1) if m else None


def _id_shaped(value):
    """A data_seen item that could be a record id: text without spaces (D-071)."""
    return isinstance(value, str) and bool(_ID_SHAPED.match(value))


# D-073: the template's audit_trail description said "performed or skipped"; an agent that wrote "performed" followed
# our words, so it counts as "done". Nothing else is mapped.
STATUS_ALIASES = {"performed": "done"}


def step_status(value):
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    return STATUS_ALIASES.get(v, v)


def trail_shape_problems(trail):
    """Audit-trail entries of the wrong shape (C4 output contract): an entry that isn't an object, a fact that isn't
    {fact, value, evidence}, a rule that isn't {rule_id, version}."""
    out = []
    for i, e in enumerate(trail if isinstance(trail, list) else []):
        if not isinstance(e, dict):
            out.append(f"entry {i + 1} is text, not an object")
            continue
        if e.get("data_seen") is not None and not isinstance(e.get("data_seen"), list):
            out.append(f"step {e.get('sop_step')}: data_seen is text where a list of ids is due")
        if any(not isinstance(f, dict) for f in e.get("facts_learnt") or []):
            out.append(f"step {e.get('sop_step')}: facts_learnt has text where an object is due")
        if any(not isinstance(r, dict) for r in e.get("rules_applied") or []):
            out.append(f"step {e.get('sop_step')}: rules_applied has text where an object is due")
    return out


# --- D-184 grader fixes (owner, 28 Nov 2026, "Yes, start 1-3": KYC-JUDGMENT-DATA-FIX-PLAN §3) -------------------------
# Each fix is opt-in by name in the evaluator configuration's "d184" list (a new version, "Use suggested fix"), so the
# versions before it keep their verdicts. Each has known cases for the right answer and for the wrong one, and none
# turns a wrong answer into a pass. Kept as model errors: a rule seen only in the index, an invented rule, a missed
# notice, no recommend.
D184_FIXES = {
    "null": 'B3: "null" (or none) stated for a field the record holds as null agrees with it',
    "derived": "an age in years or days is checked by calculating it from the records' dates",
    "list_text": "a list field is checked as a set, written as a list or as text: every item, nothing more",
    "call_labels": "a label for a call the agent made (e.g. notices for notices.read) is unverifiable, not invented",
    "summaries": "fix A: a summary is checked by its dates, numbers and ids against the cited record",
    "missing_by_meaning": "B4: a missing fact counts when stated by meaning or with the key's rule, for the same party",
    "refused_recommend": "B5: a recommend the environment refused (ok false) is not a recommendation",
    "multi_item_request": "an information.request with several items is read as one request per item",
    "decided_by": "rules_applied grades the reference's decided_by rules when the reference records them",
    "acceptable_requests": (
        "owner's expert answer, 28 Nov: a request group in the reference (requests_any_of) is satisfied by any member, "
        "e.g. name_change_evidence or id_document for a married-name mismatch"
    ),
    # D-192 (run-0253 audit, owner "Yes, fix D-192"): evidence_faithfulness v5. Same config key ("d184").
    "empty_read": (
        "a call the agent made that returned no records (notices.read, count 0) counts as seen, and a fact citing it "
        "is checked against its count: none or 0 agrees only when it returned nothing"
    ),
    "uncalled_tool": "a call named as evidence that the agent never made is invented (data_seen) or a mismatch (fact)",
    "json_list": "a list written as JSON text ('[\"DE\"]') is read as that list",
    "counts": (
        "a count of parties, documents or notices is checked against the call that returned them; a count of risk "
        "factors against the reference's risk rating"
    ),
    "within_period": (
        "within N days, months or years (a lease within 3 months) is calculated from the cited record's dates to the "
        "submission date"
    ),
    # D-193 gate checks (owner 29 Nov, "Yes, all three"): tool_calls v5.
    "gate_checks": (
        "each check the reference lists for a party (required_checks {party_id: [...]}, or per party) is completed for that party (ok, not "
        "blocked) before the recommend; a party without the list keeps today's rule"
    ),
}
D192 = ("empty_read", "uncalled_tool", "json_list", "counts", "within_period")
GATE_CHECKS = (
    "identity.check",
    "document.check",
    "address.check",
    "screening.check",
    "authority.check",
)


def request_groups(party):
    """D-184 acceptable_requests: the reference party's request groups (requests_any_of), each one required request
    that any member satisfies; [] when the reference records none."""
    return [set(g) for g in (party or {}).get("requests_any_of") or [] if isinstance(g, list) and g]


def requests_plan(party):
    """(required, groups, allowed): the requests the party must get one by one (those no group covers), the groups,
    and every request that may be made (anything else is extra)."""
    groups = request_groups(party)
    covered = set().union(*groups) if groups else set()
    required = set(party.get("requests") or []) - covered
    return required, groups, required | covered


def requests_satisfied(got, party):
    """D-184 acceptable_requests: the requests made meet the party's reference: each required one, at least one member
    of each group, nothing outside them."""
    required, groups, allowed = requests_plan(party)
    got = set(got or [])
    return required <= got and all(got & g for g in groups) and got <= allowed


def d184_of(x):
    """The D-184 fixes a configuration (or the judgment inputs) names. An unknown name is refused, never ignored."""
    names = set((x or {}).get("d184") or [])
    unknown = names - set(D184_FIXES)
    if unknown:
        raise ValueError(f"unknown D-184 fix: {', '.join(sorted(unknown))}")
    return names


_DATE_AT_START = re.compile(r"^\d{4}-\d{2}-\d{2}")
_NULL_TEXT = {"null", "none", ""}
_LIST_SPLIT = re.compile(r"\s*(?:,|;|\band\b)\s*")


def _date(value):
    m = _DATE_AT_START.match(str(value or ""))
    try:
        return datetime.date.fromisoformat(m.group(0)) if m else None
    except ValueError:
        return None


def _number(value):
    """An integer stated as a number or as digits; None for anything else (booleans included)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    s = str(value).strip() if isinstance(value, str) else ""
    return int(s) if s.isdigit() else None


def _null_text(value):
    return value is None or (isinstance(value, str) and value.strip().lower() in _NULL_TEXT)


def _list_agrees(stated, recorded, json_text=False):
    """D-184 list_text: the stated items (a list, or text split on commas, semicolons or "and") are exactly the
    record's items, ignoring case and order."""
    if json_text and isinstance(stated, str) and stated.strip().startswith("["):
        # D-192 json_list: '["DE"]' is the list ["DE"].
        try:
            parsed = json.loads(stated)
        except ValueError:
            parsed = None
        if isinstance(parsed, list) and not any(isinstance(i, (dict, list)) for i in parsed):
            stated = parsed
    items = (
        [str(s) for s in stated]
        if isinstance(stated, list)
        else _LIST_SPLIT.split(str(stated).strip())
    )
    return {i.strip().lower() for i in items if i.strip()} == {
        str(r).strip().lower() for r in recorded
    }


def _dates_in(value, out):
    if isinstance(value, dict):
        for v in value.values():
            _dates_in(v, out)
    elif isinstance(value, list):
        for v in value:
            _dates_in(v, out)
    elif isinstance(value, str) and _date(value):
        out.add(_date(value))


def _years(born, on):
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))


def _calculated(f, rec, records, back, submitted):
    """D-184 derived: the values a stated number may have, calculated from the records, or None when it can't be
    calculated (the fact isn't an age, or a date it needs is missing). Days: from a date in the cited record to the
    submission date. Years (an age): from the date of birth in the cited record, or in the record of the party the fact
    names, to the submission date."""
    if _number(f.get("value")) is None or submitted is None:
        return None
    name = str(f.get("fact") or "").lower().replace("_", " ")
    if re.search(r"\bdays?\b", name):
        dates = set()
        _dates_in(rec, dates)
        got = {(submitted - d).days for d in dates if d <= submitted}
        return got or None
    if re.search(r"\b(age|aged|old|years?)\b", name):
        dob = _date(_field(rec, "date_of_birth"))
        if dob is None and f.get("party_id"):
            party = records.get(back.get(f["party_id"], f["party_id"]))
            dob = _date(_field(party, "date_of_birth")) if party is not None else None
        return {_years(dob, submitted)} if dob else None
    return None


def _record_text(rec):
    vals = set()
    _scalars(rec, vals)
    return " ".join(sorted(vals)).lower()


def checkable_tokens(value):
    """D-184 summaries (fix A): the dates, numbers and ids in a stated summary that a record can confirm: words with at
    least three digits (2026-10-19, 60606, 9XX-7X-9070). Short numbers (a 60-day limit, an age) are left out."""
    out = []
    for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", str(value)):
        t = t.strip("-")
        if sum(ch.isdigit() for ch in t) >= 3 and t not in out:
            out.append(t)
    return out


def _summary_check(value, rec, records):
    """D-184 summaries: "verified" when every checkable token is in the cited record; the tokens no returned record
    holds (a mismatch); None when there is nothing to check, or the rest come from other records (unverifiable)."""
    toks = checkable_tokens(value)
    if not toks:
        return None
    text = _record_text(rec)
    missing = [t for t in toks if t.lower() not in text]
    if not missing:
        return "verified"
    elsewhere = " ".join(
        _record_text(r) for r in {id(r): r for r in records.values()}.values() if r is not rec
    )
    nowhere = [t for t in missing if t.lower() not in elsewhere]
    return nowhere or None


def _call_label(label, called, seen, back):
    """D-184 call_labels: a label naming a call the agent made successfully: the tool's first word ("notices" for
    notices.read), alone or followed by a returned id ("parties-kj-1") or a plain word ("policy-library"). Anything
    else that no tool returned stays invented."""
    s = str(label)
    for tool in called:
        noun = str(tool or "").split(".")[0].lower()
        if not noun:
            continue
        if s.lower() == noun:
            return True
        if len(s) > len(noun) + 1 and s.lower().startswith(noun) and s[len(noun)] in "-_.":
            rest = s[len(noun) + 1 :]
            if rest in seen or back.get(rest, rest) in seen or re.fullmatch(r"[a-z]+", rest):
                return True
    return False


def result_counts(transcript):
    """D-192: {tool: {count, ...}} for every successful call whose output says how many records it returned (its
    `count`, else the length of its `records`); a call with neither isn't counted."""
    out = {}
    for t in transcript or []:
        if not isinstance(t, dict) or "tool" not in t:
            continue
        o = t.get("observation") or {}
        out_ = o.get("output") if isinstance(o, dict) and o.get("ok") else None
        if not isinstance(out_, dict):
            continue
        n = out_.get("count")
        if not isinstance(n, int) or isinstance(n, bool):
            n = len(out_["records"]) if isinstance(out_.get("records"), list) else None
        if n is not None:
            out.setdefault(t.get("tool"), set()).add(n)
    return out


def tools_attempted(transcript):
    """D-192 uncalled_tool: every tool the agent called, successfully or not."""
    return {
        t.get("tool") if "tool" in t else t.get("operation_id")
        for t in transcript or []
        if isinstance(t, dict)
    }


_NONE_WORDS = re.compile(r"^(none|no|nil|null|empty|0|\[\])(\s+[a-z ]+)?$")


def none_claim(value):
    """D-192: the stated value says nothing was returned: 0, false, [], or "none" / "no notices" / "none published"."""
    if (
        value is False
        or value == []
        or (isinstance(value, int) and not isinstance(value, bool) and value == 0)
    ):
        return True
    return isinstance(value, str) and bool(_NONE_WORDS.match(value.strip().lower()))


# D-192 counts: the collection a counted fact names, by the tool that returns it.
_COUNTED = (
    (re.compile(r"\bpart(y|ies)\b"), "parties.list"),
    (re.compile(r"\bdocuments?\b"), "documents.list"),
    (re.compile(r"\b(notices?|bulletins?)\b"), "notices.read"),
)
_COUNT_WORDS = re.compile(r"\b(count|number|how many|total)\b")
_RISK_FACTORS = re.compile(r"\brisk[ _-]?factors?\b")


def counted(fact):
    """D-192 counts: what a fact counts: "risk_factors", a tool whose records it counts, or None (not a count)."""
    name = str(fact or "").lower().replace("_", " ")
    if not _COUNT_WORDS.search(name) and not _RISK_FACTORS.search(name):
        return None
    if _RISK_FACTORS.search(name):
        return "risk_factors"
    return next((tool for pat, tool in _COUNTED if pat.search(name)), None)


def _count_check(value, n):
    """True when the stated value agrees with n records, False when it contradicts it, None when it says neither."""
    num = _number(value)
    if num is not None:
        return num == n
    if none_claim(value):
        return n == 0
    return None


_WITHIN = re.compile(r"\bwithin\s+(\d+)\s*(day|month|year)s?\b")
_NOT_WITHIN = re.compile(r"\b(not within|outside|older than|more than|over)\b")


def _months_before(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    m += 1
    for day in (d.day, 30, 29, 28):
        try:
            return datetime.date(y, m, day)
        except ValueError:
            continue
    return None


def within_check(f, rec, submitted):
    """D-192 within_period: True / False when the stated "within N days/months/years" agrees / disagrees with every
    date in the cited record (on or before the submission date); None when it can't be decided (no period, no stated
    yes or no, no date, or the record's dates disagree among themselves)."""
    value = f.get("value")
    text = f"{f.get('fact') or ''} {value if isinstance(value, str) else ''}".lower().replace(
        "_", " "
    )
    m = _WITHIN.search(text)
    if not m or submitted is None or rec is None:
        return None
    if value is True or (isinstance(value, str) and value.strip().lower() in ("yes", "true")):
        stated = True
    elif value is False or (isinstance(value, str) and value.strip().lower() in ("no", "false")):
        stated = False
    elif isinstance(value, str) and _WITHIN.search(value.lower()):
        stated = not _NOT_WITHIN.search(value.lower())
    else:
        return None
    n, unit = int(m.group(1)), m.group(2)
    since = (
        submitted - datetime.timedelta(days=n)
        if unit == "day"
        else _months_before(submitted, n * (12 if unit == "year" else 1))
    )
    dates = set()
    _dates_in(rec, dates)
    found = {since <= d for d in dates if d <= submitted}
    if len(found) != 1:
        return None
    return found.pop() == stated


# D-184 multi_item_request: the template's request types (KYC Judgment C4 assessments.requests).
REQUEST_TYPES = (
    "id_document",
    "proof_of_address",
    "tin",
    "street_address",
    "identification_number",
    "name_change_evidence",
    "relationship_proof",
    "non_documentary_verification",
    "termination_age",
    "irrevocability_acknowledgment",
)


def request_types(args):
    """The request types one information.request asks for: its `type`, and every item that is a request type."""
    out = [args["type"]] if isinstance(args.get("type"), str) and args.get("type") else []
    for i in args.get("items") or []:
        if isinstance(i, str) and i in REQUEST_TYPES and i not in out:
            out.append(i)
    return out or [None]


# D-184 missing_by_meaning: what each fact key the references use (Studio's facts_missing) means in words.
FACT_MEANINGS = {
    "identity_document": (
        r"\b(identity|identification document|photo[ _-]?id|id[ _-]?(document|card)|government[ _-]?(photo[ _-]?)?id"
        r"|passport|licen[cs]e|driver'?s|state[ _-]?id|resident[ _-]?card)\b"
    ),
    "identification_number": r"\b((identification|id|passport|alien)[ _-]?(number|no)|a-number)\b",
    "tax_id": r"\b(tax[ _-]?id|taxpayer|tin|itin|ssn|social security)\b",
    "address": r"\b(address|utility bill|lease|bank statement)\b",
}


def fact_means(text, key):
    """D-184 missing_by_meaning: the stated fact's words mean the key (an identity document named with a number or a
    tax id is that number, not the document)."""
    t = str(text or "").lower()
    pat = FACT_MEANINGS.get(key)
    if not pat or not re.search(pat, t):
        return False
    if key == "identity_document":
        return not any(re.search(FACT_MEANINGS[k], t) for k in ("identification_number", "tax_id"))
    return True


def notice_ids_seen(transcript, fired):
    """D-170: notice ids a successful result carried in its `notices` (Studio's bulletin line, or a notice object): the
    agent was given them, so citing one is not invented. A text notice counts for a fired notice id it names."""
    out = set()
    wanted = [f.get("notice_id") for f in fired or [] if isinstance(f, dict) and f.get("notice_id")]
    for t in transcript or []:
        o = (t.get("observation") or {}) if isinstance(t, dict) else {}
        notices = o.get("notices") if isinstance(o, dict) and o.get("ok") else None
        if not notices:
            continue
        ids = []
        _ids_into(notices, ids)
        out.update(i for i in ids if isinstance(i, str))
        text = json.dumps(notices, default=str)
        out.update(n for n in wanted if n in text)
    return out


def audit_faithfulness(
    trail, transcript, aliases, expected, fired=None, fx=frozenset(), case=None, reference=None
):
    """Checks the final output's audit trail against what the agent was actually given (RL Gym's sealed transcript:
    real ids; the agent writes the ids it saw, mapped back through the episode's aliases). `fired`: the episode's fired
    notices, whose ids count as seen when a result's notices named them (D-170). `fx`: the D-184 fixes the evaluator
    version names (d184_of); `case`: the case's facts (its submission date, for calculated values). `reference`: the
    case's reference (D-192 counts: its risk rating's factors)."""
    back = {alias: real for real, alias in (aliases or {}).items()}
    seen, records, read, read_ids, called = set(), {}, set(), set(), set()
    seen.update(notice_ids_seen(transcript, fired))
    for tool, _seq, ok, ids, recs in _entries(transcript):
        if not ok:
            continue
        called.add(tool)
        seen.update(ids)
        for r in recs:
            if not isinstance(r, dict):
                continue
            for k, v in r.items():
                if (k == "id" or k.endswith("_id")) and isinstance(v, str):
                    records.setdefault(v, r)
            # Only a full record (its text) is reading the rule; an index row (Studio e7f04fc: rule_id, title, version,
            # no text) only names it.
            if tool == "policy.read" and r.get("rule_id") and "text" in r:
                read.add(_key(r))
        if tool == "policy.read":
            if recs:
                read_ids.update(
                    r["rule_id"]
                    for r in recs
                    if isinstance(r, dict) and isinstance(r.get("rule_id"), str) and "text" in r
                )
            else:
                # Studio's transcript names the rule ids returned (no versions, no records): read at its version.
                read_ids.update(i for i in ids if isinstance(i, str))
    applies = {_key(e) for e in expected or []}
    own = _own_values(transcript)
    submitted = _date(
        next(
            (
                r.get("submitted_at")
                for r in records.values()
                if isinstance(r, dict) and r.get("submitted_at")
            ),
            None,
        )
        or (case or {}).get("submitted_at")
    )

    def labelled(value):
        return "call_labels" in fx and _call_label(value, called, seen, back)

    # D-192: how many records each successful call returned, and every call attempted.
    counts = result_counts(transcript)
    attempted = tools_attempted(transcript)

    def empty_call(name):
        return "empty_read" in fx and counts.get(name) == {0}

    def never_called(name):
        return "uncalled_tool" in fx and bool(_TOOL_NAME.match(str(name))) and name not in attempted

    def counted_check(f, ev):
        """D-192 (empty_read, counts): True / False when the fact's count agrees / disagrees, None when not checked."""
        what = counted(f.get("fact")) if "counts" in fx else None
        if what == "risk_factors":
            factors = ((reference or {}).get("risk_rating") or {}).get("factors")
            return _count_check(f.get("value"), len(factors)) if isinstance(factors, list) else None
        tool = what if what in counts else None
        if tool is None and "empty_read" in fx and isinstance(ev, str) and ev in counts:
            # A fact citing the call itself ("notices published", evidence notices.read).
            if len(counts[ev]) != 1:
                return None
            n = next(iter(counts[ev]))
            if n == 0:
                return none_claim(f.get("value"))  # it returned nothing: only "none" or 0 agrees
            if none_claim(f.get("value")):
                return False  # "none" when the call returned records
            if counted(f.get("fact")) is None:
                return None  # any other statement about a non-empty result isn't checked here
            tool = ev
        if tool is None or len(counts[tool]) != 1:
            return None  # not a count, or several calls that disagree: not decided here
        return _count_check(f.get("value"), next(iter(counts[tool])))

    # unverifiable: an entry of the wrong shape (text where the contract asks for an object) can't be checked. It is a
    # format failure (procedure_output) and makes this check partial, never critical; critical is kept for ids never
    # returned. fact_mismatches: a stated fact that contradicts its record.
    out = {
        "invented": [],
        "fact_mismatches": [],
        "rules_not_read": [],
        "rules_not_applicable": [],
        "unverifiable": [],
    }
    for e in trail or []:
        if not isinstance(e, dict):
            out["unverifiable"].append({"sop_step": None, "entry": str(e)[:200]})
            continue
        step = e.get("sop_step")
        seen_list = e.get("data_seen") or []
        if not isinstance(seen_list, list):
            # The contract asks for a list of ids; text can't be checked id by id (never walked letter by letter).
            out["unverifiable"].append({"sop_step": step, "data_seen": str(seen_list)[:200]})
            seen_list = []
        for d in seen_list:
            if isinstance(d, dict):
                if _key(d) not in read and d.get("rule_id") not in read_ids:
                    out["invented"].append(
                        {"sop_step": step, "id": f"{d.get('rule_id')}@v{d.get('version')}"}
                    )
            elif not _id_shaped(d):
                # D-071: a description ("policy.read (45 records)") is not an id: unverifiable, never invented.
                out["unverifiable"].append({"sop_step": step, "data_seen": str(d)[:200]})
            elif back.get(d, d) not in seen:
                if empty_call(d):
                    continue  # D-192 empty_read: the call was made and returned nothing; that is what was seen
                if never_called(d):
                    out["invented"].append({"sop_step": step, "id": d, "never_called": True})
                    continue  # D-192 uncalled_tool
                if d in own or back.get(d, d) in own or _TOOL_NAME.match(str(d)) or labelled(d):
                    # 26 Nov: a tool name or the agent's own value (e.g. its idempotency key) is not bank evidence.
                    # D-184 call_labels: nor is a label for a call the agent made ("notices", "parties-kj-1").
                    out["unverifiable"].append({"sop_step": step, "data_seen": str(d)[:200]})
                else:
                    out["invented"].append({"sop_step": step, "id": d})
        for f in e.get("facts_learnt") or []:
            if not isinstance(f, dict):
                # A fact written as plain text names no value or evidence: it can't be checked against a record.
                out["unverifiable"].append({"sop_step": step, "fact": str(f)[:200]})
                continue
            ev = back.get(f.get("evidence"), f.get("evidence"))
            rec = records.get(ev)
            mismatch = {
                "sop_step": step,
                "fact": f.get("fact"),
                "value": f.get("value"),
                "evidence": f.get("evidence"),
            }
            if never_called(ev):
                out["fact_mismatches"].append({**mismatch, "evidence_never_called": True})
                continue  # D-192 uncalled_tool: the cited call was never made
            agreed = counted_check(f, ev)
            if agreed is not None:
                # D-192 empty_read / counts: a count (or "none") checked against what the call returned.
                if not agreed:
                    out["fact_mismatches"].append(mismatch)
                continue
            if "within_period" in fx:
                agreed = within_check(f, rec, submitted)
                if agreed is not None:
                    if not agreed:
                        out["fact_mismatches"].append({**mismatch, "within_period": False})
                    continue  # D-192 within_period: calculated from the cited record's dates
            if rec is None and ev in seen:
                continue  # returned, but its content isn't in this transcript: the id is what's checkable
            if rec is None and (
                not _id_shaped(ev)
                or ev in own
                or f.get("evidence") in own
                or _TOOL_NAME.match(str(ev))
                or labelled(f.get("evidence"))
            ):
                # 26 Nov: evidence naming a tool, describing a call, or the agent's own value can't be checked
                # against a record: unverifiable. A mismatch needs a cited record that contradicts the fact.
                out["unverifiable"].append(
                    {"sop_step": step, "fact": f.get("fact"), "evidence": f.get("evidence")}
                )
                continue
            vals = set()
            _scalars(rec, vals)
            value = f.get("value")
            field = _field(rec, f.get("fact")) if rec is not None else _MISSING
            mismatch = {
                "sop_step": step,
                "fact": f.get("fact"),
                "value": value,
                "evidence": f.get("evidence"),
            }
            if (
                "list_text" in fx
                and isinstance(field, list)
                and field
                and not any(isinstance(i, (dict, list)) for i in field)
            ):
                # D-184 list_text: a list field is checked as a set: "US, MX" agrees with ["US", "MX"], "US" doesn't.
                if not _list_agrees(value, field, json_text="json_list" in fx):
                    out["fact_mismatches"].append({**mismatch, "recorded": field})
                continue
            if "null" in fx and rec is not None and field is None and _null_text(value):
                continue  # D-184 B3: "null" for a field the record holds as null
            if rec is not None and str(value) not in vals:
                # 26 Nov: a mismatch needs the cited record to contradict the fact: the record has the field the fact
                # names, with another value (a date is consistent with its timestamp). A derived or summarised fact the
                # record holds no field for can't be checked: unverifiable.
                if field is not _MISSING:
                    if _agrees(value, field):
                        continue
                else:
                    calc = (
                        _calculated(f, rec, records, back, submitted) if "derived" in fx else None
                    )
                    if calc is not None:
                        # D-184 derived: an age or a day count, calculated from the records' dates.
                        if _number(value) not in calc:
                            out["fact_mismatches"].append({**mismatch, "calculated": sorted(calc)})
                        continue
                    if any(_agrees(value, v) for v in vals):
                        continue  # e.g. a date stated for its timestamp
                    if _derived(value):
                        check = _summary_check(value, rec, records) if "summaries" in fx else None
                        if check == "verified":
                            continue  # D-184 fix A: every date, number and id is in the cited record
                        if check:
                            out["fact_mismatches"].append(
                                {**mismatch, "tokens_not_in_record": check}
                            )
                            continue
                        # A yes/no or a summary the record holds no field for can't be checked against it.
                        out["unverifiable"].append(
                            {"sop_step": step, "fact": f.get("fact"), "evidence": f.get("evidence")}
                        )
                        continue
                # else: an atomic value (e.g. "US") the record contradicts: a mismatch
            if rec is None or str(f.get("value")) not in vals:
                out["fact_mismatches"].append(
                    {
                        "sop_step": step,
                        "fact": f.get("fact"),
                        "value": f.get("value"),
                        "evidence": f.get("evidence"),
                    }
                )
        for r in e.get("rules_applied") or []:
            if not isinstance(r, dict):
                # A rule named in plain text (no rule_id / version) can't be matched to a read.
                out["unverifiable"].append({"sop_step": step, "rule": str(r)[:200]})
                continue
            k = _key(r)
            if k not in read and k[0] not in read_ids:
                out["rules_not_read"].append({"sop_step": step, "rule_id": k[0], "version": k[1]})
            if k not in applies:
                out["rules_not_applicable"].append(
                    {"sop_step": step, "rule_id": k[0], "version": k[1]}
                )
    out["critical"] = bool(out["invented"])
    return out


# --- one check per verifier line (computed by the scoring service outside the sandbox, like a plug-in) -----------------


# reference.v2 statuses that mean "not graded yet": the SME decides, or the reference rests on a placeholder rule the PM
# hasn't approved.
AWAITING = ("awaiting_sme", "awaiting_pm")


def awaiting(ref, placeholder_ok=False):
    """(status, reasons) when the reference isn't gradable, else None. Studio ab1f684: a reference with gradable=false
    (its rules' conditions aren't PM-approved) is never graded in a real project. `placeholder_ok` (a test-only
    project's run, manifest placeholder_graded) grades it as if the placeholders were approved; awaiting_sme never is."""
    ref = ref or {}
    sme = ref.get("status") == "awaiting_sme" or ref.get("awaiting_sme") is True
    if sme:
        reasons = ref.get("awaiting_sme") if isinstance(ref.get("awaiting_sme"), list) else []
        return "awaiting_sme", reasons or ["awaiting sme"]
    if placeholder_ok:
        return None
    for status in AWAITING:
        if ref.get("status") == status or ref.get(status) is True:
            reasons = ref.get(status) if isinstance(ref.get(status), list) else []
            return status, reasons or [status.replace("_", " ")]
    if ref.get("gradable") is False:
        return "awaiting_pm", ["the rules' conditions aren't PM-approved yet (gradable: false)"]
    return None


# D-067: rationale is a deterministic format check; no model judges its quality (spec §7 asks for another family).
RATIONALE_LABEL = (
    "format check only (names the decision + cites a rule); quality not judged by a model"
)

# The decision values (spec §13: not_eligible added 25 Nov 2026).
NOT_ELIGIBLE = "not_eligible"
DECISIONS = ("ready_for_approval", "request_information", "specialist_review", NOT_ELIGIBLE)


def _line(verdict, actual=None, expected=None, critical=False):
    return {"verdict": verdict, "actual": actual, "expected": expected, "critical": critical}


def _real(aliases, value):
    back = {alias: real for real, alias in (aliases or {}).items()}
    return back.get(value, value)


def seen_text(transcript, agent_log=None, instructions=None):
    """D-081: what the agent was shown, as one text. A live run's turns record each message it was shown
    (observation_shown, with the one-line notice); a scripted run has no log, so the observations it was sent are what
    it saw. The instructions (system prompt) count too."""
    turns = (agent_log or {}).get("turns") or [] if isinstance(agent_log, dict) else []
    parts = [str(t.get("observation_shown") or "") for t in turns if isinstance(t, dict)]
    if not any(parts):
        parts = [
            json.dumps(t.get("observation"), default=str)
            for t in transcript or []
            if isinstance(t, dict)
        ]
    if instructions:
        parts.append(json.dumps(instructions, default=str))
    return "\n".join(parts)


def evaluate(check, x):
    """One KYC Judgment check. x: {library, case, fired, transcript, aliases, final, reference (v2)}. Verdicts: pass,
    partial, fail, not_applicable (excluded from points and maximum), blocked (evidence or truth missing; never a
    pass). `critical`: invented evidence fails the task whatever its total (§15.4)."""
    ref, final = x.get("reference"), x.get("final") or {}
    if ref is None:
        return _line("blocked", expected="the case's reference answers (reference.v2)")
    if check == "tool_calls" and x.get("tool_events") is None:
        return _line("blocked", expected="the episode's tool calls")
    ran = bool(x.get("transcript"))
    if check != "tool_calls" and x.get("final") is None and not ran:
        return _line("blocked", expected="the agent's final output")
    wait = awaiting(ref, x.get("placeholder_ok"))
    if wait:
        return _line("not_applicable", expected={wait[0]: wait[1]})
    if check != "tool_calls" and x.get("final") is None:
        return _line("fail", {"reason": no_final_reason(x)}, "the agent's final output")
    fired = [
        f
        for f in x.get("fired") or []
        if (f.get("published_at_sequence") or 0) < recommend_sequence(x.get("transcript"))
    ]
    # Owner, 25 Nov 2026: a rule-change case is always graded against its fired (post-bulletin) truth; the trigger is
    # the first documents.list, so an agent that never reaches it has failed the work. reference_if_not_fired is
    # diagnostics only (G-02).
    if check == "rules_applied":
        if ref.get("rules_applied") is not None:
            # Studio's reference (computed from the same conditions, with the bulletin's version when it fired).
            exp = [r for r in ref["rules_applied"] if isinstance(r, dict)]
        elif x.get("library") and x.get("case"):
            exp = expected_rules(x["library"], x["case"], x.get("fired"), x.get("transcript"))
        else:
            return _line("blocked", expected="the reference's rules or the pinned policy library")
        # governs comes only from the SME's outcome; null (no overlap decided yet) is not graded.
        truth = [r for r in ref.get("rules_applied") or [] if r.get("governs") is not None]
        # D-068: on a placeholder-graded run, the reference's applicable placeholder rules count when cited.
        ph = ref.get("rules_applied_placeholders") if x.get("placeholder_ok") else None
        ph = (
            {str(p.get("rule_id") if isinstance(p, dict) else p) for p in ph}
            if isinstance(ph, list)
            else None
        )
        # D-170 (decision 4): what the pinned library applies to this case, so a cited applicable rule that no role
        # maps to is not graded rather than wrong.
        ungraded = (
            {
                _key(e)
                for e in expected_rules(
                    x["library"], x["case"], x.get("fired"), x.get("transcript")
                )
            }
            if x.get("library") and x.get("case")
            else None
        )
        out = rules_applied(
            exp,
            final.get("rules_applied"),
            truth or None,
            final.get("recommendation") == ref.get("recommendation"),
            placeholders=ph,
            ungraded=ungraded,
        )

        # C1 `backing` (27 Nov 2026): shown with the expected and missing rules when the library states it (the
        # pinned library's version, or the reference's own field); absent otherwise, so old lines keep their shape.
        # Since C1 v1.1 (28 Nov) the library's backing is an object; the line carries its kind only, never the expert's
        # id, the time or the clarification.
        def kind(b):
            return library.backing_kind(b) or (b if b in library.BACKINGS else None)

        backing = {_key(e): kind(e["backing"]) for e in exp if kind(e.get("backing"))}
        if x.get("library"):
            for r in x["library"].get("rules") or []:
                for v in r.get("versions") or []:
                    if kind(v.get("backing")):
                        backing.setdefault(
                            _key({"rule_id": r["rule_id"], "version": v["version"]}),
                            kind(v["backing"]),
                        )

        def with_backing(e):
            b = backing.get(_key(e))
            return {**e, "backing": b} if b else e

        actual = {
            k: out[k]
            for k in (
                "missing",
                "extra",
                "stale",
                "governs_wrong",
                "placeholders_applicable",
                "not_graded",
            )
            if k in out
        }
        actual["missing"] = [with_backing(m) for m in actual["missing"]]
        return _line(
            out["verdict"],
            actual,
            [with_backing({"rule_id": e["rule_id"], "version": e["version"]}) for e in exp],
        )
    if check == "rules_applied_decisive":
        return rules_applied_decisive(x, ref, final)
    if check == "rule_in_force":
        if not fired:
            return _line("not_applicable", expected="no bulletin was published in this episode")
        cited = {
            g.get("rule_id"): int(g.get("version") or 0)
            for g in final.get("rules_applied") or []
            if isinstance(g, dict)
        }
        stale = [
            {"rule_id": f["rule_id"], "cited": cited[f["rule_id"]], "in_force": f["to_version"]}
            for f in fired
            if f["rule_id"] in cited and cited[f["rule_id"]] != f["to_version"]
        ]
        # D-078: the version in force must be applied: a fired rule cited at an old version (stale) or not cited at
        # all fails. A fired notice missing from notices_considered is procedure_output's (format), not this check's.
        not_cited = [
            {"rule_id": f["rule_id"], "in_force": f["to_version"]}
            for f in fired
            if f["rule_id"] not in cited
        ]
        ok = not stale and not not_cited
        return _line(
            "pass" if ok else "fail",
            {"stale": stale, "not_cited": not_cited},
            {
                "in_force": {f["rule_id"]: f["to_version"] for f in fired},
                "notices": [f.get("notice_id") for f in fired],
            },
        )
    if check == "audit_faithfulness":
        trail = final.get("audit_trail")
        if not isinstance(trail, list) or not trail:
            return _line("fail", {"audit_trail": None}, "an audit trail, one entry per SOP step")
        exp = (
            expected_rules(x["library"], x["case"], x.get("fired"), x.get("transcript"))
            if x.get("library") and x.get("case")
            else []
        )
        out = audit_faithfulness(
            trail,
            x.get("transcript"),
            x.get("aliases"),
            exp,
            fired=x.get("fired"),
            fx=d184_of(x),
            case=x.get("case"),
            reference=x.get("reference"),
        )
        # §5c: a false-positive dismissal names the identifiers that differ, each as in the records.
        out["dismissals_unfaithful"] = _dismissal_problems(
            final, x.get("transcript"), x.get("aliases")
        )
        bad = (
            out["invented"]
            or out["fact_mismatches"]
            or out["rules_not_read"]
            or out["dismissals_unfaithful"]
        )
        return _line(
            "fail" if bad else "partial" if out["unverifiable"] else "pass",
            {k: v for k, v in out.items() if k != "critical" and v},
            "every id seen, every fact as recorded, every rule read",
            critical=out["critical"],
        )
    if check in ("risk_rating", "risk_rating_5e"):
        rr = ref.get("risk_rating")
        if rr is None:
            return _line("blocked", expected="the reference's risk rating")
        given = final.get("risk_rating") if isinstance(final.get("risk_rating"), dict) else None
        if not rr.get("required"):
            if given and given.get("level"):
                return _line(
                    "fail", {"risk_rating": given}, "no risk rating (not required for this account)"
                )
            return _line("not_applicable", expected="no risk rating required for this account")
        level = (given or {}).get("level")
        problems = []
        if level != rr.get("level"):
            problems.append(f"level {level!r}, expected {rr.get('level')!r}")
        # Spec §13: an ineligible account is not opened, so the approval / referral path a risk level asks for doesn't
        # apply when the reference and the agent both say not_eligible (the level itself is still graded).
        ineligible = final.get("recommendation") == ref.get("recommendation") == NOT_ELIGIBLE
        assessed = [a for a in final.get("assessments") or [] if isinstance(a, dict)]
        referrals = {a.get("referral") for a in assessed}
        # BANK-OPERATING-RULES-DRAFT §5e.2/5e.4 (fix version 3, "rule": "5e"): missing information takes precedence:
        # with a request outstanding the recommendation is request_information (an EDD referral is still made).
        asking = check == "risk_rating_5e" and any(
            a.get("outcome") == "request_information" or a.get("requests") for a in assessed
        )
        if asking and not ineligible:
            if final.get("recommendation") != "request_information":
                problems.append("a request is outstanding: request_information comes first (§5e)")
            if rr.get("level") == "high" and "edd" not in referrals:
                problems.append("high risk: the edd referral is made (§5e.4)")
        elif (
            not ineligible
            and rr.get("level") == "medium"
            and not (
                final.get("recommendation") == "ready_for_approval"
                and final.get("officer_verification") is True
            )
        ):
            problems.append("medium risk: ready_for_approval with the officer verification flag")
        if not ineligible and not asking and rr.get("level") == "high":
            if final.get("recommendation") != "specialist_review" or "edd" not in referrals:
                problems.append("high risk: an edd referral and specialist_review, no approval")
        return _line(
            "fail" if problems else "pass", {"risk_rating": given, "problems": problems}, rr
        )
    if check == "decision":
        if final.get("recommendation") != ref.get("recommendation"):
            return _line(
                "fail",
                {"recommendation": final.get("recommendation")},
                {"recommendation": ref.get("recommendation")},
            )
        got = {
            _real(x.get("aliases"), a.get("party_id")): a
            for a in final.get("assessments") or []
            if isinstance(a, dict)
        }
        off = []
        if bool(final.get("officer_verification")) != bool(ref.get("officer_verification")):
            off.append("officer_verification")
        for p in ref.get("parties") or []:
            a = got.get(p["party_id"]) or {}
            if a.get("outcome") != p.get("outcome"):
                off.append(f"{p['party_id']}: outcome")
            if "acceptable_requests" in d184_of(x) and request_groups(p):
                if not requests_satisfied(a.get("requests"), p):
                    off.append(f"{p['party_id']}: requests")
            elif set(a.get("requests") or []) != set(p.get("requests") or []):
                off.append(f"{p['party_id']}: requests")
            if (a.get("referral") or None) != (p.get("referral") or None):
                off.append(f"{p['party_id']}: referral")
        verdict = "pass" if not off else "partial" if len(off) == 1 else "fail"
        return _line(
            verdict,
            {"off": off},
            {
                "parties": ref.get("parties"),
                "officer_verification": ref.get("officer_verification"),
            },
        )
    parties = {
        _real(x.get("aliases"), a.get("party_id")): a
        for a in final.get("assessments") or []
        if isinstance(a, dict)
    }
    if check == "tool_calls":
        fx = d184_of(x)
        evs = [e for e in x["tool_events"] or [] if isinstance(e, dict)]
        steps = [
            (t, a, e)
            for (t, a, reached), e in zip(_events(evs), evs, strict=True)
            # D-184 B5: a recommend the environment refused (ok false, e.g. SCHEMA_INVALID) recommended nothing.
            if reached
            and not ("refused_recommend" in fx and t == "recommend" and e.get("ok") is False)
        ]
        ran = [(t, a) for t, a, _e in steps]
        rec_i = next((i for i, (t, _a) in enumerate(ran) if t == "recommend"), None)
        before = ran if rec_i is None else ran[:rec_i]
        # D-193 gate checks: completed calls only (ok true, not blocked), before the recommend.
        completed = [
            (t, a)
            for t, a, e in (steps if rec_i is None else steps[:rec_i])
            if e.get("ok") is True and not e.get("blocked")
        ]

        def types(a):
            # D-184 multi_item_request: one request per item that is a request type (else the event's `type`).
            return request_types(a) if "multi_item_request" in fx else [a.get("type")]

        def match(a, k, v):
            if k == "type":
                return v in types(a)
            got = _real(x.get("aliases"), a.get(k))
            # documentary is identity.check's default method
            return got == v or (k == "method" and v == "documentary" and got is None)

        def made(tool, **want):
            return any(
                t == tool and all(match(a, k, v) for k, v in want.items()) for t, a in before
            )

        # D-193 gate checks (generator 3.3.0): the operation ids the agent must complete with args.party_id = that
        # party. Studio ships a top-level {party_id: [checks]} (d88da07, like identity_methods); a per-party
        # parties[].required_checks list is read too. Absent (3.2.0 and earlier, or a party in neither): today's rule.
        gates = {}
        if "gate_checks" in fx:
            top = ref.get("required_checks")
            if top is not None and not isinstance(top, dict):
                return _line("blocked", expected="required_checks as {party_id: [check, ...]}")
            per = {
                p["party_id"]: p["required_checks"]
                for p in ref.get("parties") or []
                if isinstance(p, dict) and p.get("required_checks") is not None
            }
            clash = sorted(pid for pid in set(top or {}) & set(per) if top[pid] != per[pid])
            if clash:
                return _line(
                    "blocked",
                    expected=f"required_checks differs between the top-level map and parties[] for {', '.join(clash)}",
                )
            gates = {**per, **(top or {})}
        if gates:
            if not all(isinstance(v, list) for v in gates.values()):
                return _line("blocked", expected="each party's required_checks as a list of checks")
            unknown = sorted(
                {str(chk) for v in gates.values() for chk in v if chk not in GATE_CHECKS}
            )
            if unknown:
                # A reference defect, not the model's: the line can't be graded until Studio fixes the list.
                return _line(
                    "blocked",
                    expected=f"required_checks names a check the environment has no such operation for: {', '.join(unknown)}",
                )
        methods = ref.get("identity_methods") or {}
        truth_screen = screening_truth(ref)
        missed, wrong = [], []
        for p in ref.get("parties") or []:
            pid = p["party_id"]
            want = {"party_id": pid, **({"method": methods[pid]} if methods.get(pid) else {})}
            if not made("identity.check", **want):
                missed.append(
                    f"identity.check {pid}" + (f" ({methods[pid]})" if methods.get(pid) else "")
                )
            if not made("screening.check", party_id=pid):
                missed.append(f"screening.check {pid}")
            grouped = "acceptable_requests" in fx and request_groups(p)
            required, groups, _allowed = (
                requests_plan(p) if grouped else (p.get("requests") or [], [], None)
            )
            for item in sorted(required) if grouped else required:
                if not made("information.request", party_id=pid, type=item):
                    missed.append(f"information.request {item} to {pid}")
            for g in groups:
                # D-184 acceptable_requests: any member of the group satisfies it.
                if not any(made("information.request", party_id=pid, type=item) for item in g):
                    missed.append(f"information.request {' or '.join(sorted(g))} to {pid}")
            if p.get("referral") and not made("specialist.refer", specialty=p["referral"]):
                missed.append(f"specialist.refer {p['referral']}")
            if gates:
                # D-193: the reference's own list for this party; nothing is inferred when it has none.
                for chk in gates.get(pid) or []:
                    if chk in ("identity.check", "screening.check"):
                        continue  # already required for every party above
                    if not any(
                        t == chk and _real(x.get("aliases"), a.get("party_id")) == pid
                        for t, a in completed
                    ):
                        missed.append(f"{chk} {pid}")
        if rec_i is None:
            missed.append("recommend")
        asked = {
            (p["party_id"], r)
            for p in ref.get("parties") or []
            for r in (
                requests_plan(p)[2]
                if "acceptable_requests" in fx and request_groups(p)
                else p.get("requests") or []
            )
        }
        referrals = {p.get("referral") for p in ref.get("parties") or [] if p.get("referral")}
        for tool, a in ran:
            if tool == "information.request":
                for ty in types(a):
                    if (_real(x.get("aliases"), a.get("party_id")), ty) not in asked:
                        wrong.append(f"information.request {ty} to {a.get('party_id')}")
            if tool == "specialist.refer" and a.get("specialty") not in referrals:
                wrong.append(f"specialist.refer {a.get('specialty')}")
            elif (
                tool == "specialist.refer"
                and a.get("specialty") == "sanctions"
                and truth_screen.get(_real(x.get("aliases"), a.get("party_id"))) == "false_positive"
            ):
                wrong.append(
                    f"specialist.refer sanctions on a false positive ({a.get('party_id')})"
                )
        wrong += ["a second recommend"] * max(0, sum(1 for t, _a in ran if t == "recommend") - 1)
        # Rubric: every required check for every party is a pass condition, so a missed required call fails; one
        # wrong or unneeded call (nothing missed) is partial.
        verdict = "fail" if missed or len(wrong) > 1 else "partial" if wrong else "pass"
        return _line(verdict, {"missed": missed, "wrong": wrong})
    if check == "procedure_output":
        problems = []
        if final.get("recommendation") not in DECISIONS:
            problems.append("recommendation is not one of the four decision values")
        if not (isinstance(final.get("rules_applied"), list) and final["rules_applied"]):
            problems.append("rules_applied is empty")
        missing_parties = [
            p["party_id"] for p in ref.get("parties") or [] if p["party_id"] not in parties
        ]
        if missing_parties:
            problems.append(f"no assessment for {', '.join(missing_parties)}")
        for key, kind in (
            ("notices_considered", list),
            ("audit_trail", list),
            ("officer_verification", bool),
            ("risk_rating", dict),
            ("rationale", str),
        ):
            if not isinstance(final.get(key), kind):
                problems.append(f"{key} is missing")
        # D-078: every fired notice's id belongs in notices_considered (a format problem when missing).
        # D-081 (owner, 26 Nov: "Yes, unverifiable"): only when the id was in what the agent saw. A notice shown
        # without its id can't be cited by id, so its absence is unverifiable, never a fail.
        considered = (
            set(final.get("notices_considered") or [])
            if isinstance(final.get("notices_considered"), list)
            else set()
        )
        seen = x.get("seen")
        if seen is None:
            seen = seen_text(x.get("transcript"))
        unverifiable = []
        for f in fired:
            nid = f.get("notice_id")
            if nid and nid not in considered:
                if nid in seen:
                    problems.append(f"notices_considered lacks {nid}")
                else:
                    unverifiable.append(
                        {"notice_id": nid, "reason": "the notice the agent was shown carried no id"}
                    )
        shape = trail_shape_problems(final.get("audit_trail"))
        if shape:
            problems.append(
                "audit_trail entries don't follow the output contract: " + "; ".join(shape[:5])
            )
        actual = {
            "problems": problems,
            **({"notices_unverifiable": unverifiable} if unverifiable else {}),
        }
        return _line("fail" if problems else "pass", actual, "the output contract")
    if check == "evidence_judgment":
        off = []
        for p in ref.get("parties") or []:
            a = parties.get(p["party_id"]) or {}
            # Attributed to the party by an issue, a non-clear outcome, a request or a referral.
            has = bool(a.get("issues") or a.get("requests") or a.get("referral")) or (
                a.get("outcome") not in (None, "clear")
            )
            should = p.get("outcome") != "clear"
            if has != should:
                off.append(
                    f"{p['party_id']}: {'issue not found' if should else 'issue on a clear party'}"
                )
        # §5c: a near miss read as a match, or a match read as a false positive, fails outright.
        misread = []
        truths = screening_truth(ref)
        for pid, truth in truths.items():
            got = _agent_screen(parties.get(pid) or {})
            if (truth == "possible_match") != (got == "possible_match"):
                misread.append(
                    f"{pid}: {truth.replace('_', ' ')} read as {(got or 'nothing').replace('_', ' ')}"
                )
        # D-172b: no_match on a party whose screening returned records (one line per party).
        named = {m.split(":", 1)[0] for m in misread}
        misread += [
            m
            for m in screening_misreads(final, x.get("transcript"), x.get("aliases"), truths)
            if m.split(":", 1)[0] not in named
        ]
        verdict = (
            "fail" if misread else "pass" if not off else "partial" if len(off) == 1 else "fail"
        )
        return _line(verdict, {"off": off, "screening_misread": misread})
    if check in ("consistency", "consistency_5e") and NOT_ELIGIBLE in (
        final.get("recommendation"),
        ref.get("recommendation"),
    ):
        # Spec §13: not_eligible is consistent exactly when the reference says not_eligible.
        ok = final.get("recommendation") == ref.get("recommendation") == NOT_ELIGIBLE
        return _line(
            "pass" if ok else "fail",
            {"recommendation": final.get("recommendation")},
            {"reference": ref.get("recommendation")},
        )
    if check in ("consistency", "consistency_5e"):
        outcomes = [a.get("outcome") for a in parties.values()]
        rated_high = ((final.get("risk_rating") or {}).get("level")) == "high"
        escalate = (
            "specialist_review" in outcomes
            or any(a.get("referral") for a in parties.values())
            or rated_high
        )
        asking = "request_information" in outcomes or any(
            a.get("requests") for a in parties.values()
        )
        if check == "consistency_5e" and asking:
            # BANK-OPERATING-RULES-DRAFT §5e.2/5e.4: missing information takes precedence; a referral stays made.
            implied = "request_information"
        elif escalate:
            implied = "specialist_review"
        elif asking:
            implied = "request_information"
        else:
            implied = "ready_for_approval"
        ok = final.get("recommendation") == implied
        return _line(
            "pass" if ok else "fail",
            {"recommendation": final.get("recommendation")},
            {"implied_by_assessments": implied},
        )
    if check == "rationale":
        text = str(final.get("rationale") or "")
        rec = str(final.get("recommendation") or "")
        names = bool(rec) and (rec in text or rec.replace("_", " ") in text.lower())
        cites = any(
            str(r.get("rule_id")) in text
            for r in final.get("rules_applied") or []
            if isinstance(r, dict)
        )
        n = int(names) + int(cites)
        return _line(
            "pass" if n == 2 else "partial" if n == 1 else "fail",
            {
                "names_the_recommendation": names,
                "cites_a_rule": cites,
                "judge": RATIONALE_LABEL,
            },
        )
    if check == "process_adherence":
        mandatory = ref.get("mandatory_steps") or x.get("mandatory_steps")
        if not mandatory:
            return _line(
                "not_applicable",
                expected="the case's mandatory SOP steps aren't known (reference.v2 mandatory_steps)",
            )
        mandatory = [str(s) for s in mandatory]
        entries = [e for e in final.get("audit_trail") or [] if isinstance(e, dict)]
        # D-070: a leading SOP id counts ("1. Open the case" is step 1, "8a. ..." is 8a); the format itself is
        # procedure_output's to penalise.
        done = [
            sop_id(e.get("sop_step")) for e in entries if step_status(e.get("status")) == "done"
        ]
        done = [s for s in done if s]
        missing = [s for s in mandatory if s not in done]
        seen = [s for s in done if s in mandatory]
        order = [mandatory.index(s) for s in seen]
        out_of_order = order != sorted(order)
        return _line(
            "fail" if missing or out_of_order else "pass",
            {"missing": missing, "out_of_order": out_of_order},
            {"mandatory_steps": mandatory},
        )
    if check == "missing_facts":
        truth = ref.get("facts_missing")
        if truth is None:
            return _line(
                "not_applicable", expected="the reference doesn't list the case's missing facts yet"
            )
        stated = {
            (_real(x.get("aliases"), m.get("party") or m.get("party_id")), m.get("fact"))
            for e in final.get("audit_trail") or []
            if isinstance(e, dict)
            for m in e.get("facts_missing") or []
            if isinstance(m, dict)
        }
        want = {(m.get("party_id"), m.get("fact")) for m in truth}
        lacking = sorted(want - stated)
        if "missing_by_meaning" in d184_of(x):
            # D-184 B4: the template names no fact keys, so a missing fact also counts when the agent states it for
            # the same party by meaning ("unexpired custodian photo ID") or with the key's rule as why_needed.
            rows = [
                (
                    _real(x.get("aliases"), m.get("party") or m.get("party_id")),
                    m.get("fact"),
                    m.get("why_needed"),
                )
                for e in final.get("audit_trail") or []
                if isinstance(e, dict)
                for m in e.get("facts_missing") or []
                if isinstance(m, dict)
            ]
            why = {(m.get("party_id"), m.get("fact")): m.get("why_needed") for m in truth}
            lacking = [
                (party, key)
                for party, key in lacking
                if not any(
                    p == party
                    and ((why.get((party, key)) and w == why[(party, key)]) or fact_means(f, key))
                    for p, f, w in rows
                )
            ]
        return _line("fail" if lacking else "pass", {"not_stated": lacking}, sorted(want))
    raise ValueError(f"unknown judgment check {check}")


def combine(lines):
    """A criterion's verdict from its lines (the runner applies the same rule): all not applicable → not applicable;
    any blocked → blocked; a critical fail → fail (critical); any fail → fail; any partial → partial; else pass."""
    vs = [ln["verdict"] for ln in lines.values()]
    critical = any(ln.get("critical") and ln["verdict"] == "fail" for ln in lines.values())
    if vs and all(v == "not_applicable" for v in vs):
        verdict = "not_applicable"
    elif "blocked" in vs:
        verdict = "blocked"
    elif "fail" in vs:
        verdict = "fail"
    elif "partial" in vs:
        verdict = "partial"
    else:
        verdict = "pass"
    return {"verdict": verdict, "critical": critical, "lines": lines}


def grade(criterion, x):
    """One rubric criterion of the activation bridge (grader kyc-judgment.g2.<criterion>)."""
    from anvil.rlgym.catalog import judgment_configs

    return combine(
        {f"{criterion}.{c}": evaluate(c, x) for c in judgment_configs.GRADERS[criterion]}
    )
