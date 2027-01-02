'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { NumberBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { ACTIVE, Compare, modelLabel, progressText, type Run, scoreText, usePolling } from './SuiteRuns';
import type { SuiteChoice } from './RunArea';

/** Run (owner's design, 1 Jan 2027): New run (suite, models with an active live approval, run name, number of
 *  attempts 1 to 9, cases at a time per model in fives (1 = 5, 2 = 10; owner, 2 Jan 2027), the estimated cost checked against each model's approved limit, Start) and the project's runs
 *  (model, records, progress, running scores, PDF) with compare. Pressing Start after seeing the estimate is the
 *  owner's confirmation; Start is offered only when every chosen model is within its approved limit. Each model runs
 *  as its own run, side by side. */

type Limits = { approval_id: string; per_run_cap_usd: string; remaining_usd: string; expires_at?: string };
type Choices = {
  suites: SuiteChoice[];
  mock_models: { key: string; label: string; mock: Record<string, string> }[];
  live_models: { key: string; label: string; system_id: string; version: number; approval: Limits }[];
  max_attempts: number;
  max_parallel?: number;
  parallel_step?: number;
};
type Preview = {
  suite_version_id: string; attempts: number; parallel?: number; cases_at_a_time?: number; total_max_usd: string; paid: boolean; blockers: string[];
  confirm: string; trust_and_safety: string;
  models: { key: string; label: string; paid: boolean; episodes: { cases: number; safety: number; total: number };
    judge: { used: boolean; label: string; model?: string };
    estimate: { agent_max_usd: string; judge_max_usd: string; total_max_usd: string };
    limits?: Limits | null; blockers?: string[] }[];
};
export type ListedRun = Run & { project_id: string; suite_name?: string | null;
  records?: { cases: number; safety: number }; pdf_revision?: number | null };

