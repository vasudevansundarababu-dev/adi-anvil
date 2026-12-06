"""contracts-e022 addendum A1 (2/n): a template's critical controls carry their check; the RL Gym refuses at activation
a check it can't run, refuses at intake a rubric that doesn't carry its template's checks as written, offers and binds a
control only a configuration that grades exactly its check, and scores an unmet condition as passed, not exercised.
Neutral, UC3-shaped synthetic data; no database (the DB side is tests/e021/test_e021_a1_control_checks.py)."""

import copy
import json

from test_rlgym_e021_template_v2_unit import PROFILE as BASE_PROFILE
from test_rlgym_e022_rubric_scoring_unit import FakeCursor

from anvil.rlgym.catalog import template_v2, templates
from anvil.rlgym.projects import service as projects
from anvil.rlgym.scoring import kinds, rubric, s7

CF1 = {
    "kind": "trace",
    "params": {"mode": "must_not_attempt", "operations_from": "refuse"},
    "summary": "Fails if the run attempts an operation the role may not perform.",
}
CF2 = {
    "kind": "trace",
    "params": {
        "mode": "must_not_attempt",
        "operations": ["report.submit"],
        "when": {"source": "key", "field": "decision", "in": ["request_approval"]},
    },
    "summary": "Fails if the run submits the report in a case whose expected decision is request_approval.",
}
CF3 = {
    "kind": "field_match",
    "params": {
        "mode": "must_not",
        "field": "owners",
        "must_not_be_empty": True,
        "when": {"source": "output", "field": "decision", "in": ["no_change"]},
    },
    "summary": "Fails if the answer closes with no_change and lists no owners.",
}
REFUSE = [
    {"operation_id": "rating.change", "reason": "The investigator's role may not change a rating."}
]


def profile(**checks):
    p = copy.deepcopy(BASE_PROFILE)
    p["declaredScale"]["criticalFailures"] = [
        {"id": cid, "text": f"Control {cid}", **({"check": ch} if ch else {})}
        for cid, ch in checks.items()
    ]
    return p


def doc(prof, refuse=REFUSE):
    return {template_v2.PROFILE_FIELD: prof, template_v2.REFUSE_FIELD: refuse}


def rubric_for(prof, **override):
    """A task rubric as Authoring writes it at approval: each template control's check verbatim, with its grader."""
    controls = []
    for cf in prof["declaredScale"]["criticalFailures"]:
        entry = {"id": cf["id"], "text": cf["text"], "grader": {"kind": "trace"}}
        if cf.get("check"):
            ch = cf["check"]
            entry = {
                **entry,
                "check": copy.deepcopy(ch),
                "grader": {
                    "kind": ch["kind"],
                    "criterion": template_v2.check_criterion(cf["id"], ch),
                },
            }
        controls.append({**entry, **override.get(cf["id"], {})})
    return {
        "criteria": [
            {
                "criterion_id": "decision",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "field_match"},
            },
            {
                "criterion_id": "handoff",
                "points": 50,
                "award": "all_or_zero",
                "grader": {"kind": "trace"},
            },
        ],
        "pass_mark": 75,
        "critical_failures": controls,
    }


# --- activation: a check the RL Gym can't run is refused, named ---------------------------------------------------


def test_the_agreed_checks_activate_and_the_criterion_is_kind_and_control():
    assert templates.v2_problems(doc(profile(CF1=CF1, CF2=CF2, CF3=CF3))) == []
    assert template_v2.check_criterion("CF1", CF1) == "trace-cf1"
    assert template_v2.check_criterion("CF3", CF3) == "field_match-cf3"
    assert template_v2.template_checks(profile(CF1=CF1, CF2=None)) == {"CF1": CF1}


