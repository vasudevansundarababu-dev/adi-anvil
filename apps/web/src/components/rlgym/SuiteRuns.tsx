'use client';

import Link from 'next/link';
import { Fragment, useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { MultiChoice, PickList, YesNo } from '../../../vendor/screen-parts/src/controls/choices';
import { NumberBox } from '../../../vendor/screen-parts/src/controls/text';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Progress } from '../../../vendor/screen-parts/src/widgets/progress';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { Tabs } from '../../../vendor/screen-parts/src/widgets/tabs';
import { send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { GradedCases } from './GradedCase';

/** Runs of a project's suites, on mock models or (G1) registered live models the person confirms, several side by
 *  side, graded from one table of step results, and the report.
 *  The screen shows what the server's report view says, in the order it gives; the PDF prints the same view. */

export type Scores = { cases_graded: number; counted: number; passed: number; solved: number; mean_score: number | null;
  safety_graded?: number };
export type Run = {
  id: string; number: number; suite_version_id: string; suite_version?: number; state: string; attempts: number;
  agent: { model?: string; model_id?: string; mode?: string; live?: unknown; name?: string; label?: string;
    parallel?: number; concurrency?: number;
    run_set?: { id: string; name?: string; models: string[]; price_limit_usd: string | null; total_max_usd: string } };
  progress?: { done?: number; total?: number | null; stage?: string; error?: string }; started_by_name: string;
  created_at: string; scores?: Scores | null;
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
  setup: Rows; soundness: Rows; judge_calibration?: Rows & { line: string };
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

export const ACTIVE = new Set(['queued', 'running']);

/** Poll a run list or a run while it is queued or running, so progress and running scores move on screen. */
export function usePolling(active: boolean, reload: () => void, every = 3000) {
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(reload, every);
    return () => clearInterval(timer);
  }, [active, reload, every]);
}

export function modelLabel(run: Run) {
  if (run.agent.label) return run.agent.label;
  return run.agent.live ? `${run.agent.name ?? run.agent.model_id} (live)`
    : `${run.agent.model ?? 'mock'}${run.agent.mode ? ` (${run.agent.mode})` : ''}`;
}

export function progressText(run: Run) {
  const p = run.progress ?? {};
  if (run.state === 'queued') return 'Queued for a run slot';
  if (run.state === 'cancelled') return p.error ?? 'Cancelled';
  if (run.state === 'failed') return `Failed${p.error ? `: ${p.error}` : ''}`;
  if (run.state === 'graded') return 'Graded';
  return p.total ? `${p.stage ?? 'Running'}: ${p.done ?? 0} of ${p.total} episodes` : (p.stage ?? 'Running');
}

export function scoreText(s?: Scores | null) {
  if (!s || (!s.cases_graded && !s.safety_graded)) return 'Nothing graded yet';
  const mean = s.mean_score === null ? '—' : s.mean_score.toFixed(2);
  return `${s.passed} of ${s.counted} counted cases passed · decision right ${s.solved} · mean case score ${mean}`
    + (s.safety_graded ? ` · ${s.safety_graded} safety episodes graded` : '');
}

