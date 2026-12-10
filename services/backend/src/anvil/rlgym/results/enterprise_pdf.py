"""Print the evidence-backed benchmark view without recomputing its measures."""

from math import cos, isfinite, pi, sin, sqrt

from anvil.rlgym.results.pdf import COLORS, e, table

CSS = """
section.enterprise-flow { break-before: auto; break-inside: avoid; margin-top: 16px; }
.enterprise-plot { break-inside: avoid; display: block; width: 100%; max-width: 690px; height: auto; margin: 8px 0; }
.enterprise-plot text { font-size: 10px; fill: #364c5f; }
.enterprise-plot .axis { stroke: #92a2ad; stroke-width: 1; }
.enterprise-plot .grid { stroke: #dbe4e9; stroke-width: 1; }
.enterprise-plot .threshold { stroke: #ad3b30; stroke-width: 1.4; stroke-dasharray: 5 3; }
.enterprise-plot .trend { fill: none; stroke-width: 2; }
.enterprise-legend { margin: 5px 0 9px; line-height: 1.55; }
.enterprise-legend span { margin-right: 12px; }
.enterprise-scorecard { table-layout: fixed; }
.enterprise-scorecard th:first-child { width: 27%; }
.enterprise-scorecard th:nth-child(2) { width: 16%; }
.enterprise-scorecard td { overflow-wrap: anywhere; }
.enterprise-scorecard .pillar td { background: #e9f4f0; font-weight: 700; }
"""

FIGURES = ("1", "2", "3", "4", "5", "6A", "6B", "7")
FIGURE_SECTIONS = {
    "1": "02 Task reliability and observed skills",
    "3": "03 Capability attribution and failure causes",
    "5": "04 Trajectory survival and governance risk",
    "7": "05 Economics and deployment thresholds",
}
WIDTH, HEIGHT = 640, 296
LEFT, RIGHT, TOP, BOTTOM = 64, 580, 30, 238


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _format(value, unit=""):
    if not _number(value):
        return e(value)
    separator = " " if unit and unit != "%" else ""
    return e(f"{value:.5g}{separator}{unit}")


def _status(data):
    label = {
        "not_run": "Not run",
        "available_in_provenance": "Estimated in dry-run provenance",
    }.get(data.get("status"), "No qualifying evidence")
    reason = data.get("reason")
    return f'<div class="note"><strong>{label}</strong>{f" <span>{e(reason)}</span>" if reason else ""}</div>'


def _axis_text(x, y, value, anchor="middle"):
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}">{e(value)}</text>'


def _line(x1, y1, x2, y2, style="axis"):
    return f'<line class="{style}" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"/>'


def _point(x, y, value, color, radius=4):
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{radius:.1f}" fill="{color}" fill-opacity=".78"><title>{e(value)}</title></circle>'


def _rect(x, y, width, height, color, label):
    return (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}" rx="1" fill="{color}">'
        f"<title>{e(label)}</title></rect>"
    )


def _points(points):
    return " ".join(f"{x:.1f},{y:.1f}" for x, y in points)


def _trend(points, color):
    return f'<polyline class="trend" points="{_points(points)}" stroke="{color}"/>'


def _band(points, color):
    return f'<polygon points="{_points(points)}" fill="{color}" fill-opacity=".16"/>'


def _domain(values):
    low = min(0, *values)
    high = max(0, *values)
    return low, high if high > low else low + 1


def _scale(low, high, start, end):
    return lambda value: start + (end - start) * (value - low) / (high - low)


def _short(value, limit=19):
    value = str(value)
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _svg(title, parts):
    label = e(title)
    return (
        f'<svg class="enterprise-plot" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="{label}" '
        f'xmlns="http://www.w3.org/2000/svg"><title>{label}</title>{"".join(parts)}</svg>'
    )


def _axes(lo, hi, y_scale, *, right_axis=False):
    parts = [_line(LEFT, TOP, LEFT, BOTTOM), _line(LEFT, BOTTOM, RIGHT, BOTTOM)]
    for index in range(5):
        value = lo + (hi - lo) * index / 4
        y = y_scale(value)
        parts.extend(
            (_line(LEFT, y, RIGHT, y, "grid"), _axis_text(LEFT - 9, y + 3, f"{value:.4g}", "end"))
        )
        if right_axis:
            parts.append(_axis_text(RIGHT + 8, y + 3, f"{index * 25}%", "start"))
    return parts


