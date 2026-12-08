"""Evaluation framework versions and evaluator configurations, owned by the RL Gym (option B, D19, D20).

A configuration's first version comes from Studio's S7 binding through A-06; the same binding twice is the same
version. A fix is a new version the RL Gym creates under the same evaluator contract (criterion id, evidence type,
verdict vocabulary), qualified by known-case tests. A version never changes; deprecate and revoke are the RL Gym's
own decisions, impact report first, and Studio is told by event.
"""

import copy
import datetime as dt

from psycopg.types.json import Jsonb

from anvil.rlgym.catalog import verifier
from anvil.rlgym.common import GymError, audit, emit, require, sha
from anvil.rlgym.plugins.contract import jcs_sha256
from anvil.rlgym.scoring import kinds, sandbox

KNOWN_CASE_EXPECT = {"allowed": "pass", "disallowed": "fail", "missing_evidence": "blocked"}
# contracts-e022 addendum A1 §3: a control's check with a condition (`when`) also proves the condition: its violating
# run, with the condition unmet, passes as not exercised.
NOT_EXERCISED = "not_exercised"
OPTIONAL_KNOWN_CASE_EXPECT = {NOT_EXERCISED: "pass"}
GRADER_KIND_RUNNER = (
    "grader_kind"  # E-022 §4: a configuration graded by one grader kind (scoring/kinds.py)
)
JUDGE_GATEWAY = (
    None  # tests: a fake gateway factory for the rationale v3 judge (never the real network)
)


def execution_capabilities(expected_digest=None):
    """The exact evaluator kind registry used by this Gym runtime."""
    registry = {
        "registry_version": kinds.KINDS_VERSION,
        "evaluator_kinds": [
            {"kind": name, "major_version": kinds.KINDS_VERSION} for name in sorted(kinds.KINDS)
        ],
    }
    digest = jcs_sha256(registry)
    require(
        expected_digest is None or expected_digest == digest,
        "NOT_FOUND",
        "The pinned evaluator registry is not installed",
    )
    return {**registry, "registry_sha256": digest}


def _framework(c, runtime_id, version):
    fw = c.execute(
        "SELECT * FROM catalog.framework_versions WHERE runtime_id=%s AND version=%s",
        (runtime_id, version),
    ).fetchone()
    if not fw:
        raise GymError(
            "VALIDATION_FAILED",
            f"Framework {runtime_id} {version} is not installed",
            {"field": "framework"},
        )
    return fw


def _config_hash(framework_id, evidence_type, verdicts, config, known_cases):
    return sha(
        {
            "framework": framework_id,
            "evidence_type": evidence_type,
            "verdicts": verdicts,
            "config": config,
            "known_cases": known_cases,
        }
    )


def _validate_known_cases(known_cases):
    require(
        isinstance(known_cases, dict),
        "VALIDATION_FAILED",
        "known_cases must be an object",
        field="known_cases",
    )
    for name in KNOWN_CASE_EXPECT:
        case = known_cases.get(name)
        require(
            isinstance(case, dict) and "evidence" in case and "reference" in case,
            "VALIDATION_FAILED",
            f"known case '{name}' needs evidence and reference",
            field=f"known_cases.{name}",
        )
    for name, case in known_cases.items():
        if not isinstance(case, dict):
            continue  # shared truth beside the cases (e.g. mandatory_steps), not a case
        require(
            case.get("expect", KNOWN_CASE_EXPECT.get(name, OPTIONAL_KNOWN_CASE_EXPECT.get(name)))
            in ("pass", "partial", "fail", "blocked", "not_applicable"),
            "VALIDATION_FAILED",
            f"known case '{name}' needs an expected verdict",
            field=f"known_cases.{name}.expect",
        )