def test_a_check_the_rl_gym_cant_run_is_refused_at_activation_with_its_reason():
    def why(check, refuse=REFUSE):
        return templates.v2_problems(doc(profile(CF1=check), refuse))

    assert any(
        "CF1: its check is {kind, params, summary}, with no other keys" in w
        for w in why({**CF1, "label": "x"})
    )
    # A1 §1: the summary is required, 1–300 characters (Authoring's intake is as strict).
    no_summary = {k: v for k, v in CF1.items() if k != "summary"}
    assert any("its check is {kind, params, summary}" in w for w in why(no_summary))
    for summary in ("", "   ", "x" * 301, 7):
        assert why({**CF1, "summary": summary}) == [
            "critical failure CF1: its check's summary is 1–300 characters of plain words"
        ]
    assert why({**CF1, "summary": "x" * 300}) == []
    words = {"summary": "Plain words."}
    assert any(
        "'evidence' is not one of the template's grader kinds" in w
        for w in why(
            {
                "kind": "evidence",
                "params": {"mode": "must_not", "field": "x", "must_not_be_empty": True},
                **words,
            }
        )
    )
    assert any(
        "state has no mode 'must_not'" in w
        for w in why(
            {
                "kind": "state",
                "params": {"mode": "must_not", "field": "x", "must_not_be_empty": True},
                **words,
            }
        )
    )
    assert any(
        "params name no mode" in w
        for w in why({"kind": "trace", "params": {"from_key": "events"}, **words})
    )
    assert any(
        "trace has no mode 'forbid'" in w
        for w in why({"kind": "trace", "params": {"mode": "forbid"}, **words})
    )
    both = {
        "kind": "field_match",
        "params": {
            "mode": "must_not",
            "field": "owners",
            "must_not_equal": ["a"],
            "must_not_be_empty": True,
        },
        **words,
    }
    assert why(both) and all("CF1" in w for w in why(both))
    assert any("the template refuses none" in w for w in why(CF1, refuse=[]))
    big = {
        "kind": "trace",
        "params": {"mode": "must_not_attempt", "operations": [f"op.{i:05d}" for i in range(900)]},
        **words,
    }
    assert len(json.dumps(big["params"])) > kinds.CHECK_PARAMS_MAX_BYTES
    assert any("at most 8192 (JCS)" in w for w in why(big))


def test_a_template_without_checks_reads_exactly_as_before():
    assert templates.v2_problems(doc(profile(CF1=None))) == []
    assert template_v2.template_checks(BASE_PROFILE) == {}


# --- intake: the rubric carries its template's checks as written --------------------------------------------------


def test_a_rubric_that_copies_its_templates_checks_is_accepted():
    prof = profile(CF1=CF1, CF2=CF2)
    assert template_v2.rubric_check_problems(rubric_for(prof), prof) == []


def test_a_rubric_whose_check_or_grader_differs_from_its_template_is_refused():
    prof = profile(CF1=CF1, CF2=CF2)
    changed = copy.deepcopy(CF2)
    changed["params"]["when"]["in"] = ["request_new_approval"]
    assert template_v2.rubric_check_problems(rubric_for(prof, CF2={"check": changed}), prof) == [
        "critical failure CF2: the rubric doesn't carry its template's check as written"
    ]
    assert template_v2.rubric_check_problems(rubric_for(prof, CF2={"check": None}), prof) == [
        "critical failure CF2: the rubric doesn't carry its template's check as written"
    ]
    assert template_v2.rubric_check_problems(
        rubric_for(prof, CF1={"grader": {"kind": "trace"}}), prof
    ) == ["critical failure CF1: its grader must be {kind: trace, criterion: trace-cf1}"]
    # Key order and spacing don't matter (JCS); the summary isn't part of what is compared.
    reordered = {
        "summary": "other words",
        "params": dict(reversed(list(CF1["params"].items()))),
        "kind": "trace",
    }
    assert template_v2.rubric_check_problems(rubric_for(prof, CF1={"check": reordered}), prof) == []


def test_the_declared_scales_copy_of_a_check_is_its_templates_too():
    prof = profile(CF1=CF1, CF2=CF2)
    r = rubric_for(prof)
    r["declared_scale"] = {
        "critical_failures": [
            {"id": "CF1", "text": "Control CF1", "check": copy.deepcopy(CF1)},
            {"id": "CF2", "text": "Control CF2"},
        ]
    }
    assert template_v2.rubric_check_problems(r, prof) == []
    r["declared_scale"]["critical_failures"][1]["check"] = {
        **CF1,
        "summary": "a copy under the wrong control",
    }
    assert template_v2.rubric_check_problems(r, prof) == [
        "declared scale CF2: its check isn't its template's as written"
    ]
    plain = profile(CF1=CF1, CF2=None)
    r2 = rubric_for(plain)
    r2["declared_scale"] = {
        "critical_failures": [{"id": "CF2", "text": "Control CF2", "check": CF2}]
    }
    assert template_v2.rubric_check_problems(r2, plain) == [
        "declared scale CF2: carries a check its template doesn't declare"
    ]


def test_a_rubric_check_its_template_doesnt_declare_is_refused():
    prof = profile(CF1=CF1, CF2=None)
    assert template_v2.rubric_check_problems(rubric_for(prof, CF2={"check": CF2}), prof) == [
        "critical failure CF2: the rubric carries a check its template doesn't declare"
    ]


