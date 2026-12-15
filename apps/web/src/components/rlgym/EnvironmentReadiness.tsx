'use client';

import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Progress } from '../../../vendor/screen-parts/src/widgets/progress';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Loading, useData, useGym } from './ui';

type Choice = { id: string; key: string; version: number; registry_received?: boolean };
type CompileJob = {
  stage: string;
  completed: number;
  total: number;
  tools_compiled: number;
  tools_total: number;
  started_by: { actor_id: string; name: string | null };
  started_at: string | null;
  finished_at: string | null;
  compiled_at: string | null;
  built_at: string | null;
};
type Job = {
  id: string;
  version_id: string;
  actor_name: string;
  state: 'queued' | 'running' | 'succeeded' | 'failed';
  created_at: string;
  progress: {
    stage?: string;
    compile?: CompileJob;
    error?: string;
    qualification_started_at?: string;
    registered_at?: string;
    checks?: { name: string; result: string; evidence?: { reason?: string; error?: string } }[];
  };
};
type Arrival = {
  project_id: string;
  name: string;
  choices: Choice[];
  ready: { id: string; issued_at: string }[];
  // D-102: the fitted versions that can be made ready now (with one ready, only a newer version of it).
  makeable: string[];
  job: Job | null;
  problem: string | null;
  blocked: string | null;
};

function active(job: Job | null) {
  return job?.state === 'queued' || job?.state === 'running';
}

function status(row: Arrival) {
  if (active(row.job)) return ['Qualifying', 'Registering'].includes(row.job?.progress.stage ?? '') ? 'Qualifying' : 'Compiling';
  if (row.ready.length) return 'Ready';
  if (row.blocked) return 'Blocked';
  if (row.problem || (row.job?.state === 'failed' && row.choices.some(({ id }) => id === row.job?.version_id))) return 'Failed';
  return row.blocked ? 'Blocked' : 'Not ready';
}

function ReadinessProgress({ job, title }: { job: Job; title: string }) {
  const { compile, error, checks = [], stage, qualification_started_at, registered_at } = job.progress;
  const elapsed = compile?.started_at
    ? Math.max(0, Math.floor(((compile.finished_at ? Date.parse(compile.finished_at) : Date.now()) - Date.parse(compile.started_at)) / 1000))
    : 0;
  return (
    <section className="card environment-readiness-progress" aria-label={`Readiness progress for ${title}`}>
      <h4>{title}</h4>
      <small>Started by {job.actor_name} · {when(job.created_at)}</small>
      {active(job) ? <Progress progress={{ state: 'running', words: stage ?? 'Waiting for Studio' }} /> : null}
      {compile ? (
        <>
          <progress aria-label="Studio compile and image build" max={compile.total} value={compile.completed} />
          <small>
            {Math.floor(100 * compile.completed / compile.total)}% · {compile.stage} · {compile.tools_compiled} of {compile.tools_total} tools · {elapsed}s
            {' · '}Started by {compile.started_by.name ?? compile.started_by.actor_id}
          </small>
        </>
      ) : null}
      <ol>
        <li>Compiled in Studio {compile?.compiled_at ? <small>{when(compile.compiled_at)}</small> : null}</li>
        <li>Image built {compile?.built_at ? <small>{when(compile.built_at)}</small> : null}</li>
        <li>Qualifying ({checks.length} of 6 checks) {qualification_started_at ? <small>{when(qualification_started_at)}</small> : null}</li>
        <li>Registered {registered_at ? <small>{when(registered_at)}</small> : null}</li>
      </ol>
      {checks.length ? (
        <ul>
          {checks.map((check) => (
            <li key={check.name}>
              {check.name.replaceAll('_', ' ')} {' '}
              <Badge state={check.result === 'pass' ? 'qualified' : check.result === 'fail' ? 'failed' : 'draft'} label={check.result} />
              {check.evidence?.reason || check.evidence?.error ? <small>{check.evidence.reason ?? check.evidence.error}</small> : null}
            </li>
          ))}
        </ul>
      ) : null}
      {error ? <p className="error" role="alert">{error}</p> : null}
    </section>
  );
}