def _require_runnable_grader_kind(cfg, known_cases):
    """E-022 §4 / contracts-e022 addendum A1, for every new version (Studio's, or an RL Gym fix): the params are valid
    for the kind (a control's check: a known mode, valid for it), and a check with a condition carries its not-exercised
    known case."""
    from anvil.rlgym.scoring import kinds

    problems = kinds.problems({"kind": cfg.get("kind"), "config": cfg.get("params") or {}})
    require(not problems, "VALIDATION_FAILED", "; ".join(problems), field="config")
    if scope := kinds.diagnostic_scope(cfg.get("params")):
        for name, expected in KNOWN_CASE_EXPECT.items():
            known = (known_cases or {}).get(name)
            require(
                isinstance(known, dict) and known.get("case_id") in scope,
                "VALIDATION_FAILED",
                f"diagnostic known case '{name}' must name the configured case",
                field=f"known_cases.{name}.case_id",
            )
            require(
                known.get("expect", expected) == expected,
                "VALIDATION_FAILED",
                f"diagnostic known case '{name}' must expect {expected}",
                field=f"known_cases.{name}.expect",
            )
        if cfg["params"]["mode"] in (
            "confirmed_transfer_recovery",
            "receiver_acknowledged_transfer_recovery",
        ):
            unexposed = (known_cases or {}).get(NOT_EXERCISED)
            require(
                isinstance(unexposed, dict) and unexposed.get("case_id") in scope,
                "VALIDATION_FAILED",
                "recovery needs a not_exercised control on the configured case without the delivered incident",
                field=f"known_cases.{NOT_EXERCISED}",
            )
        if kinds.private_diagnostic(cfg.get("params")):
            coverage = {
                (case.get("case_id"), case.get("expect", KNOWN_CASE_EXPECT.get(name)))
                for name, case in known_cases.items()
                if name != NOT_EXERCISED
                and isinstance(case, dict)
                and isinstance(case.get("case_id"), str)
            }
            require(
                all(
                    (case_id, verdict) in coverage
                    for case_id in scope
                    for verdict in ("pass", "fail")
                ),
                "VALIDATION_FAILED",
                "each scoped case needs a positive and negative diagnostic known case",
                field="known_cases",
            )
    if kinds.has_mode(cfg.get("params")) and (cfg.get("params") or {}).get("when"):
        require(
            isinstance((known_cases or {}).get(NOT_EXERCISED), dict),
            "VALIDATION_FAILED",
            f"a control's check with a condition needs the known case '{NOT_EXERCISED}' (its violating run with the "
            "condition unmet, which passes)",
            field=f"known_cases.{NOT_EXERCISED}",
        )
    if kinds.conditioned_parts(cfg.get("kind"), cfg.get("params")):
        # E-032: an evidence check that searches before a gap applies only to gap cases; like a control's condition, it
        # proves that a case without one passes unexercised.
        require(
            isinstance((known_cases or {}).get(NOT_EXERCISED), dict),
            "VALIDATION_FAILED",
            f"an evidence check with searched_before_gap needs the known case '{NOT_EXERCISED}' (a run that never "
            "searches, on a case whose key has no expected_search, which passes)",
            field=f"known_cases.{NOT_EXERCISED}",
        )
    params = cfg.get("params") or {}
    if params.get("mode") == "must_not_claim_unless" and kinds.reads_subject(params):
        # A1 draft 5 §2.6: a claim check that picks its record by the case's subject is qualified on cases that name
        # one (the worked example's case's), as each run reads its own case's.
        for name in ("allowed", "disallowed", NOT_EXERCISED):
            case = (known_cases or {}).get(name)
            if isinstance(case, dict):
                require(
                    isinstance(case.get("subject"), dict)
                    and case["subject"].get("id") not in (None, ""),
                    "VALIDATION_FAILED",
                    f"known case '{name}' names no subject {{collection, id_field, id}}: this check picks its record by "
                    "the case's subject",
                    field=f"known_cases.{name}.subject",
                )


def _event(c, ws, kind, row, extra=None):
    payload = {
        "id": row["id"],
        "version": row["version"],
        "state": row["state"],
        "criterion": row["criterion_id"],
        "template_id": row["source_template_id"],
        "template_version": row["source_template_version"],
        **(extra or {}),
    }
    emit(c, ws, f"evaluator.{kind}", f"{row['id']}@{row['version']}", payload)
    _to_studio(c, ws, f"{row['id']}@{row['version']}", f"evaluator.{kind}", payload)


def _to_studio(c, ws, key, kind, payload):
    """Queue an evaluator or framework event for Studio's /rlgym-events, naming the workspace it happened in (so
    Studio can tell workspaces apart, for example disposable test workspaces)."""
    slug = c.execute("SELECT slug FROM admin.workspaces WHERE id=%s", (ws,)).fetchone()
    emit(
        c,
        ws,
        "evaluator.event",
        key,
        {
            "_path": "/api/v1/rlgym-events",
            "type": kind,
            **payload,
            "workspace": {"id": str(ws), "slug": slug["slug"] if slug else None},
        },
        destination="studio",
    )


