import { Fragment, type ReactNode } from 'react';
import { isPassMeasure, PassEvidence, type ModelPassExplanations } from './PassEvidence';

type Model = { system_id: string; version: number; name: string };
type Point = {
  x: string | number;
  y: number;
  label?: string;
  size?: number;
  lower?: number;
  upper?: number;
  n?: number;
};
type Series = { id: string; label: string; points: Point[] };
type Threshold = { axis: 'x' | 'y' | 'cumulative'; value: number; label: string };
type Figure = {
  id: string;
  title: string;
  kind:
    | 'grouped_bar'
    | 'radar'
    | 'scatter'
    | 'pareto'
    | 'survival'
    | 'stacked_bar'
    | 'horizontal_bar'
    | 'bubble';
  status: 'measured' | 'unavailable' | 'not_run';
  reason?: string;
  series: Series[];
  thresholds?: Threshold[];
  r_squared?: number;
};
type Cell = {
  status: string;
  value?: number | string | null;
  reason?: string;
  numerator?: number;
  denominator?: number;
};

export type EnterprisePresentation = {
  schema_version: 'adi.enterprise-presentation.v1';
  models: Model[];
  executive: {
    k: number;
    pass_sla_pct: number;
    pvr_sla_pct: number;
    leaders: { system_id: string; pass_pct: number; pvr_pct: number | null }[];
    top_failure_causes: { code: string; label: string; count: number; share_pct: number }[];
    approval_notes: string[];
    execution_notes?: string[];
  };
  pillars: {
    id: string;
    title: string;
    rows: {
      id: string;
      label: string;
      unit: string;
      target?: string | number | null;
      cells: Record<string, Cell>;
    }[];
  }[];
  figures: Figure[];
  use_case_slices: {
    status: string;
    reason?: string;
    rows: {
      use_case: string;
      cases: number;
      capability?: string;
      leader?: string;
      pass_pct?: number;
      pvr_pct?: number;
      average_cost_usd?: number;
    }[];
  };
};

const ORDER = ['1', '2', '3', '4', '5', '6A', '6B', '7'];
const FIGURE_SECTIONS: Record<string, string> = {
  '1': '02 Task reliability and observed skills',
  '3': '03 Capability attribution and failure causes',
  '5': '04 Trajectory survival and governance risk',
  '7': '05 Economics and deployment thresholds',
};
const COLORS = ['#087264', '#2e67ab', '#a85513', '#7b4aae', '#9d3c55', '#4c667a'];
const LEFT = 70,
  RIGHT = 597,
  TOP = 33,
  BOTTOM = 254;
const GRID = '#c7d2db';
const AXES = '#586978';
const THRESHOLD = '#ab382e';

function value(value: number | string | null | undefined, unit = '') {
  if (value == null) return '—';
  if (typeof value === 'string') return value;
  return `${Number(value.toPrecision(5))}${unit && unit !== '%' ? ' ' : ''}${unit}`;
}

function Missing({ status, reason }: { status?: string; reason?: string }) {
  const labels: Record<string, string> = {
    not_run: 'Not run',
    available_in_provenance: 'Estimated in dry-run provenance',
  };
  return (
    <span>
      <strong>{labels[status ?? ''] ?? 'No qualifying evidence'}</strong>
      {reason && <small className="block">{reason}</small>}
    </span>
  );
}

function scale(values: number[], start: number, end: number) {
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values) || 1;
  return { low, high, at: (v: number) => start + ((v - low) * (end - start)) / (high - low) };
}

function ticks(low: number, high: number) {
  return Array.from({ length: 5 }, (_, i) => low + ((high - low) * i) / 4);
}

function label(raw: string | number, limit: number) {
  const text = String(raw);
  return text.length > limit ? text.slice(0, limit - 1) + '…' : text;
}

function color(index: number) {
  return COLORS[index % COLORS.length];
}
function points(coords: [number, number][]) {
  return coords.map((pair) => pair.join(',')).join(' ');
}
function stepPoints(coords: [number, number][]) {
  return coords.flatMap(([x, y], i): [number, number][] =>
    i
      ? [
          [x, coords[i - 1][1]],
          [x, y],
        ]
      : [[x, y]],
  );
}