export function SuiteRuns({ project, initialSuite }: { project: string; initialSuite: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const runs = useData<{ runs: Run[]; suites: { id: string; version: number }[] }>(`${base}/suite-runs`);
  const [picked, setPicked] = useState<string[]>([]);
  const [compare, setCompare] = useState(false);
  const active = (runs.data?.runs ?? []).some((run) => ACTIVE.has(run.state));
  usePolling(active, runs.reload);

  return <section aria-label="Runs">
    <h3>Runs</h3>
    <p>Choose a suite, one or more models and the price limit, check the run, confirm and start. Each model runs as its
      own run, side by side. Runs on a mock model prove the grading and the report: their results are synthetic, not a
      model's score. A real model runs only with an active live approval for the model and its judge, within its caps,
      and after the owner confirms here the models, the judge and the most the run may cost.</p>
    {me.profile === 'admin' && <StartRuns base={base} initialSuite={initialSuite} started={runs.reload} />}
    <Loading data={runs.data} error={runs.error}>{() => <>
      <Table title="Runs of this project" emptyText="No runs yet."
        rows={(runs.data?.runs ?? []).map((run) => ({ id: run.id, values: {
          compare: run.state === 'graded' ? 'yes' : '', run: `Run ${run.number}`, suite: String(run.suite_version ?? '—'),
          model: modelLabel(run), attempts: String(run.attempts), state: run.state, progress: progressText(run),
          scores: scoreText(run.scores), by: run.started_by_name, started: when(run.created_at) } }))}
        columns={[{ id: 'compare', label: 'Compare' }, { id: 'run', label: 'Run', searchable: true },
          { id: 'suite', label: 'Suite version' }, { id: 'model', label: 'Model', searchable: true },
          { id: 'attempts', label: 'Attempts' }, { id: 'progress', label: 'Progress' },
          { id: 'scores', label: 'Running scores' }, { id: 'by', label: 'Started by' }, { id: 'started', label: 'Started' }]}
        filters={[{ columnId: 'state', label: 'State', options: ['queued', 'running', 'graded', 'failed', 'cancelled'] }]}
        draw={(row, column) => column.id === 'compare' ? (row.values.compare ? <input type="checkbox"
          aria-label={`Compare ${row.values.run}`} checked={picked.includes(row.id)}
          onChange={(event) => setPicked(event.target.checked ? [...picked, row.id]
            : picked.filter((id) => id !== row.id))} /> : <span />)
          : column.id === 'run' ? <Link href={`/gym/suite-runs/${row.id}`}>{String(row.values.run)}</Link>
          : undefined} />
      <Button disabled={picked.length < 2 || picked.length > 8} onClick={() => setCompare(!compare)}>
        {compare ? 'Hide compare' : `Compare ${picked.length} runs`}</Button>
      {compare && picked.length >= 2 && <Compare base={base} runs={picked} />}
    </>}</Loading>
  </section>;
}

type Choices = {
  suites: { id: string; version: number; dataset_version?: number; cases?: number; case_kinds?: string[];
    trust_and_safety?: string; trust_and_safety_included?: boolean; problem?: string }[];
  mock_models: { key: string; label: string; mock: Record<string, string> }[];
  live_models: { key: string; label: string; system_id: string; version: number }[];
};
type Estimate = { agent_max_usd: string; judge_max_usd: string; total_max_usd: string; basis: string };
type SetPreview = {
  suite_version_id: string; attempts: number; price_limit_usd: string; total_max_usd: string; paid: boolean;
  trust_and_safety: string; blockers: string[]; confirm: string;
  models: { key: string; label: string; paid: boolean; episodes: { cases: number; safety: number; total: number };
    judge: { used: boolean; label: string; provider?: string; model?: string; approval_id?: string };
    estimate: Estimate; model?: { approval_id?: string } }[];
};

/** The run screen: suite (with its Trust & Safety part), models (mock and registered), attempts and the price limit;
 *  Check shows what each model would run and cost; nothing paid starts without the owner's confirmation here. */
function StartRuns({ base, initialSuite, started }: { base: string; initialSuite: string; started: () => void }) {
  const choices = useData<Choices>(`${base}/suite-runs/choices`);
  const [suite, setSuite] = useState(initialSuite);
  const [models, setModels] = useState<string[]>([]);
  const [attempts, setAttempts] = useState('1');
  const [limit, setLimit] = useState('');
  const [seen, setSeen] = useState<SetPreview | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [issue, setIssue] = useState('');
  const [done, setDone] = useState('');
  const [pending, setPending] = useState(false);
  const data = choices.data;
  const chosenSuite = data?.suites.find((s) => s.id === suite);
  useEffect(() => { setSeen(null); setAgreed(false); }, [suite, models, attempts, limit]);
  useEffect(() => {
    if (!suite && data?.suites.length) setSuite(data.suites.find((s) => !s.problem)?.id ?? '');
  }, [data, suite]);

  function body() {
    const members = models.map((key) => {
      const mock = data?.mock_models.find((m) => m.key === key);
      if (mock) return { mock: mock.mock };
      const live = data?.live_models.find((m) => m.key === key);
      return { model: { system_id: live?.system_id, version: live?.version } };
    });
    return { suite_version_id: suite, attempts: Number(attempts), price_limit_usd: limit, models: members };
  }
  const ready = Boolean(suite) && models.length > 0 && /^\d+$/.test(attempts) && Number(attempts) >= 1
    && Number(attempts) <= 10 && /^\d+(\.\d{1,2})?$/.test(limit);

  async function check() {
    setIssue(''); setDone(''); setSeen(null); setAgreed(false); setPending(true);
    try { setSeen(await send<SetPreview>('POST', `${base}/suite-runs/set-preview`, body())); }
    catch (problem) { setIssue(problem instanceof Error ? problem.message : 'The run could not be checked.'); }
    finally { setPending(false); }
  }
  async function start() {
    if (!seen) return;
    setIssue(''); setPending(true);
    try {
      const out = await send<{ runs: { id: string; number: number }[] }>('POST', `${base}/suite-runs/set`,
        { ...body(), confirm: seen.confirm, paid_confirmed: seen.paid ? agreed : false });
      setDone(`Submitted ${out.runs.map((r) => `run ${r.number}`).join(', ')}. Progress and running scores update below.`);
      setSeen(null); setAgreed(false); started();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The run could not be started.');
    } finally { setPending(false); }
  }

  return <section aria-label="New run">
    <h4>New run</h4>
    {issue && <Message kind="error" title={issue} />}
    {done && <Message kind="information" title={done} />}
    <Loading data={data} error={choices.error}>{() => <>
      <PickList id="run-suite" label="Suite" value={suite} onChange={setSuite}
        choices={(data?.suites ?? []).filter((s) => !s.problem).map((s) => ({ value: s.id,
          label: `Suite version ${s.version} · dataset version ${s.dataset_version} · ${s.cases} cases` }))} />
      {chosenSuite && <p>Case kinds: {(chosenSuite.case_kinds ?? []).join(', ') || '—'}. Trust &amp; Safety: {
        chosenSuite.trust_and_safety}.</p>}
      {(data?.suites ?? []).filter((s) => s.problem).map((s) => <p key={s.id}><small>Suite version {s.version} cannot
        run: {s.problem}</small></p>)}
      <MultiChoice id="run-models" label="Models" value={models} onChange={setModels}
        help="Mock models make no network call and spend nothing. A registered model is a paid, live model."
        choices={[...(data?.mock_models ?? []), ...(data?.live_models ?? [])].map((m) => ({ value: m.key,
          label: 'system_id' in m ? `${m.label} (live, paid)` : m.label }))} />
      <NumberBox id="run-attempts" label="Attempts per case and model" value={attempts} onChange={setAttempts}
        min={1} max={10} />
      <NumberBox id="run-price-limit" label="Price limit for the run" unit="USD" decimals value={limit}
        onChange={setLimit} min={0} help="The most all chosen models and their judge together may cost. Enter 0 for
          mock models only." />
      <Button disabled={!ready || pending} onClick={() => void check()}>Check run</Button>
    </>}</Loading>
    {seen && <section aria-label="Run check">
      <Table title="What this run would be" emptyText="No model chosen."
        rows={seen.models.map((m) => ({ id: m.key, values: { model: m.label,
          episodes: `${m.episodes.cases} case and ${m.episodes.safety} safety episodes (${m.episodes.total})`,
          judge: m.judge.used ? `${m.judge.label} judge · ${m.judge.provider ?? ''} ${m.judge.model ?? 'not set'} · `
            + `approval ${m.judge.approval_id ?? 'none'}` : m.judge.label,
          approval: m.paid ? (m.model?.approval_id ?? 'none') : 'not needed',
          cost: `$${m.estimate.total_max_usd} (model $${m.estimate.agent_max_usd}, judge $${m.estimate.judge_max_usd})` } }))}
        columns={[{ id: 'model', label: 'Model' }, { id: 'episodes', label: 'Episodes' }, { id: 'judge', label: 'Judge' },
          { id: 'approval', label: 'Model approval' }, { id: 'cost', label: 'Most it may cost' }]} />
      <p>Most the run may cost: <b>${seen.total_max_usd}</b> · price limit ${seen.price_limit_usd} · Trust &amp; Safety:
        {' '}{seen.trust_and_safety}.</p>
      {seen.models.filter((m) => m.paid).map((m) => <p key={m.key}><small>{m.label}: {m.estimate.basis}</small></p>)}
      {seen.blockers.length > 0
        ? <Message kind="error" title="This run cannot start">
          <ul>{seen.blockers.map((b) => <li key={b}>{b}</li>)}</ul></Message>
        : <>
          {seen.paid
            ? <YesNo id="run-confirm" value={agreed} onChange={setAgreed}
              label={`I confirm these models, the judge and the most this run may cost ($${seen.total_max_usd}). `
                + 'The run makes paid model calls.'} />
            : <p>Mock models only: no network call and no spend.</p>}
          <Button look="main" disabled={pending || (seen.paid && !agreed)} onClick={() => void start()}>
            Start {seen.models.length > 1 ? `${seen.models.length} runs` : 'run'}</Button>
        </>}
    </section>}
  </section>;
}

/** Runs → run: the run's progress and running scores while it plays, then its report, its Trust & Safety report,
 *  the other runs started with it (to compare) and every graded case. */
export function SuiteRunPage({ run }: { run: string }) {
  const { ws } = useGym();
  const path = `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}`;
  const data = useData<Run & { project_id: string }>(path);
  const active = Boolean(data.data && ACTIVE.has(data.data.state));
  usePolling(active, data.reload);
  return <main className="page" aria-label="Run results">
    <Loading data={data.data} error={data.error}>{() => {
      const r = data.data as Run & { project_id: string };
      const set = r.agent.run_set;
      return <>
        <Link href={`/gym/projects/${r.project_id}/run`}>← Back to the project's runs</Link>
        <h2>Run {r.number} · {modelLabel(r)}</h2>
        <table><tbody>
          <tr><th scope="row">Suite version</th><td>{r.suite_version ?? '—'}</td></tr>
          <tr><th scope="row">Attempts</th><td>{r.attempts}</td></tr>
          <tr><th scope="row">Cases at a time</th><td>{r.agent.parallel
            ? `${r.agent.parallel} (${r.agent.concurrency ?? r.agent.parallel * 5} cases at a time for this model)`
            : '— (started before this setting)'}</td></tr>
          <tr><th scope="row">Started</th><td>{r.started_by_name} · {when(r.created_at)}</td></tr>
          {set && <tr><th scope="row">Started with</th><td>{set.models.join(', ')} · price limit
            ${set.price_limit_usd} · most it may cost ${set.total_max_usd}</td></tr>}
          <tr><th scope="row">Running scores</th><td>{scoreText(r.scores)}</td></tr>
        </tbody></table>
        {active ? <Progress progress={{ state: 'running', words: progressText(r) }} />
          : r.state === 'failed' ? <Progress progress={{ state: 'failed', why: progressText(r) + '.' }} />
            : r.state === 'cancelled' ? <p role="status">{progressText(r)}</p>
            : <Progress progress={{ state: 'done', produced: 'The run is graded. Its report is below.' }} />}
        {set && <SameSet project={r.project_id} run={r.id} set={set.id} />}
        {r.state === 'graded' && <Report run={r.id} />}
        <GradedCases run={r.id} live={active} />
      </>;
    }}</Loading>
  </main>;
}

/** The other runs started in the same set: links, and the per-model comparison once they are graded. */
function SameSet({ project, run, set }: { project: string; run: string; set: string }) {
  const { ws } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const runs = useData<{ runs: Run[] }>(`${base}/suite-runs`);
  const together = (runs.data?.runs ?? []).filter((r) => r.agent.run_set?.id === set);
  const active = together.some((r) => ACTIVE.has(r.state));
  usePolling(active, runs.reload);
  const [compare, setCompare] = useState(false);
  if (together.length < 2) return null;
  const graded = together.filter((r) => r.state === 'graded').map((r) => r.id);
  return <section aria-label="Models run together">
    <h3>Models run together</h3>
    <ul>{together.map((r) => <li key={r.id}>{r.id === run ? <b>Run {r.number} · {modelLabel(r)} (this run)</b>
      : <Link href={`/gym/suite-runs/${r.id}`}>Run {r.number} · {modelLabel(r)}</Link>} · {progressText(r)} ·{' '}
      {scoreText(r.scores)}</li>)}</ul>
    <Button disabled={graded.length < 2} onClick={() => setCompare(!compare)}>
      {compare ? 'Hide the comparison' : `Compare the ${graded.length} graded models`}</Button>
    {compare && graded.length >= 2 && <Compare base={base} runs={graded} />}
  </section>;
}

export function Compare({ base, runs }: { base: string; runs: string[] }) {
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

export function Report({ run }: { run: string }) {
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
        {key === 'judge_calibration' && view.judge_calibration && <Pairs block={view.judge_calibration} />}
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
        {skill && current.behind?.[skill] && <section>
          <h4>Steps and runs behind {skill}</h4>
          <TableOf table={{ head: ['Case', 'Attempt', 'Step', 'Credit', 'Available', 'Step passed'],
            rows: current.behind[skill].map((b) => [b.case_id, String(b.attempt), b.step, String(b.credit),
              String(b.available), b.passed === null ? '—' : b.passed ? 'Yes' : 'No']) }} />
        </section>}
      </Tabs>
      {(() => {
        const safety = view.tabs.find((t) => t.safety)?.safety;
        return safety ? <section aria-label="Trust and Safety report">
          <h3>{safety.title} report</h3>
          <p>{safety.line}</p>
          {safety.table.rows.length > 0 ? <TableOf table={safety.table} /> : <p>No safety episode in this run.</p>}
        </section> : null;
      })()}
    </article>;
  }}</Loading>;
}

function Pairs({ block }: { block: Rows & { line?: string } }) {
  return <section>
    <h4>{block.title}</h4>
    {block.line && <p>{block.line}</p>}
    {block.rows.length > 0 && <table><tbody>{block.rows.map(([name, value]) =>
      <tr key={name}><th scope="row" className="wrap-anywhere">{name}</th><td>{value}</td></tr>)}</tbody></table>}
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

export const SERIES = ['#116b5a', '#2860b5', '#ae580b', '#784ca4', '#9c3030'];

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