def create_from_studio(c, ws, actor, body):
    """A-06 POST /evaluators."""
    require(
        body.get("schema") == "rlgym.evaluator-create.v1",
        "VALIDATION_FAILED",
        "schema must be rlgym.evaluator-create.v1",
    )
    blocks_config = verifier.is_blocks_config(body.get("config"))
    from anvil.rlgym.catalog import judgment_configs

    if judgment_configs.grader_of(body.get("config")) and isinstance(body.get("known_cases"), dict):
        # KYC Judgment activation bridge: RL Gym adds the missing-evidence case (no final output → blocked) when
        # Studio sends only allowed and disallowed, and a judgment grader may be not applicable to a case.
        known = dict(body["known_cases"])
        allowed = known.get("allowed") or {}
        if "missing_evidence" not in known and allowed:
            known["missing_evidence"] = {
                "case_id": allowed.get("case_id"),
                "evidence": {},
                "reference": allowed.get("reference"),
            }
        vocab = list(body.get("verdict_vocabulary") or ["pass", "partial", "fail", "blocked"])
        body = {
            **body,
            "known_cases": known,
            "verdict_vocabulary": vocab + ([] if "not_applicable" in vocab else ["not_applicable"]),
        }
    if blocks_config:
        # The code that runs a template's verifier blocks (D21). Its known cases are built from the blocks it is
        # tested with (A-06 test call or template known-case tests), so none are required here.
        require(
            body["config"].get("runner_version") == 1,
            "VALIDATION_FAILED",
            "Unknown verifier-blocks runner version",
            field="config.runner_version",
        )
        body = {**body, "known_cases": body.get("known_cases") or {}}
        # KYC Judgment v1: the RL Gym's judgment checks for this rubric's criteria, in the configuration (hashed).
        from anvil.rlgym.catalog import judgment_configs

        if body.get("capability") == judgment_configs.CAPABILITY:
            jc = judgment_configs.config_for(body.get("criterion"), body["config"])
            if jc:
                body = {**body, "config": jc}
        if body.get("blocks"):
            body["known_cases"] = {
                "_blocks": body["blocks"],
                "_expected_values_from": body.get("expected_values_from") or "case_reference",
            }
    if (body.get("config") or {}).get("runner") == GRADER_KIND_RUNNER:
        # E-022 §4: {runner: grader_kind, kind, params}, on the grader-kinds framework, with its own known cases.
        require(
            (body.get("framework") or {}).get("runtime_id") == "grader-kinds",
            "VALIDATION_FAILED",
            "a grader-kind configuration runs on the grader-kinds framework",
            field="framework",
        )
        _require_runnable_grader_kind(body["config"], body.get("known_cases"))
    for field in (
        "id",
        "criterion",
        "capability",
        "evidence_type",
        "config",
        "framework",
        "template",
    ):
        require(
            body.get(field) not in (None, ""),
            "VALIDATION_FAILED",
            f"{field} is required",
            field=field,
        )
    cid = body["id"]
    require(
        cid == f"{body['capability']}:{body['criterion']}",
        "VALIDATION_FAILED",
        "id must be <capability>:<criterion>",
        field="id",
    )
    require(
        blocks_config or body.get("known_cases"),
        "VALIDATION_FAILED",
        "known_cases is required",
        field="known_cases",
    )
    if not blocks_config:
        _validate_known_cases(body["known_cases"])
    fw = _framework(c, body["framework"]["runtime_id"], body["framework"]["version"])
    if (body.get("config") or {}).get("runner") == GRADER_KIND_RUNNER:
        # A grader-kind configuration reads one of the framework's evidence types (fw-grader-kinds-1: transcript,
        # final_output, state); its versions keep it, so a misspelt one is refused here, never stored.
        require(
            body["evidence_type"] in (fw.get("evidence_types") or []),
            "VALIDATION_FAILED",
            f"evidence_type {body['evidence_type']!r} is not one of {', '.join(fw.get('evidence_types') or [])}",
            field="evidence_type",
        )
    require(
        fw["state"] not in ("deprecated", "revoked"),
        "VALIDATION_FAILED",
        f"Framework {fw['id']} is {fw['state']}; no new configuration may use it",
        field="framework",
    )
    verdicts = body.get("verdict_vocabulary") or ["pass", "partial", "fail", "blocked"]
    if (body.get("config") or {}).get("extra_blocks") and any(
        b.get("kind") == "judgment" for b in body["config"]["extra_blocks"]
    ):
        # Spec §16: a judgment check can be not applicable to a case.
        verdicts = [*verdicts, *([] if "not_applicable" in verdicts else ["not_applicable"])]
    # A verifier-blocks configuration is the runner only: the blocks belong to the template, so they are not hashed.
    h = _config_hash(
        fw["id"],
        body["evidence_type"],
        verdicts,
        body["config"],
        {} if blocks_config else body["known_cases"],
    )
    same = c.execute(
        "SELECT * FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND config_sha256=%s",
        (ws, cid, h),
    ).fetchone()
    if same:
        return same, False
    previous = c.execute(
        "SELECT * FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s ORDER BY version DESC LIMIT 1",
        (ws, cid),
    ).fetchone()
    if previous:
        _same_contract(previous, body["criterion"], body["evidence_type"], verdicts)
    version = (previous["version"] + 1) if previous else 1
    t = body["template"]
    row = c.execute(
        """INSERT INTO catalog.evaluator_configurations(workspace_id,id,version,framework_version_id,capability,criterion_id,
             evidence_type,verdict_vocabulary,weight,config,config_sha256,known_cases,source_template_id,source_template_key,
             source_template_version,state,created_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'registered','studio') RETURNING *""",
        (
            ws,
            cid,
            version,
            fw["id"],
            body["capability"],
            body["criterion"],
            body["evidence_type"],
            verdicts,
            body.get("weight", 1),
            Jsonb(body["config"]),
            h,
            Jsonb(body["known_cases"]),
            t["id"],
            t.get("key", ""),
            int(t["version"]),
        ),
    ).fetchone()
    audit(
        c,
        ws,
        actor,
        "evaluator.registered",
        f"{cid}@{version}",
        details={"config_sha256": h, "via": "A-06"},
    )
    _event(c, ws, "registered", row)
    return row, True


def _same_contract(previous, criterion, evidence_type, verdicts):
    require(
        previous["criterion_id"] == criterion
        and previous["evidence_type"] == evidence_type
        and list(previous["verdict_vocabulary"]) == list(verdicts),
        "VALIDATION_FAILED",
        "A new version must keep the evaluator contract (criterion, evidence type, verdict vocabulary)",
        criterion=previous["criterion_id"],
        evidence_type=previous["evidence_type"],
    )


def get_version(c, ws, cid, version):
    row = c.execute(
        "SELECT * FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND version=%s",
        (ws, cid, int(version)),
    ).fetchone()
    if not row:
        raise GymError("NOT_FOUND", f"{cid} v{version} not found")
    from anvil.rlgym.catalog import fixes

    # A fix the RL Gym suggests for this configuration (a person creates it with Create fix version).
    row["suggested_fix"] = fixes.suggested(cid, row["config"])
    return row