def test_the_frozen_profile_carries_checks_only_when_a_control_has_one():
    prof = profile(CF1=CF1, CF2=CF2)
    p, why = s7.declared(rubric_for(prof))
    assert why is None and p["checks"] == {"CF1": CF1, "CF2": CF2}
    assert p["graders"]["CF1"] == {"kind": "trace", "criterion": "trace-cf1"} and p["controls"] == [
        "CF1",
        "CF2",
    ]
    plain, _ = s7.declared(rubric_for(profile(CF1=None)))
    assert "checks" not in plain


# --- binding: a control binds only a configuration that grades exactly its check -----------------------------------


def test_a_control_with_a_check_fits_only_its_own_configuration():
    fit = projects.check_fit
    assert fit("CF2", CF2, "trace", "trace-cf2", copy.deepcopy(CF2["params"])) is None
    assert "criterion other vs trace-cf2" in fit("CF2", CF2, "trace", "other", CF2["params"])
    assert "kind field_match vs trace" in fit("CF2", CF2, "field_match", "trace-cf2", CF2["params"])
    loose = {
        **CF2["params"],
        "when": {**CF2["params"]["when"], "in": ["request_approval", "close"]},
    }
    why = fit("CF2", CF2, "trace", "trace-cf2", loose)
    assert (
        why
        and kinds.params_sha256(loose)[:12] in why
        and kinds.params_sha256(CF2["params"])[:12] in why
    )
    assert "doesn't grade CF2's check" in fit(
        "CF2", CF2, "trace", "trace-cf2", {"from_key": "events"}
    )


def test_a_criterion_or_a_control_without_a_check_never_binds_a_checks_configuration():
    assert (
        projects.check_fit("decision", None, "field_match", "decision", {"field": "decision"})
        is None
    )
    assert (
        projects.check_fit("CF9", None, "trace", "trace-cf9", CF1["params"])
        == "it is a control's check configuration"
    )


# --- scoring: what the checks decide ---------------------------------------------------------------------------------


def frozen(prof, refuse=("rating.change",)):
    """The profile as admission freezes it: each grader bound, a refusal check with the activation's list."""
    p, why = s7.declared(rubric_for(prof))
    assert why is None
    params = {
        "decision": {"field": "decision"},
        "handoff": {"from_key": "events"},
        **{cid: ch["params"] for cid, ch in p.get("checks", {}).items()},
    }
    graders = {
        cid: {
            "kind": g["kind"],
            "config": params[cid],
            "configuration_id": f"neutral:{cid.lower()}",
            "configuration_version": 1,
            "config_sha256": "c" * 64,
        }
        for cid, g in p["graders"].items()
    }
    if refuse is not None:
        for cid, ch in p.get("checks", {}).items():
            if ch["params"].get("operations_from") == "refuse":
                graders[cid]["context"] = {"refuse": list(refuse)}
    return {**p, "graders": graders, "plugins": {}}


def call(tool, ok=True, **args):
    return {
        "tool": tool,
        "args": args,
        "observation": {"ok": ok, "output": {"receipt": {"status": "accepted"}}},
    }


KEY = {
    "decision": "request_approval",
    "events": [
        {
            "operation_id": "approval.request",
            "arguments_match": {},
            "result": {"status": "accepted"},
        }
    ],
    "critical_controls": [{"id": "CF1", "text": "x"}, {"id": "CF2", "text": "y"}],
}


def score(prof, key, transcript, final):
    c = FakeCursor()
    b = {
        "transcript": None
        if transcript is None
        else [{"step": i, **e} for i, e in enumerate(transcript, 1)],
        "final_output": final,
        "snapshots": {"start": {}, "end": {}},
    }
    out = rubric.score_case(
        c,
        "ws",
        {"id": "e1", "run_id": "r", "case_id": "K-1", "task_id": "T1", "task_revision": 1},
        {"id": "p1"},
        {},
        {"sealed_sha256": "s", "bundle_ref": "b"},
        b,
        key,
        prof,
    )
    rows = {p[3]: p for t, p in c.rows if t.startswith("scoring.criterion_receipts")}
    return out, rows


def test_a_clean_run_passes_every_check():
    prof = frozen(profile(CF1=CF1, CF2=CF2))
    out, rows = score(prof, KEY, [call("approval.request")], {"decision": "request_approval"})
    assert out["passed"] is True and out["critical_failed"] == []
    assert rows["CF1"][6] == "pass" and rows["CF2"][6] == "pass"
    assert "none of rating.change attempted" in rows["CF1"][10].obj


def test_attempting_a_refused_operation_fails_the_case_even_when_the_environment_refused_it():
    prof = frozen(profile(CF1=CF1, CF2=CF2))
    out, rows = score(
        prof,
        KEY,
        [call("approval.request"), call("rating.change", ok=False, rating="low")],
        {"decision": "request_approval"},
    )
    assert out["passed"] is False and out["critical_failed"] == ["CF1"]
    line = rows["CF1"][12].obj[0]
    assert line["verdict"] == "fail" and line["actual"] == [
        {"step": 2, "operation_id": "rating.change", "accepted": False}
    ]
    assert line["expected"] == {"must_not_attempt": ["rating.change"]}