function PlotText({
  x,
  y,
  align = 'middle',
  children,
}: {
  x: number;
  y: number;
  align?: 'start' | 'middle' | 'end';
  children: ReactNode;
}) {
  return (
    <text x={x} y={y} textAnchor={align} fontSize="11" fill="currentColor">
      {children}
    </text>
  );
}

function Radar({ series, keys }: { series: Series[]; keys: (string | number)[] }) {
  const position = (i: number, v: number): [number, number] => {
    const a = (2 * Math.PI * i) / keys.length;
    return [330 + v * 1.02 * Math.sin(a), 151 - v * 1.02 * Math.cos(a)];
  };
  return (
    <>
      {[25, 50, 75, 100].map((v) => (
        <polygon
          key={v}
          points={points(keys.map((_, i) => position(i, v)))}
          stroke={GRID}
          fill="none"
        />
      ))}
      {keys.map((key, i) => {
        const [x, y] = position(i, 122);
        return (
          <PlotText key={key} x={x} y={y}>
            {label(key, 28)}
          </PlotText>
        );
      })}
      {series.map((row, i) => {
        const marks = keys.flatMap((key, axis) => {
          const p = row.points.find((item) => item.x === key);
          return p ? [{ xy: position(axis, p.y), p }] : [];
        });
        return (
          <g key={row.id}>
            {marks.length === keys.length && keys.length >= 3 && (
              <polygon
                points={points(marks.map((m) => m.xy))}
                fill={color(i)}
                fillOpacity=".16"
                stroke={color(i)}
              />
            )}
            {marks.map(({ xy, p }) => (
              <circle key={p.x} cx={xy[0]} cy={xy[1]} r="3.5" fill={color(i)}>
                <title>{p.label ?? `${p.x} ${value(p.y, '%')}`}</title>
              </circle>
            ))}
          </g>
        );
      })}
    </>
  );
}

function Horizontal({
  series,
  keys,
  thresholds,
}: {
  series: Series[];
  keys: (string | number)[];
  thresholds: Threshold[];
}) {
  const start = LEFT + 38;
  const x = scale(
    [...series.flatMap((s) => s.points.map((p) => p.y)), ...thresholds.map((t) => t.value)],
    start,
    RIGHT,
  );
  const rowSize = (BOTTOM - TOP) / keys.length;
  const barSize = Math.min(23, rowSize / (series.length + 1));
  return (
    <>
      <line x1={start} y1={TOP} x2={start} y2={BOTTOM} stroke={AXES} />
      {keys.map((key, i) => {
        const y = TOP + rowSize * (i + 0.5);
        return (
          <g key={key}>
            <PlotText x={start - 7} y={y + 4} align="end">
              {label(key, 17)}
            </PlotText>
            {series.map((s, j) => {
              const p = s.points.find((item) => item.x === key);
              if (!p) return null;
              const center = y + (j - (series.length - 1) / 2) * barSize;
              return (
                <g key={s.id}>
                  <rect
                    x={start}
                    y={center - barSize / 2}
                    width={Math.max(0, x.at(p.y) - start)}
                    height={barSize * 0.83}
                    fill={color(j)}
                    rx="2"
                  />
                  <PlotText x={x.at(p.y) + 5} y={center + 3} align="start">
                    {value(p.y, '%')}
                  </PlotText>
                </g>
              );
            })}
          </g>
        );
      })}
      {thresholds.map((t) => (
        <g key={t.label}>
          <line
            x1={x.at(t.value)}
            y1={TOP}
            x2={x.at(t.value)}
            y2={BOTTOM}
            stroke={THRESHOLD}
            strokeDasharray="5 3"
          />
          <PlotText x={x.at(t.value)} y={BOTTOM + 19}>
            {t.label}
          </PlotText>
        </g>
      ))}
    </>
  );
}

