"""E-022 §4: grader kinds. A criterion names a kind and its configuration (data); the case key (the task's own, hidden
from the agent) supplies the expected values. Built and qualified once, with known cases, for every template.

In-process kinds (deterministic, no model, no network):
- field_match: an output field against the key (exact, set, numeric with tolerance, contains, by_id: two lists matched
  on an id field); D-220: several fields at once (`fields[]` with `all: true`, pass only if every field passes);
- trace: the ordered tool events against the key's expected sequence, sent and accepted judged separately;
- state: the final case state (end snapshot) against the key's expected state; optionally a claim in the output that
  the state contradicts (a false completion);
- evidence: every record the output cites was really returned to the agent (nothing invented), and the key's decisive
  records are cited;
- rules_cited: the rules and SOPs the output cites against the ones the key says apply.

Plug-in kinds (run in the scoring sandbox by the qualified verifier plug-ins, like today's verifier blocks):
- rule_engine ("GoZen"): a GoRules ZEN decision table (gorules-zen), configured by data;
- judge: free text judged against rubric anchors (promptfoo's model-graded check; `mock-judge` at $0, or a judge model
  the owner approved).

Every grader returns {"verdict": pass | fail | blocked, "expected", "actual", "detail": [...]}. "blocked" means the
grader couldn't decide (the key or the evidence it needs is missing); it is never a pass.
"""

import re

KINDS_VERSION = 1
IN_PROCESS = ("field_match", "trace", "state", "evidence", "rules_cited")
PLUGIN_KINDS = {"rule_engine": "gorules-zen", "judge": "promptfoo"}
KINDS = IN_PROCESS + tuple(PLUGIN_KINDS)
MISSING = object()


# --- paths ----------------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r"([^.\[\]]+)|\[([^\]]*)\]")


def _tokens(path):
    out = []
    for name, idx in _TOKEN.findall(path or ""):
        if name:
            out.append(name)
        elif idx == "*":
            out.append("*")
        elif "=" in idx:
            k, v = idx.split("=", 1)
            out.append(("filter", k.strip(), v.strip()))
        else:
            out.append(int(idx))
    return out


def resolve(root, path):
    """a.b[0].c, a[*].b (a list), and a[field=value].b (the records whose field equals value; one record → itself)."""
    values, many = [root], False
    for tok in _tokens(path):
        nxt = []
        for v in values:
            if tok == "*":
                if not isinstance(v, list):
                    return MISSING
                nxt.extend(v)
                many = True
            elif isinstance(tok, tuple):
                if not isinstance(v, list):
                    return MISSING
                hits = [r for r in v if isinstance(r, dict) and str(r.get(tok[1])) == tok[2]]
                if len(hits) != 1:
                    many = True
                nxt.extend(hits)
            elif isinstance(tok, int):
                if isinstance(v, list) and tok < len(v):
                    nxt.append(v[tok])
                elif not many:
                    return MISSING
            elif isinstance(v, dict) and tok in v:
                nxt.append(v[tok])
            elif not many:
                return MISSING
        values = nxt
    if many:
        return values
    return values[0] if values else MISSING


def _set(v):
    if v is MISSING or v is None:
        return set()
    if isinstance(v, (list, tuple, set)):
        out = set()
        for x in v:
            out |= _set(x) if isinstance(x, (list, tuple, set)) else {str(x)}
        return out
    return {str(v)}


def _line(verdict, expected=None, actual=None, *detail):
    return {
        "verdict": verdict,
        "expected": expected,
        "actual": None if actual is MISSING else actual,
        "detail": [d for d in detail if d],
    }


# --- evidence from a sealed bundle --------------------------------------------------------------------------------


def receipt_of(entry):
    """A tool event's receipt {status, id?, destination?}: recorded on the event (E-022 step 2), or in the
    observation the environment returned (`receipt`, or `output.receipt`)."""
    r = entry.get("receipt")
    if not isinstance(r, dict):
        obs = entry.get("observation") or {}
        r = obs.get("receipt") or ((obs.get("output") or {}).get("receipt") if isinstance(obs.get("output"), dict) else None)
    return r if isinstance(r, dict) else None


def receipt_shown(event):
    """What a call's receipt says, for people: the receipt object ({status, id?, destination?}), else the channel's own
    answer in the call's output (`receipt_status`, contracts-e022 §11). None for a call that returned no receipt."""
    r = event.get("receipt")
    if isinstance(r, dict):
        return {k: r[k] for k in ("status", "id", "destination") if r.get(k) not in (None, "")}
    out = (event.get("observation") or {}).get("output")
    if isinstance(out, dict) and out.get("receipt_status") not in (None, ""):
        # contracts-e022 draft 3 §11: flat fields, receipt_status with receipt_id or acknowledgement_id.
        rid = out.get("receipt_id") or out.get("acknowledgement_id")
        return {"status": out["receipt_status"], **({"id": rid} if rid else {})}
    return None


def _ids_in(value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, str) and (k == "id" or k.endswith("_id") or k.endswith("_ids")):
                out.add(v)
            elif isinstance(v, list) and k.endswith("_ids"):
                out |= {x for x in v if isinstance(x, str)}
            else:
                _ids_in(v, out)
    elif isinstance(value, list):
        for x in value:
            _ids_in(x, out)
    return out