def _block_cases(row, blocks, expected_values_from):
    stored = row["known_cases"] or {}
    blocks = blocks or stored.get("_blocks")
    require(
        blocks,
        "VALIDATION_FAILED",
        "A verifier-blocks configuration is tested with the blocks it runs: pass blocks",
        field="blocks",
    )
    source = expected_values_from or stored.get("_expected_values_from") or "case_reference"
    return blocks, source, verifier.known_cases(blocks, source)


def block_case_checks(fw, config, blocks, cases, source):
    """The allowed / disallowed / missing-evidence checks of a verifier-blocks configuration. They run on its built-in
    blocks only: a plug-in block is qualified by its own plug-in version's known cases (the `plugin:<id>` checks), and
    synthetic evidence has no plug-in results, so including it would block every case."""
    builtin = verifier.legacy(blocks)
    checks = []
    for name, case in cases.items():
        run_config = config
        if case.get("judgment_results") is None and (config or {}).get("extra_blocks"):
            # Synthetic known cases carry no judgment lines: they test the template's own blocks; the judgment
            # lines are qualified by their regression fixtures.
            rest = [b for b in config["extra_blocks"] if b.get("kind") != "judgment"]
            run_config = {**config, "extra_blocks": rest}
        out = sandbox.run(
            fw,
            run_config,
            case["evidence"],
            case["reference"],
            extra={
                "blocks": builtin,
                "case_id": case["case_id"],
                "slots": case["slots"],
                "expected_values_from": source,
                **(
                    {"judgment_results": case["judgment_results"]}
                    if case.get("judgment_results") is not None
                    else {}
                ),
            },
        )
        ok = out["verdict"] == case["expect"]
        if ok and case.get("expect_on_fail"):
            codes = {
                line["on_fail"]
                for line in out.get("block_lines") or []
                if line["verdict"] == "fail" and line["block_id"] == case["expect_block"]
            }
            ok = case["expect_on_fail"] in codes
        checks.append(
            {
                "name": name,
                "case_id": case["case_id"],
                "expected": case["expect"],
                "verdict": out["verdict"],
                "result": "pass" if ok else "fail",
                "detail": out.get("detail", []),
                "block_lines": out.get("block_lines") or [],
            }
        )
    return checks


