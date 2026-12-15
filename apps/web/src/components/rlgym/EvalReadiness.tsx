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
};

type Status = {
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
              <td>{row.name ? `${row.name} v${row.version}` : `Evaluator ${row.evaluator_id}`}</td>
              <td>{row.status ? <Badge state="blocked" label={row.status} /> : null} {row.gap ?? 'Mapped'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function EvalReadiness({ project }: { project: string }) {
  const { ws, me } = useGym();
  const path = me.profile === 'admin' ? `${wsBase(ws)}/projects/${encodeURIComponent(project)}/eval-readiness` : null;
  const { data, error, reload } = useData<Status>(path);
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

  async function makeReady() {
    if (!path) return;
    setSending(true);
    setFailure(null);
    try {
      await send('POST', path, {});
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
                <Button className="primary" disabled={active || sending} onClick={() => void makeReady()}>
                  Make evals ready
                </Button>
                {data.version.mapping.some((row) => row.evaluator_id === 1 && row.reference) && (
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
