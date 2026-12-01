"""E-022 §4: grader kinds. A criterion names a kind and its configuration (data); the case key (the task's own, hidden
from the agent) supplies the expected values. Built and qualified once, with known cases, for every template.

In-process kinds (deterministic, no model, no network):
- field_match: an output field against the key (exact, set, numeric with tolerance, contains);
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
        "returned_ids": returned,
    }


# --- the in-process kinds -----------------------------------------------------------------------------------------


def _expected(config, key, default_path):
    if "expected" in config:
        return config["expected"]
    return resolve(key or {}, config.get("from_key") or config.get("key") or default_path)


def field_match(config, ev, key):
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
    if how == "set":
        ok = _set(actual) == _set(expected)
    elif how == "subset":
        ok = _set(expected) <= _set(actual)
    elif how == "numeric":
        try:
            ok = abs(float(actual) - float(expected)) <= float(config.get("tolerance", 0))
        except (TypeError, ValueError):
            ok = False
    elif how == "contains":
        ok = str(expected).lower() in str(actual).lower()
    else:
        ok = actual == expected or (
            isinstance(actual, str) and isinstance(expected, str) and actual.strip().lower() == expected.strip().lower()
        )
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


MODES = {
    ("trace", "must_not_attempt"): must_not_attempt,
    ("trace", "requires_before"): requires_before,
    ("field_match", "must_not"): must_not,
}
MODE_KEYS = {
    ("trace", "must_not_attempt"): {"operations", "operations_from"},
    ("trace", "requires_before"): {"operation", "requires"},
    ("field_match", "must_not"): {"field", "must_not_equal", "must_not_be_empty"},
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
    evidence and the key (`refuse`: the activation's refused operations, for operations_from)."""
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


def problems(grader):
    """Why a criterion's grader can't be used (checked when the rubric is read)."""
    kind = (grader or {}).get("kind")
    cfg = (grader or {}).get("config") or {}
    if kind not in KINDS:
        return [f"unknown grader kind {kind!r}"]
    if has_mode(cfg):
        return mode_problems(kind, cfg)
    out = []
    if kind == "field_match" and not cfg.get("field"):
        out.append("field_match needs a field")
    if kind == "rule_engine" and not ((cfg.get("rules") or {}).get("sha256")):
        out.append("rule_engine needs its decision table (rules.sha256)")
    if kind == "judge" and not (cfg.get("rubric") or cfg.get("anchors")):
        out.append("judge needs rubric anchors")
    return out