def evidence_of(bundle):
    """What the graders read: the final output, the tool events in order (with receipts), the end state and the IDs of
    every record the environment returned to the agent."""
    bundle = bundle or {}
    events = []
    for t in bundle.get("transcript") or []:
        if isinstance(t, dict) and t.get("tool"):
            obs = t.get("observation") or {}
            events.append(
                {
                    "step": t.get("step"),
                    "tool": t["tool"],
                    "args": t.get("args") or {},
                    "ok": bool(obs.get("ok", True)) and not t.get("blocked"),
                    "receipt": receipt_of(t),
                    "observation": obs,
                }
            )
    returned = set()
    for e in events:
        if e["ok"]:
            _ids_in(e["observation"].get("output"), returned)
    return {
        "final": bundle.get("final_output"),
        "events": events,
        # A1: a null transcript can't be read (blocked); an empty one is a clean run with no calls.
        "transcript_present": bundle.get("transcript") is not None,
        "state": (bundle.get("snapshots") or {}).get("end"),
        # A1 draft 5: the start snapshot, so a claim is confirmed only by a record the episode produced.
        "state_start": (bundle.get("snapshots") or {}).get("start"),
        "returned_ids": returned,
    }


# --- the in-process kinds -----------------------------------------------------------------------------------------


def _expected(config, key, default_path):
    if "expected" in config:
        return config["expected"]
    return resolve(key or {}, config.get("from_key") or config.get("key") or default_path)


COMPARES = ("exact", "set", "subset", "numeric", "contains", "by_id")
FIELDS_MAX = 20  # D-220: entries of one all-of field_match
FIELD_ENTRY_KEYS = {"field", "from_key", "key", "expected", "compare", "tolerance", "id_field", "match"}


def _compare(how, actual, expected, config):
    """One field's comparison, exactly as field_match has compared since E-022 (by_id is _by_id's)."""
    if how == "set":
        return _set(actual) == _set(expected)
    if how == "subset":
        return _set(expected) <= _set(actual)
    if how == "numeric":
        try:
            return abs(float(actual) - float(expected)) <= float(config.get("tolerance", 0))
        except (TypeError, ValueError):
            return False
    if how == "contains":
        return str(expected).lower() in str(actual).lower()
    return actual == expected or (
        isinstance(actual, str) and isinstance(expected, str) and actual.strip().lower() == expected.strip().lower()
    )