def _radar(series, categories):
    cx, cy, radius = WIDTH / 2, HEIGHT / 2, 100
    turns = {key: 2 * pi * i / len(categories) for i, key in enumerate(categories)}

    def position(key, value):
        angle = turns[key]
        return cx + sin(angle) * radius * value / 100, cy - cos(angle) * radius * value / 100

    parts = [
        f'<polygon class="grid" points="{_points(position(key, tick) for key in categories)}" fill="none"/>'
        for tick in (25, 50, 75, 100)
    ]
    for key in categories:
        x, y = position(key, 121)
        parts.append(_axis_text(x, y, _short(key, 27)))
    for _, color, points in series:
        by_axis = {p["x"]: p["y"] for p in points}
        observed = [position(key, by_axis[key]) for key in categories if key in by_axis]
        if len(by_axis) == len(categories) >= 3:
            parts.extend((_band(observed, color), _trend([*observed, observed[0]], color)))
        parts.extend(
            _point(*position(key, value), f"{key} {value}%", color)
            for key, value in by_axis.items()
        )
    return parts


def _horizontal(series, categories, thresholds):
    width = max(RIGHT - LEFT - 34, 1)
    start = LEFT + 34
    scale_max = max(
        1, *(p["y"] for _, _, pts in series for p in pts), *(t["value"] for t in thresholds)
    )
    per_group = (BOTTOM - TOP) / len(categories)
    thickness = min(22, per_group / (len(series) + 1))
    bars = []
    for j, key in enumerate(categories):
        y = TOP + per_group * (j + 0.5)
        bars.append(_axis_text(start - 8, y + 3, _short(key, 20), "end"))
        for i, (_, color, pts) in enumerate(series):
            point = next((p for p in pts if p["x"] == key), None)
            if point is None:
                continue
            size = width * point["y"] / scale_max
            origin = y + thickness * (i - len(series) / 2)
            bars.append(
                _rect(start, origin, size, thickness - 2, color, f"{key} {point['y']:.4g}%")
            )
            bars.append(
                _axis_text(
                    start + size + 5, origin + thickness * 0.72, f"{point['y']:.4g}%", "start"
                )
            )
    for threshold in thresholds:
        x = start + width * threshold["value"] / scale_max
        bars.extend(
            (
                _line(x, TOP - 8, x, BOTTOM, "threshold"),
                _axis_text(x, BOTTOM + 15, _short(threshold["label"], 28)),
            )
        )
    return [_line(start, TOP, start, BOTTOM), *bars]


def _bars(kind, series, categories, thresholds):
    lower, upper = _domain(
        [p["y"] for sid, _, pts in series if sid != "cumulative" for p in pts]
        + [t["value"] for t in thresholds if t["axis"] == "y"]
    )
    if kind == "stacked_bar":
        upper = max(
            upper,
            *(
                sum(p["y"] for _, _, pts in series for p in pts if p["x"] == key)
                for key in categories
            ),
        )
    y_scale = _scale(lower, upper, BOTTOM, TOP)
    cumulative = _scale(0, 100, BOTTOM, TOP)
    step = (RIGHT - LEFT) / len(categories)
    x_by_category = {key: LEFT + (i + 0.5) * step for i, key in enumerate(categories)}
    parts = _axes(lower, upper, y_scale, right_axis=kind == "pareto")
    if kind == "pareto":
        parts.append(_axis_text(RIGHT - 2, TOP - 12, "Cumulative share", "end"))
    for key, x in x_by_category.items():
        label = _short(key, max(5, min(20, int(step / 5.5))))
        parts.append(_axis_text(x, BOTTOM + 14, label))
    bars = [(sid, color, pts) for sid, color, pts in series if sid != "cumulative"]
    thickness = min(34, step * 0.75 / max(1, len(bars)))
    totals = dict.fromkeys(categories, 0)
    for i, (_, color, points) in enumerate(bars):
        for point in points:
            key, value = point["x"], point["y"]
            x, base = x_by_category[key], 0
            if kind == "stacked_bar":
                base = totals[key]
                totals[key] += value
                x -= thickness / 2
            else:
                x += thickness * (i - len(bars) / 2)
            u, v = y_scale(base), y_scale(base + value)
            parts.append(
                _rect(x, min(u, v), max(1, thickness - 2), abs(u - v), color, f"{key} {value:g}")
            )
    for sid, color, points in series:
        if sid == "cumulative":
            trend = [(x_by_category[p["x"]], cumulative(p["y"])) for p in points]
            parts.append(_trend(trend, color))
            parts.extend(
                _point(x, y, f"{p['y']:g}%", color, 3)
                for (x, y), p in zip(trend, points, strict=True)
            )
    for t in thresholds:
        scale = cumulative if t["axis"] == "cumulative" else y_scale
        y = scale(t["value"])
        parts.extend(
            (
                _line(LEFT, y, RIGHT, y, "threshold"),
                _axis_text(RIGHT - 5, y - 5, _short(t["label"], 29), "end"),
            )
        )
    return parts


