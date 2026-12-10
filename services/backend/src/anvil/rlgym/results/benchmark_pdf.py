"""Benchmark overview with governed verification and optional case evidence."""

from collections import Counter, defaultdict

from anvil.rlgym.results import enterprise_pdf, pdf

_VERIFICATION_NOTICE = "This report is under verification."
# Place the line in the existing gap below the first title.
_VERIFICATION_CSS = """
section.cover { position: relative; }
.pdf-verification-notice {
    position: absolute;
    top: 23px;
    left: 0;
    margin: 0;
    color: #536779;
    font-size: 7px;
    line-height: 7px;
}
"""

PAGES = (
    "Executive summary",
    "Visual scorecard",
    "Intrinsic model capability",
    "Model-to-agent mapping",
    "Failure attribution",
    "Repeat reliability and survival",
    "Scaffold gain and governance",
    "Cost, latency and workflow",
    "Report guide",
    "Enterprise metric results",
    "Rubric and observed skills",
)


def render(view, appendix):
    e, table = pdf.e, pdf.table
    under_verification = appendix.get("under_verification", False)
    h, cards = view["header"], view["benchmark"]
    # Bound the printed grid. The web scorecard retains the full model set.
    models = h["models"][:6]
    names = [m["name"] for m in models]
    ids = [m["system_id"] for m in models]
    outcomes, metrics = cards["outcomes"], cards["metrics"]
    explanations = view.get("pass_explanations") or {}
    case_pass = {
        row["episode_id"]: row for model in explanations.values() for row in model["episodes"]
    }

    def model_pass_context(system_id):
        return enterprise_pdf.pass_context(explanations.get(system_id), aggregate=True)

    notes = (
        "Full model columns are available in the web report."
        if len(models) < len(h["models"])
        else ""
    )

    def value(cell, unit, metric, detailed=False):
        if cell["value"] is None:
            return {
                "not_applicable": "No configured cases",
                "no_eligible_observations": "No observations",
                "declared_unavailable": "Declared unavailable",
                "insufficient_sample": "Insufficient sample",
            }.get(cell.get("status"), "Unmeasured")
        shown = e(f"{cell['value']:g} {unit}")
        detail = cell.get("breakdown") or {}
        if metric == "E06" and detailed and (fpr := detail.get("false_positive_rate")) is not None:
            shown = e(f"TPR {cell['value']:g}% · FPR {fpr:g}%")
        if metric in ("E15", "E16") and detailed:
            p95 = detail.get("p95_seconds")
            upper = f"{p95:g}" if p95 is not None else "—"
            shown = e(f"p50 {cell['value']:g} · p95 {upper} s (n={detail.get('samples', 0)})")
        return shown

    def metric_table(visual=False):
        rows = []
        for metric in metrics:
            line = [e(metric["label"])]
            for sid in ids:
                cell, unit = metric["models"][sid], metric["unit"]
                shown = value(cell, unit, metric["id"], detailed=not visual)
                if visual and cell["value"] is not None and unit == "%":
                    width = max(0, min(100, cell["value"]))
                    shown += f'<div class="bar" style="width:{width}%"></div>'
                if cell.get("denominator") is not None:
                    counts_text = (
                        f"USD {cell['numerator']:.4f} / {cell['denominator']} verified successes"
                        if metric["id"] == "E13"
                        else f"{cell['numerator']:g} / {cell['denominator']}"
                    )
                    shown += "<br><small>" + e(counts_text) + "</small>"
                elif cell.get("coverage"):
                    c = cell["coverage"]
                    shown += (
                        "<br><small>"
                        + e(f"{c['observations']} / {c['configured_episodes']} observed")
                        + "</small>"
                    )
                if metric["id"] in {"E01", "E02"} and cell["value"] is not None:
                    shown += model_pass_context(sid)
                line.append(shown)
            rows.append(line)
        return table(["Metric", *names], rows)

    def panel(title, content, cover=False, anchor=None, *, flow=False):
        target = f' id="{e(anchor)}"' if anchor else ""
        style = "cover" if cover else "enterprise-flow" if flow else ""
        notice = (
            f'<p class="pdf-verification-notice">{e(_VERIFICATION_NOTICE)}</p>'
            if cover and under_verification
            else ""
        )
        return f'<section{target} class="{style}"><h2>{e(title)}</h2>{notice}{content}</section>'

    def counts(keys):
        return table(
            ["Outcome", *names],
            [
                [
                    e(label),
                    *[
                        e(outcomes[sid].get(key, 0))
                        + (model_pass_context(sid) if key == "passed" else "")
                        for sid in ids
                    ],
                ]
                for key, label in keys
            ],
        )

    def subset(metric_ids):
        return table(
            ["Measure", *names],
            [
                [
                    e(m["label"]),
                    *[
                        value(m["models"][sid], m["unit"], m["id"], detailed=True)
                        + (model_pass_context(sid) if m["id"] in {"E01", "E02"} else "")
                        for sid in ids
                    ],
                ]
                for m in metrics
                if m["id"] in metric_ids
            ],
        )

    base = f"<p>{e(h['run_id'])} · {e(h['name'])} · {e(h['environment'])} · scoring pass {e(h['pass']['number'])}</p>"
    summary = counts(
        (
            ("assigned", "Assigned"),
            ("passed", "Passed"),
            ("failed", "Rubric failure"),
            ("refused", "Provider refusal"),
            ("runtime_error", "Runtime error"),
            ("cancelled", "Cancelled"),
            ("ungraded", "Ungraded"),
            ("rubric_graded", "Rubric-graded"),
        )
    )
    repeat_table = table(
        ["Model", "Trials", "Complete cases", "Any pass", "All pass"],
        [
            [
                e(m["name"]),
                e(r["k"]),
                e(f"{r['complete']}/{r['groups']}"),
                e(r["any"]),
                e(r["all"]) + model_pass_context(m["system_id"]),
            ]
            for m in models
            if (r := cards["repeat"].get(m["system_id"]))
        ],
    )

    def score_range(bounds):
        return e(f"{bounds[0]:g}–{bounds[1]:g}" if bounds else "Insufficient sample")

    range_table = ""
    if any("likely_range" in result for result in cards["repeat"].values()):
        range_table = (
            "<h3>Likely score range</h3>"
            + table(
                ["Model", "Likely score range (/100)"],
                [
                    [e(m["name"]), score_range(result.get("likely_range"))]
                    for m in models
                    if (result := cards["repeat"].get(m["system_id"])) is not None
                ],
            )
            + "<p>95% bootstrap interval across case mean scores.</p>"
        )
    duration_table = table(
        ["Model", "Execution duration p50 (s)", "Execution duration p95 (s)", "Sample"],
        [
            [e(m["name"]), e(r["p50"]), e(r["p95"]), e(r["n"])]
            for m in models
            if (r := cards.get("duration", {}).get(m["system_id"]))
        ],
    )
    efficiency_table = ""
    if effort := view.get("efficiency"):

        def tokens(cell):
            return e(f"{cell['value']:,}" if cell["value"] is not None else "Unknown")

        efficiency_table = (
            "<h3>Cost and effort</h3>"
            + table(
                ["Model", "Input", "Output", "Cache read", "Cache write", "Case spend", "Per pass"],
                [
                    [
                        e(m["name"]),
                        *[
                            tokens(m["tokens"][key])
                            for key in ("input", "output", "cache_read", "cache_write")
                        ],
                        e(f"${m['case_cost_usd']:.4f}"),
                        e(
                            f"${m['cost_per_passed_case']:.4f}"
                            if m["cost_per_passed_case"] is not None
                            else "No passes"
                        ),
                    ]
                    for m in effort["models"][:6]
                ],
            )
            + "<p>Each model counts tokens with its own tokenizer. The web report has the full distributions.</p>"
        )
    rubric = view["criteria"]
    skill = view.get("skills", {})

    def skill_cell(model, key):
        return skill.get(f"{model['system_id']}@{model['version']}", {}).get(key, {})

    skill_axes = [
        {
            "capability": label,
            "per_model": {
                m["system_id"]: cell.get("value")
                if (cell := skill_cell(m, key)).get("measured")
                else None
                for m in models
            },
        }
        for key, label in pdf.LABELS.items()
    ]
    skill_chart = pdf.radar(
        skill_axes,
        [dict(m, name=f"{m['name']} v{m['version']}") for m in models],
        size=200,
        skip_missing=True,
    )
    protocol = cards.get("protocol")
    protocol_note = ""
    if protocol:
        protocol_note = (
            f"<p>Metric protocol {e(protocol['schema'])} · {e(protocol['scope'])}</p>"
            f"<p>Authoring coverage <span class='mono'>{e(protocol['authoring_coverage_sha256'])}</span><br>"
            f"Studio evidence <span class='mono'>{e(protocol['studio_evidence_sha256'])}</span></p>"
        )
    if mapping := h.get("failure_code_mapping"):
        protocol_note += (
            f"<p>Failure-code mapping v{e(mapping['version'])} "
            f"<span class='mono'>{e(mapping['sha256'])}</span></p>"
        )
    if replay := h.get("record_set_replay"):
        protocol_note += (
            f"<p>Record-set checks with invalid replay evidence {e(replay['invalid_checks'])}</p>"
        )
    if review := h.get("review_evidence"):
        protocol_note += (
            f"<p>Review checks awaiting native evidence {e(review['pending_checks'])}</p>"
        )
    provenance = (
        f"<p>Manifest <span class='mono'>{e(h['manifest_sha256'])}</span></p>"
        f"<p>Report {e(appendix['revision'])} · view <span class='mono'>{e(appendix['view_sha256'])}</span></p>"
        + protocol_note
    )
    pages = [
        base + f"<p>{e(h.get('scoring'))}</p>" + summary + f"<p>{e(notes)}</p>",
        metric_table(True)
        + "<p>Bars use the measured percentage. Other units are printed as values.</p>",
        "<p>Intrinsic model probes are reported when a qualified independent study is attached. "
        "This run has no bound intrinsic model probe results.</p>",
        "<h3>Observed agent skills by model version</h3>"
        + skill_chart
        + "<p>Skill coverage and observation counts appear on the Rubric and observed skills page.</p>"
        + "<p>Paired minimal and full harness evidence is unavailable for this run.</p>",
        counts(
            (
                ("failed", "Rubric failure"),
                ("refused", "Provider refusal"),
                ("runtime_error", "Runtime error"),
            )
        )
        + "<p>These are observed outcomes. Reviewed causal attribution requires its own evidence.</p>",
        repeat_table
        + range_table
        + subset({"E01", "E02"})
        + "<p>Trajectory survival evidence is unavailable.</p>",
        subset({"E05", "E06", "E07"})
        + "<p>Rates require supported exposures. No paired scaffold study is bound.</p>",
        subset({"E10", "E13", "E14", "E15", "E16"})
        + (efficiency_table or duration_table)
        + "<p>Recorded wall-clock execution duration and exact state completion are different measures. "
        "A cost frontier requires a comparable study cohort.</p>",
        "<ol>" + "".join(f"<li>{e(title)}</li>" for title in PAGES) + "</ol>" + provenance,
        metric_table()
        + f"<p>{e(notes)} Unmeasured values have no qualifying evidence in this report.</p>",
        table(
            ["Criterion", "Passes", "Verified receipts"],
            [
                [e(cid), e(counts["pass"]), e(sum(counts.values()))]
                for cid, counts in list(rubric.items())[:14]
            ],
        )
        + table(
            ["Observed skill", *names],
            [
                [
                    e(label),
                    *[
                        e(f"{cell['value']}% (n={cell['n']})")
                        if (cell := skill_cell(m, key)).get("measured")
                        else e(f"Unmeasured (n={cell.get('n', 0)})")
                        for m in models
                    ],
                ]
                for key, label in pdf.LABELS.items()
            ],
        )
        + "<p>Open case analysis for all criteria and supporting evidence.</p>",
    ]
    presentation = view.get("presentation")
    enterprise = (
        presentation and presentation.get("schema_version") == "adi.enterprise-presentation.v1"
    )
    parts = [
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{e(h['run_id'])}</title>"
        f"<style>{pdf.CSS}{enterprise_pdf.CSS if enterprise else ''}"
        f"{_VERIFICATION_CSS if under_verification else ''}</style></head><body>"
    ]
    overview = zip(PAGES, pages, strict=True)
    if enterprise:
        overview = [
            *enterprise_pdf.panels(
                presentation, base + f"<p>{e(h.get('scoring'))}</p>", range_table, explanations
            ),
            ("Evidence and provenance", provenance),
            ("Enterprise metric results", pages[-2]),
            ("Rubric and observed skills", pages[-1]),
        ]
    parts.extend(
        panel(
            title,
            content,
            i == 0,
            flow=bool(enterprise and i in (3, 5, 7, 8, 10)),
        )
        for i, (title, content) in enumerate(overview)
    )
    if governed := view.get("governed"):

        def label(value):
            if isinstance(value, dict) and value.get("status") == "unavailable":
                return f"Unavailable — {value['reason']}"
            return value

        variants = label(governed.get("variant_cohorts"))
        variant_note = (
            ", ".join(f"{key} {count}" for key, count in variants.items())
            if isinstance(variants, dict)
            else variants
        )
        origins = governed.get("case_origin_counts")
        origin_note = (
            ", ".join(f"{key.replace('_', ' ')} {count}" for key, count in origins.items())
            if origins
            else None
        )
        parts.append(
            panel(
                "Governed grading",
                (f"<p>Variant cohorts · {e(variant_note)}</p>" if variant_note else "")
                + (f"<p>Case origins · {e(origin_note)}</p>" if origin_note else "")
                + table(
                    ["Verdict", "Checks"],
                    [[e(status), count] for status, count in governed["verdict_counts"].items()],
                )
                + table(
                    ["Plan valid", "Adhered to plan", "Episodes"],
                    [
                        [e(cell["valid"]), e(cell["followed"]), cell["episodes"]]
                        for cell in governed["plan_matrix"]
                    ],
                ),
            )
        )
        for row in governed["rows"]:
            plan, checks, safety, sme = (
                row[key] for key in ("plan", "checks", "safety", "sme_judgment")
            )
            plan_note = label(plan)
            if isinstance(plan_note, dict):
                plan_note = plan_note.get("first_invalid_step") or "No invalid step recorded"
            check_grid = (
                table(
                    ["Check", "Verdict", "Result comparator", "Path"],
                    [
                        [
                            e(check["check_id"]),
                            e(check["verdict"]),
                            e(check["result"]["compare"]),
                            e(", ".join(f"{key} {value}" for key, value in check["path"].items())),
                        ]
                        for check in checks
                    ],
                )
                if isinstance(checks, list)
                else f"<p>{e(label(checks))}</p>"
            )
            narratives = "".join(
                f"<p>{e(narrative['check_id'])} · {e(narrative['narrative_quality'])}</p>"
                + table(
                    ["Required element", "Clause", "Value", "Appears in narrative"],
                    [
                        [
                            e(item["element_id"]),
                            e(item["clause_id"]),
                            e(item["value"]),
                            e(item["presence"]),
                        ]
                        for item in narrative["elements"]
                    ],
                )
                for narrative in row.get("narrative_checks", ())
            )
            human = row["human_review"]
            human_note = label(human)
            if isinstance(human_note, dict):
                outcomes = ", ".join(human["outcomes"]) or "No review activity recorded"
                human_note = f"{outcomes} · Rework rounds {label(human['rework_rounds'])}"
            parts.append(
                panel(
                    f"Case {row['case_id']} • attempt {row['attempt']}",
                    f"<p>Case status {e(label(row['case_status']))} · Plan {e(plan_note)} · Calibration {e(label(row['calibration']))}</p>"
                    f"<p>Safety {e(', '.join(gate['gate_id'] for gate in safety) or 'No violations observed' if isinstance(safety, list) else label(safety))}</p>"
                    f"<p>Human review {e(human_note)} · SME judgment {e(sme.get('decision') or label(sme))}</p>"
                    + (
                        "<p>"
                        + ("Passed" if pass_row["passed"] else "Did not pass")
                        + f" · {e(pass_row['score'])} /100"
                        + enterprise_pdf.pass_context(pass_row)
                        + "</p>"
                        if (pass_row := case_pass.get(row["episode_id"]))
                        else ""
                    )
                    + check_grid
                    + narratives,
                )
            )
    details = view.get("details", [])
    if view["scope"] != "summary":
        parts.append(
            panel(
                "Case analysis appendix",
                f"<p>{len(details)} model episodes in the {e(view['scope'])} export.</p>",
            )
        )
    verifier_counts = defaultdict(Counter)
    for row in details:
        for receipt in row.get("reporting_verifiers", []):
            verifier_counts[receipt["block_id"]][receipt["status"]] += 1
    if verifier_counts:
        fixture_scope = view.get("reporting_fixture_scope")
        scope_note = f"<p>{e(fixture_scope)}</p>" if fixture_scope else ""
        parts.append(
            panel(
                "Reporting-only verifier counts",
                scope_note
                + table(
                    [
                        "Verifier receipt",
                        "Assessed",
                        "Pass",
                        "Fail",
                        "Blocked",
                        "Unexercised",
                        "Inapplicable",
                        "Unavailable",
                    ],
                    [
                        [
                            e(block),
                            e(counts["pass"] + counts["fail"]),
                            *[
                                e(counts[status])
                                for status in (
                                    "pass",
                                    "fail",
                                    "blocked",
                                    "unexercised",
                                    "not_applicable",
                                    "unavailable",
                                )
                            ],
                        ]
                        for block, counts in sorted(verifier_counts.items())
                    ],
                ),
            )
        )
    for model in models:
        evidence = explanations.get(model["system_id"], {})
        failed = [row for row in evidence.get("episodes", []) if not row["passed"]]
        if failed:
            parts.append(
                panel(
                    f"Case pass evidence · {model['name']}",
                    table(
                        ["Case", "Attempt", "Score", "Case pass"],
                        [
                            [
                                e(row["case_id"]),
                                e(row["attempt"]),
                                f"{e(row['score'])} /100",
                                "Did not pass" + enterprise_pdf.pass_context(row),
                            ]
                            for row in failed
                        ],
                    ),
                )
            )
    for index in range(0, len(details), 6):
        lines = []
        for row_index, row in enumerate(details[index : index + 6], start=index):
            lines.append(
                f"<h3>{e(row['case_id'])} · {e(row['model'])} · {e(row['outcome'])} · "
                f"{e(row['score'])} · {e(row['episode_id'])}</h3>"
            )
            if pass_row := row.get("pass_explanation"):
                lines.append(
                    "<p>" + enterprise_pdf.pass_context(pass_row).removeprefix("<br>") + "</p>"
                )
            criteria = ", ".join(f"{k} {v}" for k, v in row["criteria"].items())
            lines.append(
                f"<p>{e(criteria or row['error_code'] or 'No verified rubric receipts')}</p>"
            )
            for t in row["traces"]:
                tools = ", ".join(f"{name} ×{n}" for name, n in t.get("counts", {}).items())
                lines.append(
                    f"<p>{e(t['source'])} attempt {e(t['try'])} · {e(t.get('call_count', len(t.get('calls', []))))} calls · "
                    f"{e(tools or t['status'])}</p>"
                )
            has_trajectory = any(
                trace["source"] == "sealed" and trace.get("calls") for trace in row["traces"]
            )
            if row.get("step_evidence"):
                lines.append("<h4>Reporting-only step evidence</h4>")
                for step in row["step_evidence"]:
                    checks = " · ".join(
                        f"{name}: {check['status'].replace('_', ' ')}"
                        + (
                            f" [{check['result_source'].replace('_', ' ')}]"
                            if "result_source" in check
                            else ""
                        )
                        + (f" [{check['finding'].replace('_', ' ')}]" if "finding" in check else "")
                        + (
                            f", source window verified ({check['input_window']['ledger_pages']} pages)"
                            if check.get("input_window")
                            else ""
                        )
                        + (f" ({check['count']}/{check['expected']})" if "count" in check else "")
                        + (
                            f", tool sequence {', '.join(map(str, check['sequences']))}"
                            if check["sequences"]
                            else ""
                        )
                        for name, check in step["checks"].items()
                    )
                    label = f"Step {step['step']}"
                    linked = e(label)
                    if has_trajectory and step.get("evidence_href"):
                        linked = f'<a href="#sealed-trajectory-{row_index}">{linked}</a>'
                    lines.append(f"<p>{linked} · {e(checks)}</p>")
            if row.get("reporting_verifiers"):
                lines.append("<h4>Reporting-only verifier receipts</h4>")
                for receipt in row["reporting_verifiers"]:
                    label = e(f"{receipt['step_id']} · {receipt['block_id']}")
                    if has_trajectory and receipt.get("evidence_href"):
                        label = f'<a href="#receipt-{e(receipt["receipt_sha256"])}">{label}</a>'
                    mode = (
                        " · Injected fixture label"
                        if receipt.get("provider_mode") == "injected_fixture"
                        else ""
                    )
                    lines.append(
                        f"<p>{label} · {e(receipt['status'].replace('_', ' '))} · {e(receipt['assessed'])} assessed{mode}</p>"
                    )
        parts.append(panel("Case evidence", "".join(lines)))
    for row_index, row in enumerate(details):
        for trace in row["traces"]:
            calls = trace.get("calls") or []
            for offset in range(0, len(calls), 24):
                title = f"{row['case_id']} · {row['model']} · {row['episode_id']}"
                has_evidence_link = any(
                    item.get("evidence_href")
                    for key in ("step_evidence", "reporting_verifiers")
                    for item in row.get(key, [])
                )
                anchor = (
                    f"sealed-trajectory-{row_index}"
                    if not offset and trace["source"] == "sealed" and has_evidence_link
                    else None
                )
                verifier_targets = (
                    "".join(
                        f'<p id="receipt-{e(item["receipt_sha256"])}">{e(item["block_id"])} · '
                        f"Tool sequence {e(', '.join(map(str, item['evidence_sequences'])))}</p>"
                        for item in row.get("reporting_verifiers", [])
                        if item.get("evidence_href")
                    )
                    if anchor
                    else ""
                )
                parts.append(
                    panel(
                        "Trajectory",
                        f"<p>{e(title)} · {e(trace['source'])} trace · try {e(trace['try'])}</p>"
                        + verifier_targets
                        + table(
                            ["Step", "Tool", "Outcome"],
                            [
                                [e(i), e(call["tool"]), e(call["outcome"])]
                                for i, call in enumerate(calls[offset : offset + 24], offset + 1)
                            ],
                        ),
                        anchor=anchor,
                    )
                )
    step_rows = []
    for row in details:
        label = f"{row['case_id']} · {row['model']} · {row['episode_id']}"
        for step in row.get("workflow_steps") or []:
            refs = (step.get("check"), step.get("ordering_check"))
            step_rows.append(
                [
                    e(label),
                    e(f"{step['label']} ({step['id']})"),
                    e(step["status"].replace("_", " ")),
                    e(
                        " · ".join(ref.get("block") or ref["criterion"] for ref in refs if ref)
                        or "—"
                    ),
                ]
            )
    for index in range(0, len(step_rows), 12):
        parts.append(
            panel(
                "SME workflow evidence",
                table(
                    ["Case attempt", "Step", "Status", "Receipt"],
                    step_rows[index : index + 12],
                ),
            )
        )
    return "".join(parts) + "</body></html>"