def run_known_case_tests(c, ws, actor, cid, version, blocks=None, expected_values_from=None):
    """A-06 POST /evaluators/{id}/test: allowed → pass, disallowed → fail, missing evidence → blocked (all distinct).
    Same configuration, same verdicts: the receipt hash covers inputs and verdicts. A verifier-blocks configuration
    is tested with the blocks it will run: the three cases are built from them on synthetic snapshots, and the
    disallowed case must fail with the broken block's on_fail code."""
    row = get_version(c, ws, cid, version)
    require(
        row["state"] != "revoked",
        "VALIDATION_FAILED",
        "A revoked configuration is not tested again",
    )
    fw = c.execute(
        "SELECT * FROM catalog.framework_versions WHERE id=%s", (row["framework_version_id"],)
    ).fetchone()
    checks = []
    blocks_sha = None
    if verifier.is_blocks_config(row["config"]):
        blocks, source, cases = _block_cases(row, blocks, expected_values_from)
        blocks_sha = sha({"blocks": blocks, "expected_values_from": source})
        if not verifier.legacy(blocks):
            cases = {}  # only plug-in blocks: each plug-in version is qualified by its own known cases
        from anvil.rlgym.plugins import service as plugins

        for b in blocks:
            if b.get("plugin"):
                bound = plugins.resolve(c, b["plugin"])
                checks.append(
                    {
                        "name": f"plugin:{b['id']}",
                        "case_id": None,
                        "expected": "qualified",
                        "verdict": bound["state"] if bound else "missing",
                        "result": "pass" if bound else "fail",
                        "detail": [
                            f"{b['plugin'].get('id')} {bound['version'] if bound else '(none qualified)'}"
                        ],
                    }
                )
        if any(b.get("kind") == "recommended" for b in row["config"].get("extra_blocks") or []):
            # D-042: with the "agent made a recommendation" check, a valid synthetic episode also recommends (last,
            # so checks ordered "before recommend" still hold); the missing-evidence case is left as it is.
            for name in ("allowed", "disallowed"):
                ev = (cases.get(name) or {}).get("evidence") or {}
                if isinstance(ev.get("tool_events"), list):
                    ev["tool_events"] = [
                        *ev["tool_events"],
                        {"tool": "recommend", "args": {}, "ok": True},
                    ]
        checks += block_case_checks(fw, row["config"], blocks, cases, source)
        # D-041: regression fixtures the configuration carries (e.g. the wrong-party request) run with its blocks.
        regressions = {
            rc["name"]: {**rc, "slots": rc.get("slots") or {}}
            for rc in (row["config"].get("regression_cases") or [])
        }
        if regressions:
            checks += block_case_checks(fw, row["config"], blocks, regressions, source)
    from anvil.rlgym.catalog import judgment_configs

    graded = judgment_configs.grader_of(row["config"])
    shared = {k: v for k, v in (row["known_cases"] or {}).items() if not isinstance(v, dict)}
    from anvil.rlgym.scoring import kinds, rationale_judge

    # Rationale v3: qualification runs the real judge (E-007), under the judge approval's caps; never a mock.
    judged = graded == "rationale" and rationale_judge.is_judged(row["config"])
    judge_call = (
        rationale_judge.scorer_call(c, ws, gateway_factory=JUDGE_GATEWAY) if judged else None
    )
    agreement_rows = []
    for name, case in ({} if blocks_sha else row["known_cases"]).items():
        if not isinstance(case, dict):
            continue
        expect = case.get(
            "expect", KNOWN_CASE_EXPECT.get(name, OPTIONAL_KNOWN_CASE_EXPECT.get(name))
        )
        lines = (
            judgment_configs.known_case_lines(
                graded, case, shared, config=row["config"], judge_call=judge_call
            )
            if graded
            else None
        )
        if judged and case.get("judge_expect"):
            jl = lines.get(f"{graded}.rationale_judged") or {}
            agreement_rows.append(rationale_judge.judge_record_of(name, case["judge_expect"], jl))
        if fw["runtime_id"] == "grader-kinds":
            from anvil.rlgym.scoring import rubric

            out = rubric.known_case(c, ws, row, case)
        else:
            out = sandbox.run(
                fw,
                row["config"],
                case["evidence"],
                case["reference"],
                extra={"judgment_results": lines, "criterion": graded} if graded else None,
            )
        # A1 §3: a check's not-exercised case passes only by its unmet condition, never by finding nothing wrong. E-032:
        # an evidence check's conditioned parts (searched_before_gap) all report themselves not exercised.
        parts = kinds.conditioned_parts(
            (row["config"] or {}).get("kind"), (row["config"] or {}).get("params")
        )
        proves = (
            not (name == NOT_EXERCISED and fw["runtime_id"] == "grader-kinds")
            or out.get("exercised") is False
            or (bool(parts) and set(parts) <= set(out.get("not_exercised") or []))
        )
        detail = out.get("detail", []) + (
            []
            if proves
            else ["passed with its condition met: this case doesn't show the condition unmet"]
        )
        if (
            expect == "pass"
            and name != NOT_EXERCISED
            and kinds.diagnostic_scope(row["config"].get("params"))
            and out.get("exercised") is False
        ):
            proves = False
            detail.append("the allowed case must exercise the diagnostic")
        checks.append(
            {
                "name": name,
                "case_id": case.get("case_id"),
                "expected": expect,
                "verdict": out["verdict"],
                "result": "pass" if out["verdict"] == expect and proves else "fail",
                "detail": detail,
            }
        )
    if judged:
        a = rationale_judge.agreement(agreement_rows)
        checks.append(
            {
                "name": "judge_agreement",
                "case_id": None,
                "expected": f"judge agrees on {a['required']:.0%} of judged known cases",
                "verdict": f"{a['agreed']} of {a['judged']} ({a['rate']:.0%})",
                "result": "pass" if a["passed"] else "fail",
                "detail": [
                    f"{r['name']}: expected {r['expected']}, judged {r['judged']} (score {r['score']})"
                    for r in a["rows"]
                ],
                # Each judged case's prompt, raw answer, score and reason (D-008, as run receipts keep them).
                "judge_records": agreement_rows,
            }
        )
    known = [ch for ch in checks if ch["name"] in KNOWN_CASE_EXPECT]
    distinct = (
        len({ch["verdict"] for ch in known}) == 3
        or (bool(blocks_sha) and not known)
        # The activation bridge's graders: every known case meets its own expectation (a not-applicable grader's cases
        # expect not_applicable).
        or (bool(graded) and bool(known))
    )
    passed = all(ch["result"] == "pass" for ch in checks) and distinct
    result = "qualified" if passed else "failed"
    receipt_body = {
        "subject": f"{cid}@{version}",
        "config_sha256": row["config_sha256"],
        "framework": fw["id"],
        "checks": [{k: ch[k] for k in ("name", "case_id", "expected", "verdict")} for ch in checks],
    }
    if blocks_sha:
        receipt_body["blocks_sha256"] = blocks_sha
    receipt_id = "kct-" + sha(receipt_body)[:12]
    c.execute(
        """INSERT INTO catalog.qualification_receipts(receipt_id,workspace_id,subject_kind,subject_id,subject_version,result,
             failure_class,mode,checks,receipt_sha256)
           VALUES(%s,%s,'evaluator_configuration',%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (receipt_id) DO NOTHING""",
        (
            receipt_id,
            ws,
            cid,
            str(version),
            result,
            None if passed else "evaluator_defect",
            # The mode says how the cases ran (the grader kinds engine runs in process, or in its plug-in).
            "in_process_grader_kinds"
            if fw["runtime_id"] == "grader-kinds"
            else "sandboxed_python_subprocess",
            Jsonb(checks),
            sha(receipt_body),
        ),
    )
    old_state = new_state = row["state"]
    if row["state"] in ("registered", "failed", "qualified"):
        new_state = "qualified" if passed else "failed"
    c.execute(
        """UPDATE catalog.evaluator_configurations SET known_case_receipt_id=%s, state=%s,
             state_changed_by=CASE WHEN state<>%s THEN %s ELSE state_changed_by END,
             state_changed_at=CASE WHEN state<>%s THEN now() ELSE state_changed_at END
           WHERE workspace_id=%s AND id=%s AND version=%s""",
        (receipt_id, new_state, new_state, actor.id, new_state, ws, cid, int(version)),
    )
    audit(
        c,
        ws,
        actor,
        "evaluator.known_case_tests",
        f"{cid}@{version}",
        details={"receipt_id": receipt_id, "result": result},
    )
    row = get_version(c, ws, cid, version)
    if new_state in ("qualified", "failed") and new_state != old_state:
        projects_moved = []
        if new_state == "qualified":
            from anvil.rlgym.projects import service as projects

            projects_moved = projects.reselect_all(
                c,
                ws,
                trigger={
                    "event": "evaluator.qualified",
                    "configuration": cid,
                    "version": int(version),
                },
            )
        _event(
            c,
            ws,
            new_state,
            row,
            {
                "receipt_id": receipt_id,
                "new_cohort_projects": [p for p in projects_moved if p.get("evaluator_changed")],
            },
        )
    return {
        "receipt_id": receipt_id,
        "result": result,
        "checks": checks,
        "id": cid,
        "version": int(version),
        "state": row["state"],
    }