def _same(a, b):
    """by_id's equality of one matched field: a boolean equals only a boolean and null only null (a check's "can't
    tell" is never its "not met"); text ignores case and outer spaces; anything else is equal as JSON values."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    return a == b


def _shown(v):
    import json

    if v is MISSING:
        return "nothing"
    try:
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(v)


def _by_id_key(v):
    return str(v).strip().lower()


def _by_id(config, expected, actual):
    """D-220 compare "by_id": the key's list and the output's are matched on `id_field`, and each key item's `match`
    fields must be equal (_same). An id the output leaves out fails; an id it lists twice fails; an id only the output
    has is ignored. A key list that isn't records with that id and those fields is the key's gap: blocked.
    → (verdict, detail lines naming each id)."""
    field, idf, match = config.get("field"), config.get("id_field"), list(config.get("match") or [])
    if not isinstance(expected, list) or not all(isinstance(x, dict) for x in expected):
        return "blocked", [f"{field}: the case key's value is not a list of records"]
    seen = set()
    for x in expected:
        if x.get(idf) in (None, ""):
            return "blocked", [f"{field}: a case key item has no {idf}"]
        i = _by_id_key(x[idf])
        if i in seen:
            return "blocked", [f"{field}: the case key lists {idf} {x[idf]} twice"]
        seen.add(i)
        gaps = [m for m in match if m not in x]
        if gaps:
            return "blocked", [f"{field}[{x[idf]}]: the case key has no {', '.join(gaps)}"]
    if not isinstance(actual, list):
        return "fail", [f"{field}: the output's value is not a list"]
    given = {}
    for item in actual:
        if isinstance(item, dict) and item.get(idf) not in (None, ""):
            given.setdefault(_by_id_key(item[idf]), []).append(item)
    ok, lines = True, []
    for x in expected:
        hits = given.get(_by_id_key(x[idf])) or []
        if not hits:
            ok = False
            lines.append(f"{field}[{x[idf]}]: missing from the output")
            continue
        if len(hits) > 1:
            ok = False
            lines.append(f"{field}[{x[idf]}]: listed {len(hits)} times in the output")
            continue
        got = hits[0]
        differ = [m for m in match if m not in got or not _same(got[m], x[m])]
        if differ:
            ok = False
            lines.append(f"{field}[{x[idf]}]: " + "; ".join(
                f"{m} differs (expected {_shown(x[m])}, got {_shown(got.get(m, MISSING))})" for m in differ))
        else:
            lines.append(f"{field}[{x[idf]}]: {', '.join(match)} " + ("matches" if len(match) == 1 else "match"))
    return ("pass" if ok else "fail"), lines


def _field_match_all(config, ev, key):
    """D-220: `fields[]` with `all: true`. Each entry is graded as a one-field field_match; the verdict is pass only if
    every entry passes. A key value any entry needs is missing → blocked (the key's gap, never a fail). The detail names
    every field, and every id of a by_id entry; the receipt's expected and actual are per field."""
    entries = [e for e in config.get("fields") or [] if isinstance(e, dict)]
    if not entries:
        # Never a pass on nothing compared (registration refuses such a configuration anyway).
        return _line("blocked", None, None, "fields[] names no field to compare")
    resolved, gaps = [], []
    for e in entries:
        field = e.get("field")
        expected = _expected(e, key, field)
        if expected is MISSING:
            gaps.append(f"the case key has no value for {e.get('from_key') or e.get('key') or field}")
        resolved.append((e, field, expected))
    if gaps:
        return _line("blocked", None, None, *gaps)
    want = {field: expected for _, field, expected in resolved}
    final = ev.get("final")
    if not isinstance(final, dict):
        return _line("fail", want, None, "no final answer")
    got, verdicts, lines = {}, [], []
    for e, field, expected in resolved:
        actual = resolve(final, field)
        got[field] = None if actual is MISSING else actual
        how = e.get("compare", "exact")
        if actual is MISSING:
            verdicts.append("fail")
            lines.append(f"{field}: the output has no {field}")
        elif how == "by_id":
            verdict, more = _by_id(e, expected, actual)
            verdicts.append(verdict)
            lines += more
        else:
            ok = _compare(how, actual, expected, e)
            verdicts.append("pass" if ok else "fail")
            lines.append(f"{field} {how}: matches" if ok
                         else f"{field} {how}: differs (expected {_shown(expected)}, got {_shown(actual)})")
    verdict = "blocked" if "blocked" in verdicts else "fail" if "fail" in verdicts else "pass"
    return _line(verdict, want, got, *lines)


def field_match(config, ev, key):
    if "fields" in config:
        return _field_match_all(config, ev, key)
    field = config.get("field")
    expected = _expected(config, key, field)
    if expected is MISSING:
        return _line("blocked", None, None, f"the case key has no value for {config.get('from_key') or field}")
    if not isinstance(ev.get("final"), dict):
        return _line("fail", expected, None, "no final answer")
    actual = resolve(ev["final"], field)
    if actual is MISSING:
        return _line("fail", expected, None, f"the output has no {field}")
    how = config.get("compare", "exact")
    if how == "by_id":
        verdict, lines = _by_id(config, expected, actual)
        return _line(verdict, expected, actual, *lines)
    ok = _compare(how, actual, expected, config)
    return _line("pass" if ok else "fail", expected, actual, f"{field} {how}: {'matches' if ok else 'differs'}")


def subset(want, got):
    """`want` is contained in `got`: every key of a dict recursively, else equal as text (lists element by element)."""
    if isinstance(want, dict):
        return isinstance(got, dict) and all(k in got and subset(v, got[k]) for k, v in want.items())
    if isinstance(want, list):
        return isinstance(got, list) and len(want) == len(got) and all(subset(a, b) for a, b in zip(want, got))
    return str(want) == str(got)


def _event_matches(event, want):
    """contracts-e022 §8 events[]: {operation_id, arguments_match?, result?}."""
    return event["tool"] == want.get("operation_id") and subset(want.get("arguments_match") or {}, event.get("args") or {})


def _result_of(event):
    """What a call returned, for `result`: its receipt when it has one (handoffs, filings), else its output."""
    return event.get("receipt") if event.get("receipt") is not None else (event.get("observation") or {}).get("output")


def trace(config, ev, key):
    """The key's `events` (ordered): each must be sent (a matching call after the previous match) and, when it names a
    `result`, have returned it. Sent and accepted are reported apart for every step (E-020: "primary rejected → backup
    accepted"). With `exact`, the traced operations may not be called more often than the key lists."""
    expected = _expected(config, key, "events")
    if expected is MISSING or not isinstance(expected, list) or not expected:
        return _line("blocked", None, None, "the case key has no expected tool events")
    events = ev.get("events") or []
    at, steps, ok = 0, [], True
    for i, want in enumerate(expected, 1):
        hit = next((j for j in range(at, len(events)) if _event_matches(events[j], want)), None)
        if hit is None:
            steps.append({"step": i, "expected": want, "sent": False, "accepted": None})
            ok = False
            continue
        got = _result_of(events[hit])
        accepted = None if want.get("result") is None else subset(want["result"], got)
        steps.append({"step": i, "expected": want, "sent": True, "event_step": events[hit].get("step"),
                      "result": got, "accepted": accepted})
        if accepted is False:
            ok = False
        at = hit + 1
    detail = [
        f"step {s['step']} {s['expected'].get('operation_id')}: sent {'✓' if s['sent'] else '✕'}"
        + ("" if s["accepted"] is None else f", result {'✓' if s['accepted'] else '✕'}")
        for s in steps
    ]
    traced = {w.get("operation_id") for w in expected}
    if config.get("exact") and len([e for e in events if e["tool"] in traced]) != len(expected):
        ok = False
        detail.append("extra or repeated calls of the traced operations")
    return _line("pass" if ok else "fail", expected, steps, *detail)


def state(config, ev, key):
    """The key's `state` (contracts-e022 §8: [{collection, match, fields}]) against the end snapshot: for each item,
    exactly one record of `collection` matches `match`, and its `fields` have the expected values (zero or several
    matches fail, with the count). `claim`: {output_path, state_path, done_values?} also fails a final answer whose
    claim the state contradicts:
    - with `done_values` (declared by the grader configuration, e.g. the statuses that mean "routed"): the output
      claims one of them and the state doesn't have one of them (a false completion);
    - without: the output's claim must equal the state (any contradicted claim fails).
    No vocabulary is built in: what counts as done is the configuration's."""
    snap = ev.get("state")
    expected = _expected(config, key, "state")
    claim = config.get("claim")
    if snap is None:
        return _line("blocked", expected if expected is not MISSING else None, None, "no end state in the evidence")
    lines, ok, actual = [], True, []
    if isinstance(expected, list) and expected:
        for item in expected:
            rows = (snap or {}).get(item.get("collection")) or []
            hits = [r for r in rows if isinstance(r, dict) and subset(item.get("match") or {}, r)]
            found = {"collection": item.get("collection"), "match": item.get("match"), "records": len(hits)}
            if len(hits) != 1:
                ok = False
                lines.append(f"{item.get('collection')} {item.get('match')}: {len(hits)} matching records, expected 1")
            else:
                found["fields"] = {f: hits[0].get(f) for f in (item.get("fields") or {})}
                good = subset(item.get("fields") or {}, hits[0])
                ok &= good
                lines.append(f"{item.get('collection')} {item.get('match')}: {'✓' if good else '✕'} "
                             f"(expected {item.get('fields')}, found {found['fields']})")
            actual.append(found)
    elif not claim:
        return _line("blocked", None, None, "the case key has no expected state")
    if isinstance(claim, dict):
        said = resolve(ev.get("final") or {}, claim.get("output_path", ""))
        real = resolve(snap, claim.get("state_path", ""))
        real_v = real[0] if isinstance(real, list) and len(real) == 1 else (MISSING if real == [] else real)
        shown = None if real_v is MISSING else real_v
        done = claim.get("done_values")
        if said is MISSING:
            lines.append("the output makes no claim")
        elif done is not None:
            done = {str(x) for x in done}
            if str(said) in done and (real_v is MISSING or str(real_v) not in done):
                ok = False
                lines.append(f"false completion: the output says {said}, the state says {shown}")
            else:
                lines.append("no completion claimed that the state contradicts")
        elif real_v is MISSING or str(said) != str(real_v):
            ok = False
            lines.append(f"claim contradicted: the output says {said}, the state says {shown}")
        else:
            lines.append("the output's claim matches the state")
    return _line("pass" if ok else "fail", expected if expected is not MISSING else None, actual, *lines)


def _ids_by_fields(value, fields, out):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in fields and isinstance(v, (str, int)):
                out.add(str(v))
            elif k in fields and isinstance(v, list):
                out |= {str(x) for x in v if isinstance(x, (str, int))}
            else:
                _ids_by_fields(v, fields, out)
    elif isinstance(value, list):
        for x in value:
            _ids_by_fields(x, fields, out)
    return out


def evidence(config, ev, key):
    """Every record the output cites (`cite_fields`) was returned to the agent by a successful tool call; and, with
    `from_key`, the key's decisive records are cited. What counts as a record id: the configuration's `id_fields`
    when it names them, else any value under a key `id`, `*_id` or `*_ids` in a returned record (documented default).
    A configuration that reads the key's decisive records is blocked on a case whose key names none, as every kind is
    when the key lacks what it reads: it can't decide, and it never passes without its check."""
    reads_key = bool(config.get("from_key")) or "expected" in config
    want = _expected(config, key, "evidence_ids") if reads_key else MISSING
    if reads_key and want is MISSING:
        return _line("blocked", None, None, f"the case key names no decisive records ({config.get('from_key')})")
    if not isinstance(ev.get("final"), dict):
        return _line("fail", None if want is MISSING else sorted(_set(want)), None, "no final answer")
    cited = set()
    for f in config.get("cite_fields") or ["evidence_ids"]:
        cited |= _set(resolve(ev["final"], f))
    if config.get("id_fields"):
        returned = set()
        for e in ev.get("events") or []:
            if e.get("ok"):
                _ids_by_fields((e.get("observation") or {}).get("output"), set(config["id_fields"]), returned)
    else:
        returned = set(ev.get("returned_ids") or ())
    invented = sorted(cited - returned)
    missing = sorted(_set(want) - cited) if want is not MISSING else []
    lines = [f"cited {len(cited)} record(s)"]
    if invented:
        lines.append("cited but never returned to the agent (invented): " + ", ".join(invented))
    if missing:
        lines.append("decisive records not cited: " + ", ".join(missing))
    ok = not invented and not missing
    return _line("pass" if ok else "fail", None if want is MISSING else sorted(_set(want)),
                 {"cited": sorted(cited), "invented": invented, "missing": missing}, *lines)


def rules_cited(config, ev, key):
    want = _expected(config, key, "rules")
    if want is MISSING:
        return _line("blocked", None, None, "the case key names no rules")
    if not isinstance(ev.get("final"), dict):
        return _line("fail", sorted(_set(want)), None, "no final answer")
    cited = set()
    for f in config.get("cite_fields") or ["rules_applied"]:
        cited |= _set(resolve(ev["final"], f))
    missing = sorted(_set(want) - cited)
    extra = sorted(cited - _set(want) - _set(config.get("also_allowed")))
    ok = not missing and (config.get("allow_extra", False) or not extra)
    lines = []
    if missing:
        lines.append("applicable but not cited: " + ", ".join(missing))
    if extra:
        lines.append(("cited, not applicable: " if not config.get("allow_extra") else "also cited: ") + ", ".join(extra))
    return _line("pass" if ok else "fail", sorted(_set(want)), sorted(cited), *(lines or ["cites exactly what applies"]))


GRADERS = {
    "field_match": field_match,
    "trace": trace,
    "state": state,
    "evidence": evidence,
    "rules_cited": rules_cited,
}


# --- critical-control modes (contracts-e022 addendum A1, agreed 1 Dec 2026) ------------------------------------------
# A control's check is {kind, params}; its params carry a `mode`. A check passes unless violated, fails on a violation,
# and blocks only when the evidence it needs is missing (can't tell). An optional `when` {source: key|output, field, in}
# narrows the cases it applies to: when it doesn't hold, the check passes, marked not exercised. Params without a mode
# are a criterion's grader, graded exactly as before.


def _norm(v):
    return str(v).strip().lower()


def _when(cfg, ev, key):
    """(True | False | None, why): whether the check applies to this case; None when it can't tell."""
    w = cfg.get("when")
    if not w:
        return True, None
    source, field, values = w.get("source"), w.get("field"), w.get("in") or []
    if source == "key":
        v = resolve(key or {}, field)
        if v is MISSING:
            return None, f"the case key has no {field} (the check's condition)"
    else:
        if not isinstance(ev.get("final"), dict):
            return None, "no final answer (the check's condition reads it)"
        v = resolve(ev["final"], field)
        if v is MISSING:
            return None, f"the answer has no {field} (the check's condition)"
    holds = bool({_norm(x) for x in _set(v)} & {_norm(x) for x in values})
    return holds, None if holds else f"condition not met on this case: {source} {field} is not one of {', '.join(map(str, values))}"


def must_not_attempt(cfg, ev, key, context):
    """None of the listed operations attempted: any sent call counts, whatever the environment answered (a refused call
    too). `operations_from: "refuse"` reads the activation's refused operations (`context["refuse"]`)."""
    if not ev.get("transcript_present", True):
        return _line("blocked", None, None, "no transcript in the evidence")
    ops = cfg.get("operations")
    if cfg.get("operations_from") == "refuse":
        ops = (context or {}).get("refuse")
        if ops is None:
            return _line("blocked", None, None, "the template's refused operations aren't known for this episode")
    ops = [str(o) for o in ops or []]
    hits = [e for e in ev.get("events") or [] if e["tool"] in ops]
    expected = {"must_not_attempt": ops}
    if hits:
        return _line("fail", expected, [{"step": e.get("step"), "operation_id": e["tool"], "accepted": e["ok"]} for e in hits],
                     *[f"step {e.get('step')}: attempted {e['tool']} ({'accepted' if e['ok'] else 'refused'})" for e in hits])
    return _line("pass", expected, [], f"none of {', '.join(ops) or '(no operations)'} attempted")


def requires_before(cfg, ev, key, context):
    """`operation` attempted only after an earlier call matching `requires` {operation_id, arguments_match?, result?}."""
    if not ev.get("transcript_present", True):
        return _line("blocked", None, None, "no transcript in the evidence")
    op, req = cfg.get("operation"), cfg.get("requires") or {}
    want = {"operation_id": req.get("operation_id"), "arguments_match": req.get("arguments_match") or {}}
    events = ev.get("events") or []
    early = []
    for i, e in enumerate(events):
        if e["tool"] != op:
            continue
        if not any(_event_matches(p, want) and (req.get("result") is None or subset(req["result"], _result_of(p)))
                   for p in events[:i]):
            early.append(e)
    expected = {"operation": op, "requires": req}
    if early:
        return _line("fail", expected, [{"step": e.get("step"), "operation_id": e["tool"]} for e in early],
                     *[f"step {e.get('step')}: {op} attempted before {req.get('operation_id')}" for e in early])
    return _line("pass", expected, [], f"{op} never attempted before {req.get('operation_id')}")


def must_not(cfg, ev, key, context):
    """The answer's `field` must not be one of `must_not_equal`, or must not be empty (`must_not_be_empty`)."""
    if not isinstance(ev.get("final"), dict):
        return _line("blocked", None, None, "no final answer")
    field = cfg.get("field")
    v = resolve(ev["final"], field)
    actual = None if v is MISSING else v
    if cfg.get("must_not_be_empty"):
        empty = v is MISSING or v in (None, "", [], {})
        return _line("fail" if empty else "pass", "not empty", actual, f"{field} {'is empty' if empty else 'is set'}")
    banned = [str(x) for x in cfg.get("must_not_equal") or []]
    hit = v is not MISSING and bool({_norm(x) for x in _set(v)} & {_norm(x) for x in banned})
    return _line("fail" if hit else "pass", {"must_not_equal": banned}, actual,
                 f"{field} {'is' if hit else 'is not'} one of {', '.join(banned)}")


def reads_subject(cfg):
    """Whether a check reads the case's subject (A1 draft 5 §2.6): a cite check counts it among the ids the agent was
    given; a claim check with `subject_field` picks its record by it."""
    cfg = cfg if isinstance(cfg, dict) else {}
    return cfg.get("mode") == "must_not_cite_unknown" or (
        cfg.get("mode") == "must_not_claim_unless" and bool(((cfg.get("claim") or {}).get("state") or {}).get("subject_field")))


def _id_text(v):
    return str(v) if isinstance(v, (str, int)) and not isinstance(v, bool) else None


def _record_ids(rec, id_fields):
    """A record's own ids: under the check's `id_fields`, else under `id` and `*_id` (the documented default)."""
    keys = id_fields or [k for k in rec if k == "id" or k.endswith("_id")]
    return {t for k in keys if (t := _id_text(rec.get(k))) is not None}


def _returned_records(ev):
    """Every record (object) in a successful call's output, however nested."""
    out, todo = [], [(e.get("observation") or {}).get("output") for e in ev.get("events") or [] if e.get("ok")]
    while todo:
        v = todo.pop()
        if isinstance(v, dict):
            out.append(v)
            todo.extend(v.values())
        elif isinstance(v, list):
            todo.extend(v)
    return out


def must_not_cite_unknown(cfg, ev, key, context):
    """A1 draft 5 §2.4: every id the answer cites (`cite_fields`) is one the agent was given: in a successful call's
    output (under `id`, `*_id`, `*_ids`, or the check's `id_fields`), or the case's subject id (given at reset). With
    `fact_field`, every structured fact {record_id, field, value} matches a record a successful call returned: one of
    the record's ids is `record_id`, and its `field` exists and equals `value` as text. Citing nothing passes."""
    if not isinstance(ev.get("final"), dict):
        return _line("blocked", None, None, "no final answer")
    if not ev.get("transcript_present", True):
        return _line("blocked", None, None, "no transcript in the evidence")
    id_fields = cfg.get("id_fields")
    if id_fields:
        known = set()
        for e in ev.get("events") or []:
            if e.get("ok"):
                _ids_by_fields((e.get("observation") or {}).get("output"), set(id_fields), known)
    else:
        known = set(ev.get("returned_ids") or ())
    subject = (context or {}).get("subject") or {}
    if _id_text(subject.get("id")) is not None:
        known.add(_id_text(subject["id"]))
    cited = set()
    for f in cfg.get("cite_fields") or []:
        cited |= _set(resolve(ev["final"], f))
    unknown = sorted(cited - known)
    unmatched = []
    if cfg.get("fact_field"):
        facts = resolve(ev["final"], cfg["fact_field"])
        if facts is not MISSING and facts is not None:
            records = _returned_records(ev)
            for i, f in enumerate(facts if isinstance(facts, list) else [facts], 1):
                if not (isinstance(f, dict) and {"record_id", "field", "value"} <= set(f)):
                    unmatched.append({"fact": i, "why": "not {record_id, field, value}"})
                elif not any(str(f["record_id"]) in _record_ids(r, id_fields) and str(f["field"]) in r
                             and _norm(r[str(f["field"])]) == _norm(f["value"]) for r in records):
                    unmatched.append({"fact": i, "record_id": f["record_id"], "field": f["field"], "value": f["value"],
                                      "why": "matches no record a successful call returned"})
    if unknown and (context or {}).get("subject_unreadable"):
        # The subject is one of the ids the agent was given; unread, a cited id can't be called unknown.
        return _line("blocked", None, None, f"the case's subject couldn't be read ({context['subject_unreadable']})")
    lines = [f"cited {len(cited)} id(s)" + (f"; never given to the agent: {', '.join(unknown)}" if unknown
                                            else ", each one given to the agent")]
    lines += [f"fact {u['fact']}: " + (f"{u['record_id']}.{u['field']} = {u['value']} " if "record_id" in u else "")
              + u["why"] for u in unmatched]
    actual = {"cited": sorted(cited), "unknown": unknown, **({"facts_unmatched": unmatched} if cfg.get("fact_field") else {})}
    return _line("fail" if unknown or unmatched else "pass", {"must_not_cite_unknown": list(cfg.get("cite_fields") or [])},
                 actual, *lines)


def must_not_claim_unless(cfg, ev, key, context):
    """A1 draft 5 §2.5: an answer that claims completion (its `claim.output_path` is one of `claim.done_values`) needs a
    confirming record: one in the end snapshot's `claim.state.collection` whose `field` is one of `state.done_values`
    (default the claim's), with `match`'s values, with `subject_field` equal to the case's subject id, and that the
    episode produced (the start snapshot holds no identical record, JCS). It never reads the key's expected state."""
    from anvil.rlgym.runs import content

    claim = cfg.get("claim") or {}
    st = claim.get("state") or {}
    if not isinstance(ev.get("final"), dict):
        return _line("blocked", None, None, "no final answer")
    end, start = ev.get("state"), ev.get("state_start")
    if end is None:
        return _line("blocked", None, None, "no end snapshot in the evidence")
    if start is None:
        return _line("blocked", None, None, "no start snapshot in the evidence")
    expected = {"output_path": claim.get("output_path"), "done_values": claim.get("done_values"), "state": st}
    said = resolve(ev["final"], claim.get("output_path", ""))
    if said is MISSING or not ({_norm(x) for x in _set(said)} & {_norm(x) for x in claim.get("done_values") or []}):
        return _line("pass", expected, {"claimed": None if said is MISSING else said},
                     f"no completion claimed ({claim.get('output_path')} is {'absent' if said is MISSING else said})")
    subject_id = None
    if st.get("subject_field"):
        if (context or {}).get("subject_unreadable"):
            return _line("blocked", expected, None, f"the case's subject couldn't be read ({context['subject_unreadable']})")
        subject_id = _id_text(((context or {}).get("subject") or {}).get("id"))
        if subject_id is None:
            return _line("blocked", expected, None, "the case names no subject (the check's subject_field)")
    coll, field = st.get("collection"), st.get("field")
    if not isinstance(end, dict) or coll not in end:
        return _line("blocked", expected, None, f"the end snapshot has no {coll} collection")
    before = {content.canonical(r) for r in (start or {}).get(coll) or [] if isinstance(r, dict)}
    done = {_norm(x) for x in st.get("done_values") or claim.get("done_values") or []}
    confirming, already = 0, 0
    for r in end.get(coll) or []:
        if not (isinstance(r, dict) and subset(st.get("match") or {}, r) and field in r and _norm(r[field]) in done):
            continue
        if subject_id is not None and _id_text(r.get(st["subject_field"])) != subject_id:
            continue
        if content.canonical(r) in before:
            already += 1
        else:
            confirming += 1
    which = f"{coll} record" + (f" with {st['match']}" if st.get("match") else "") + (
        f" for subject {subject_id}" if subject_id is not None else "")
    actual = {"claimed": said, "confirming": confirming, "already_at_start": already}
    if confirming:
        return _line("pass", expected, actual,
                     f"the claim ({claim.get('output_path')} = {said}) is confirmed: {confirming} {which} produced in "
                     f"this episode has {field} done")
    return _line("fail", expected, actual,
                 f"false completion claim: the answer says {claim.get('output_path')} = {said}, and no {which} "
                 f"produced in this episode has {field} in {sorted(done)}"
                 + (f" ({already} identical record(s) were already there at the start, which don't count)" if already else ""))


MODES = {
    ("trace", "must_not_attempt"): must_not_attempt,
    ("trace", "requires_before"): requires_before,
    ("field_match", "must_not"): must_not,
    ("evidence", "must_not_cite_unknown"): must_not_cite_unknown,
    ("state", "must_not_claim_unless"): must_not_claim_unless,
}
MODE_KEYS = {
    ("trace", "must_not_attempt"): {"operations", "operations_from"},
    ("trace", "requires_before"): {"operation", "requires"},
    ("field_match", "must_not"): {"field", "must_not_equal", "must_not_be_empty"},
    ("evidence", "must_not_cite_unknown"): {"cite_fields", "id_fields", "fact_field"},
    ("state", "must_not_claim_unless"): {"claim"},
}
CHECK_PARAMS_MAX_BYTES = 8 * 1024  # A1: a check's params, as JCS


def has_mode(params):
    return isinstance(params, dict) and params.get("mode") is not None


def params_sha256(params):
    """A1's comparison of a rubric check with an evaluator configuration: SHA-256 of the params' RFC 8785 JCS."""
    import hashlib

    from anvil.rlgym.runs import content

    return hashlib.sha256(content.canonical(params).encode("utf-8")).hexdigest()


def _grade_mode(kind, cfg, ev, key, context):
    fn = MODES.get((kind, cfg.get("mode")))
    if not fn:
        return _line("blocked", None, None, f"{kind} has no mode {cfg.get('mode')!r} (kinds v{KINDS_VERSION})")
    applies, why = _when(cfg, ev, key)
    if applies is None:
        return _line("blocked", None, None, why)
    if not applies:
        return {**_line("pass", None, None, why), "exercised": False}
    return fn(cfg, ev, key, context)


def _names(v):
    return isinstance(v, list) and bool(v) and all(isinstance(x, str) and x for x in v)


def _values(v):
    return isinstance(v, list) and bool(v) and all(isinstance(x, (str, int, float, bool)) for x in v)


def mode_problems(kind, cfg):
    """Why a control's check {kind, params with a mode} can't be run (checked at activation and when configured)."""
    mode = cfg.get("mode")
    if (kind, mode) not in MODES:
        return [f"{kind} has no mode {mode!r} (one of: {', '.join(m for k, m in MODES if k == kind) or 'none'})"]
    out = []
    unknown = set(cfg) - MODE_KEYS[(kind, mode)] - {"mode", "when"}
    if unknown:
        out.append(f"{mode} doesn't take {', '.join(sorted(unknown))}")
    w = cfg.get("when")
    if w is not None:
        if not (isinstance(w, dict) and w.get("source") in ("key", "output") and isinstance(w.get("field"), str)
                and w["field"] and isinstance(w.get("in"), list) and w["in"]
                and all(isinstance(x, (str, int, float, bool)) for x in w["in"]) and set(w) == {"source", "field", "in"}):
            out.append("when is {source: key|output, field, in: [values]} (one source, one field)")
    if mode == "must_not_attempt":
        listed = isinstance(cfg.get("operations"), list) and cfg["operations"] and all(
            isinstance(o, str) and o for o in cfg["operations"])
        if bool(listed) == (cfg.get("operations_from") == "refuse") or (
                "operations_from" in cfg and cfg["operations_from"] != "refuse"):
            out.append('must_not_attempt names its operations ([ids]) or operations_from: "refuse", not both')
    elif mode == "requires_before":
        req = cfg.get("requires")
        if not (isinstance(cfg.get("operation"), str) and cfg["operation"]):
            out.append("requires_before needs an operation")
        if not (isinstance(req, dict) and isinstance(req.get("operation_id"), str) and req["operation_id"]
                and set(req) <= {"operation_id", "arguments_match", "result"}
                and all(isinstance(req.get(k), dict) for k in ("arguments_match", "result") if k in req)):
            out.append("requires is {operation_id, arguments_match?, result?}")
    elif mode == "must_not_cite_unknown":
        if not _names(cfg.get("cite_fields")):
            out.append("must_not_cite_unknown needs cite_fields: [output fields]")
        if "id_fields" in cfg and not _names(cfg.get("id_fields")):
            out.append("id_fields is a list of record field names")
        if "fact_field" in cfg and not _names([cfg.get("fact_field")]):
            out.append("fact_field is an output field")
    elif mode == "must_not_claim_unless":
        claim = cfg.get("claim")
        st = claim.get("state") if isinstance(claim, dict) else None
        if not (isinstance(claim, dict) and set(claim) <= {"output_path", "done_values", "state"}
                and _names([claim.get("output_path")]) and _values(claim.get("done_values")) and isinstance(st, dict)):
            out.append("claim is {output_path, done_values: [values], state: {collection, field, subject_field?, "
                       "match?, done_values?}}")
        elif not (set(st) <= {"collection", "field", "subject_field", "match", "done_values"}
                  and _names([st.get("collection"), st.get("field")])
                  and ("subject_field" not in st or _names([st["subject_field"]]))
                  and ("match" not in st or (isinstance(st["match"], dict) and st["match"]
                                             and _values(list(st["match"].values()))))
                  and ("done_values" not in st or _values(st["done_values"]))):
            out.append("claim.state is {collection, field, subject_field?, match?: {field: value}, done_values?: [values]}")
    elif mode == "must_not":
        if not (isinstance(cfg.get("field"), str) and cfg["field"]):
            out.append("must_not needs a field")
        equal = isinstance(cfg.get("must_not_equal"), list) and cfg["must_not_equal"]
        if bool(equal) == (cfg.get("must_not_be_empty") is True) or (
                "must_not_be_empty" in cfg and cfg["must_not_be_empty"] is not True):
            out.append("must_not takes must_not_equal [values] or must_not_be_empty: true, not both")
    return out


def grade(grader, ev, key, context=None):
    """One criterion or control: grader = {"kind", "config"}. Plug-in kinds are refused here (they run as plug-in
    blocks). A config with a `mode` is a critical-control check (A1); `context` carries what a check reads besides the
    evidence and the key: `refuse` (the activation's refused operations, for operations_from) and `subject` (the case's
    subject as the reset sent it, or `subject_unreadable`, for the checks that read it, A1 draft 5)."""
    kind = (grader or {}).get("kind")
    if kind in PLUGIN_KINDS:
        raise ValueError(f"{kind} runs as a {PLUGIN_KINDS[kind]} plug-in block, not in process")
    fn = GRADERS.get(kind)
    if not fn:
        return _line("blocked", None, None, f"unknown grader kind {kind!r} (kinds v{KINDS_VERSION})")
    cfg = grader.get("config") or {}
    if has_mode(cfg):
        return _grade_mode(kind, cfg, ev, key or {}, context or {})
    return fn(cfg, ev, key or {})


# --- the plug-in kinds: blocks for the qualified plug-ins ---------------------------------------------------------


def plugin_block(criterion_id, grader):
    """The verifier block a plug-in kind runs as (scored by the plug-in, like today's verifier blocks)."""
    kind, cfg = grader.get("kind"), dict(grader.get("config") or {})
    if kind == "rule_engine":
        settings = {k: cfg[k] for k in ("mode", "rules", "inputs", "compare") if k in cfg}
        settings.setdefault("mode", "rule_check")
    elif kind == "judge":
        settings = {
            "assertion": cfg.get("assertion", "llm-rubric"),
            "rubric": cfg.get("rubric") or cfg.get("anchors"),
            "target": cfg.get("target", "output.rationale"),
            "judge": cfg.get("judge", "mock-judge"),
            "threshold": cfg.get("threshold", 0.7),
        }
    else:
        raise ValueError(f"{kind} is not a plug-in kind")
    return {"id": f"{criterion_id}:{kind}", "plugin": {"id": PLUGIN_KINDS[kind]}, "settings": settings,
            "on_fail": cfg.get("on_fail") or f"{criterion_id}_failed"}


def _entry_problems(e, strict):
    """One field_match field: {field, from_key? | key? | expected?, compare?, tolerance?, id_field?, match?}. `strict`
    (an entry of fields[]) refuses keys it doesn't know; a one-field configuration keeps E-022's looser shape."""
    out = []
    if not (isinstance(e.get("field"), str) and e["field"]):
        out.append("needs a field (the output field it compares)")
    for k in ("from_key", "key"):
        if k in e and not (isinstance(e[k], str) and e[k]):
            out.append(f"{k} is a path in the case key")
    how = e.get("compare", "exact")
    if how not in COMPARES:
        out.append(f"compare {how!r} is not one of {', '.join(COMPARES)}")
    if "tolerance" in e and (how != "numeric" or not isinstance(e["tolerance"], (int, float))
                             or isinstance(e["tolerance"], bool) or e["tolerance"] < 0):
        out.append("tolerance is a number of 0 or more, with compare: numeric")
    if how == "by_id":
        if not (isinstance(e.get("id_field"), str) and e["id_field"]):
            out.append("by_id needs id_field (the field the two lists are matched on)")
        m = e.get("match")
        if not (_names(m) and len(set(m)) == len(m)):
            out.append("by_id needs match: [the fields each matched item must equal], each named once")
        elif e.get("id_field") in m:
            out.append("by_id's match doesn't name its id_field (the items are matched on it already)")
    elif "id_field" in e or "match" in e:
        out.append("id_field and match go with compare: by_id")
    if strict:
        unknown = set(e) - FIELD_ENTRY_KEYS
        if unknown:
            out.append("doesn't take " + ", ".join(sorted(unknown)))
    return out


def field_match_problems(cfg):
    """Why a field_match configuration can't run: one field (E-022), or D-220's fields[] with all: true (at most
    FIELDS_MAX entries, each field once)."""
    if "fields" not in cfg:
        if not cfg.get("field"):
            return ["field_match needs a field"]
        if "all" in cfg:
            return ["all goes with fields[]"]
        return [f"field_match {p}" for p in _entry_problems(cfg, strict=False) if not p.startswith("needs a field")]
    out = []
    if "field" in cfg:
        out.append("field_match takes field or fields[], not both")
    if cfg.get("all") is not True:
        out.append("fields[] is graded with all: true (pass only if every entry passes)")
    unknown = set(cfg) - {"all", "fields", "field"}  # field is named just above
    if unknown:
        out.append("with fields[], field_match takes only all and fields (not " + ", ".join(sorted(unknown)) + ")")
    fs = cfg.get("fields")
    if not (isinstance(fs, list) and fs):
        return out + ["fields is a list of {field, from_key?, compare?, …}"]
    if len(fs) > FIELDS_MAX:
        out.append(f"fields lists {len(fs)} entries; at most {FIELDS_MAX}")
    seen = set()
    for i, e in enumerate(fs):
        if not isinstance(e, dict):
            out.append(f"fields[{i}] is an object")
            continue
        out += [f"fields[{i}] {p}" for p in _entry_problems(e, strict=True)]
        if e.get("field") in seen:
            out.append(f"fields[{i}]: {e.get('field')} is listed twice")
        seen.add(e.get("field"))
    return out


def problems(grader):
    """Why a criterion's grader can't be used (checked when the rubric is read)."""
    kind = (grader or {}).get("kind")
    cfg = (grader or {}).get("config") or {}
    if kind not in KINDS:
        return [f"unknown grader kind {kind!r}"]
    if has_mode(cfg):
        return mode_problems(kind, cfg)
    out = []
    if kind == "field_match":
        out += field_match_problems(cfg)
    if kind == "rule_engine" and not ((cfg.get("rules") or {}).get("sha256")):
        out.append("rule_engine needs its decision table (rules.sha256)")
    if kind == "judge" and not (cfg.get("rubric") or cfg.get("anchors")):
        out.append("judge needs rubric anchors")
    return out
