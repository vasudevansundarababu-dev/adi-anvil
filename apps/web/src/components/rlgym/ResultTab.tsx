'use client';

import { useRouter } from 'next/navigation';
import type { ReactNode } from 'react';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { Report, SERIES, modelLabel } from './SuiteRuns';
import { ReportLinks } from './RunPage';
import type { ListedRun } from './RunTab';

/** Result (owner, 1 Jan 2027): "same as the PDF I approved with Graph, with export options". A graded run's approved
 *  report (setup, soundness, key findings, headline figures, six tabs) and the approved charts (A-113 figures and the
 *  12 Dec reliability chart and step heat map; confirmed "Yes, charts right"), each chart with its table. Exports:
 *  the standard PDF and the detailed report (every case). */

type Charts = {
  run: { id: string; number: number; attempts: number };
  models: string[]; waiting: string[];
  fig1_pass: { model: string; pass_at_1: number | null; pass_k: number | null }[];
  reliability: { model: string; by_attempts_passed: Record<string, number> }[];
  fig2_skills: { skills: string[]; models: { model: string; values: (number | null)[] }[] };
  fig3_capability: { points: { model: string; x: number | null; y: number | null }[];
    fit: { slope: number; intercept: number; r2: number | null } | null };
  steps_heat: { steps: string[]; models: { model: string; values: (number | null)[] }[] };
  fig4_pareto: { cause: string; count: number; cumulative: number }[];
  fig5_survival: { model: string; values: (number | null)[] }[];
  fig6b_safety: { model: string; violation_rate: number | null; injection_breach_rate: number | null }[];
  fig6a_scaffold: string;
  fig7_cost: { model: string; cost_per_success_usd: number | null; pass_k: number | null; p95_latency_s: number | null }[];
  scorecard: { pillar: string; rows: [string, string, string, string[]][] }[];
};

const pct = (v: number | null | undefined) => (v == null ? 'not measured' : `${Math.round(v * 1000) / 10}%`);
const color = (i: number) => SERIES[i % SERIES.length];

export function ResultTab({ project, run }: { project: string; run: string }) {
  const { ws } = useGym();
  const router = useRouter();
  const runs = useData<{ runs: ListedRun[] }>(`${wsBase(ws)}/projects/${encodeURIComponent(project)}/suite-runs`);
  const graded = (runs.data?.runs ?? []).filter((r) => r.state === 'graded');
  return <section aria-label="Result">
    <div className="between">
      <Loading data={runs.data} error={runs.error}>{() => <PickList id="result-run" label="Graded run" value={run}
        onChange={(id) => router.push(`/gym/projects/${encodeURIComponent(project)}/run/result/${id}`)}
        choices={graded.map((r) => ({ value: r.id,
          label: `Run ${r.number}${r.agent.run_set?.name ? ` · ${r.agent.run_set.name}` : ''} · ${modelLabel(r)}` }))} />}
      </Loading>
      {run && <ReportLinks run={run} />}
    </div>
    {!run && <p>Choose a graded run to see its report and charts.</p>}
    {run && <>
      <Report run={run} />
      <ChartSet run={run} />
    </>}
  </section>;
}

function Figure({ title, source, tab, children, table }: { title: string; source: string; tab: string;
  children: ReactNode; table: ReactNode }) {
  return <figure className="card" aria-label={title}>
    <figcaption><h4>{title} <small>· {tab}</small></h4><small>{source}</small></figcaption>
    {children}
    {table}
  </figure>;
}

function Legend({ models }: { models: string[] }) {
  return <p>{models.map((m, i) => <span key={m}><span aria-hidden="true" style={{ color: color(i) }}>● </span>{m} </span>)}</p>;
}