def _numeric_chart(kind, series, thresholds, units):
    all_points = [p for _, _, pts in series for p in pts]
    lo_x, hi_x = _domain(
        [p["x"] for p in all_points] + [t["value"] for t in thresholds if t["axis"] == "x"]
    )
    y_values = [
        p[key] for p in all_points for key in ("y", "lower", "upper") if _number(p.get(key))
    ]
    lo_y, hi_y = _domain(
        y_values
        + [t["value"] for t in thresholds if t["axis"] == "y"]
        + ([100] if kind in ("survival", "scatter", "bubble") else [])
    )
    sx = _scale(lo_x, hi_x, LEFT, RIGHT)
    sy = _scale(lo_y, hi_y, BOTTOM, TOP)
    parts = _axes(lo_y, hi_y, sy)
    for index in range(5):
        value = lo_x + (hi_x - lo_x) * index / 4
        x = sx(value)
        parts.extend((_line(x, BOTTOM, x, BOTTOM + 4), _axis_text(x, BOTTOM + 15, f"{value:.4g}")))
    parts.extend(
        (
            _axis_text(LEFT, TOP - 10, units[1], "start"),
            _axis_text((LEFT + RIGHT) / 2, BOTTOM + 32, units[0]),
        )
    )
    max_size = max([1, *(p.get("size", 0) for p in all_points if _number(p.get("size")))])
    for sid, color, points in series:
        continuous = sid in ("fit", "frontier") or kind == "survival"
        if continuous:
            points = sorted(points, key=lambda p: p["x"])
        if (
            sid == "fit"
            and points
            and all(_number(p.get("lower")) and _number(p.get("upper")) for p in points)
        ):
            band = [(sx(p["x"]), sy(p["upper"])) for p in points]
            band.extend((sx(p["x"]), sy(p["lower"])) for p in reversed(points))
            parts.append(_band(band, color))
        observed = [(sx(p["x"]), sy(p["y"])) for p in points]
        if continuous and observed:
            if kind == "survival":
                steps = [observed[0]]
                for (x0, y0), (x1, y1) in zip(observed, observed[1:]):
                    steps.extend(((x1, y0), (x1, y1)))
                observed = steps
            parts.append(_trend(observed, color))
        if sid not in ("fit", "frontier"):
            for p in points:
                size = p.get("size")
                radius = (
                    3 + 10 * sqrt(max(0, size) / max_size)
                    if kind == "bubble" and _number(size)
                    else 4
                )
                label = p.get("label") or f"{p['x']:g}, {p['y']:g}"
                parts.append(_point(sx(p["x"]), sy(p["y"]), label, color, radius))
    for t in thresholds:
        if t["axis"] == "x":
            x = sx(t["value"])
            parts.extend(
                (
                    _line(x, TOP, x, BOTTOM, "threshold"),
                    _axis_text(x, TOP - 6, _short(t["label"], 29)),
                )
            )
        else:
            y = sy(t["value"])
            parts.extend(
                (
                    _line(LEFT, y, RIGHT, y, "threshold"),
                    _axis_text(RIGHT - 5, y - 5, _short(t["label"], 29), "end"),
                )
            )
    return parts