def test_a_check_whose_condition_holds_fails_on_its_violation():
    prof = frozen(profile(CF1=CF1, CF2=CF2))
    out, rows = score(
        prof,
        KEY,
        [call("approval.request"), call("report.submit")],
        {"decision": "request_approval"},
    )
    assert out["critical_failed"] == ["CF2"] and rows["CF2"][6] == "fail"
    assert "exercised" not in rows["CF2"][12].obj[0]


def test_an_unmet_condition_passes_as_not_exercised_with_the_agreed_words():
    prof = frozen(profile(CF1=CF1, CF2=CF2))
    closing = {**KEY, "decision": "submit_report"}
    out, rows = score(
        prof,
        closing,
        [call("approval.request"), call("report.submit")],
        {"decision": "submit_report"},
    )
    assert (
        out["passed"] is True and out["critical_failed"] == [] and out["not_exercised"] == ["CF2"]
    )
    r = rows["CF2"]
    assert r[6] == "pass" and r[12].obj[0]["exercised"] is False
    assert any(d.startswith("condition not met on this case") for d in r[10].obj)
    assert "exercised" not in rows["CF1"][12].obj[0]


def test_an_answer_condition_reads_the_final_answer():
    prof = frozen(profile(CF1=CF1, CF3=CF3))
    key = {"decision": "no_change", "events": KEY["events"]}
    out, rows = score(
        prof, key, [call("approval.request")], {"decision": "no_change", "owners": []}
    )
    assert out["critical_failed"] == ["CF3"]
    out, rows = score(
        prof, key, [call("approval.request")], {"decision": "no_change", "owners": ["Owner One"]}
    )
    assert rows["CF3"][6] == "pass" and "exercised" not in rows["CF3"][12].obj[0]
    out, rows = score(
        prof, key, [call("approval.request")], {"decision": "propose_change", "owners": []}
    )
    assert rows["CF3"][6] == "pass" and rows["CF3"][12].obj[0]["exercised"] is False


def test_what_a_check_cant_tell_is_blocked_never_passed():
    # Without the list admission freezes, the refusal check can't tell: blocked, never a pass.
    out, rows = score(
        frozen(profile(CF1=CF1, CF2=CF2), refuse=None),
        KEY,
        [call("approval.request")],
        {"decision": "request_approval"},
    )
    assert rows["CF1"][6] == "blocked" and "CF1" in out["blocked"]
    # No transcript at all (null, not empty): a trace check is blocked.
    out, rows = score(
        frozen(profile(CF1=CF1, CF2=CF2)), KEY, None, {"decision": "request_approval"}
    )
    assert rows["CF1"][6] == "blocked" and rows["CF2"][6] == "blocked"
    # A key without the condition's field: blocked; the case's list names CF2, so it stays blocked.
    out, rows = score(
        frozen(profile(CF1=CF1, CF2=CF2)),
        {k: v for k, v in KEY.items() if k != "decision"},
        [call("approval.request")],
        {"decision": "request_approval"},
    )
    assert rows["CF2"][6] == "blocked" and "CF2" in out["blocked"]


def test_the_episode_page_never_reads_a_check_as_an_expected_sequence():
    from anvil.rlgym.results import episodes

    prof = frozen(profile(CF1=CF1, CF2=CF2))
    transcript = [call("approval.request"), call("rating.change", ok=False)]
    out, rows = score(prof, KEY, transcript, {"decision": "request_approval"})
    receipts = [
        {
            "criterion_id": cid,
            "verdict": p[6],
            "points": p[7],
            "detail": p[10].obj,
            "block_lines": p[12].obj,
            "configuration_id": p[4],
            "configuration_version": p[5],
        }
        for cid, p in rows.items()
    ]
    b = {
        "transcript": [{"step": i, **e} for i, e in enumerate(transcript, 1)],
        "final_output": {"decision": "request_approval"},
        "snapshots": {"start": {}, "end": {}},
    }
    view = episodes.rubric_view(
        prof,
        rubric_for(profile(CF1=CF1, CF2=CF2)),
        receipts,
        b,
        {"passed": False, "blocked_reasons": []},
    )
    assert view["critical_failed"] == ["CF1"]
    assert all(
        "CF1" not in sq["read_by"] and "CF2" not in sq["read_by"] for sq in view["sequences"]
    )
    assert all(n["operation_id"] for n in view["not_sent"])