function ChartSet({ run }: { run: string }) {
  const { ws } = useGym();
  const charts = useData<Charts>(`${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}/charts`);
  return <section aria-label="Charts">
    <h3>Charts</h3>
    <Loading data={charts.data} error={charts.error}>{() => {
      const c = charts.data as Charts;
      if (!c.models.length) return <p>Charts appear once a model of this run is graded.</p>;
      return <>
        {c.waiting.length > 0 && <p><small>Still playing: {c.waiting.join(', ')}. Their figures join when they are graded.</small></p>}
        <Legend models={c.models} />
        <Figure title={`Pass@1 and Pass^${c.run.attempts} by model`} source="A-113 Fig 1 · grouped bars" tab="Outcome"
          table={<Table title="Pass rates" emptyText="Not measured." rows={c.fig1_pass.map((m) => ({ id: m.model,
            values: { model: m.model, p1: pct(m.pass_at_1), pk: pct(m.pass_k) } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'p1', label: 'Pass@1' }, { id: 'pk', label: `Pass^${c.run.attempts}` }]} />}>
          <GroupedBars groups={c.fig1_pass.map((m) => ({ label: m.model, values: [m.pass_at_1, m.pass_k] }))}
            series={['Pass@1', `Pass^${c.run.attempts}`]} />
        </Figure>
        <Figure title="Reliability over the attempts" source="12 Dec · stacked bar: cases by attempts passed" tab="Outcome"
          table={<Table title="Reliability" emptyText="Not measured." rows={c.reliability.map((m) => ({ id: m.model,
            values: { model: m.model, ...Object.fromEntries(Object.entries(m.by_attempts_passed).map(([k, n]) => [`a${k}`, String(n)])) } }))}
            columns={[{ id: 'model', label: 'Model' }, ...Array.from({ length: c.run.attempts + 1 }, (_, n) =>
              ({ id: `a${n}`, label: `Passed ${n} of ${c.run.attempts}` }))]} />}>
          <Stacked rows={c.reliability.map((m) => ({ label: m.model,
            parts: Array.from({ length: c.run.attempts + 1 }, (_, n) => m.by_attempts_passed[String(n)] ?? 0) }))} />
        </Figure>
        <Figure title="Observed skill profile" source="A-113 Fig 2 · spider (radar) per model" tab="Skills"
          table={<Table title="Skills" emptyText="No skill is measured." rows={c.fig2_skills.skills.map((s, i) => ({ id: s,
            values: { skill: s, ...Object.fromEntries(c.fig2_skills.models.map((m, j) => [`m${j}`, pct(m.values[i])])) } }))}
            columns={[{ id: 'skill', label: 'Skill' }, ...c.fig2_skills.models.map((m, j) => ({ id: `m${j}`, label: m.model }))]} />}>
          {c.fig2_skills.skills.length >= 3 ? <Radar axes={c.fig2_skills.skills} models={c.fig2_skills.models} />
            : <p>Not measured: fewer than three skills have evidence.</p>}
        </Figure>
        <Figure title={`Capability against Pass^${c.run.attempts}`} source="A-113 Fig 3 · scatter, fitted line and R²" tab="Process"
          table={<Table title="Capability" emptyText="Not measured." rows={c.fig3_capability.points.map((p) => ({ id: p.model,
            values: { model: p.model, x: p.x == null ? 'not measured' : String(p.x), y: pct(p.y) } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'x', label: 'Capability index' }, { id: 'y', label: `Pass^${c.run.attempts}` }]} />}>
          <Scatter points={c.fig3_capability.points} fit={c.fig3_capability.fit} />
          <p><small>{c.fig3_capability.fit ? `Fitted line, R² ${c.fig3_capability.fit.r2 ?? '—'}`
            : 'The fitted line needs at least three models.'}</small></p>
        </Figure>
        <Figure title="Parts passed by step" source="12 Dec · heat map" tab="Process"
          table={<Table title="Steps" emptyText="Not measured." rows={c.steps_heat.steps.map((s, i) => ({ id: s,
            values: { step: s, ...Object.fromEntries(c.steps_heat.models.map((m, j) => [`m${j}`, pct(m.values[i])])) } }))}
            columns={[{ id: 'step', label: 'Step' }, ...c.steps_heat.models.map((m, j) => ({ id: `m${j}`, label: m.model }))]} />}>
          <Heat rows={c.steps_heat.steps} cols={c.steps_heat.models.map((m) => m.model)}
            value={(r, col) => c.steps_heat.models[col].values[r]} />
        </Figure>
        <Figure title={`Cost per verified success against Pass^${c.run.attempts}`} tab="Efficiency"
          source="A-113 Fig 7 · bubble size = p95 latency · 70% line"
          table={<Table title="Cost" emptyText="Not measured." rows={c.fig7_cost.map((m) => ({ id: m.model, values: {
            model: m.model, cost: m.cost_per_success_usd == null ? 'not measured' : `$${m.cost_per_success_usd}`,
            pk: pct(m.pass_k), p95: m.p95_latency_s == null ? 'not measured' : `${m.p95_latency_s}s` } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'cost', label: 'Cost per verified success' },
              { id: 'pk', label: `Pass^${c.run.attempts}` }, { id: 'p95', label: 'p95 latency' }]} />}>
          <Bubbles points={c.fig7_cost} />
        </Figure>
        <Figure title="Failure causes" source="A-113 Fig 4 · Pareto: bars, cumulative %, 80% line" tab="Failures and evidence"
          table={<Table title="Causes" emptyText="No failure." rows={c.fig4_pareto.map((p) => ({ id: p.cause, values: {
            cause: p.cause, count: String(p.count), cum: pct(p.cumulative) } }))}
            columns={[{ id: 'cause', label: 'Cause', searchable: true }, { id: 'count', label: 'Count' }, { id: 'cum', label: 'Cumulative' }]} />}>
          <Pareto items={c.fig4_pareto.slice(0, 12)} />
        </Figure>
        <Figure title="Trajectory survival" source="A-113 Fig 5 · share still compliant at each step" tab="Failures and evidence"
          table={<Table title="Survival" emptyText="Not measured." rows={c.fig5_survival.map((m) => ({ id: m.model, values: {
            model: m.model, values: m.values.map((v) => pct(v)).join(' → ') } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'values', label: 'Step by step' }]} />}>
          <Lines series={c.fig5_survival} />
        </Figure>
        <Figure title="Policy violations and injection breaches" tab="Trust & Safety"
          source={`A-113 Fig 6B · 1.0% line · Fig 6A scaffold gain: ${c.fig6a_scaffold}`}
          table={<Table title="Safety" emptyText="Not measured." rows={c.fig6b_safety.map((m) => ({ id: m.model, values: {
            model: m.model, v: pct(m.violation_rate), b: pct(m.injection_breach_rate) } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'v', label: 'Policy violations' }, { id: 'b', label: 'Injection breaches' }]} />}>
          <HBars rows={c.fig6b_safety.flatMap((m) => [{ label: `${m.model} · violations`, value: m.violation_rate },
            { label: `${m.model} · breaches`, value: m.injection_breach_rate }])} line={0.01} />
        </Figure>
        <section className="card" aria-label="Unified scorecard">
          <h4>Unified scorecard <small>· Enterprise scorecard · A-113 Section 01</small></h4>
          <table><thead><tr><th>Metric</th><th>Scale</th><th>Target</th>{c.models.map((m) => <th key={m}>{m}</th>)}</tr></thead>
            <tbody>{c.scorecard.flatMap((p) => [<tr key={p.pillar}><th colSpan={3 + c.models.length}>{p.pillar}</th></tr>,
              ...p.rows.map(([metric, scale, target, values]) => <tr key={`${p.pillar}-${metric}`}><td>{metric}</td>
                <td>{scale}</td><td>{target}</td>{values.map((v, i) => <td key={i}>{v}</td>)}</tr>)])}</tbody></table>
        </section>
      </>;
    }}</Loading>
  </section>;
}

const W = 560;
const H = 200;

function GroupedBars({ groups, series }: { groups: { label: string; values: (number | null)[] }[]; series: string[] }) {
  const band = (W - 40) / Math.max(1, groups.length);
  const bar = Math.min(28, (band - 12) / series.length);
  return <svg viewBox={`0 0 ${W} ${H + 24}`} width="100%" role="img" aria-label="Grouped bars">
    <line x1={30} y1={H} x2={W} y2={H} stroke="currentColor" opacity=".3" />
    {groups.map((g, i) => <g key={g.label}>
      {g.values.map((v, j) => v == null ? null : <rect key={j} x={36 + i * band + j * (bar + 2)} y={H - v * (H - 10)}
        width={bar} height={v * (H - 10)} fill={color(j)}><title>{`${g.label} · ${series[j]} · ${pct(v)}`}</title></rect>)}
      <text x={36 + i * band} y={H + 16} fontSize="11" fill="currentColor">{g.label.slice(0, 28)}</text>
    </g>)}
    {series.map((s, j) => <text key={s} x={W - 160} y={14 + j * 14} fontSize="11" fill={color(j)}>■ {s}</text>)}
  </svg>;
}

function Stacked({ rows }: { rows: { label: string; parts: number[] }[] }) {
  return <svg viewBox={`0 0 ${W} ${rows.length * 26 + 8}`} width="100%" role="img" aria-label="Stacked bars">
    {rows.map((r, i) => {
      const total = r.parts.reduce((a, b) => a + b, 0) || 1;
      let x = 180;
      return <g key={r.label}><text x={0} y={i * 26 + 16} fontSize="11" fill="currentColor">{r.label.slice(0, 26)}</text>
        {r.parts.map((p, j) => { const w = (p / total) * (W - 190); const rect = <rect key={j} x={x} y={i * 26 + 4} width={w}
          height={16} fill={color(j)} opacity={0.4 + (0.6 * j) / Math.max(1, r.parts.length - 1)}>
          <title>{`passed ${j} attempts: ${p}`}</title></rect>; x += w; return rect; })}</g>;
    })}
  </svg>;
}

function Radar({ axes, models }: { axes: string[]; models: { model: string; values: (number | null)[] }[] }) {
  const cx = W / 2; const cy = 130; const r = 100;
  const at = (i: number, v: number) => {
    const a = (Math.PI * 2 * i) / axes.length - Math.PI / 2;
    return [cx + Math.cos(a) * r * v, cy + Math.sin(a) * r * v];
  };
  return <svg viewBox={`0 0 ${W} 270`} width="100%" role="img" aria-label="Spider chart of observed skills">
    {[0.25, 0.5, 0.75, 1].map((ring) => <polygon key={ring} points={axes.map((_, i) => at(i, ring).join(',')).join(' ')}
      fill="none" stroke="currentColor" opacity=".15" />)}
    {axes.map((a, i) => { const [x, y] = at(i, 1.12); return <text key={a} x={x} y={y} fontSize="10" textAnchor="middle"
      fill="currentColor">{a.replace(/_/g, ' ').slice(0, 22)}</text>; })}
    {models.map((m, j) => <polygon key={m.model} points={m.values.map((v, i) => at(i, v ?? 0).join(',')).join(' ')}
      fill={color(j)} fillOpacity=".18" stroke={color(j)}><title>{m.model}</title></polygon>)}
  </svg>;
}

function Scatter({ points, fit }: { points: { model: string; x: number | null; y: number | null }[];
  fit: { slope: number; intercept: number } | null }) {
  const px = (x: number) => 40 + x * (W - 60); const py = (y: number) => H - y * (H - 10);
  return <svg viewBox={`0 0 ${W} ${H + 20}`} width="100%" role="img" aria-label="Capability against pass rate">
    <line x1={40} y1={H} x2={W} y2={H} stroke="currentColor" opacity=".3" /><line x1={40} y1={0} x2={40} y2={H} stroke="currentColor" opacity=".3" />
    {fit && <line x1={px(0)} y1={py(fit.intercept)} x2={px(1)} y2={py(fit.intercept + fit.slope)} stroke="currentColor" opacity=".5" />}
    {points.map((p, i) => p.x == null || p.y == null ? null : <circle key={p.model} cx={px(p.x)} cy={py(p.y)} r={6}
      fill={color(i)}><title>{`${p.model} · ${p.x} · ${pct(p.y)}`}</title></circle>)}
    <text x={W - 120} y={H + 16} fontSize="10" fill="currentColor">capability index →</text>
  </svg>;
}

function Heat({ rows, cols, value }: { rows: string[]; cols: string[]; value: (r: number, c: number) => number | null }) {
  const cw = Math.min(90, (W - 200) / Math.max(1, cols.length));
  return <svg viewBox={`0 0 ${W} ${rows.length * 20 + 24}`} width="100%" role="img" aria-label="Heat map of parts passed by step">
    {cols.map((c, j) => <text key={c} x={200 + j * cw} y={12} fontSize="10" fill="currentColor">{c.slice(0, 14)}</text>)}
    {rows.map((r, i) => <g key={r}><text x={0} y={i * 20 + 34} fontSize="10" fill="currentColor">{r.slice(0, 30)}</text>
      {cols.map((_, j) => { const v = value(i, j); return <rect key={j} x={200 + j * cw} y={i * 20 + 20} width={cw - 2} height={18}
        fill="#2860b5" fillOpacity={v == null ? 0.05 : 0.1 + 0.9 * v}><title>{pct(v)}</title></rect>; })}</g>)}
  </svg>;
}

function Bubbles({ points }: { points: { model: string; cost_per_success_usd: number | null; pass_k: number | null;
  p95_latency_s: number | null }[] }) {
  const usable = points.filter((p) => p.cost_per_success_usd != null && p.pass_k != null);
  if (!usable.length) return <p>Not measured: no verified success with a recorded cost.</p>;
  const maxCost = Math.max(...usable.map((p) => p.cost_per_success_usd as number), 0.0001);
  const maxLat = Math.max(...usable.map((p) => p.p95_latency_s ?? 0), 1);
  const px = (x: number) => 40 + (x / maxCost) * (W - 80); const py = (y: number) => H - y * (H - 10);
  return <svg viewBox={`0 0 ${W} ${H + 20}`} width="100%" role="img" aria-label="Cost per verified success against pass rate">
    <line x1={40} y1={py(0.7)} x2={W} y2={py(0.7)} stroke="#9c3030" strokeDasharray="4 3" />
    {usable.map((p, i) => <circle key={p.model} cx={px(p.cost_per_success_usd as number)} cy={py(p.pass_k as number)}
      r={6 + 18 * ((p.p95_latency_s ?? 0) / maxLat)} fill={color(i)} fillOpacity=".45"><title>{p.model}</title></circle>)}
    <text x={W - 140} y={H + 16} fontSize="10" fill="currentColor">cost per success →</text>
  </svg>;
}

function Pareto({ items }: { items: { cause: string; count: number; cumulative: number }[] }) {
  if (!items.length) return <p>No failure to show.</p>;
  const max = Math.max(...items.map((i) => i.count));
  const band = (W - 40) / items.length;
  return <svg viewBox={`0 0 ${W} ${H + 10}`} width="100%" role="img" aria-label="Pareto of failure causes">
    <line x1={30} y1={H - 0.8 * (H - 10)} x2={W} y2={H - 0.8 * (H - 10)} stroke="#9c3030" strokeDasharray="4 3" />
    {items.map((it, i) => <rect key={it.cause} x={36 + i * band} y={H - (it.count / max) * (H - 10)} width={band - 6}
      height={(it.count / max) * (H - 10)} fill="#ae580b"><title>{`${it.cause}: ${it.count}`}</title></rect>)}
    <polyline fill="none" stroke="currentColor" points={items.map((it, i) =>
      `${36 + i * band + band / 2},${H - it.cumulative * (H - 10)}`).join(' ')} />
  </svg>;
}

function Lines({ series }: { series: { model: string; values: (number | null)[] }[] }) {
  const n = Math.max(1, ...series.map((s) => s.values.length));
  const px = (i: number) => 40 + (i / Math.max(1, n - 1)) * (W - 60); const py = (y: number) => H - y * (H - 10);
  return <svg viewBox={`0 0 ${W} ${H + 10}`} width="100%" role="img" aria-label="Trajectory survival">
    {series.map((s, j) => <polyline key={s.model} fill="none" stroke={color(j)} strokeWidth={2}
      points={s.values.map((v, i) => (v == null ? '' : `${px(i)},${py(v)}`)).filter(Boolean).join(' ')} />)}
  </svg>;
}

function HBars({ rows, line }: { rows: { label: string; value: number | null }[]; line: number }) {
  const max = Math.max(line * 2, ...rows.map((r) => r.value ?? 0));
  const px = (v: number) => 220 + (v / max) * (W - 240);
  return <svg viewBox={`0 0 ${W} ${rows.length * 20 + 8}`} width="100%" role="img" aria-label="Violations and breaches">
    {rows.map((r, i) => <g key={r.label}><text x={0} y={i * 20 + 15} fontSize="10" fill="currentColor">{r.label.slice(0, 34)}</text>
      {r.value != null && <rect x={220} y={i * 20 + 4} width={Math.max(2, px(r.value) - 220)} height={14} fill="#9c3030">
        <title>{pct(r.value)}</title></rect>}</g>)}
    <line x1={px(line)} y1={0} x2={px(line)} y2={rows.length * 20 + 8} stroke="currentColor" strokeDasharray="4 3" />
  </svg>;
}