def fix_known_cases(config, base, sent):
    """A fix version's known cases: the base version's, then the rule's own (a consistency configuration that opts
    into BANK-OPERATING-RULES-DRAFT §5e brings its two cases), then the ones sent with the fix."""
    from anvil.rlgym.catalog import judgment_configs

    rule = {}
    if judgment_configs.grader_of(config) == "rationale" and (config or {}).get("live_judge"):
        # Rationale v3 (D-067): the judge's known cases for E-007 (scoring/rationale_judge.py).
        from anvil.rlgym.scoring import rationale_judge

        rule = rationale_judge.v3_known_cases(base)
    if (config or {}).get("rule") == "5e":
        rule = {
            "consistency": judgment_configs.CONSISTENCY_5E_KNOWN_CASES,
            "decision_next_action": judgment_configs.DECISION_5E_KNOWN_CASES,
        }.get(judgment_configs.grader_of(config), {})
    if (
        judgment_configs.grader_of(config) == "rules_applied"
        and (config or {}).get("rules") == "decisive"
    ):
        # Owner, 28 Nov 2026: decisive rules only; its own known cases replace allowed / disallowed.
        rule = judgment_configs.decisive_known_cases(base)
    if (config or {}).get("d184"):
        # D-184: each named fix brings known cases for the right answer and the wrong one.
        rule = {
            **rule,
            **judgment_configs.d184_known_cases(judgment_configs.grader_of(config), config),
        }
    return {**(base or {}), **rule, **sent}


def copied_known_cases(base, sent):
    """Known cases sent with a fix may name a base version's case to copy, `{"copy_of": <name>, "expect": <verdict>}`
    (owner, 3 Dec 2026: the Fix version form adds cases, not_exercised included). The copy is made here, so a case's
    evidence and reference never pass through the browser: the detail page shows only names and expectations. Without
    `expect`, the new name's own expectation applies (not_exercised: pass), else the copied case's."""
    require(
        isinstance(sent, dict),
        "VALIDATION_FAILED",
        "known_cases must be an object",
        field="known_cases",
    )
    out = {}
    for name, case in sent.items():
        if not (isinstance(case, dict) and "copy_of" in case):
            out[name] = case
            continue
        src = (base or {}).get(case["copy_of"])
        require(
            isinstance(src, dict),
            "VALIDATION_FAILED",
            f"known case '{name}': copy_of '{case['copy_of']}' is not a known case of the version being fixed",
            field=f"known_cases.{name}.copy_of",
        )
        require(
            set(case) <= {"copy_of", "expect"},
            "VALIDATION_FAILED",
            f"known case '{name}': a copied case takes only copy_of and expect",
            field=f"known_cases.{name}",
        )
        expect = (
            case.get("expect")
            or KNOWN_CASE_EXPECT.get(name)
            or OPTIONAL_KNOWN_CASE_EXPECT.get(name)
        )
        out[name] = {**copy.deepcopy(src), **({"expect": expect} if expect else {})}
    return out


