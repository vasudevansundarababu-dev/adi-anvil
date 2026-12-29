'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Loading, useData, useGym } from './ui';

type Mapping = {
  step: string | null;
  field: string | null;
  evaluator_id: number;
  name: string | null;
  version: number | null;
  reference?: string;
  status?: string;
  gap: string | null;
  cases?: string[];
  judge_version?: number;
  waiting_points?: string[];
};

type Status = {
  library_graded?: boolean;
  rules_ready?: boolean;
  work?: { name: string; gap: string }[];
  version: { id: string; mapping: Mapping[] } | null;
  job: {
    state: 'queued' | 'running' | 'succeeded';
    actor_name: string;
    created_at: string;
    progress: { stage?: string; completed?: number; total?: number };
    receipt: {
      status: string;
      reason: string;
      work: Mapping[];
      plan?: {
        blocked?: string;
        checks?: { case_kind: string; action: string[]; missing: string; trace: { val_agrees: boolean } }[];
      };
    } | null;
    sha256: string | null;
  } | null;
};

function MappingTable({ items }: { items: Mapping[] }) {
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Step</th><th>Template field</th><th>Evaluator</th><th>Status</th></tr></thead>
        <tbody>
          {items.map((row, index) => (
            <tr key={index}>
              <td>{row.step ?? 'Whole case'}</td>
              <td>{[row.field, row.reference].filter(Boolean).join(' · ')}</td>
              <td>{row.name ?? `Evaluator ${row.evaluator_id}`}{(row.judge_version ?? row.version) ? ` v${row.judge_version ?? row.version}` : ''}</td>
              <td>{row.status ? <Badge state={row.status === 'Ready' ? 'ready' : 'blocked'} label={row.status} /> : null} {row.gap ?? 'Mapped'}
                {!!row.waiting_points?.length && <ul>{row.waiting_points.map((point, index) => <li key={index}>{point}</li>)}</ul>}
                {row.cases?.length ? <div>Cases {row.cases.join(', ')}</div> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function EvalReadiness({ project }: { project: string }) {
  const { ws, me } = useGym();
  const base = me.profile === 'admin' ? `${wsBase(ws)}/projects/${encodeURIComponent(project)}` : null;
  const path = base ? `${base}/eval-readiness` : null;
  const [dataset, setDataset] = useState('');
  const versions = useData<{ id: string; version: number; document: { case_set_name: string } }[]>(
    base ? `${base}/dataset-versions` : null,
  );
  const { data, error, reload } = useData<Status>(
    dataset && dataset !== 'setup' && path ? `${path}?dataset_id=${encodeURIComponent(dataset)}` : path,
  );
  const [sending, setSending] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const job = data?.job;
  const active = job?.state === 'queued' || job?.state === 'running';
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(reload, 1000);
    return () => clearInterval(timer);
  }, [active, reload]);
  if (!path) return null;
  if (data?.library_graded) {
    const projectPath = `/gym/projects/${encodeURIComponent(project)}`;
    return <section className="card" aria-label="Library grading readiness">
      <ol>
        <li><Link href={`${projectPath}/library`}>Rules ready</Link>
          <Badge state={data.rules_ready ? 'ready' : 'blocked'} label={data.rules_ready ? 'Ready' : 'Needs work'} />
          {!!data.work?.length && <ul>{data.work.map((item, index) => <li key={index}>{item.gap}</li>)}</ul>}
        </li>
        <li><Link href={`${projectPath}/library?step=dataset`}>Dataset ready</Link></li>
        <li><Link href={`${projectPath}/suites`}>Create suite and run</Link></li>
      </ol>
    </section>;
  }

  async function makeReady() {
    if (!path) return;
    setSending(true);
    setFailure(null);
    try {
      await send('POST', path, dataset ? { dataset_version_id: dataset === 'setup' ? null : dataset } : {});
      reload();
    } catch (cause) {
      setFailure(cause as GymApiError);
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="card" aria-label="Evals and scoring">
      <h3>Evals and scoring</h3>
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() => (
          <>
            {data?.version ? (
              <>
                {versions.data?.length ? <label>Dataset version <select value={dataset} onChange={(event) => setDataset(event.target.value)}>
                  <option value="">Latest saved version</option>
                  <option value="setup">Evaluator setup only</option>
                  {versions.data.map((version) => <option key={version.id} value={version.id}>
                    Version {version.version} · {version.document.case_set_name}
                  </option>)}
                </select></label> : null}
                <Button className="primary" disabled={active || sending} onClick={() => void makeReady()}>
                  Make evals ready
                </Button>
                {data.version.mapping.some((row) => (row.evaluator_id === 1 && row.reference) ||
                  (row.evaluator_id === 13 && row.field === 'rule_refs')) && (
                  <Link className="button" href={`/gym/projects/${encodeURIComponent(project)}/rules`}>Open Rule Studio</Link>
                )}
              </>
            ) : !active ? <p>Save an eval set version in Studio.</p> : null}
            {job ? (
              <section className="card environment-readiness-progress">
                <small>Started by {job.actor_name} · {when(job.created_at)}</small>
                <p>{job.progress.stage ?? 'Waiting to start'}</p>
                <progress aria-label="Eval qualification" max={job.progress.total ?? 1} value={job.progress.completed ?? 0} />
                {job.progress.total ? <small>{Math.floor(100 * (job.progress.completed ?? 0) / job.progress.total)}%</small> : null}
                {job.receipt ? (
                  <>
                    <Badge state="blocked" label={job.receipt.status} />
                    <p>{job.receipt.reason}</p>
                    <small>Receipt <code>{job.sha256}</code></small>
                    {job.receipt.plan ? (
                      <details>
                        <summary>Plan checker</summary>
                        {job.receipt.plan.blocked ? <p>{job.receipt.plan.blocked}</p> : (
                          <ul>
                            {job.receipt.plan.checks?.map((check, index) => (
                              <li key={index}>{check.case_kind} · {check.action[1]} · {check.missing} · Both validators agreed</li>
                            ))}
                          </ul>
                        )}
                      </details>
                    ) : null}
                    {job.receipt.work.length ? <MappingTable items={job.receipt.work} /> : null}
                  </>
                ) : null}
              </section>
            ) : null}
            {data?.version ? <MappingTable items={data.version.mapping} /> : null}
          </>
        )}
      </Loading>
    </section>
  );
}
