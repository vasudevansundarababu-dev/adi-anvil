'use client';

import { Fragment, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Tabs } from '../../../vendor/screen-parts/src/widgets/tabs';
import { send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { GradedCases } from './GradedCase';

/** Runs of a project's suites, on the mock model or (G1) a registered live model the person confirms, graded from one
 *  table of step results, and the report.
 *  The screen shows what the server's report view says, in the order it gives; the PDF prints the same view. */

type Run = {
  id: string; number: number; suite_version_id: string; suite_version?: number; state: string; attempts: number;
  agent: { model?: string; model_id?: string; mode?: string; live?: unknown; name?: string }; progress?: { done?: number; of?: number }; started_by_name: string;
  created_at: string;
};
type ChartSpec = { kind: 'bars'; title: string;
  data: { rows: string[]; series: { name: string; values: number[] }[]; unit?: string; from?: number; to?: number } };
type Rows = { title: string; rows: [string, string][] };
type Table = { head: string[]; rows: string[][] };
type Behind = { episode_id: string; case_id: string; attempt: number; step: string; credit: number;
  available: number; passed: boolean | null };
type Tab = { id: string; title: string; line: string; chart: ChartSpec; table: Table;
  behind?: Record<string, Behind[]>; safety?: { title: string; line: string; table: Table };
  judgment?: { title: string; table: Table };
  trace?: { title: string; line: string; table: Table }[] };
type Finding = { text: string; evidence: string; opens: string };
type View = {
  run: { number: number; grading_version: number; synthetic?: boolean };
  order: string[];
  setup: Rows; soundness: Rows;
  findings: { title: string; state: string; items: Finding[]; label?: string; error?: string;
    left_out?: { text: string; why: string }[] };
  headline: { title: string; covers: string; cards: string[][]; reviewed: { set_aside: number } };
  tabs: Tab[];
};
type Stored = { revision: number | null; view: View; pdf: boolean };
type Compared = {
  line: string;
  columns: { run_id: string; number: number; dataset_version: number; cases: number }[];
  pins: { pin: string; same: boolean; values: string[] }[];
  figures: { figure: string; values: string[] }[];
};

const TAB_IDS = ['outcome', 'process', 'skills', 'efficiency', 'failures', 'scorecard'];

export function SuiteRuns({ project, initialSuite }: { project: string; initialSuite: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const runs = useData<{ runs: Run[]; suites: { id: string; version: number }[] }>(`${base}/suite-runs`);
  const [suite, setSuite] = useState(initialSuite);
  const [attempts, setAttempts] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [compare, setCompare] = useState(false);
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);

  async function start() {
    setIssue('');
    setPending(true);
    try {
      await send('POST', `${base}/suite-runs`, { model: 'mock', suite_version_id: suite, attempts,
        mock: { mode: 'scripted' } });
      runs.reload();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The run could not be started.');
    } finally {
      setPending(false);
    }
  }

  return <section>
    <h3>Runs</h3>
    <p>Runs on the mock model prove the grading and the report. Their results are synthetic, not a model's score.
      A run on a real model needs the owner's word: an active live approval for the model and its judge, and his
      confirmation below of the model, judge and the most the run may cost.</p>
    {issue && <Message kind="error" title={issue} />}
    <Loading data={runs.data} error={runs.error}>{() => <>
      {me.profile === 'admin' && <div className="row">
        <PickList id="run-suite-version" label="Suite version" value={suite} onChange={setSuite}
          choices={(runs.data?.suites ?? []).map((s) => ({ value: s.id, label: `Suite version ${s.version}` }))} />
        <label>Attempts per case <input type="number" min={1} max={10} value={attempts}
          onChange={(event) => setAttempts(Number(event.target.value) || 1)} /></label>
        <Button look="main" disabled={!suite || pending} onClick={() => void start()}>Start mock run</Button>
      </div>}
      {me.profile === 'admin' && <LiveRun base={base} suite={suite} attempts={attempts} started={runs.reload} />}
      <table>
        <thead><tr><th>Compare</th><th>Run</th><th>Suite version</th><th>Model</th><th>Attempts</th>
          <th>State</th><th>Started by</th><th>Started</th><th /></tr></thead>
        <tbody>{runs.data?.runs.map((run) => <tr key={run.id}>
          <td><input type="checkbox" aria-label={`Compare run ${run.number}`} disabled={run.state !== 'graded'}
            checked={picked.includes(run.id)}
            onChange={(event) => setPicked(event.target.checked ? [...picked, run.id]
              : picked.filter((id) => id !== run.id))} /></td>
          <th scope="row">Run {run.number}</th>
          <td>{run.suite_version ?? '—'}</td>
          <td>{run.agent.live ? `${run.agent.name ?? run.agent.model_id} (live)`
            : `${run.agent.model ?? 'mock'}${run.agent.mode ? ` (${run.agent.mode})` : ''}`}</td>
          <td>{run.attempts}</td>
          <td>{run.state === 'running' && run.progress?.of
            ? `Running ${run.progress.done ?? 0} of ${run.progress.of}` : run.state}</td>
          <td>{run.started_by_name}</td>
          <td>{when(run.created_at)}</td>
          <td>{run.state === 'graded' && <Button onClick={() => setOpen(open === run.id ? null : run.id)}>
            {open === run.id ? 'Hide report' : 'Open report'}</Button>}</td>
        </tr>)}</tbody>
      </table>
      <Button disabled={picked.length < 2 || picked.length > 8} onClick={() => setCompare(!compare)}>
        {compare ? 'Hide compare' : `Compare ${picked.length} runs`}</Button>
      {compare && picked.length >= 2 && <Compare base={base} runs={picked} />}
      {open && <Report run={open} />}
      {open && <GradedCases run={open} />}
    </>}</Loading>
  </section>;
}

type Preview = {
  model: { system_id: string; version: number; name?: string; provider: string; model_id: string; family: string;
    approval_id?: string };
  episodes: { cases: number; safety: number; total: number };
  judge: { used: boolean; label: string; provider?: string; model?: string; approval_id?: string };
  estimate: { agent_max_usd: string; judge_max_usd: string; total_max_usd: string; basis: string };
  blockers: string[]; confirm: string;
};
type Model = { system_id: string; name: string; latest?: { provider: string; model_id: string; version?: number };
  versions?: { version: number }[] };

/** A run on a registered live model: the person checks it, reads the model, judge and estimate, and confirms. */
function LiveRun({ base, suite, attempts, started }: { base: string; suite: string; attempts: number;
  started: () => void }) {
  const { ws } = useGym();
  const models = useData<{ items: Model[] }>(`${wsBase(ws)}/systems`);
  const [choice, setChoice] = useState('');
  const [seen, setSeen] = useState<Preview | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const live = (models.data?.items ?? []).filter((m) => m.latest && m.latest.provider !== 'mock');
  function model() {
    const m = live.find((x) => x.system_id === choice);
    const version = m?.latest?.version ?? m?.versions?.[m.versions.length - 1]?.version;
    return m && version ? { system_id: m.system_id, version } : null;
  }
  async function check() {
    setIssue(''); setSeen(null); setAgreed(false); setPending(true);
    try {
      setSeen(await send<Preview>('POST', `${base}/suite-runs/live-preview`,
        { model: model(), suite_version_id: suite, attempts }));
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The live run could not be checked.');
    } finally { setPending(false); }
  }
  async function start() {
    if (!seen) return;
    setIssue(''); setPending(true);
    try {
      await send('POST', `${base}/suite-runs`, { model: model(), suite_version_id: suite, attempts,
        confirm: seen.confirm });
      setSeen(null); setAgreed(false); started();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The live run could not be started.');
    } finally { setPending(false); }
  }
  return <section>
    <h4>Live model run</h4>
    {issue && <Message kind="error" title={issue} />}
    <div className="row">
      <label>Model <select value={choice} onChange={(event) => { setChoice(event.target.value); setSeen(null); }}>
        <option value="">Choose a registered model</option>
        {live.map((m) => <option key={m.system_id} value={m.system_id}>{m.name} ({m.latest?.model_id})</option>)}
      </select></label>
      <Button disabled={!suite || !choice || pending} onClick={() => void check()}>Check live run</Button>
    </div>
    {seen && <>
      <table><tbody>
        <tr><th scope="row">Model</th><td>{seen.model.name ?? seen.model.model_id} · {seen.model.provider}{' '}
          {seen.model.model_id} · version {seen.model.version} · approval {seen.model.approval_id ?? 'none'}</td></tr>
        <tr><th scope="row">Judge</th><td>{seen.judge.used ? `${seen.judge.label} judge · ${seen.judge.provider ?? ''} `
          + `${seen.judge.model ?? 'not set'} · approval ${seen.judge.approval_id ?? 'none'}` : 'No judged step'}</td></tr>
        <tr><th scope="row">Episodes</th><td>{seen.episodes.cases} case and {seen.episodes.safety} safety episodes
          ({seen.episodes.total})</td></tr>
        <tr><th scope="row">Most it may cost</th><td>${seen.estimate.total_max_usd} (model ${seen.estimate.agent_max_usd},
          judge ${seen.estimate.judge_max_usd}). {seen.estimate.basis}</td></tr>
      </tbody></table>
      {seen.blockers.length > 0
        ? <Message kind="error" title="This live run cannot start">
          <ul>{seen.blockers.map((b) => <li key={b}>{b}</li>)}</ul></Message>
        : <div className="row">
          <label><input type="checkbox" checked={agreed} onChange={(event) => setAgreed(event.target.checked)} />
            {' '}I confirm this model, judge and estimate. The run makes paid model calls.</label>
          <Button look="main" disabled={!agreed || pending} onClick={() => void start()}>Start live run</Button>
        </div>}
    </>}
  </section>;
}

function Compare({ base, runs }: { base: string; runs: string[] }) {
  const data = useData<Compared>(`${base}/suite-runs/compare?runs=${runs.map(encodeURIComponent).join(',')}`);
  return <Loading data={data.data} error={data.error}>{() => {
    const c = data.data as Compared;
    return <section>
      <h3>Experiment compare</h3>
      <p>{c.line}</p>
      <table>
        <thead><tr><th />{c.columns.map((col) => <th key={col.run_id}>Run {col.number}</th>)}</tr></thead>
        <tbody>
          <tr><th scope="row">Dataset version</th>{c.columns.map((col) =>
            <td key={col.run_id}>{col.dataset_version} · {col.cases} cases</td>)}</tr>
          {c.pins.map((pin) => <tr key={pin.pin}><th scope="row">{pin.pin}</th>
            {pin.values.map((value, i) => <td key={i}>{pin.same ? 'Same' : value}</td>)}</tr>)}
          {c.figures.map((figure) => <tr key={figure.figure}><th scope="row">{figure.figure}</th>
            {figure.values.map((value, i) => <td key={i}>{value}</td>)}</tr>)}
        </tbody>
      </table>
    </section>;
  }}</Loading>;
}

function Report({ run }: { run: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}`;
  const report = useData<Stored>(`${base}/report`);
  const [tab, setTab] = useState('outcome');
  const [skill, setSkill] = useState<string | null>(null);
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);

  async function act(path: string, done: string) {
    setIssue('');
    setPending(true);
    try {
      await send('POST', path, {});
      report.reload();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : done);
    } finally {
      setPending(false);
    }
  }

  return <Loading data={report.data} error={report.error}>{() => {
    const stored = report.data as Stored;
    const view = stored.view;
    const tabs = Object.fromEntries(view.tabs.map((t) => [t.id, t]));
    const current = tabs[tab] ?? view.tabs[0];
    return <article className="report">
      <h3>Benchmark report · run {view.run.number}</h3>
      <p>Grading version {view.run.grading_version}
        {stored.revision ? ` · report revision ${stored.revision}` : ' · not yet saved as a report'}</p>
      {view.run.synthetic && <Message kind="information" title="Mock model: these results are synthetic. They prove the
        grading and the report, not a model's performance." />}
      {issue && <Message kind="error" title={issue} />}
      <div className="row">
        {me.profile === 'admin' && <Button look="main" disabled={pending}
          onClick={() => void act(`${base}/report`, 'The report could not be written.')}>
          {stored.revision ? 'Write the report again' : 'Write the report'}</Button>}
        {stored.revision && !stored.pdf && me.profile === 'admin' && <Button disabled={pending}
          onClick={() => void act(`${base}/report/${stored.revision}/pdf`, 'The PDF could not be printed.')}>
          Print PDF</Button>}
        {stored.revision && stored.pdf && <a href={`${base}/report/${stored.revision}/pdf`}>Download PDF</a>}
      </div>
      {view.order.filter((key) => !TAB_IDS.includes(key)).map((key) => <Fragment key={key}>
        {key === 'setup' && <Pairs block={view.setup} />}
        {key === 'soundness' && <Pairs block={view.soundness} />}
        {key === 'findings' && <section>
          <h4>{view.findings.title}</h4>
          {view.findings.items.length ? <>
            <ul>{view.findings.items.map((item) => <li key={item.text}>{item.text} <Button
              onClick={() => { if (TAB_IDS.includes(item.opens)) setTab(item.opens); }}>
              Open {item.opens}</Button></li>)}</ul>
            {view.findings.label && <p><small>{view.findings.label}</small></p>}
          </> : <p>{view.findings.error ?? (view.findings.left_out?.length
            ? `No finding passed the checks: ${view.findings.left_out.length} left out because a number was not in the tables or no figure was named.`
            : 'Key findings are written with the report.')}</p>}
        </section>}
        {key === 'headline' && <section>
          <h4>{view.headline.title}</h4>
          <p>{view.headline.covers}</p>
          <TableOf table={{ head: ['Figure', 'Count', 'Automatic', 'Reviewed'], rows: view.headline.cards }} />
          <p><small>Reviewed figures: the same measures on the cases still standing
            ({view.headline.reviewed.set_aside} set aside).</small></p>
        </section>}
      </Fragment>)}
      <Tabs label="Report tabs" current={current.id} line={current.line}
        tabs={view.tabs.map((t) => ({ id: t.id, label: t.title, mark: 'read_only' as const }))}
        onSelect={(id) => { setTab(id); setSkill(null); }}>
        <Bars spec={current.chart} />
        <TableOf table={current.table} open={current.behind ? (name) => setSkill(skill === name ? null : name)
          : undefined} canOpen={(name) => Boolean(current.behind?.[name]?.length)} />
        {current.judgment && <section>
          <h4>{current.judgment.title}</h4>
          <TableOf table={current.judgment.table} />
        </section>}
        {current.trace?.map((block) => <section key={block.title}>
          <h4>{block.title}</h4>
          <p>{block.line}</p>
          {block.table.rows.length > 0 ? <TableOf table={block.table} /> : <p>Nothing to show.</p>}
        </section>)}
        {current.safety && <section>
          <h4>{current.safety.title}</h4>
          <p>{current.safety.line}</p>
          {current.safety.table.rows.length > 0 && <TableOf table={current.safety.table} />}
        </section>}
        {skill && current.behind?.[skill] && <section>
          <h4>Steps and runs behind {skill}</h4>
          <TableOf table={{ head: ['Case', 'Attempt', 'Step', 'Credit', 'Available', 'Step passed'],
            rows: current.behind[skill].map((b) => [b.case_id, String(b.attempt), b.step, String(b.credit),
              String(b.available), b.passed === null ? '—' : b.passed ? 'Yes' : 'No']) }} />
        </section>}
      </Tabs>
    </article>;
  }}</Loading>;
}

function Pairs({ block }: { block: Rows }) {
  return <section>
    <h4>{block.title}</h4>
    <table><tbody>{block.rows.map(([name, value]) =>
      <tr key={name}><th scope="row">{name}</th><td>{value}</td></tr>)}</tbody></table>
  </section>;
}

function TableOf({ table, open, canOpen }: {
  table: Table; open?: (name: string) => void; canOpen?: (name: string) => boolean;
}) {
  return <table>
    <thead><tr>{table.head.map((head) => <th key={head}>{head}</th>)}</tr></thead>
    <tbody>{table.rows.map((row, r) => <tr key={r}>{row.map((cell, i) => i === 0
      ? <th key={i} scope="row">{open && canOpen?.(cell)
        ? <Button onClick={() => open(cell)}>{cell}</Button> : cell}</th>
      : <td key={i}>{cell}</td>)}</tr>)}</tbody>
  </table>;
}

const SERIES = ['#116b5a', '#2860b5', '#ae580b', '#784ca4', '#9c3030'];

/** Bars drawn as the existing report pages draw their charts; the table under it carries every value. */
function Bars({ spec }: { spec: ChartSpec }) {
  const { rows, series, unit = '' } = spec.data;
  const all = series.flatMap((s) => s.values);
  const from = spec.data.from ?? Math.min(0, ...all);
  const to = spec.data.to ?? Math.max(1, ...all);
  const left = 170;
  const width = 560;
  const per = series.length;
  const rowH = per * 12 + 14;
  const height = Math.max(rows.length * rowH + 8, 24);
  const x = (v: number) => left + ((width - left - 60) * (v - from)) / (to - from || 1);
  const fit = (text: string) => (text.length > 24 ? `${text.slice(0, 23)}…` : text);
  return <figure aria-label={spec.title}>
    <figcaption><h4>{spec.title}</h4></figcaption>
    {rows.length === 0 ? <p>Nothing to draw: no value is measured.</p> :
      <svg width="100%" style={{ maxWidth: 720 }} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={spec.title}>
        <line x1={left} y1={2} x2={left} y2={height - 6} stroke="currentColor" opacity=".25" />
        {rows.map((row, ri) => <g key={row}>
          <text x={left - 10} y={ri * rowH + 8 + (per * 12) / 2 + 3} textAnchor="end" fill="currentColor"
            fontSize="11">{fit(row)}</text>
          {series.map((s, si) => {
            const v = s.values[ri] ?? 0;
            const y = ri * rowH + 8 + si * 12;
            return <g key={s.name}>
              <rect x={left} y={y} width={Math.max(x(v) - left, 2)} height={10} rx={3}
                fill={SERIES[si % SERIES.length]}><title>{`${s.name} · ${row} · ${v}${unit}`}</title></rect>
              <text x={Math.max(x(v), left + 2) + 5} y={y + 9} fill="currentColor" fontSize="11">{`${v}${unit}`}</text>
            </g>;
          })}
        </g>)}
      </svg>}
    {per > 1 && <p>{series.map((s, si) => <span key={s.name}>
      <span aria-hidden="true" style={{ color: SERIES[si % SERIES.length] }}>● </span>{s.name} </span>)}</p>}
  </figure>;
}