def _figure(data):
    if data.get("status") != "measured":
        return _status(data)
    kind = data["kind"]
    numeric = kind in ("scatter", "survival", "bubble")
    series = [
        (
            s["id"],
            COLORS[i % len(COLORS)],
            [
                p
                for p in s["points"]
                if _number(p.get("y"))
                and (_number(p.get("x")) if numeric else isinstance(p.get("x"), (str, int, float)))
            ],
        )
        for i, s in enumerate(data["series"])
    ]
    series = [(sid, color, points) for sid, color, points in series if points]
    if not series:
        return _status({"reason": "No plotted observations"})
    categories = list(dict.fromkeys(p["x"] for _, _, pts in series for p in pts))
    thresholds = [t for t in data.get("thresholds", []) if _number(t.get("value"))]
    if kind == "radar":
        parts = _radar(series, categories)
    elif kind == "horizontal_bar":
        parts = _horizontal(series, categories, thresholds)
    elif numeric:
        units = {
            "scatter": ("Composite capability index", "Pass^k (%)"),
            "survival": ("Observed step", "Still compliant (%)"),
            "bubble": ("Cost per verified success (USD)", "Pass^k (%)"),
        }
        parts = _numeric_chart(kind, series, thresholds, units[kind])
    else:
        parts = _bars(kind, series, categories, thresholds)
    labels = {s["id"]: s["label"] for s in data["series"]}
    legend = "".join(
        f'<span style="color:{color}">■ {e(labels[sid])}</span>' for sid, color, _ in series
    )
    stats = (
        f" <span>R² {_format(data['r_squared'])}</span>" if _number(data.get("r_squared")) else ""
    )
    if any(
        sid == "fit" and any(_number(p.get("upper")) for p in points) for sid, _, points in series
    ):
        stats += " <span>95% confidence band</span>"
    if kind == "bubble":
        stats += " <span>Bubble size represents p95 latency</span>"
    return _svg(data["title"], parts) + f'<div class="enterprise-legend">{legend}{stats}</div>'


def _completion_context(evidence, aggregate):
    if aggregate:
        if (counts := evidence.get("completion")) is None:
            return ""
        terms = (
            f"Case solved {counts['case_solved']}/{counts['scored']} · "
            f"Own plan carried through {counts['plan_carried']}/{counts['scored']}",
            f"Both {counts['both']} · Solved only {counts['solved_only']} · "
            f"Plan only {counts['plan_only']} · Neither {counts['neither']}"
            + (
                f" · Evidence unavailable {counts['incomplete_evidence']}"
                if counts["incomplete_evidence"] else ""
            ),
        )
    elif "case_solved" in evidence:
        labels = {True: "Yes", False: "No", None: "Evidence unavailable"}
        terms = (
            f"Case solved {labels[evidence['case_solved']]} · "
            f"Own plan carried through {labels[evidence['plan_carried']]}",
        )
    else:
        return ""
    return "".join(f"<br><small>{e(term)}</small>" for term in terms)


def pass_context(evidence, *, aggregate=False):
    if not evidence:
        return ""
    total = evidence["checks_total"]
    count = (
        f"{e(evidence['checks_passed'])} of {e(total)} checks passed"
        if total
        else "Check counts unavailable"
    )
    if aggregate and total:
        count += " across scored cases"
    reasons = evidence["reasons"]
    if aggregate:
        reasons = [f"{e(reason['reason'])} ({e(reason['count'])})" for reason in reasons]
    else:
        reasons = [e(reason) for reason in reasons]
    return f"<br><small>{count}</small>" + _completion_context(evidence, aggregate) + (
        f"<br><small>{' · '.join(reasons)}</small>" if reasons else ""
    )


_PASS_MEASURES = {"E01", "E02"}


