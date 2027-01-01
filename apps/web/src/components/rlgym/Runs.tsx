'use client';

import Link from 'next/link';
import { useState } from 'react';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { when, wsBase } from './api';
import { ACTIVE, modelLabel, progressText, type Run, scoreText, usePolling } from './SuiteRuns';
import { Loading, Search, useClientList, useData, useGym } from './ui';

type ArchivedRun = {
  id: string;
  name: string;
  state: string;
  created_at: string;
  project_id: string;
  project_name?: string;
  manifest?: { project?: { name?: string } };
};

export default function Runs({ parts }: { parts: string[] }) {
  return parts[0] && !['new', 'compare'].includes(parts[0])
    ? <ArchivedRunPage id={parts[0]} /> : <main className="page"><CurrentRuns /><ArchivedRuns /></main>;
}

type CurrentRun = Run & { project_id: string; project_name: string; project_state: string };

/** Every project's current suite runs: progress and running scores while they play; each opens its run page. Runs are
 *  started from a project's Run tab. */
function CurrentRuns() {
  const { ws } = useGym();
  const runs = useData<{ items: CurrentRun[] }>(`${wsBase(ws)}/suite-runs`);
  const items = runs.data?.items ?? [];
  usePolling(items.some((run) => ACTIVE.has(run.state)), runs.reload);
  return <section aria-label="Current runs">
    <h2>Runs</h2>
    <p>Every project's runs. Start a run from the project's Run tab.</p>
    <Loading data={runs.data} error={runs.error}>{() => <Table title="Current runs" emptyText="No runs yet."
      rows={items.map((run) => ({ id: run.id, values: {
        run: `Run ${run.number}`, project: run.project_name, model: modelLabel(run), suite: String(run.suite_version ?? '—'),
        state: run.state, progress: progressText(run), scores: scoreText(run.scores), by: run.started_by_name,
        started: when(run.created_at) } }))}
      columns={[{ id: 'run', label: 'Run', searchable: true }, { id: 'project', label: 'Project', searchable: true },
        { id: 'model', label: 'Model', searchable: true }, { id: 'suite', label: 'Suite version' },
        { id: 'progress', label: 'Progress' }, { id: 'scores', label: 'Running scores' },
        { id: 'by', label: 'Started by' }, { id: 'started', label: 'Started' }]}
      filters={[{ columnId: 'state', label: 'State', options: ['queued', 'running', 'graded', 'failed', 'cancelled'] }]}
      draw={(row, column) => {
        const run = items.find((item) => item.id === row.id);
        if (column.id === 'run') return <Link href={`/gym/suite-runs/${row.id}`}>{String(row.values.run)}</Link>;
        if (column.id === 'project' && run) return <Link href={`/gym/projects/${run.project_id}/run`}>
          {run.project_name}</Link>;
        return undefined;
      }} />}</Loading>
  </section>;
}

function ArchivedRuns() {
  const { ws } = useGym();
  const { data, error } = useData<{ items: ArchivedRun[] }>(`${wsBase(ws)}/runs`);
  const [q, setQ] = useState('');
  const rows = data?.items.filter((run) =>
    `${run.name} ${run.id} ${run.project_name}`.toLowerCase().includes(q.trim().toLowerCase()));
  const list = useClientList(rows, { name: 'runs', text: (run) => run.name });
  return <section aria-label="Archived runs">
    <h3>Archived runs</h3>
    <Message kind="information" title="Made before this version" />
    <Search value={q} onChange={setQ} placeholder="Search archived runs" />
    <Loading data={data} error={error}>{() => <>
      <table>
        <thead><tr><th>Run</th><th>Project</th><th>Created</th><th>Last recorded state</th></tr></thead>
        <tbody>{list.visible.map((run) => <tr key={run.id}>
          <td><Link href={`/gym/runs/${run.id}`}>{run.name}</Link></td>
          <td>{run.project_name}</td><td>{when(run.created_at)}</td><td>{run.state}</td>
        </tr>)}</tbody>
      </table>
      {list.pager}
    </>}</Loading>
  </section>;
}

function ArchivedRunPage({ id }: { id: string }) {
  const { ws } = useGym();
  const { data, error } = useData<ArchivedRun>(`${wsBase(ws)}/runs/${id}`);
  return <main className="page">
    <Link href="/gym/runs">Back to archived runs</Link>
    <Loading data={data} error={error}>{() => data && <>
      <h2>{data.name}</h2>
      <Message kind="information" title="Archived · made before this version" />
      <p><Link href={`/gym/projects/${data.project_id}`}>{data.manifest?.project?.name ?? data.project_id}</Link></p>
      <p>{when(data.created_at)} · Last recorded state {data.state}</p>
    </>}</Loading>
  </main>;
}