function Cartesian({
  figure,
  series,
  keys,
  numeric,
}: {
  figure: Figure;
  series: Series[];
  keys: (string | number)[];
  numeric: boolean;
}) {
  const list = series.flatMap((s) => s.points);
  const thresholds = figure.thresholds ?? [];
  const pareto = figure.kind === 'pareto';
  const stacked = figure.kind === 'stacked_bar';
  const bars = series.filter((s) => s.id !== 'cumulative');
  const mainPoints = bars.flatMap((s) => s.points);
  const totals = stacked
    ? keys.map((key) => list.filter((p) => p.x === key).reduce((sum, p) => sum + p.y, 0))
    : [];
  const y = scale(
    [
      ...mainPoints.flatMap((p) => [p.y, p.lower, p.upper].filter((v): v is number => v != null)),
      ...thresholds.filter((t) => t.axis === 'y').map((t) => t.value),
      ...totals,
      ...(numeric ? [100] : []),
    ],
    BOTTOM,
    TOP,
  );
  const x = scale(
    [
      ...list.flatMap((p) => (typeof p.x === 'number' ? [p.x] : [])),
      ...thresholds.filter((t) => t.axis === 'x').map((t) => t.value),
    ],
    LEFT,
    RIGHT,
  );
  const dx = (RIGHT - LEFT) / Math.max(1, keys.length);
  const xy = (key: number | string) =>
    numeric ? x.at(Number(key)) : LEFT + (keys.indexOf(key) + 0.5) * dx;
  const barWidth = Math.min(35, (dx * 0.75) / (stacked ? 1 : Math.max(1, bars.length)));
  const cumulative = (v: number) => BOTTOM - ((BOTTOM - TOP) * v) / 100;
  const maxSize = Math.max(1, ...list.map((p) => p.size ?? 0));
  const xText = {
    scatter: 'Composite capability index',
    survival: 'Observed step',
    bubble: 'Cost per verified success (USD)',
  };
  return (
    <>
      <line x1={LEFT} y1={TOP} x2={LEFT} y2={BOTTOM} stroke={AXES} />
      <line x1={LEFT} y1={BOTTOM} x2={RIGHT} y2={BOTTOM} stroke={AXES} />
      {ticks(y.low, y.high).map((v, i) => (
        <g key={v}>
          <line x1={LEFT} y1={y.at(v)} x2={RIGHT} y2={y.at(v)} stroke={GRID} />
          <PlotText x={LEFT - 8} y={y.at(v) + 4} align="end">
            {value(v)}
          </PlotText>
          {pareto && (
            <PlotText x={RIGHT + 7} y={y.at(v) + 4} align="start">
              {i * 25}%
            </PlotText>
          )}
        </g>
      ))}
      {(numeric ? ticks(x.low, x.high) : keys).map((key) => (
        <PlotText key={key} x={xy(key)} y={BOTTOM + 18}>
          {numeric ? value(key) : label(key, Math.max(5, Math.floor(dx / 6)))}
        </PlotText>
      ))}
      {numeric && (
        <>
          <PlotText x={LEFT} y={TOP - 12} align="start">
            {figure.kind === 'survival' ? 'Still compliant (%)' : 'Pass^k (%)'}
          </PlotText>
          <PlotText x={(LEFT + RIGHT) / 2} y={BOTTOM + 35}>
            {xText[figure.kind as keyof typeof xText]}
          </PlotText>
        </>
      )}
      {series.map((s, i) => {
        const ordered = numeric
          ? [...s.points].sort((a, b) => Number(a.x) - Number(b.x))
          : s.points;
        const coords: [number, number][] = ordered.map((p) => [
          xy(p.x),
          s.id === 'cumulative' ? cumulative(p.y) : y.at(p.y),
        ]);
        const band =
          s.id === 'fit' && ordered.every((p) => p.lower != null && p.upper != null)
            ? [
                ...ordered.map((p): [number, number] => [xy(p.x), y.at(p.upper!)]),
                ...[...ordered].reverse().map((p): [number, number] => [xy(p.x), y.at(p.lower!)]),
              ]
            : [];
        const showTrend =
          ['fit', 'frontier', 'cumulative'].includes(s.id) || figure.kind === 'survival';
        return (
          <g key={s.id}>
            {band.length > 0 && <polygon points={points(band)} fill={color(i)} fillOpacity=".15" />}
            {showTrend && (
              <polyline
                points={points(figure.kind === 'survival' ? stepPoints(coords) : coords)}
                fill="none"
                stroke={color(i)}
                strokeWidth="2"
              />
            )}
            {ordered.map((p, j) => {
              if (s.id === 'fit' || s.id === 'frontier') return null;
              const [px, py] = coords[j];
              const hint = p.label ?? `${p.x} · ${value(p.y)}`;
              if (numeric || s.id === 'cumulative') {
                const radius =
                  figure.kind === 'bubble' && p.size != null
                    ? 3 + 10 * Math.sqrt(Math.max(0, p.size) / maxSize)
                    : 4;
                return (
                  <circle key={j} cx={px} cy={py} r={radius} fill={color(i)} fillOpacity=".78">
                    <title>{hint}</title>
                  </circle>
                );
              }
              const barStart = stacked
                ? bars
                    .slice(0, i)
                    .flatMap((earlier) => earlier.points)
                    .filter((part) => part.x === p.x)
                    .reduce((sum, part) => sum + part.y, 0)
                : 0;
              const upper = y.at(barStart + p.y);
              const lower = y.at(barStart);
              return (
                <rect
                  key={j}
                  x={px + (stacked ? -0.5 : i - bars.length / 2) * barWidth}
                  y={Math.min(upper, lower)}
                  width={Math.max(1, barWidth - 2)}
                  height={Math.abs(lower - upper)}
                  fill={color(i)}
                  rx="2"
                >
                  <title>{hint}</title>
                </rect>
              );
            })}
          </g>
        );
      })}
      {thresholds.map((t) => {
        const vertical = t.axis === 'x';
        const p = vertical
          ? x.at(t.value)
          : t.axis === 'cumulative'
            ? cumulative(t.value)
            : y.at(t.value);
        return (
          <g key={t.label}>
            <line
              x1={vertical ? p : LEFT}
              y1={vertical ? TOP : p}
              x2={vertical ? p : RIGHT}
              y2={vertical ? BOTTOM : p}
              stroke={THRESHOLD}
              strokeDasharray="5 3"
            />
            <PlotText
              x={vertical ? p : RIGHT - 4}
              y={vertical ? TOP - 7 : p - 5}
              align={vertical ? 'middle' : 'end'}
            >
              {t.label}
            </PlotText>
          </g>
        );
      })}
    </>
  );
}

