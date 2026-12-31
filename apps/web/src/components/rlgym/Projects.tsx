'use client';

import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Fragment, useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { GymApiError, HELD_VERSIONS, at, send, short, when, wsBase } from './api';
import { SuiteEditor, SuitesTab } from './Suites';
import {
  Badge,
  Env,
  Failure,
  Hash,
  Loading,
  Search,
  Tabs,
  useClientList,
  useData,
  useGym,
} from './ui';
import { HowScored, ScoredBy } from './Scoring';
import { PageHelp } from './help';
import { CompiledChecks, type CompiledTemplateView } from './CompiledChecks';
import { EvalReadiness } from './EvalReadiness';
import { DataStudio } from './DataStudio';
import { DatasetSuites } from './DatasetSuites';
import { DatasetTrustSafety } from './DatasetTrustSafety';
import { SuiteRuns } from './SuiteRuns';
import { RuleStudio } from './RuleStudio';
import { LibraryGrading } from './LibraryGrading';
import { TaskDiagram } from './TaskDiagram';

function caseText(sel: any) {
  if (!sel) return '—';
  // E-020: a task that brings its own cases runs exactly them.
  if (Array.isArray(sel.case_ids) && sel.case_ids.length)
    return `${sel.case_ids.length} own case${sel.case_ids.length === 1 ? '' : 's'}: ${sel.case_ids.slice(0, 6).join(', ')}${sel.case_ids.length > 6 ? ' …' : ''}`;
  return [sel.application_type, sel.completeness, ...(sel.edge_cases ?? [])]
    .filter(Boolean)
    .join(' · ');
}

function ProjectVersion({ project }: { project: any }) {
  const values = project.config?.authoring_export?.values?.revision;
  const conformance = project.config?.conformance;
  return (
    <>
      <small>Template version {project.template_version}</small>
      {project.config?.bundle_sha256 && (
        <>
          <small>Values revision {values ?? 'unavailable'}</small>
          <small>
            {conformance?.result
              ? `Conformance ${conformance.result}`
              : 'Conformance unavailable · no qualified check is recorded'}
          </small>
        </>
      )}
    </>
  );
}

function SuggestedAction({ actions }: { actions: any[] }) {
  const router = useRouter();
  const first = actions[0];
  if (!first) return null;
  return (
    <label style={{ textAlign: 'left' }}>
      <select
        aria-label={`Suggested: ${first.label}`}
        value=""
        onChange={(e) => e.target.value && router.push(e.target.value)}
        style={{
          borderColor:
            first.kind === 'bad' ? '#dc2626' : first.kind === 'warn' ? '#d97706' : undefined,
        }}
      >
        <option value="">Suggested: {first.label}</option>
        {actions.map((a, i) => (
          <option key={a.label} value={a.link}>
            {i === 0 ? '★ ' : ''}
            {a.label}
          </option>
        ))}
      </select>
      {first.reason ? <small>{first.reason}</small> : null}
    </label>
  );
}