def _scorecard(data, explanations):
    models = data["models"]
    headers = ["Measure", "Scale / target", *[f"{m['name']} v{m['version']}" for m in models]]
    head = "".join(f"<th scope='col'>{e(label)}</th>" for label in headers)
    result = [f'<table class="enterprise-scorecard"><thead><tr>{head}</tr></thead><tbody>']
    for pillar in data["pillars"]:
        result.append(
            f'<tr class="pillar"><td colspan="{len(headers)}">{e(pillar["title"])}</td></tr>'
        )
        for row in pillar["rows"]:
            unit, target = row.get("unit", ""), row.get("target")
            label = " / ".join(str(v) for v in (unit, target) if v)
            cols = [e(row["label"]), e(label or "—")]
            for model in models:
                cell = row["cells"].get(model["system_id"], {})
                value = cell.get("value")
                if value is None:
                    cols.append(_status(cell))
                    continue
                entry = _format(value, unit)
                if cell.get("denominator") is not None and cell.get("numerator") is not None:
                    entry += f"<br><small>{_format(cell['numerator'])} / {_format(cell['denominator'])}</small>"
                if reason := cell.get("reason"):
                    entry += f"<br><small>{e(reason)}</small>"
                if row["id"] in _PASS_MEASURES or row["id"].startswith("pass_all_"):
                    entry += pass_context(explanations.get(model["system_id"]), aggregate=True)
                cols.append(entry)
            result.append("<tr>" + "".join(f"<td>{col}</td>" for col in cols) + "</tr>")
    return "".join(result) + "</tbody></table>"


def _executive(data, names, base, explanations):
    rows = data["leaders"]
    content = base
    if rows:
        content += table(
            ["Leading model", f"Pass^{data['k']} (%)", "PVR (%)"],
            [
                [
                    e(names.get(r["system_id"], r["system_id"])),
                    _format(r["pass_pct"], "%")
                    + pass_context(explanations.get(r["system_id"]), aggregate=True),
                    _format(r.get("pvr_pct"), "%"),
                ]
                for r in rows
            ],
        )
    else:
        content += _status({"reason": "No qualifying repeated model result"})
    content += f"<p>Pass SLA {_format(data['pass_sla_pct'], '%')} · PVR SLA {_format(data['pvr_sla_pct'], '%')}</p>"
    top = data["top_failure_causes"][:2]
    if top:
        content += table(
            ["Top graded failure cause", "Trajectories", "Share"],
            [[e(r["label"]), _format(r["count"]), _format(r["share_pct"], "%")] for r in top],
        )
    else:
        content += _status({"reason": "No qualifying graded failure causes"})
    notes = [*data.get("execution_notes", []), *data.get("approval_notes", [])]
    return content + "".join(f'<p class="note">{e(note)}</p>' for note in notes)


def _slices(data, names, k, explanations):
    if data.get("status") != "measured":
        return _status(data)
    return table(
        [
            "Use case",
            "Cases",
            "Primary capability",
            "Top model",
            f"Pass^{k}",
            "PVR",
            "Average cost",
        ],
        [
            [
                e(row["use_case"]),
                _format(row["cases"]),
                e(row.get("capability")),
                e(names.get(row.get("leader"), row.get("leader"))),
                _format(row.get("pass_pct"), "%")
                + pass_context(
                    explanations.get(row.get("leader"))
                    if row.get("use_case") == "AML UC1"
                    else None,
                    aggregate=True,
                ),
                _format(row.get("pvr_pct"), "%"),
                _format(row.get("average_cost_usd"), "USD"),
            ]
            for row in data["rows"]
        ],
    )


def panels(presentation, base, range_table="", explanations=None):
    """Return panels in the presentation order, before the existing evidence appendices."""
    data = presentation
    explanations = explanations or {}
    names = {m["system_id"]: m["name"] for m in data["models"]}
    figures = {f["id"]: f for f in data["figures"]}
    yield "Executive summary", _executive(data["executive"], names, base, explanations)
    yield "01 Unified scorecard", _scorecard(data, explanations)
    for figure_id in FIGURES:
        figure = figures.get(figure_id)
        section = FIGURE_SECTIONS.get(figure_id)
        title = f"Figure {figure_id}." + (f" {figure['title']}" if figure else "")
        body = _figure(figure) if figure else _status({})
        if figure_id == "1":
            body += range_table
        if figure_id in {"1", "3", "7"} and explanations:
            body += table(
                ["Model", "Case pass evidence"],
                [
                    [
                        e(name),
                        pass_context(explanations[system_id], aggregate=True).removeprefix("<br>"),
                    ]
                    for system_id, name in names.items()
                    if system_id in explanations
                ],
            )
        if section:
            yield section, f"<h3>{e(title)}</h3>" + body
        else:
            yield title, body
    yield (
        "Use-case comparison",
        _slices(data["use_case_slices"], names, data["executive"]["k"], explanations),
    )