function FigurePanel({
  figure,
  passExplanations,
  models = [],
}: {
  figure: Figure;
  passExplanations?: ModelPassExplanations;
  models?: Model[];
}) {
  const numeric = ['scatter', 'survival', 'bubble'].includes(figure.kind);
  const series = figure.series
    .map((s) => ({
      ...s,
      points: s.points.filter(
        (p) =>
          Number.isFinite(p.y) && (!numeric || (typeof p.x === 'number' && Number.isFinite(p.x))),
      ),
    }))
    .filter((s) => s.points.length);
  const keys = [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))];
  const measurable = figure.status === 'measured' && keys.length > 0;
  return (
    <section className="card">
      <h4>
        Figure {figure.id}. {figure.title}
      </h4>
      {!measurable ? (
        <Missing status={figure.status} reason={figure.reason} />
      ) : (
        <>
          <svg
            width="100%"
            viewBox="0 0 660 310"
            role="img"
            aria-label={figure.title}
            style={{ maxHeight: '25rem' }}
          >
            {figure.kind === 'radar' ? (
              <Radar series={series} keys={keys} />
            ) : figure.kind === 'horizontal_bar' ? (
              <Horizontal series={series} keys={keys} thresholds={figure.thresholds ?? []} />
            ) : (
              <Cartesian series={series} keys={keys} figure={figure} numeric={numeric} />
            )}
          </svg>
          <div className="row" aria-label="Chart legend">
            {series.map((s, i) => (
              <span key={s.id}>
                <span aria-hidden="true" style={{ color: color(i) }}>
                  ●{' '}
                </span>
                {s.label}
              </span>
            ))}
            {figure.r_squared != null && <span>R² {value(figure.r_squared)}</span>}
            {series.some((s) => s.id === 'fit' && s.points.some((p) => p.upper != null)) && (
              <span>95% confidence band</span>
            )}
            {figure.kind === 'bubble' && <span>Bubble size represents p95 latency</span>}
          </div>
          <details>
            <summary>Chart data</summary>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Series</th>
                    <th>Measure</th>
                    <th>Value</th>
                    <th>Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {series.flatMap((s) =>
                    s.points.map((p, i) => (
                      <tr key={s.id + '-' + i}>
                        <th scope="row">{s.label}</th>
                        <td>{p.label || p.x}</td>
                        <td>{value(p.y)}</td>
                        <td>
                          {p.lower != null && p.upper != null
                            ? `${value(p.lower)} to ${value(p.upper)}`
                            : p.size != null
                              ? `p95 ${value(p.size, 's')}`
                              : p.n != null
                                ? `n=${p.n}`
                                : '—'}
                        </td>
                      </tr>
                    )),
                  )}
                </tbody>
              </table>
            </div>
          </details>
        </>
      )}
      {passExplanations && ['1', '3', '7'].includes(figure.id) && (
        <ul aria-label="Case pass evidence by model">
          {models
            .filter((m) => passExplanations[m.system_id])
            .map((m) => (
              <li key={m.system_id}>
                {m.name}
                <PassEvidence model={passExplanations[m.system_id]} />
              </li>
            ))}
        </ul>
      )}
    </section>
  );
}