export function ProjectsList() {
  const { ws } = useGym();
  const [q, setQ] = useState('');
  const [state, setState] = useState('');
  const params = new URLSearchParams({ ...(q ? { q } : {}), ...(state ? { state } : {}) });
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/projects?${params}`);
  const list = useClientList<any>(data?.items, {
    name: 'projects',
    text: (p) => `${p.name} ${p.project_id}`,
  });
  return (
    <main className="page">
      <div className="toolbar">
        <div>
          <h2>Projects</h2>
          <small>
            Authoring projects in this workspace. Projects are created only by Authoring export.
          </small>
        </div>
        <Search value={q} onChange={setQ} placeholder="Search projects" />
        <label>
          <small>Status</small>
          <select value={state} onChange={(e) => setState(e.target.value)} aria-label="Status">
            <option value="">All</option>
            <option value="ready">Ready</option>
            <option value="blocked">Blocked</option>
            <option value="revoked">Revoked</option>
            <option value="archived">Archived</option>
          </select>
        </label>
      </div>
      <PageHelp page="projects" />
      <Arriving refreshProjects={reload} />
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Project</th>
                  <th>Mode</th>
                  <th>Template</th>
                  <th>Environment</th>
                  <th>Tasks</th>
                  <th>Status</th>
                  <th>Last export</th>
                  <th>Suggested action</th>
                </tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={8} style={{ textAlign: 'left' }}>
                      No {state || ''} projects.
                    </td>
                  </tr>
                )}
                {list.visible.map((p: any) => (
                  <tr key={p.project_id}>
                    <td>
                      <Link className="link" href={`/gym/projects/${p.project_id}`}>
                        {p.name}
                      </Link>{' '}
                      {p.test_only && <Badge state="draft" label="TEST" />}
                      <small>Project ID {p.project_id}</small>
                    </td>
                    <td>
                      <Badge
                        state="progress"
                        label={p.mode === 'single_agent' ? 'Single agent' : 'Multi agent'}
                      />
                    </td>
                    <td>
                      {p.template_name}
                      <small>Template ID {p.template_id}</small>
                      <ProjectVersion project={p} />
                    </td>
                    <td>
                      {p.environments.map((e: any) => (
                        <div key={e.alias}>
                          <Env ok={e.ok} label={e.label} />
                        </div>
                      ))}
                    </td>
                    <td>
                      <Link href={`/gym/projects/${p.project_id}/tasks`}>{p.tasks} tasks</Link>
                    </td>
                    <td>
                      <Badge state={p.state} />
                    </td>
                    <td>
                      {p.last_export ? (
                        <>
                          {p.last_export.export_id} · {when(p.last_export.received_at)}
                          <small>
                            {p.last_export.new_count} new · {p.last_export.superseding_count}{' '}
                            superseding · {p.last_export.unchanged_count} unchanged
                            {p.last_export.map_attached_count
                              ? ` · ${p.last_export.map_attached_count} map attached`
                              : ''}
                          </small>
                        </>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>
                      <SuggestedAction actions={p.suggested_actions} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {list.pager}
          </div>
        )}
      </Loading>
    </main>
  );
}

type Arrival = {
  authoring_project_id: string;
  export_sha256: string;
  project_id: string | null;
  label: string;
  state: 'received' | 'receiving' | 'refused' | 'replaced';
  message: string | null;
};

function Arriving({ refreshProjects }: { refreshProjects: () => void }) {
  const { ws, me } = useGym();
  const path = `${wsBase(ws)}/v4-export-arrivals`;
  const { data, error, reload } = useData<{ items: Arrival[]; link_error: string | null }>(path);
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const received = data?.items.filter((item) => item.state === 'received').map((item) => item.export_sha256).join(',');
  useEffect(() => {
    const timer = window.setInterval(reload, 5_000);
    return () => window.clearInterval(timer);
  }, [reload]);
  useEffect(() => {
    if (received) refreshProjects();
  }, [received, refreshProjects]);

  async function retry(item: Arrival) {
    setBusy(item.export_sha256);
    setFailure(null);
    try {
      await send('POST', `${path}/${item.authoring_project_id}/${item.export_sha256}/retry`, {});
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card" aria-labelledby="arriving-title">
      <h3 id="arriving-title">Arriving</h3>
      {data?.link_error && <Message kind="warning" title={data.link_error} />}
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() => data?.items.length ? (
          <ul>
            {data.items.map((item) => (
              <li className="row" key={item.export_sha256}>
                {item.project_id && item.state === 'received'
                  ? <Link className="link" href={`/gym/projects/${item.project_id}`}>{item.label}</Link>
                  : <span>{item.label}</span>}
                <Badge
                  state={{ received: 'ready', receiving: 'progress', refused: 'blocked', replaced: 'superseded' }[item.state]}
                  label={{ received: 'Received', receiving: 'Receiving', refused: 'Refused',
                    replaced: 'Replaced by a newer export' }[item.state]}
                />
                {item.message && <span>{item.message}</span>}
                {item.state === 'refused' && me.profile === 'admin' &&
                  <Button disabled={busy !== null} onClick={() => void retry(item)}>Retry</Button>}
              </li>
            ))}
          </ul>
        ) : <small>No exports have arrived yet.</small>}
      </Loading>
    </section>
  );
}

export function ProjectPage({ id, tab, rest }: { id: string; tab: string; rest: string[] }) {
  const router = useRouter();
  const { ws, me } = useGym();
  const project = useData<any>(`${wsBase(ws)}/projects/${id}`);
  const [lifecycleError, setLifecycleError] = useState('');
  const [savingLifecycle, setSavingLifecycle] = useState(false);
  const base = `/gym/projects/${id}`;
  async function changeLifecycle(name: string, deleting: boolean) {
    const message = deleting
      ? `Permanently delete "${name}" and its suites, datasets, case answers, check receipts, runs and gradings? This cannot be undone.`
      : `Archive "${name}" and its suites? They will become read-only and can no longer run.`;
    if (!window.confirm(message)) return;
    setSavingLifecycle(true);
    setLifecycleError('');
    try {
      const path = `${wsBase(ws)}/projects/${id}`;
      if (deleting) {
        await send('DELETE', path, {});
        router.replace('/gym/projects');
      } else {
        await send('POST', `${path}/archive`, {});
        project.reload();
      }
    } catch (error) {
      setLifecycleError(error instanceof Error ? error.message : 'The project action failed.');
    } finally {
      setSavingLifecycle(false);
    }
  }
  // D-108: the task page and the suite editor return before the tabs, so they carry their own help box.
  if (tab === 'tasks' && rest[0])
    return (
      <>
        <PageHelp page="project-tasks" />
        <TaskDetail project={id} taskId={rest[0]} />
      </>
    );
  if (tab === 'suites' && rest[0] === 'trust-safety' && rest[1])
    return <DatasetTrustSafety key={`${id}/${rest[1]}`} project={id} dataset={rest[1]} />;
  if (tab === 'suites' && rest[0])
    return (
      <>
        <PageHelp page="project-suites" />
        <SuiteEditor project={id} id={rest[0]} step={rest[1] ?? 'bindings'} />
      </>
    );
  return (
    <Loading data={project.data} error={project.error}>
      {() => {
        const p = project.data;
        const inactive = p.state === 'revoked' || p.state === 'blocked';
        // D-90: an arrived V4 project is 'blocked' only while its suite checks are pending; its tasks stay readable.
        const tasksReadable = !inactive || (Boolean(p.config?.v4_arrival) && p.state === 'blocked');
        return (
          <div className="work wide">
            <main>
              {/* E-008: the project's facts in a header strip on top, tabs underneath. */}
              <section className="pagehead">
                <Link href="/gym/projects">← Back to projects</Link>
                <div className="between">
                  <div className="row">
                    <h3>{p.name}</h3>
                    <Badge state={p.state} />
                    {p.test_only && <Badge state="draft" label="TEST" />}
                    <small>Project · from Authoring</small>
                  </div>
                  {p.state === 'ready' && (
                    <Link className="button primary" href={`/gym/runs/new?project=${p.project_id}`}>
                      Run benchmark
                    </Link>
                  )}
                  {me.profile === 'admin' && (
                    <button type="button" className="button" disabled={savingLifecycle}
                      onClick={() => changeLifecycle(p.name, p.state === 'archived')}>
                      {p.state === 'archived' ? 'Delete project' : 'Archive project'}
                    </button>
                  )}
                </div>
                {lifecycleError && <p role="alert">{lifecycleError}</p>}
                {inactive ? (
                  <p role="status">{p.state_reason || 'This project is inactive.'}</p>
                ) : p.state_reason ? (
                  <small>{p.state_reason}</small>
                ) : null}
                <div className="facts">
                  <span>
                    <small>Mode</small>
                    {p.mode === 'single_agent' ? 'Single agent' : 'Multi agent'}
                  </span>
                  <span>
                    <small>Environment rule</small>
                    {p.environments.map((e: any) => (
                      <Env
                        key={e.alias}
                        ok={e.ok}
                        label={`${e.rule} → ${at(e.version_id)}${e.ok ? ' · Qualified' : ` · ${e.code}: ${e.reason}`}`}
                      />
                    ))}
                  </span>
                  <span>
                    <small>Project ID</small>
                    <code>{p.project_id}</code>
                  </span>
                  <span>
                    <small>Template ID</small>
                    <code>
                      {p.template_id} V{p.template_version}
                    </code>
                  </span>
                  {p.config?.bundle_sha256 && (
                    <span>
                      <small>Current binding</small>
                      <Hash value={p.config.bundle_sha256} />
                      <ProjectVersion project={p} />
                      <Link href={`${base}/exports`}>View Authoring export and rebind history</Link>
                    </span>
                  )}
                </div>
              </section>
              <Tabs
                current={tab}
                items={[
                  { key: 'tasks', label: 'Tasks', href: `${base}/tasks` },
                  ...(p.config?.v4_arrival && me.profile === 'admin'
                    ? [{ key: 'evals', label: 'Evals and scoring', href: `${base}/evals` }]
                    : []),
                  ...(p.config?.v4_arrival && ['admin', 'rl_engineer'].includes(me.profile)
                    ? [{ key: 'rules', label: 'Rule Studio', href: `${base}/rules` }]
                    : []),
                  ...(p.config?.v4_arrival && ['admin', 'rl_engineer'].includes(me.profile)
                    ? [{ key: 'library', label: 'Evals from the rule library', href: `${base}/library` }]
                    : []),
                  // D-91: V4 projects pin the environment by Make environment ready and the evals by the eval set
                  // version, so the older per-run selection rules do not apply to them.
                  ...(p.config?.v4_arrival ? [] : [{
                    key: 'selection-rules',
                    label: p.config?.bundle_sha256 ? 'Scoring' : 'Selection rules',
                    href: `${base}/selection-rules`,
                    badge: p.overrides_waiting,
                  }]),
                  { key: 'suites', label: 'Suites', href: `${base}/suites` },
                  ...(p.config?.v4_arrival ? [{ key: 'data-studio', label: 'Data Studio', href: `${base}/data-studio` }] : []),
                  { key: 'runs', label: 'Runs', href: `${base}/runs` },
                  { key: 'exports', label: 'Exports', href: `${base}/exports` },
                ]}
              />
              <PageHelp page={`project-${tab}`} />
              {tab === 'tasks' && tasksReadable && <TasksTab project={id} />}
              {tab === 'evals' && p.config?.v4_arrival && <EvalReadiness project={id} />}
              {tab === 'rules' && p.config?.v4_arrival && <RuleStudio project={id} kind={rest[0]} />}
              {tab === 'library' && p.config?.v4_arrival && <LibraryGrading project={id} />}
              {tab === 'selection-rules' && !p.config?.v4_arrival && (
                <SelectionRules project={id} reloadProject={project.reload} />
              )}
              {tab === 'exports' && <ExportsTab project={id} />}
              {tab === 'suites' && (p.config?.v4_arrival ? <DatasetSuites key={id} project={id} /> : <SuitesTab project={id} />)}
              {tab === 'data-studio' && p.config?.v4_arrival && <DataStudio project={id} />}
              {tab === 'runs' && (p.config?.v4_arrival ? <SuiteRuns project={id} /> : <RunsTab project={id} />)}
            </main>
          </div>
        );
      }}
    </Loading>
  );
}

function TasksTab({ project }: { project: string }) {
  const { ws } = useGym();
  const [q, setQ] = useState('');
  const { data, error } = useData<any>(
    `${wsBase(ws)}/projects/${project}/tasks${q ? `?q=${encodeURIComponent(q)}` : ''}`,
  );
  const list_tasks = useClientList<any>(data?.items, {
    name: 'tasks',
    text: (r) => `${r.task_id} ${r.case_id ?? ''}`,
  });
  return (
    <>
      <div className="toolbar">
        <Search value={q} onChange={setQ} placeholder="Search tasks" />
        <small>Read-only: tasks change only in Authoring.</small>
      </div>
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap scroll">
            <>
              <table>
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Case</th>
                    <th>Source</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.length === 0 && (
                    <tr>
                      <td colSpan={4} style={{ textAlign: 'left' }}>
                        No tasks in this project.
                      </td>
                    </tr>
                  )}
                  {list_tasks.visible.map((t: any) => (
                    <tr key={t.id}>
                      <td>
                        <Link
                          className="link"
                          href={`/gym/projects/${project}/tasks/${t.task_id}?revision=${t.revision}`}
                        >
                          {t.task_id} · r{t.revision}
                        </Link>
                        <small>
                          {t.title} · <Hash value={t.package_sha256} />
                        </small>
                      </td>
                      <td>{caseText(t.case_selector)}</td>
                      <td>
                        {t.corrects_revision
                          ? `Corrected in Authoring (corrects r${t.corrects_revision})`
                          : 'Exported by Authoring'}
                        {t.sme_batch_id ? <small>SME batch {t.sme_batch_id}</small> : null}
                        <small>{t.export_id}</small>
                      </td>
                      <td>
                        <Badge state={t.state} />
                        {t.state_reason ? <small>{t.state_reason}</small> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {list_tasks.empty}
              {list_tasks.pager}
            </>
          </div>
        )}
      </Loading>
    </>
  );
}

function TaskDetail({ project, taskId }: { project: string; taskId: string }) {
  const { ws } = useGym();
  const query = useSearchParams();
  const revision = query.get('revision');
  const { data, error } = useData<any>(
    `${wsBase(ws)}/projects/${project}/tasks/${taskId}${revision ? `?revision=${revision}` : ''}`,
  );
  const view = query.get('view');
  const pathname = usePathname();
  const viewHref = (next: string) => {
    const params = new URLSearchParams(query.toString());
    if (next === 'diagram') params.delete('view');
    else params.set('view', next);
    const text = params.toString();
    return text ? `${pathname}?${text}` : pathname;
  };
  return (
    <Loading data={data} error={error}>
      {() => data.revisions === undefined ? (
        // D-92: a V4 task arrives as an approved submission (task, private, project); it has no per-revision list,
        // workflow or compiled binding, so it gets its own read-only view.
        <div className="work">
          <aside>
            <Link href={`/gym/projects/${project}/tasks`}>← Back to {data.project.name}</Link>
            <dl className="kv">
              <dt>Project</dt>
              <dd>
                {data.project.name} · <code>{data.project.project_id}</code>
              </dd>
              <dt>Mode</dt>
              <dd>{data.project.mode}</dd>
              <dt>Export</dt>
              <dd>
                <code>{data.task.export_id}</code>
              </dd>
            </dl>
            <small>Read-only: tasks change only in Authoring.</small>
          </aside>
          <main>
            <div className="row">
              <h3>
                {data.task.title && data.task.title !== data.task.task_id ? (
                  <>
                    {data.task.title} <small>{data.task.task_id}</small>
                  </>
                ) : (
                  data.task.task_id
                )}{' '}
                · revision {data.task.revision}
              </h3>
              <Badge state={data.task.state} />
              <span className="badge immut">Immutable</span>
            </div>
            {/* D-94: the diagram is the default view; the D-92 JSON stays under Data. */}
            <Tabs
              current={view === 'data' ? 'data' : 'diagram'}
              items={[
                { key: 'diagram', label: 'Diagram', href: viewHref('diagram') },
                { key: 'data', label: 'Data', href: viewHref('data') },
              ]}
            />
            {view === 'data' ? (
              <section className="card">
                <h4>Approved submission · reviewer only</h4>
                {data.private ? (
                  <pre className="scroll">{JSON.stringify(data.private, null, 2)}</pre>
                ) : (
                  <p>Only an RL Admin or RL Engineer can read the approved submission.</p>
                )}
              </section>
            ) : (
              <TaskDiagram project={project} data={data} />
            )}
          </main>
        </div>
      ) : (
        <div className="work">
          <aside>
            <Link href={`/gym/projects/${project}/tasks`}>← Back to {data.project.name}</Link>
            <dl className="kv">
              <dt>Project</dt>
              <dd>
                {data.project.name} · <code>{data.project.project_id}</code>
              </dd>
              <dt>Mode</dt>
              <dd>{data.project.mode}</dd>
              <dt>Revisions</dt>
              <dd>
                {data.revisions.map((r: any) => (
                  <div key={r.revision}>
                    r{r.revision} · {r.export_id} · <Badge state={r.state} />
                  </div>
                ))}
              </dd>
            </dl>
            {data.compiled_project && (
              <section className="card">
                <h4>Coverage cases</h4>
                {data.coverage_cases.length ? (
                  <ul>
                    {data.coverage_cases.map(
                      (item: { case_id: string; coverage_row_id: string }) => (
                        <li key={item.case_id}>
                          <code>{item.case_id}</code> · {item.coverage_row_id}
                        </li>
                      ),
                    )}
                  </ul>
                ) : (
                  <p>Unavailable · no coverage row mapping is recorded for this task revision.</p>
                )}
              </section>
            )}
            <small>
              {data.compiled_project
                ? 'Scoring comes from the compiled project binding.'
                : 'Bindings are set per project under Selection rules.'}
            </small>
          </aside>
          <main>
            <div className="row">
              <h3>
                {/* E-022: a v2 task is named by its title (its id is Authoring's UUID). */}
                {data.v2 && data.task.title && data.task.title !== data.task.task_id ? (
                  <>
                    {data.task.title} <small>{data.task.task_id}</small>
                  </>
                ) : (
                  data.task.task_id
                )}{' '}
                · revision {data.task.revision}
              </h3>
              <Badge state={data.task.state} />
              <span className="badge immut">Immutable</span>
            </div>
            {data.task.state_reason && <small>{data.task.state_reason}</small>}
            <dl className="kv">
              <dt>Template</dt>
              <dd>{data.template_name}</dd>
              <dt>Case</dt>
              <dd>{caseText(data.task.case_selector)}</dd>
              <dt>Package</dt>
              <dd>
                <Hash value={data.task.package_sha256} />
              </dd>
            </dl>
            <section className="card">
              <h4>As the agent sees it</h4>
              <PartView value={data.actor} labels={ACTOR_LABELS} />
            </section>
            {data.private && (
              <section className="card">
                <h4>Stored expected result</h4>
                <Badge state="deprecated" label={data.private_label} />
                <PartView value={data.private} labels={PRIVATE_LABELS} />
              </section>
            )}
            {data.workflow && (data.workflow.nodes ?? []).length > 0 && (
              <section className="card">
                <h4>Workflow</h4>
                <div className="flow">
                  {data.workflow.nodes.map((n: any, i: number) => (
                    <span key={n.id} className="row">
                      {i > 0 && <span className="arrow">→</span>}
                      <span className="node">{n.label}</span>
                    </span>
                  ))}
                </div>
              </section>
            )}
            <section className="card">
              <h4>Runs of this task</h4>
              <small>{data.runs_note}</small>
            </section>
          </main>
        </div>
      )}
    </Loading>
  );
}

function RunsTab({ project }: { project: string }) {
  const { ws } = useGym();
  const { data, error } = useData<any>(`${wsBase(ws)}/runs?project=${encodeURIComponent(project)}`);
  const list_pruns = useClientList<any>(data?.items, {
    name: 'pruns',
    text: (r) => `${r.id} ${r.name ?? ''} ${r.state ?? ''}`,
  });
  return (
    <Loading data={data} error={error}>
      {() => (
        <>
          {list_pruns.toolbar('Search runs')}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Suite</th>
                  <th>Models</th>
                  <th>State</th>
                  <th>Leaderboard</th>
                  <th>Started</th>
                </tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={6} style={{ textAlign: 'left' }}>
                      No runs of this project yet.
                    </td>
                  </tr>
                )}
                {list_pruns.visible.map((r: any) => (
                  <tr key={r.id}>
                    <td>
                      <Link className="link" href={`/gym/runs/${r.id}`}>
                        {r.id}
                      </Link>
                      <small>{r.name}</small>
                    </td>
                    <td>
                      {r.suite?.name ?? r.suite?.id}
                      <small>{r.suite?.version ? `v${r.suite.version}` : ''}</small>
                    </td>
                    <td>{(r.models ?? []).join(', ') || '—'}</td>
                    <td>
                      <Badge state={r.state} />
                    </td>
                    <td>{r.leaderboard ? 'On' : 'Off'}</td>
                    <td>{when(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {list_pruns.empty}
          {list_pruns.pager}
        </>
      )}
    </Loading>
  );
}

function ExportsTab({ project }: { project: string }) {
  const { ws } = useGym();
  const { data, error } = useData<any>(`${wsBase(ws)}/projects/${project}/exports`);
  const list_exports = useClientList<any>(data?.items, {
    name: 'exports',
    text: (r) => `${r.id} ${r.result ?? ''}`,
  });
  return (
    <Loading data={data} error={error}>
      {() => (
        <>
          {list_exports.toolbar('Search exports')}
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Export</th>
                  <th>Received</th>
                  <th>Tasks</th>
                  <th>Result</th>
                  <th>Hash</th>
                </tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'left' }}>
                      No exports yet.
                    </td>
                  </tr>
                )}
                {list_exports.visible.map((e: any) => (
                  <tr key={e.export_id}>
                    <td>
                      <strong>{e.export_id}</strong>
                      <small>{e.reason}</small>
                    </td>
                    <td>{when(e.received_at)}</td>
                    <td>
                      {e.new_count +
                        e.superseding_count +
                        e.unchanged_count +
                        (e.map_attached_count || 0)}
                    </td>
                    <td>
                      {e.new_count} new · {e.superseding_count} superseding · {e.unchanged_count}{' '}
                      unchanged
                      {e.map_attached_count ? ` · ${e.map_attached_count} map attached` : ''} ·{' '}
                      {e.blocked_count} blocked
                      {e.blocked.map((b: any) => (
                        <small key={b.task_id}>
                          {b.task_id}: {b.reason} ({b.alias})
                        </small>
                      ))}
                    </td>
                    <td>
                      <Hash value={e.export_sha256} />
                      <small>
                        receipt <Hash value={e.receipt_sha256} />
                      </small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {list_exports.empty}
          {list_exports.pager}
        </>
      )}
    </Loading>
  );
}

function ruleOptionValue(o: any) {
  return JSON.stringify({
    kind: o.kind,
    pinned_version_id: o.pinned_version_id,
    seed_family: o.seed_family,
  });
}

function SelectionRules({
  project,
  reloadProject,
}: {
  project: string;
  reloadProject: () => void;
}) {
  const { ws, say, refreshTodo } = useGym();
  const query = useSearchParams();
  const router = useRouter();
  const view = useData<any>(`${wsBase(ws)}/projects/${project}/selection-rules`);
  const [alias, setAlias] = useState('');
  const [rule, setRule] = useState('');
  const [reason, setReason] = useState(
    query.get('fix') ? 'The pinned version can no longer be selected' : '',
  );
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const review = query.get('review');
  const reload = () => {
    view.reload();
    reloadProject();
    refreshTodo();
  };
  async function request() {
    setFailure(null);
    try {
      const current = view.data.aliases.find(
        (a: any) => a.alias === (alias || view.data.aliases[0].alias),
      );
      const o = JSON.parse(rule);
      const row = await send('POST', `${wsBase(ws)}/rule-overrides`, {
        project_id: project,
        alias: current.alias,
        to_rule: o,
        reason,
      });
      say(`Override ${row.short_id} requested; a binding approver other than you decides.`);
      setReason('');
      setRule('');
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const list_criteria = useClientList<any>(view.data?.criteria, {
    name: 'criteria',
    text: (r) => `${r.criterion_id ?? ''} ${r.name ?? ''}`,
  });
  const list_overrides = useClientList<any>(view.data?.overrides, {
    name: 'overrides',
    text: (r) => `${r.alias ?? ''} ${r.reason ?? ''} ${r.state ?? ''}`,
  });
  if (view.data?.compiled_project) {
    const compiled: CompiledTemplateView | null = view.data.compiled;
    return compiled ? (
      <CompiledChecks view={compiled} />
    ) : (
      <p>Scoring unavailable · the exact compiled activation is missing.</p>
    );
  }
  return (
    <Loading data={view.data} error={view.error}>
      {() => (
        <>
          {view.data.aliases.map((a: any) => (
            <section className="card" key={a.alias}>
              <div className="between">
                <div>
                  <strong>{a.alias}</strong> <small>contract {a.contract_id}</small>
                </div>
                <Env
                  ok={a.ok}
                  label={
                    a.ok
                      ? `Would bind now: ${short(a.would_bind)} · Qualified`
                      : `${a.code}: ${a.reason}`
                  }
                />
              </div>
              <div>
                Rule: <strong>{a.rule}</strong>{' '}
                {a.override && <Badge state="requested" label="override" />}
                {a.override && <small>template rule: {a.template_rule}</small>}
              </div>
              <small>The actual binding is made per run, at admission.</small>
              <details>
                <summary>Selection history ({a.history.length})</summary>
                <ul>
                  {a.history.map((h: any) => (
                    <li key={h.valid_from}>
                      <small>
                        {when(h.valid_from)} · {h.change_cause.replace(/_/g, ' ')} · {h.change_note}
                      </small>
                    </li>
                  ))}
                </ul>
              </details>
              {!a.ok && a.code === 'B2' && (
                <div className="banner">
                  No qualified version of {a.contract_id}.{' '}
                  {view.data.inbox_items.some((i: any) => i.kind === 'environment_defect')
                    ? 'Track the inbox item'
                    : 'Report an environment defect'}{' '}
                  on <Link href="/gym/admin/environments">Admin → Environments</Link>.
                </div>
              )}
            </section>
          ))}
          <section className="card">
            <h4>Evaluators · {view.data.criteria.length} criteria</h4>
            <small>
              Configurations are bound per run by rule, like environments (D20). Latest qualified: a
              new version starts a new leaderboard cohort. Pinned: its own leaderboard group.
            </small>
            <>
              {list_criteria.toolbar('Search criteria')}
              <div className="table-wrap scroll" style={{ maxHeight: 300 }}>
                <table>
                  <thead>
                    <tr>
                      <th>Criterion</th>
                      <th>Rule</th>
                      <th>Binds now</th>
                      <th>Scored by</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list_criteria.visible.map((cr: any) => (
                      <tr key={cr.criterion_id}>
                        <td>
                          {cr.criterion_id}
                          <small>
                            <Link
                              href={`/gym/admin/evaluators/${cr.configuration_id}/${cr.binds_now ?? 1}`}
                            >
                              {cr.configuration_id}
                            </Link>
                          </small>
                        </td>
                        <td>{cr.rule}</td>
                        <td>
                          <Env
                            ok={cr.ok}
                            label={cr.ok ? `v${cr.binds_now} · Qualified` : cr.reason}
                          />
                        </td>
                        <td style={{ textAlign: 'left' }}>
                          <ScoredBy s={cr.scoring} />
                          <HowScored s={cr.scoring} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {list_criteria.empty}
              {list_criteria.pager}
            </>
            {view.data.evaluator_history.length > 0 && (
              <details>
                <summary>
                  Evaluator selection history ({view.data.evaluator_history.length})
                </summary>
                <ul>
                  {view.data.evaluator_history.map((h: any) => (
                    <li key={h.criterion_id + h.valid_from}>
                      <small>
                        {when(h.valid_from)} · {h.criterion_id} · {h.change_note}
                      </small>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
          <section className="card">
            <h4>Overrides</h4>
            <>
              {list_overrides.toolbar('Search overrides')}
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Rule change</th>
                      <th>Reason</th>
                      <th>State</th>
                      <th>Decision</th>
                    </tr>
                  </thead>
                  <tbody>
                    {view.data.overrides.length === 0 && (
                      <tr>
                        <td colSpan={4} style={{ textAlign: 'left' }}>
                          No overrides.
                        </td>
                      </tr>
                    )}
                    {list_overrides.visible.map((o: any) => (
                      <tr key={o.id}>
                        <td>
                          {o.from_label} → {o.to_label}
                          <small>
                            {o.alias} · {o.short_id} · requested by {o.requested_by_name} ·{' '}
                            {when(o.requested_at)}
                          </small>
                        </td>
                        <td>{o.reason}</td>
                        <td>
                          <Badge state={o.decision} />
                        </td>
                        <td>
                          {o.decision === 'requested' ? (
                            <Link href={`?review=${o.short_id}`}>Review</Link>
                          ) : o.decided_by_name ? (
                            <small>
                              {o.decision === 'approved'
                                ? 'Approved'
                                : o.decision === 'rejected'
                                  ? 'Rejected'
                                  : 'Decided'}{' '}
                              by {o.decided_by_name}
                              {o.decision_note ? ` · ${o.decision_note}` : ''}
                            </small>
                          ) : null}
                          {o.decision === 'approved' &&
                            view.data.aliases.some((a: any) => a.override_id === o.id) && (
                              <button
                                onClick={async () => {
                                  try {
                                    await send(
                                      'POST',
                                      `${wsBase(ws)}/rule-overrides/${o.short_id}/remove`,
                                      {},
                                    );
                                    say(
                                      `Override ${o.short_id} removed; back to the template rule.`,
                                    );
                                    reload();
                                  } catch (e) {
                                    setFailure(e as GymApiError);
                                  }
                                }}
                              >
                                Remove override
                              </button>
                            )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {list_overrides.empty}
              {list_overrides.pager}
            </>
          </section>
          <section className="card">
            <h4>Request a rule change</h4>
            <small>
              An override changes the rule of one alias for this project; a binding approver other
              than you decides.
            </small>
            <div className="grid3">
              <label>
                Alias
                <select value={alias} onChange={(e) => setAlias(e.target.value)}>
                  {view.data.aliases.map((a: any) => (
                    <option key={a.alias} value={a.alias}>
                      {a.alias}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                New rule
                <select
                  value={rule}
                  onChange={(e) => setRule(e.target.value)}
                  aria-label="New rule"
                >
                  <option value="">Choose…</option>
                  {(
                    view.data.aliases.find(
                      (a: any) => a.alias === (alias || view.data.aliases[0]?.alias),
                    )?.options ?? []
                  )
                    .filter((o: any) => !o.current)
                    .map((o: any) => (
                      <option
                        key={ruleOptionValue(o)}
                        value={ruleOptionValue(o)}
                        disabled={!!HELD_VERSIONS[o.selects]}
                        title={HELD_VERSIONS[o.selects]}
                      >
                        {o.label} (selects {short(o.selects)}, {o.cases} cases)
                        {HELD_VERSIONS[o.selects] ? ' · held by the owner' : ''}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Reason
                <input
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  aria-label="Reason"
                />
              </label>
            </div>
            <div className="row">
              <button className="primary" disabled={!rule || !reason.trim()} onClick={request}>
                Request override
              </button>
            </div>
            <Failure error={failure} />
          </section>
          {review && (
            <ReviewPanel
              override={view.data.overrides.find((o: any) => o.short_id === review)}
              me={view.data.me}
              close={() => router.replace(`/gym/projects/${project}/selection-rules`)}
              done={reload}
            />
          )}
        </>
      )}
    </Loading>
  );
}

function ReviewPanel({
  override,
  me,
  close,
  done,
}: {
  override: any;
  me: any;
  close: () => void;
  done: () => void;
}) {
  const { ws, say } = useGym();
  const [ack, setAck] = useState(false);
  const [note, setNote] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  if (!override) return null;
  const r = override.review;
  const mine = !r.different_person;
  const canDecide = override.decision === 'requested' && !mine && r.you_are_approver;
  async function decide(decision: 'approved' | 'rejected') {
    setFailure(null);
    try {
      await send('POST', `${wsBase(ws)}/rule-overrides/${override.short_id}/decision`, {
        decision,
        note,
        new_cohort_acknowledged: ack,
      });
      say(`Override ${override.short_id} ${decision}.`);
      done();
      close();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <>
      <div className="backdrop" onClick={close} />
      <section className="drawer" role="dialog" aria-label={`Review override ${override.short_id}`}>
        <div className="between">
          <h3>Review override {override.short_id}</h3>
          <Badge state={override.decision} />
        </div>
        <dl className="kv">
          <dt>Alias</dt>
          <dd>{override.alias}</dd>
          <dt>Rule now</dt>
          <dd>
            {override.from_label} → selects {short(override.from_version_id)}
          </dd>
          <dt>Requested rule</dt>
          <dd>
            {override.to_label} → selects {short(r.selects_now)}
          </dd>
          <dt>Reason</dt>
          <dd>{override.reason}</dd>
          <dt>Requested by</dt>
          <dd>
            {override.requested_by_name} · {when(override.requested_at)}
          </dd>
        </dl>
        <div className="check">
          <i className={r.different_person ? 'ok' : 'no'}>{r.different_person ? '✓' : '✕'}</i>
          <span>
            Different person
            <small>
              Requested by {override.requested_by_name}; you are {me.name}
              {mine ? ' (the requester cannot decide)' : ''}
            </small>
          </span>
        </div>
        <div className="check">
          <i className={r.you_are_approver ? 'ok' : 'no'}>{r.you_are_approver ? '✓' : '✕'}</i>
          <span>
            Binding approver
            <small>
              {r.you_are_approver
                ? 'You may approve rule overrides'
                : 'You are not a binding approver'}
            </small>
          </span>
        </div>
        <div className="check">
          <i className={r.version_safe ? 'ok' : 'no'}>{r.version_safe ? '✓' : '✕'}</i>
          <span>
            Version is safe to use
            <small>Qualified, same contract, not deprecated (checked by the RL Gym)</small>
          </span>
        </div>
        <div className="check">
          <i className={r.data_change ? 'no' : 'ok'}>{r.data_change ? '!' : '✓'}</i>
          <span>
            Data change
            <small>
              {r.data_change
                ? 'The seed family changes: results are not comparable with earlier runs; the leaderboard starts a new cohort.'
                : 'Same seed family'}
            </small>
          </span>
        </div>
        <div className="check">
          <i>·</i>
          <span>
            Impact
            <small>
              {r.tasks_affected} tasks · {r.impact}
            </small>
          </span>
        </div>
        <div className="check">
          <i>·</i>
          <span>
            Lasts
            <small>Until removed; Remove override returns the alias to the template's rule.</small>
          </span>
        </div>
        {r.data_change && (
          <label className="row">
            <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> I
            understand results will start a new cohort
          </label>
        )}
        <label>
          Decision note (required to reject)
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} />
        </label>
        <div className="row">
          <button
            className="primary"
            disabled={!canDecide || (r.data_change && !ack)}
            onClick={() => decide('approved')}
          >
            Approve
          </button>
          <button disabled={!canDecide || !note.trim()} onClick={() => decide('rejected')}>
            Reject
          </button>
          <button onClick={close}>Close</button>
        </div>
        <Failure error={failure} />
      </section>
    </>
  );
}

// A task package's actor or private part, whatever its shape (the ADI Forge stub's fields, or Authoring's
// praxis.authored-task-package.v1 profile, title, sections and workflow): known fields get their label, every other
// field is shown by name; nested values are shown as formatted JSON.
const ACTOR_LABELS: Record<string, string> = {
  assignment: 'Assignment',
  inputs: 'Inputs',
  tools: 'Tools',
  output_contract: 'Output',
};
const PRIVATE_LABELS: Record<string, string> = {
  rubric: 'Rubric',
  criteria: 'Criteria',
  points_each: 'Points each',
  pass_mark: 'Pass mark',
  expected: 'Expected',
};

function PartView({ value, labels }: { value: any; labels: Record<string, string> }) {
  if (!value || typeof value !== 'object') return <small>Not in this package.</small>;
  const keys = [
    ...Object.keys(labels).filter((k) => k in value),
    ...Object.keys(value).filter((k) => !(k in labels)),
  ];
  return (
    <dl className="kv">
      {keys.map((k) => {
        const v = value[k];
        const text =
          v === null || v === undefined
            ? '—'
            : typeof v !== 'object'
              ? String(v)
              : Array.isArray(v) && v.every((x) => typeof x !== 'object')
                ? v.join(', ')
                : null;
        return (
          <Fragment key={k}>
            <dt>{labels[k] ?? k.replace(/_/g, ' ')}</dt>
            <dd>{text ?? <pre className="part-json">{JSON.stringify(v, null, 2)}</pre>}</dd>
          </Fragment>
        );
      })}
    </dl>
  );
}