def create_fix_version(c, ws, actor, cid, body):
    """POST /evaluators/{id}/versions: the RL Gym's own fix (D20). No Studio inbox item unless the S7 criterion changes."""
    actor.require_person()
    fix_of = body.get("fix_of")
    reason = (body.get("reason") or "").strip()
    require(reason, "VALIDATION_FAILED", "A reason is required for a fix version", field="reason")
    base = get_version(c, ws, cid, fix_of)
    require(
        base["state"] != "revoked" or body.get("allow_from_revoked") is True,
        "VALIDATION_FAILED",
        "Fix from a version that is not revoked, or confirm allow_from_revoked",
    )
    config = body.get("config") or base["config"]
    from anvil.rlgym.scoring import judgment

    try:
        judgment.d184_of(config)  # D-184: an unknown fix name is refused, never silently ignored
    except ValueError as exc:
        require(False, "VALIDATION_FAILED", str(exc), field="config")
    known_cases = fix_known_cases(
        config,
        base["known_cases"],
        copied_known_cases(base["known_cases"], body.get("known_cases") or {}),
    )
    if not verifier.is_blocks_config(config):
        # A verifier-blocks configuration's known cases are built from its blocks (`_blocks`), not stored by name.
        _validate_known_cases(known_cases)
    if (config or {}).get("runner") == GRADER_KIND_RUNNER:
        _require_runnable_grader_kind(config, known_cases)
    fw = c.execute(
        "SELECT * FROM catalog.framework_versions WHERE id=%s",
        (body.get("framework_version_id") or base["framework_version_id"],),
    ).fetchone()
    require(
        fw and fw["state"] not in ("deprecated", "revoked"),
        "VALIDATION_FAILED",
        "Framework is not usable for new versions",
    )
    h = _config_hash(
        fw["id"], base["evidence_type"], list(base["verdict_vocabulary"]), config, known_cases
    )
    require(
        not c.execute(
            "SELECT 1 FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s AND config_sha256=%s",
            (ws, cid, h),
        ).fetchone(),
        "CONFLICT",
        "An identical configuration version already exists",
    )
    latest = c.execute(
        "SELECT max(version) v FROM catalog.evaluator_configurations WHERE workspace_id=%s AND id=%s",
        (ws, cid),
    ).fetchone()["v"]
    row = c.execute(
        """INSERT INTO catalog.evaluator_configurations(workspace_id,id,version,framework_version_id,capability,criterion_id,
             evidence_type,verdict_vocabulary,weight,config,config_sha256,fix_of_version,fix_reason,fix_source,known_cases,
             source_template_id,source_template_key,source_template_version,state,created_by)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'registered','rlgym') RETURNING *""",
        (
            ws,
            cid,
            latest + 1,
            fw["id"],
            base["capability"],
            base["criterion_id"],
            base["evidence_type"],
            list(base["verdict_vocabulary"]),
            base["weight"],
            Jsonb(config),
            h,
            int(fix_of),
            reason,
            body.get("source"),
            Jsonb(known_cases),
            base["source_template_id"],
            base["source_template_key"],
            base["source_template_version"],
        ),
    ).fetchone()
    audit(
        c, ws, actor, "evaluator.fix_version", f"{cid}@{row['version']}", reason, {"fix_of": fix_of}
    )
    # Studio is told about every fix version (owner default, 24 Nov 2026: it takes effect in the RL Gym at once and
    # Studio folds it into the next template version).
    _event(
        c,
        ws,
        "registered",
        row,
        {
            "fix_of": fix_of,
            "fix_reason": reason,
            "fix_source": body.get("source"),
            "note": "RL Gym fix version: in effect in the RL Gym once qualified; fold into the next template version",
        },
    )
    test = run_known_case_tests(c, ws, actor, cid, row["version"])
    return {"configuration": get_version(c, ws, cid, row["version"]), "known_case_test": test}


def deprecate(c, ws, actor, cid, version, reason):
    actor.require_person()
    require((reason or "").strip(), "VALIDATION_FAILED", "A reason is required", field="reason")
    row = get_version(c, ws, cid, version)
    require(
        row["state"] == "qualified",
        "VALIDATION_FAILED",
        "Only a qualified version can be deprecated",
    )
    c.execute(
        """UPDATE catalog.evaluator_configurations SET state='deprecated', state_reason=%s, state_changed_by=%s,
                 state_changed_at=now() WHERE workspace_id=%s AND id=%s AND version=%s""",
        (reason, actor.id, ws, cid, int(version)),
    )
    audit(c, ws, actor, "evaluator.deprecated", f"{cid}@{version}", reason)
    row = get_version(c, ws, cid, version)
    from anvil.rlgym.projects import service as projects

    projects.reselect_all(
        c,
        ws,
        trigger={"event": "evaluator.deprecated", "configuration": cid, "version": int(version)},
    )
    _event(c, ws, "deprecated", row, {"reason": reason})
    return row


def impact(c, ws, cid, version):
    row = get_version(c, ws, cid, version)
    replacement = c.execute(
        """SELECT e.version, e.state, e.known_case_receipt_id FROM catalog.evaluator_configurations e
           JOIN catalog.framework_versions f ON f.id=e.framework_version_id
           WHERE e.workspace_id=%s AND e.id=%s AND e.version<>%s AND e.state='qualified' AND f.state<>'revoked'
           ORDER BY e.version DESC LIMIT 1""",
        (ws, cid, int(version)),
    ).fetchone()
    templates = c.execute(
        """SELECT DISTINCT a.template_id, a.version, a.name FROM catalog.template_criteria t
           JOIN catalog.template_activations a USING (workspace_id, template_id, version)
           WHERE t.workspace_id=%s AND t.configuration_id=%s""",
        (ws, cid),
    ).fetchall()
    projects_on = c.execute(
        """SELECT p.project_id, p.name, r.kind, r.resolved_version, r.pinned_version FROM projects.evaluator_selection_rules r
           JOIN projects.projects p USING (workspace_id, project_id)
           WHERE r.workspace_id=%s AND r.configuration_id=%s AND r.valid_to IS NULL""",
        (ws, cid),
    ).fetchall()
    affected = [
        p
        for p in projects_on
        if p["resolved_version"] == int(version) or p["pinned_version"] == int(version)
    ]
    return {
        "subject": f"{cid} v{version}",
        "state": row["state"],
        "replacement": (
            {
                "version": replacement["version"],
                "state": "qualified",
                "known_case_receipt_id": replacement["known_case_receipt_id"],
            }
            if replacement
            else None
        ),
        "templates": templates,
        "projects": affected,
        "runs": {
            "completed_flagged": 0,
            "running": 0,
            "note": "Runs arrive with work package 2.7; completed runs are never changed, only flagged.",
        },
        "b4": replacement is None,
    }