export function RunTab({ project }: { project: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  return <>
    {me.profile === 'admin' && <NewRun base={base} />}
    <RunList base={base} project={project} />
  </>;
}

function NewRun({ base }: { base: string }) {
  const router = useRouter();
  const choices = useData<Choices>(`${base}/suite-runs/choices`);
  const [suite, setSuite] = useState('');
  const [name, setName] = useState('');
  const [models, setModels] = useState<string[]>([]);
  const [attempts, setAttempts] = useState('1');
  const [parallel, setParallel] = useState('1');
  const [seen, setSeen] = useState<Preview | null>(null);
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const data = choices.data;
  const max = data?.max_attempts ?? 9;
  const maxParallel = data?.max_parallel ?? 4;
  const step = data?.parallel_step ?? 5;
  const valid = Boolean(suite) && models.length > 0 && /^\d+$/.test(attempts) && Number(attempts) >= 1
    && Number(attempts) <= max && /^\d+$/.test(parallel) && Number(parallel) >= 1 && Number(parallel) <= maxParallel;

  function body() {
    return {
      suite_version_id: suite,
      attempts: Number(attempts),
      parallel: Number(parallel),
      models: models.map((key) => {
        const mock = data?.mock_models.find((m) => m.key === key);
        if (mock) return { mock: mock.mock };
        const live = data?.live_models.find((m) => m.key === key);
        return { model: { system_id: live?.system_id, version: live?.version } };
      }),
    };
  }

  // The estimate is worked out as soon as the choices are complete (reads only; nothing is called or reserved).
  const key = valid ? JSON.stringify(body()) : '';
  useEffect(() => {
    setSeen(null);
    if (!key) return;
    let live = true;
    const timer = setTimeout(() => {
      send<Preview>('POST', `${base}/suite-runs/set-preview`, JSON.parse(key))
        .then((value) => { if (live) { setSeen(value); setIssue(''); } })
        .catch((problem) => { if (live) setIssue(problem instanceof Error ? problem.message : 'The estimate failed.'); });
    }, 300);
    return () => { live = false; clearTimeout(timer); };
  }, [key, base]);

  async function start() {
    if (!seen) return;
    setIssue(''); setPending(true);
    try {
      const out = await send<{ runs: { id: string }[] }>('POST', `${base}/suite-runs/set`, {
        ...body(), name: name.trim(), confirm: seen.confirm, paid_confirmed: seen.paid,
      });
      router.push(`/gym/suite-runs/${out.runs[0].id}`);
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The run could not be started.');
      setPending(false);
    }
  }

  const chosen = data?.suites.find((s) => s.id === suite);
  const byKey = Object.fromEntries((seen?.models ?? []).map((m) => [m.key, m]));
  const canStart = Boolean(seen) && !seen?.blockers.length && name.trim() !== '' && !pending;
  return <section className="card" aria-label="New run">
    <h3>New run</h3>
    {issue && <Message kind="error" title={issue} />}
    <Loading data={data} error={choices.error}>{() => <>
      <PickList id="run-suite" label="Suite" value={suite} onChange={setSuite}
        choices={(data?.suites ?? []).filter((s) => !s.problem).map((s) => ({ value: s.id,
          label: `${s.name ?? `Suite version ${s.version}`} · ${s.dataset_name ?? 'data set'} · ${s.cases ?? '?'} applications` }))} />
      {chosen && <p><small>Case kinds: {(chosen.case_kinds ?? []).join(', ') || '—'} · Trust &amp; Safety:{' '}
        {chosen.trust_and_safety_included ? chosen.trust_and_safety_name ?? 'included' : 'not included'}</small></p>}
      <TextBox id="run-name" label="Run name" value={name} onChange={setName} limit={80} />
      <NumberBox id="run-attempts" label="Number of attempts" value={attempts} onChange={setAttempts} min={1} max={max} />
      <NumberBox id="run-parallel" label="Cases at a time, in fives" value={parallel} onChange={setParallel} min={1}
        max={maxParallel} help={`1 means ${step} cases at a time for each model, 2 means ${2 * step}.${
          /^\d+$/.test(parallel) && Number(parallel) >= 1 ? ` Now: ${Number(parallel) * step} at a time.` : ''}`} />
      <Table title="Models" emptyText="No model has an active live approval."
        rows={[...(data?.live_models ?? []).map((m) => ({ id: m.key, values: { model: m.label, cost: '', limit:
          `$${m.approval.remaining_usd} left · $${m.approval.per_run_cap_usd} per run`, state: '' } })),
          ...(data?.mock_models ?? []).map((m) => ({ id: m.key, values: { model: m.label, cost: '', limit: 'no cost',
            state: '' } }))]}
        columns={[{ id: 'pick', label: '' }, { id: 'model', label: 'Model', searchable: true },
          { id: 'cost', label: 'Estimated cost' }, { id: 'limit', label: 'Approved limit' }, { id: 'state', label: '' }]}
        draw={(row, column) => {
          const estimate = byKey[row.id];
          if (column.id === 'pick') return <input type="checkbox" aria-label={`Choose ${row.values.model}`}
            checked={models.includes(row.id)}
            onChange={(event) => setModels(event.target.checked ? [...models, row.id] : models.filter((m) => m !== row.id))} />;
          if (column.id === 'cost') return estimate ? <span>${estimate.estimate.total_max_usd}
            <small> ({estimate.episodes.total} episodes)</small></span> : <span>—</span>;
          if (column.id === 'state') return !estimate ? <span /> : (estimate.blockers?.length
            ? <span className="no">{estimate.blockers.join('; ')}</span>
            : <span className="ok">{estimate.paid ? 'Within the limit' : 'No cost'}</span>);
          return undefined;
        }} />
    </>}</Loading>
    {seen && <p>Estimated cost of the run: <b>${seen.total_max_usd}</b> (model and judge, every record × {seen.attempts}{' '}
      attempt{seen.attempts === 1 ? '' : 's'}).</p>}
    {seen && seen.blockers.length > 0 && <Message kind="error" title="This run cannot start">
      <ul>{seen.blockers.map((b) => <li key={b}>{b}</li>)}</ul></Message>}
    <Button look="main" disabled={!canStart} onClick={() => void start()}>
      {pending ? 'Starting…' : `Start ${models.length > 1 ? `${models.length} runs` : 'run'}`}</Button>
    <p><small>Start is available when every chosen model is within its approved limit and the run has a name. Pressing
      Start after seeing the estimate is your confirmation. The models run side by side.</small></p>
  </section>;
}

function RunList({ base, project }: { base: string; project: string }) {
  const { ws } = useGym();
  const runs = useData<{ runs: ListedRun[] }>(`${base}/suite-runs`);
  const [picked, setPicked] = useState<string[]>([]);
  const [compare, setCompare] = useState(false);
  const items = runs.data?.runs ?? [];
  usePolling(items.some((run) => ACTIVE.has(run.state)), runs.reload);
  return <section aria-label="Runs of this project">
    <h3>Runs of this project</h3>
    <Loading data={runs.data} error={runs.error}>{() => <Table title="Runs" emptyText="No runs yet."
      rows={items.map((run) => ({ id: run.id, values: {
        run: `Run ${run.number}`, name: run.agent.run_set?.name ?? '—', model: modelLabel(run),
        suite: run.suite_name ?? String(run.suite_version ?? '—'),
        records: run.records ? `${run.records.cases} cases${run.records.safety ? ` · ${run.records.safety} safety` : ''}` : '—',
        state: run.state, progress: progressText(run), scores: scoreText(run.scores),
        started: `${run.started_by_name} · ${when(run.created_at)}`, pdf: run.pdf_revision ? 'PDF' : '',
      } }))}
      columns={[{ id: 'pick', label: 'Compare' }, { id: 'run', label: 'Run', searchable: true },
        { id: 'name', label: 'Run name', searchable: true }, { id: 'model', label: 'Model', searchable: true },
        { id: 'suite', label: 'Suite' }, { id: 'records', label: 'Records' }, { id: 'progress', label: 'Progress' },
        { id: 'scores', label: 'Running scores' }, { id: 'started', label: 'Started' }, { id: 'pdf', label: 'PDF' }]}
      filters={[{ columnId: 'state', label: 'State', options: ['queued', 'running', 'graded', 'failed', 'cancelled'] }]}
      draw={(row, column) => {
        const run = items.find((item) => item.id === row.id);
        if (column.id === 'pick') return run?.state === 'graded' ? <input type="checkbox"
          aria-label={`Compare ${row.values.run}`} checked={picked.includes(row.id)}
          onChange={(event) => setPicked(event.target.checked ? [...picked, row.id] : picked.filter((id) => id !== row.id))} />
          : <span />;
        if (column.id === 'run') return <Link href={`/gym/suite-runs/${row.id}`}>{String(row.values.run)}</Link>;
        if (column.id === 'pdf') return run?.pdf_revision
          ? <a href={`${wsBase(ws)}/suite-runs/${row.id}/report/${run.pdf_revision}/pdf`}>PDF</a>
          : <small>{run?.state === 'graded' ? 'being written' : 'after grading'}</small>;
        return undefined;
      }} />}</Loading>
    <Button disabled={picked.length < 2 || picked.length > 8} onClick={() => setCompare(!compare)}>
      {compare ? 'Hide compare' : `Compare ${picked.length} runs`}</Button>
    {compare && picked.length >= 2 && <Compare base={base} runs={picked} />}
    <p><small><Link href={`/gym/projects/${encodeURIComponent(project)}/run/result`}>Results</Link> show a graded
      run's report with charts.</small></p>
  </section>;
}