export function EnvironmentReadiness() {
  const { ws, me } = useGym();
  const path = me.profile === 'admin' ? `${wsBase(ws)}/catalog/environment-readiness` : null;
  const { data, error, reload } = useData<{ registry: string; items: Arrival[] }>(path);
  const [choices, setChoices] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const working = Boolean(data?.items.some((item) => active(item.job)));
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(reload, 2000);
    return () => clearInterval(timer);
  }, [working, reload]);
  if (!path) return null;

  async function makeReady(project: string, version: string) {
    setSubmitting(project);
    setFailure(null);
    try {
      await send('POST', `${path}/${encodeURIComponent(project)}/${encodeURIComponent(version)}`, {});
      reload();
    } catch (error) {
      setFailure(error as GymApiError);
    } finally {
      setSubmitting(null);
    }
  }

  return (
    <section className="card" aria-label="Arrived projects">
      <h3>Arrived projects</h3>
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() => {
          const items = data!.items;
          const ready = items.filter((row) => status(row) === 'Ready').length;
          const blocked = items.filter((row) => status(row) === 'Blocked').length;
          return (
            <>
              <small>{data!.registry}</small>
              <div className="stats">
                {[
                  ['Arrived', items.length], ['Ready', ready], ['Not ready', items.length - ready - blocked], ['Blocked', blocked],
                ].map(([label, count]) => <div className="stat" key={label}><strong>{count}</strong><small>{label}</small></div>)}
              </div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Project</th><th>Fitted environment</th><th>Status</th><th>Readiness</th></tr></thead>
                  <tbody>
                    {items.length === 0 ? <tr><td colSpan={4}>No projects have arrived.</td></tr> : null}
                    {items.map((row) => {
                      const offered = row.ready.length ? row.choices.filter(({ id }) => row.makeable.includes(id)) : row.choices;
                      const selected = choices[row.project_id] ?? (row.ready.length ? undefined : row.job?.version_id);
                      const choice = offered.find((item) => item.id === selected) ?? (offered.length === 1 ? offered[0] : undefined);
                      const current = status(row);
                      return (
                        <tr key={row.project_id}>
                          <td>{row.name}</td>
                          <td>
                            {offered.length > 1 ? (
                              <select aria-label={`Fitted environment for ${row.name}`} value={choice?.id ?? ''} disabled={active(row.job)}
                                onChange={(event) => setChoices({ ...choices, [row.project_id]: event.target.value })}>
                                <option value="">Choose an environment</option>
                                {offered.map((item) => <option key={item.id} value={item.id}>{item.key} v{item.version}</option>)}
                              </select>
                            ) : choice ? `${choice.key} v${choice.version}` : '—'}
                            {choice?.registry_received === true && <small>Received from Studio</small>}
                          </td>
                          <td>
                            <Badge state={current === 'Ready' ? 'qualified' : current.toLowerCase()} label={current} />
                            {row.blocked || row.problem || row.job?.progress.error ? <small>{row.blocked ?? row.problem ?? row.job?.progress.error}</small> : null}
                          </td>
                          <td>
                            {row.ready.map((ready) => {
                              const environment = row.choices.find(({ id }) => id === ready.id);
                              return <small key={ready.id}>{environment?.key} v{environment?.version} · Qualified {when(ready.issued_at)}</small>;
                            })}
                            {(!row.ready.length || offered.length > 0) && !row.blocked && !row.problem && !active(row.job) ? (
                              <Button className="primary" disabled={!choice || submitting === row.project_id}
                                onClick={() => choice && void makeReady(row.project_id, choice.id)}>Make environment ready</Button>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {items.map((row) => row.job ? <ReadinessProgress key={row.job.id} job={row.job} title={row.name} /> : null)}
            </>
          );
        }}
      </Loading>
    </section>
  );
}