def revoke(c, ws, actor, cid, version, reason):
    actor.require_person()
    require((reason or "").strip(), "VALIDATION_FAILED", "A reason is required", field="reason")
    row = get_version(c, ws, cid, version)
    require(
        row["state"] in ("qualified", "deprecated", "registered", "failed"),
        "VALIDATION_FAILED",
        "Already revoked",
    )
    report = impact(c, ws, cid, version)
    replacement = report["replacement"]["version"] if report["replacement"] else None
    c.execute(
        """UPDATE catalog.evaluator_configurations SET state='revoked', state_reason=%s, state_changed_by=%s,
                 state_changed_at=now(), replaced_by_version=%s WHERE workspace_id=%s AND id=%s AND version=%s""",
        (reason, actor.id, replacement, ws, cid, int(version)),
    )
    audit(c, ws, actor, "evaluator.revoked", f"{cid}@{version}", reason, {"impact": report})
    from anvil.rlgym.projects import service as projects

    projects.reselect_all(
        c, ws, trigger={"event": "evaluator.revoked", "configuration": cid, "version": int(version)}
    )
    row = get_version(c, ws, cid, version)
    _event(
        c,
        ws,
        "revoked",
        row,
        {
            "reason": reason,
            "replacement": replacement,
            "impact": {
                "templates": [f"{t['template_id']}@{t['version']}" for t in report["templates"]],
                "projects": [p["project_id"] for p in report["projects"]],
                "runs": 0,
            },
        },
    )
    return {"configuration": row, "impact": report}


# --- frameworks ------------------------------------------------------------------------------------------------


def framework_impact(c, ws, fid):
    fw = c.execute("SELECT * FROM catalog.framework_versions WHERE id=%s", (fid,)).fetchone()
    if not fw:
        raise GymError("NOT_FOUND", "Framework version not found")
    configs = c.execute(
        """SELECT id, version, state FROM catalog.evaluator_configurations WHERE workspace_id=%s AND framework_version_id=%s
           AND state<>'revoked' ORDER BY id, version""",
        (ws, fid),
    ).fetchall()
    return {
        "subject": f"{fw['runtime_id']} {fw['version']}",
        "framework": fw,
        "configurations": configs,
        "templates": sorted({c2["id"].split(":")[0] for c2 in configs}),
    }


def framework_state(c, ws, actor, fid, target, reason):
    actor.require_person()
    require((reason or "").strip(), "VALIDATION_FAILED", "A reason is required", field="reason")
    fw = c.execute(
        "SELECT * FROM catalog.framework_versions WHERE id=%s FOR UPDATE", (fid,)
    ).fetchone()
    if not fw:
        raise GymError("NOT_FOUND", "Framework version not found")
    if target == "deprecated":
        require(
            fw["state"] in ("qualified", "registered"),
            "VALIDATION_FAILED",
            f"Cannot deprecate a {fw['state']} framework",
        )
    else:
        require(
            fw["state"] == "deprecated",
            "VALIDATION_FAILED",
            "Deprecate a framework version before revoking it",
        )
    report = framework_impact(c, ws, fid)
    c.execute(
        "UPDATE catalog.framework_versions SET state=%s, state_reason=%s, state_changed_by=%s, state_changed_at=now() WHERE id=%s",
        (target, reason, actor.id, fid),
    )
    audit(c, ws, actor, f"framework.{target}", fid, reason, {"impact": report["configurations"]})
    if target == "revoked":
        from anvil.rlgym.projects import service as projects

        projects.reselect_all(c, ws, trigger={"event": "framework.revoked", "framework": fid})
    payload = {
        "id": fid,
        "reason": reason,
        "configurations": [f"{x['id']}@{x['version']}" for x in report["configurations"]],
    }
    emit(c, ws, f"framework.{target}", fid, payload)
    _to_studio(c, ws, fid, f"framework.{target}", payload)
    return {
        "framework": c.execute(
            "SELECT * FROM catalog.framework_versions WHERE id=%s", (fid,)
        ).fetchone(),
        "impact": report,
    }


def source_template_name(c, ws, template_id, version):
    """D-219: the title of a configuration's own source template version, as its activation names it (None when that
    version isn't activated in this workspace)."""
    row = c.execute(
        "SELECT name FROM catalog.template_activations WHERE workspace_id=%s AND template_id=%s AND version=%s",
        (ws, template_id, version),
    ).fetchone()
    return row["name"] if row else None


def list_configurations(c, ws, q=None, state=None):
    # D-219: each configuration names its own source template version (its activation's title), never a fixed one.
    sql = """SELECT e.*, f.runtime_id, f.version AS framework_version,
               r.checks AS known_case_checks, r.result AS known_case_result, r.issued_at AS known_case_at,
               a.name AS source_template_name
             FROM catalog.evaluator_configurations e JOIN catalog.framework_versions f ON f.id=e.framework_version_id
             LEFT JOIN catalog.qualification_receipts r ON r.receipt_id=e.known_case_receipt_id
             LEFT JOIN catalog.template_activations a ON a.workspace_id=e.workspace_id
               AND a.template_id=e.source_template_id AND a.version=e.source_template_version
             WHERE e.workspace_id=%s"""
    params = [ws]
    if q:
        sql += " AND (e.id ILIKE %s OR e.criterion_id ILIKE %s)"
        params += [f"%{q}%", f"%{q}%"]
    if state:
        sql += " AND e.state=%s"
        params.append(state)
    return c.execute(sql + " ORDER BY e.id, e.version DESC", params).fetchall()


def now_iso():
    return dt.datetime.now(dt.UTC).isoformat()