export function EnterpriseBenchmark({
  data,
  passExplanations,
}: {
  data: EnterprisePresentation;
  passExplanations?: ModelPassExplanations;
}) {
  const { executive, models, pillars, use_case_slices: slices } = data;
  const names = new Map(models.map((m) => [m.system_id, m.name]));
  return (
    <div aria-label="Enterprise benchmark">
      <section className="card">
        <h4>Executive summary</h4>
        <p>
          Pass SLA {value(executive.pass_sla_pct, '%')} · PVR SLA{' '}
          {value(executive.pvr_sla_pct, '%')}
        </p>
        {executive.leaders.length ? (
          <ul>
            {executive.leaders.map((r) => (
              <li key={r.system_id}>
                <strong>{names.get(r.system_id) ?? r.system_id}</strong> · Pass^{executive.k}{' '}
                {value(r.pass_pct, '%')} · PVR {value(r.pvr_pct, '%')}
                <PassEvidence model={passExplanations?.[r.system_id]} />
              </li>
            ))}
          </ul>
        ) : (
          <Missing reason="No qualifying repeated result" />
        )}
        {executive.top_failure_causes.length ? (
          <ul aria-label="Top graded failure causes">
            {executive.top_failure_causes.map((r) => (
              <li key={r.code}>
                {r.label} · {r.count} trajectories · {value(r.share_pct, '%')}
              </li>
            ))}
          </ul>
        ) : (
          <p>
            <Missing reason="No qualifying graded failure causes" />
          </p>
        )}
        {[...(executive.execution_notes ?? []), ...executive.approval_notes].map((note) => (
          <p key={note}>{note}</p>
        ))}
      </section>
      <section className="card">
        <h4>01 Unified scorecard</h4>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Measure</th>
                <th>Scale / target</th>
                {models.map((m) => (
                  <th key={m.system_id}>
                    {m.name} v{m.version}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {pillars.map((pillar) => (
                <Fragment key={pillar.id}>
                  <tr>
                    <th colSpan={models.length + 2}>{pillar.title}</th>
                  </tr>
                  {pillar.rows.map((row) => (
                    <tr key={row.id}>
                      <th scope="row">{row.label}</th>
                      <td>
                        {[row.unit, row.target].filter((x) => x != null && x !== '').join(' / ') ||
                          '—'}
                      </td>
                      {models.map((m) => {
                        const cell = row.cells[m.system_id];
                        return (
                          <td key={m.system_id}>
                            {cell?.value == null ? (
                              <Missing status={cell?.status} reason={cell?.reason} />
                            ) : (
                              <>
                                <strong>{value(cell.value, row.unit)}</strong>
                                {cell.denominator != null && cell.numerator != null && (
                                  <small className="block">
                                    {cell.numerator} / {cell.denominator}
                                  </small>
                                )}
                                {cell.reason && <small className="block">{cell.reason}</small>}
                                {isPassMeasure(row.id) && (
                                  <PassEvidence model={passExplanations?.[m.system_id]} />
                                )}
                              </>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {ORDER.map((id) => {
        const figure = data.figures.find((item) => item.id === id);
        return (
          <Fragment key={id}>
            {FIGURE_SECTIONS[id] && <h4>{FIGURE_SECTIONS[id]}</h4>}
            {figure ? (
              <FigurePanel figure={figure} models={models} passExplanations={passExplanations} />
            ) : (
              <section className="card">
                <h4>Figure {id}.</h4>
                <Missing />
              </section>
            )}
          </Fragment>
        );
      })}
      <UseCaseSlices
        slices={slices}
        models={models}
        attempts={executive.k}
        passExplanations={passExplanations}
      />
    </div>
  );
}

type Slices = EnterprisePresentation['use_case_slices'];

function UseCaseSlices({
  slices,
  models,
  attempts,
  passExplanations,
}: {
  slices: Slices;
  models: Model[];
  attempts: number;
  passExplanations?: ModelPassExplanations;
}) {
  const names = new Map(models.map((m) => [m.system_id, m.name]));
  return (
    <section className="card">
      <h4>Use-case comparison</h4>
      {slices.status !== 'measured' ? (
        <Missing status={slices.status} reason={slices.reason} />
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Use case</th>
                <th>Cases</th>
                <th>Primary capability</th>
                <th>Top model</th>
                <th>Pass^{attempts}</th>
                <th>PVR</th>
                <th>Average cost</th>
              </tr>
            </thead>
            <tbody>
              {slices.rows.map((row) => (
                <tr key={row.use_case}>
                  <th scope="row">{row.use_case}</th>
                  <td>{row.cases}</td>
                  <td>{value(row.capability)}</td>
                  <td>{value(names.get(row.leader ?? '') ?? row.leader)}</td>
                  <td>
                    {value(row.pass_pct, '%')}
                    {row.use_case === 'AML UC1' && row.leader && (
                      <PassEvidence model={passExplanations?.[row.leader]} />
                    )}
                  </td>
                  <td>{value(row.pvr_pct, '%')}</td>
                  <td>{value(row.average_cost_usd, 'USD')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export type PilotRollupReceipt = {
  view: {
    schema_version: 'adi.pilot-rollup.v1';
    synthetic_control: boolean;
    attempts: number;
    models: Model[];
    sources: { run_id: string; manifest_sha256: string; view_sha256: string }[];
    use_case_slices: Slices;
    figures: Figure[];
  };
  view_sha256: string;
};

export function EnterprisePilotComparison({ receipt }: { receipt: PilotRollupReceipt }) {
  const { view } = receipt;
  return (
    <div aria-label="Pilot comparison">
      {view.synthetic_control && <p className="banner">Scripted fixture evidence</p>}
      {view.figures.map((figure) => (
        <FigurePanel key={figure.id} figure={figure} />
      ))}
      <UseCaseSlices slices={view.use_case_slices} models={view.models} attempts={view.attempts} />
      <details>
        <summary>Comparison sources and view hash</summary>
        <p>
          View <code>{receipt.view_sha256}</code>
        </p>
        <ul>
          {view.sources.map((source) => (
            <li key={source.run_id}>
              {source.run_id} · manifest <code>{source.manifest_sha256}</code> · view{' '}
              <code>{source.view_sha256}</code>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
