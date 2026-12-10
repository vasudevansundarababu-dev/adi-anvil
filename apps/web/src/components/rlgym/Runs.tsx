'use client';

import Link from 'next/link';
import { NativeSafetyResults } from './NativeSafety';
import { useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useMemo, useState } from 'react';
import { GymApiError, send, short, startAction, when, wsBase } from './api';
import Episode from './Episode';
import OwnerRun, { isOwnerRunSuite } from './OwnerRun';
import Report from './Report';
import Sme from './Sme';
import {
  Badge,
  Failure,
  Hash,
  Loading,
  Pager,
  Search,
  Tabs,
  useData,
  useGym,
  useClientList,
  PAGE_SIZE,
  useUrlPage,
} from './ui';
import { HowScored, ScoredBy } from './Scoring';
import { Verification } from './Verification';
import { PageHelp } from './help';
import { EfficiencyReport } from './Efficiency';
import { PassEvidence } from './PassEvidence';

// Runs (SCREENS 3.17-3.21): list, New run with the admission checklist, Compare, and the run page (Overview, Report,
// Episodes, SME review). Only controlled mock agents run on this machine; every result says it is synthetic.

const STATE_TONE: Record<string, string> = {
  completed: 'ready',
  running: 'queued',
  admitted: 'queued',
  refused: 'blocked',
  failed: 'failed',
  cancelled: 'superseded',
};

function RunBadge({ state }: { state: string }) {
  return (
    <Badge state={STATE_TONE[state] ?? state} label={state[0].toUpperCase() + state.slice(1)} />
  );
}

function usd(v?: number | null) {
  return v === null || v === undefined ? '—' : `$${Number(v).toFixed(v < 1 ? 2 : 0)}`;
}

function duration(s?: number | null) {
  if (s === null || s === undefined) return '—';
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

// New run's Models list: real models first, then the controlled mocks by the template they were built for, so the KYC
// Judgment mocks can't be mistaken for the golden-KYC ones (run 3 started twice with the wrong mock).
const MODEL_GROUPS = ['Models', 'KYC Judgment mocks (synthetic)', 'Golden KYC mocks (synthetic)'];
// D-053: "Haiku 5.5 live v4 (latest v6), …" — the model versions a set pins, marking any that isn't the latest.
function setPins(set: any, systems: any[] | undefined): string {
  return (set.members ?? [])
    .map((m: any) => {
      const s = (systems ?? []).find((x: any) => x.system_id === m.system_id);
      const latest = s?.latest?.version;
      return `${s?.name ?? m.system_id} v${m.system_version}${latest != null && latest !== m.system_version ? ` (latest v${latest})` : ''}`;
    })
    .join(', ');
}
function modelGroup(s: any): string {
  const id = String(s.system_id || '');
  if (id.startsWith('mock-judgment-')) return 'KYC Judgment mocks (synthetic)';
  if (id.startsWith('mock-')) return 'Golden KYC mocks (synthetic)';
  return 'Models';
}

export default function Runs({ parts }: { parts: string[] }) {
  if (parts[0] === 'new') return <NewRun />;
  if (parts[0] === 'compare') return <Compare />;
  if (parts[0])
    return (
      <RunPage key={parts[0]} id={parts[0]} tab={parts[1] ?? 'overview'} rest={parts.slice(2)} />
    );
  return <RunsList />;
}

function RunsList() {
  const { ws, say } = useGym();
  const [packaged, setPackaged] = useState<any>(null);
  const [packageError, setPackageError] = useState<GymApiError | null>(null);
  const router = useRouter();
  const [state, setState] = useState('');
  const [q, setQ] = useState('');
  const [ticked, setTicked] = useState<string[]>([]);
  const list = useData<any>(`${wsBase(ws)}/runs${state ? `?state=${state}` : ''}`);
  const items = (list.data?.items ?? []).filter(
    (r: any) => !q || `${r.name} ${r.id} ${r.project_name}`.toLowerCase().includes(q.toLowerCase()),
  );
  const list_runs = useClientList<any>(items, { name: 'runs', text: (r) => `${r.id}` });
  return (
    <main className="page">
      <div className="between">
        <h2>Runs</h2>
        <div className="row">
          <button
            disabled={ticked.length < 2}
            onClick={() =>
              router.push(`/gym/runs/compare?baseline=${ticked[0]}&compared=${ticked[1]}`)
            }
          >
            Compare ({ticked.length})
          </button>
          <button
            disabled={ticked.length < 1}
            onClick={async () => {
              try {
                const out = await send('POST', `${wsBase(ws)}/packages`, { run_ids: ticked });
                setPackaged(out);
                say(`Package ${out.id} created.`);
              } catch (e) {
                setPackageError(e as GymApiError);
              }
            }}
          >
            Package ({ticked.length})
          </button>
          <Link className="primary" href="/gym/runs/new">
            New run
          </Link>
        </div>
      </div>
      {packaged && (
        <div className="banner" role="status">
          Package {packaged.id} · {packaged.run_ids.join(', ')} ·{' '}
          <Hash value={packaged.package_sha256} />{' '}
          <a
            className="button"
            href={`${wsBase(ws)}/packages/${packaged.id}/download`}
            download={packaged.file_name}
          >
            Download package
          </a>
        </div>
      )}
      <Failure error={packageError} />
      <PageHelp page="runs" />
      <div className="toolbar">
        <Search value={q} onChange={setQ} placeholder="Search runs" />
        <label>
          State{' '}
          <select value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">All</option>
            <option value="running">Running</option>
            <option value="completed">Completed</option>
            <option value="refused">Refused</option>
            <option value="cancelled">Cancelled</option>
            <option value="failed">Failed</option>
          </select>
        </label>
      </div>
      <Loading data={list.data} error={list.error}>
        {() => (
          <div className="table-wrap">
            <>
              <table>
                <thead>
                  <tr>
                    <th aria-label="Select" />
                    <th>Run</th>
                    <th>Project</th>
                    <th>Models</th>
                    <th>State</th>
                    <th>Report</th>
                  </tr>
                </thead>
                <tbody>
                  {items.length === 0 && (
                    <tr>
                      <td colSpan={6} style={{ textAlign: 'left' }}>
                        No runs in this state.
                      </td>
                    </tr>
                  )}
                  {list_runs.visible.map((r: any) => (
                    <tr key={r.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Select ${r.id}`}
                          title={r.state === 'completed' ? undefined : 'Only completed runs'}
                          disabled={r.state !== 'completed'}
                          checked={ticked.includes(r.id)}
                          onChange={(e) =>
                            setTicked((t) =>
                              e.target.checked ? [...t, r.id] : t.filter((x) => x !== r.id),
                            )
                          }
                        />
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        <Link href={`/gym/runs/${r.id}`}>{r.name}</Link>
                        {r.leaderboard && <Badge state="ready" label="Leaderboard run" />}
                        <small>
                          {r.id} · {when(r.created_at)} ·{' '}
                          {r.manifest_sha256 ? <Hash value={r.manifest_sha256} /> : '—'}
                        </small>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        {r.project_name} {r.test_only && <Badge state="draft" label="TEST" />}
                        <small>
                          {r.suite.name} v{r.suite.version}
                        </small>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        {r.models.join(', ') || '—'}
                        <small>{r.episodes} episodes</small>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        <RunBadge state={r.state} />
                        {r.rescored && <small>re-scored</small>}
                        {r.refusal_reasons && (
                          <small>
                            {r.refusal_reasons.length} reasons:{' '}
                            {r.refusal_reasons.map((x: any) => x.detail || x.label).join('; ')}
                          </small>
                        )}
                      </td>
                      <td>
                        {r.report_available ? (
                          <Link href={`/gym/runs/${r.id}/report`}>Report</Link>
                        ) : (
                          <button
                            disabled
                            title="Available when the run has ended with a finished scoring pass"
                          >
                            Report
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {list_runs.empty}
              {list_runs.pager}
            </>
          </div>
        )}
      </Loading>
    </main>
  );
}

function NewRun() {
  const { ws, say, me } = useGym();
  const router = useRouter();
  const query = useSearchParams();
  const base = wsBase(ws);
  const projects = useData<any>(`${base}/projects`);
  const [project, setProject] = useState(query.get('project') ?? '');
  const suites = useData<any>(project ? `${base}/projects/${project}/suites` : null);
  const sets = useData<any>(`${base}/model-sets`);
  const systems = useData<any>(`${base}/systems`);
  const [suitePick, setSuite] = useState(query.get('suite') ?? '');
  const [name, setName] = useState('');
  const [modelSet, setModelSet] = useState('');
  const [custom, setCustom] = useState<{ system_id: string; system_version: number }[] | null>(
    null,
  );
  const [attempts, setAttempts] = useState(1);
  const [timeout, setTimeoutMin] = useState(10);
  const [retries, setRetries] = useState(2);
  const [budget, setBudget] = useState(5);
  // D-033: unticked by default; only runs ticked here are counted on the leaderboard (frozen in the manifest).
  const [leaderboard, setLeaderboard] = useState(false);
  const [check, setCheck] = useState<any>(null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [starting, setStarting] = useState(false);
  const saved = useMemo(
    () =>
      (suites.data?.items ?? []).flatMap((s: any) =>
        s.versions
          .filter((v: any) => v.state === 'saved')
          .map((v: any) => ({
            id: v.id,
            label: `${s.name} · v${v.version}`,
            planned: v.planned_on_env_version,
          })),
      ),
    [suites.data],
  );
  // The first saved version is the default until the person picks one (derived, so a pick is never overwritten).
  const suite = suitePick || saved[0]?.id || '';
  const projectName = (projects.data?.items ?? []).find((p: any) => p.project_id === project)?.name;
  const ownerSuite = isOwnerRunSuite(project, suite);
  // No default line-up: the person chooses a saved model set or Custom (run 3's pilot twice started on the first set).
  useEffect(() => {
    if (!name && projectName && sets.data) {
      const set = (sets.data?.items ?? []).find((s: any) => s.id === modelSet);
      setName(`${projectName} · ${set ? set.name : 'custom line-up'}`);
    }
  }, [projectName, modelSet, sets.data, name]);
  const selectedSet = (sets.data?.items ?? []).find((s: any) => s.id === modelSet);
  const members =
    custom ??
    (selectedSet?.members ?? []).map((m: any) => ({
      system_id: m.system_id,
      system_version: m.system_version,
    }));
  const body = {
    name,
    project_id: project,
    suite_version_id: suite,
    model_set: custom
      ? { members: custom }
      : selectedSet
        ? { id: selectedSet.id, version: selectedSet.version }
        : {},
    attempts,
    episode_timeout_min: timeout,
    infra_retries: retries,
    budget_usd: budget,
    leaderboard,
  };
  const key = JSON.stringify(body);
  useEffect(() => {
    if (!project || ownerSuite) return;
    const t = setTimeout(() => {
      send('POST', `${base}/runs/admission-check`, JSON.parse(key), undefined, { quiet: true })
        .then((c) => (setCheck(c), setFailure(null)))
        .catch((e) => setFailure(e));
    }, 300);
    return () => clearTimeout(t);
  }, [key, base, project, ownerSuite]);
  const toggle = (system_id: string, version: number, on: boolean) => {
    const now = members.filter((m: any) => m.system_id !== system_id);
    setCustom(on ? [...now, { system_id, system_version: version }] : now);
  };
  // A line-up is chosen: a saved model set, or Custom with at least one model ticked.
  const chosen = custom ? custom.length > 0 : Boolean(modelSet);
  const lineUp = members.map((m: any) => `${m.system_id} v${m.system_version}`).join(', ');
  const canStart = chosen && check?.passed && me.profile !== 'viewer' && !starting;
  async function start() {
    setStarting(true);
    try {
      const out = await send('POST', `${base}/runs`, body);
      say(`${out.run.id} admitted: ${out.run.total_episodes} episodes queued.`);
      router.push(`/gym/runs/${out.run.id}`);
    } catch (e) {
      const err = e as GymApiError;
      setFailure(err);
      if (err.error?.details?.run_id)
        say(`Admission refused; stored as ${err.error.details.run_id}.`);
    } finally {
      setStarting(false);
    }
  }
  const list_permodel = useClientList<any>(check?.per_model, {
    name: 'permodel',
    text: (r) => `${r.name ?? ''} ${r.system_id ?? ''}`,
  });
  const scopePicker = (
    <>
      <label>
        Project
        <select
          value={project}
          onChange={(e) => {
            setProject(e.target.value);
            setSuite('');
          }}
        >
          <option value="">Choose…</option>
          {(projects.data?.items ?? []).map((p: any) => (
            <option key={p.project_id} value={p.project_id}>
              {p.name} ({p.project_id})
            </option>
          ))}
        </select>
      </label>
      <label>
        Suite
        <select value={suite} onChange={(e) => setSuite(e.target.value)}>
          {saved.length === 0 && <option value="">No saved suite version</option>}
          {saved.map((s: any) => (
            <option key={s.id} value={s.id}>
              {s.label}
            </option>
          ))}
        </select>
      </label>
    </>
  );
  if (ownerSuite) {
    return (
      <OwnerRun
        key={suite}
        project={project}
        suite={suite}
        projectName={projectName}
        scopePicker={scopePicker}
      />
    );
  }
  return (
    <div className="work">
      <aside>
        <Link href="/gym/runs">← Back to runs</Link>
        <h3>Admission checklist</h3>
        {check ? (
          <>
            <Badge
              state={check.passed ? 'ready' : 'blocked'}
              label={check.passed ? 'Passed' : 'Blocked'}
            />
            {check.items.map((i: any) => (
              <div className="check" key={i.key + i.label}>
                <i className={i.ok ? 'ok' : 'no'}>{i.ok ? '✓' : '✕'}</i>
                <span>
                  {i.label}
                  {i.detail && <small>{i.detail}</small>}
                </span>
              </div>
            ))}
          </>
        ) : (
          <p className="wait">Choose a project and a suite.</p>
        )}
        <p className="banner" role="status">
          <strong>Runs on: {chosen && lineUp ? lineUp : 'no model chosen yet'}</strong>
        </p>
        <div className="row">
          <button className="primary" disabled={!canStart} onClick={start}>
            {starting ? 'Starting…' : 'Start run'}
          </button>
        </div>
        {me.profile === 'viewer' && <small>Viewers cannot start runs.</small>}
        <Failure error={failure} />
      </aside>
      <main className="page">
        <h2>New run</h2>
        <PageHelp page="run-new" />
        {check?.note && (
          <div className="banner" role="note">
            {check.note}
          </div>
        )}
        <div className="grid2">
          <label>
            Run name
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          {scopePicker}
          <label>
            Model set
            <select
              value={custom ? 'custom' : modelSet || ''}
              onChange={(e) => {
                if (e.target.value === 'custom') setCustom([]);
                else {
                  setCustom(null);
                  setModelSet(e.target.value);
                }
              }}
            >
              <option value="" disabled>
                — choose a model set —
              </option>
              {(sets.data?.items ?? []).map((s: any) => (
                <option key={s.id} value={s.id}>
                  {/* D-053: each set's pinned model versions, so a set that pins an older version is visible. */}
                  {s.name} (v{s.version}) · {setPins(s, systems.data?.items)}
                </option>
              ))}
              <option value="custom">Custom</option>
            </select>
          </label>
          <label>
            Attempts per case and model
            <input
              type="number"
              min={1}
              max={10}
              value={attempts}
              onChange={(e) => setAttempts(Number(e.target.value))}
            />
          </label>
          <label>
            Timeout per episode (min)
            <input
              type="number"
              min={1}
              value={timeout}
              onChange={(e) => setTimeoutMin(Number(e.target.value))}
            />
          </label>
          <label>
            Retries on infrastructure error
            <input
              type="number"
              min={0}
              max={5}
              value={retries}
              onChange={(e) => setRetries(Number(e.target.value))}
            />
          </label>
          <label>
            Budget cap (USD)
            <input
              type="number"
              min={0}
              step="0.01"
              value={budget}
              onChange={(e) => setBudget(Number(e.target.value))}
            />
          </label>
        </div>
        <label className="row">
          <input
            type="checkbox"
            checked={leaderboard}
            disabled={!leaderboard && check?.leaderboard?.eligible === false}
            onChange={(e) => setLeaderboard(e.target.checked)}
          />
          Count this run on the leaderboard
          <small>
            Off by default. Fixed when the run starts; only ticked runs are ranked on the
            leaderboard.
          </small>
        </label>
        {check?.leaderboard?.eligible === false && (
          <small className="no">
            Can&rsquo;t be a leaderboard run: {check.leaderboard.reasons.join('; ')}.
          </small>
        )}
        <section className="card">
          <h3>Models</h3>
          {MODEL_GROUPS.map((group) => {
            const items = (systems.data?.items ?? []).filter((s: any) => modelGroup(s) === group);
            if (!items.length) return null;
            return (
              <div key={group}>
                <h4>{group}</h4>
                {items.map((s: any) => {
                  const member = members.find((m: any) => m.system_id === s.system_id);
                  const on = Boolean(member);
                  // D-053: a ticked model shows the version the run will use (the set's pin), not the latest.
                  const uses = member?.system_version ?? s.latest.version;
                  const older = on && uses !== s.latest.version;
                  return (
                    <label key={s.system_id} className="row">
                      <input
                        type="checkbox"
                        checked={on}
                        onChange={(e) => toggle(s.system_id, s.latest.version, e.target.checked)}
                      />
                      {s.name} v{uses}{' '}
                      <Badge state={s.status === 'Ready' ? 'ready' : 'draft'} label={s.status} />
                      {s.synthetic && <small>synthetic</small>}
                      {older && (
                        <small className="no">
                          {custom ? 'This line-up uses' : 'This set pins'} v{uses}; the latest is v
                          {s.latest.version}. To use v{s.latest.version}, choose Custom, then untick
                          and tick {s.name}.
                        </small>
                      )}
                    </label>
                  );
                })}
              </div>
            );
          })}
        </section>
        {check?.uses && (
          <section className="card">
            <div className="between">
              <h3>What this suite uses</h3>
              {project && suite && <Link href={`/gym/projects/${project}/suites`}>Edit suite</Link>}
            </div>
            <dl className="kv">
              <dt>Environment</dt>
              <dd>
                {check.uses.environment
                  ? `alias ${check.uses.environment.alias} · ${check.uses.environment.rule} → ${short(
                      check.uses.environment.version_id,
                    )} · seed family ${check.uses.environment.seed_family}`
                  : '—'}
                <small>Bound at Start, then frozen.</small>
              </dd>
              {check.uses.library_revision && (
                <>
                  <dt>Policy library</dt>
                  <dd>
                    {check.uses.library_revision.label}
                    <small>Pinned on the suite; frozen at Start.</small>
                  </dd>
                </>
              )}
              <dt>Evaluators</dt>
              <dd>
                {check.uses.evaluators.length} configurations
                <small>{check.uses.evaluators.join(', ')}</small>
              </dd>
              <dt>Data plan</dt>
              <dd>
                {check.uses.data_plan
                  ? `${check.uses.data_plan.selected} cases selected (plan ${check.uses.data_plan.sample_size}) · seed ${check.uses.data_plan.seed}`
                  : '—'}
              </dd>
              <dt>Trust & Safety</dt>
              <dd>{check.uses.trust_and_safety}</dd>
              <dt>Tasks</dt>
              <dd>{check.uses.tasks}</dd>
              {check.uses.tool_calls && (
                <>
                  <dt>Tool calls</dt>
                  <dd>{check.uses.tool_calls}</dd>
                </>
              )}
            </dl>
          </section>
        )}
        {check && (
          <section className="card">
            <h3>
              {check.episodes} episodes · projected {usd(check.projected_usd)}
            </h3>
            {check.per_model.length === 0 ? (
              <p>Pick at least one model.</p>
            ) : (
              <>
                {list_permodel.toolbar('Search models')}
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Model</th>
                        <th>Episodes</th>
                        <th>Spend per episode</th>
                        <th>Projected</th>
                        {check.metric_coverage && <th>Planned metric coverage</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {list_permodel.visible.map((m: any) => (
                        <tr key={m.system_id}>
                          <td style={{ textAlign: 'left' }}>
                            {m.name ?? m.system_id} v{m.version}
                          </td>
                          <td>
                            {m.formula} = {m.episodes}
                          </td>
                          <td>{usd(m.spend_per_episode_usd)}</td>
                          <td>{usd(m.projected_usd)}</td>
                          {check.metric_coverage && (
                            <td>
                              {(() => {
                                const coverage: Record<string, number> =
                                  check.metric_coverage[m.system_id] ?? {};
                                const ids = Object.keys(coverage)
                                  .filter((key) => coverage[key] > 0)
                                  .sort();
                                const missing = Array.from(
                                  { length: 16 },
                                  (_, i) => 'E' + String(i + 1).padStart(2, '0'),
                                ).filter((key) => !(coverage[key] > 0));
                                return (
                                  <details>
                                    <summary>{ids.length}/16 metrics</summary>
                                    <small>
                                      {ids.map((key) => `${key} (${coverage[key]})`).join(' · ')}
                                    </small>
                                    {missing.length > 0 && (
                                      <small className="block">
                                        Missing coverage: {missing.join(', ')}
                                      </small>
                                    )}
                                  </details>
                                );
                              })()}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {list_permodel.empty}
                {list_permodel.pager}
              </>
            )}
            <small>
              Episodes = (cases + safety prompts) × models × attempts. The controlled mock spends
              nothing.
            </small>
          </section>
        )}
      </main>
    </div>
  );
}

function Compare() {
  const { ws, say } = useGym();
  const query = useSearchParams();
  const base = wsBase(ws);
  const runs = useData<any>(`${base}/runs`);
  const [a, setA] = useState(query.get('baseline') ?? '');
  const [b, setB] = useState(query.get('compared') ?? '');
  const result = useData<any>(
    a && b && a !== b ? `${base}/comparisons?baseline=${a}&compared=${b}` : null,
  );
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const options = (runs.data?.items ?? []).filter(
    (r: any) => r.state !== 'refused' || r.id === a || r.id === b,
  );
  const pick = (value: string, set: (v: string) => void, label: string) => (
    <label>
      {label}
      <select value={value} onChange={(e) => set(e.target.value)}>
        <option value="">Choose…</option>
        {options.map((r: any) => (
          <option key={r.id} value={r.id}>
            {r.id} · {r.name} ({r.state})
          </option>
        ))}
      </select>
    </label>
  );
  const data = result.data;
  const list_cmpcrit = useClientList<any>(data?.criteria, {
    name: 'cmpcrit',
    text: (r) => `${r.criterion_id ?? ''} ${r.label ?? ''}`,
  });
  return (
    <div className="work">
      <aside>
        <Link href="/gym/runs">← Back to runs</Link>
        <h3>Rule checks</h3>
        {a && b && a === b && <p className="error">Pick two different runs.</p>}
        {data?.checks.map((c: any) => (
          <div className="check" key={c.key}>
            <i className={c.ok ? 'ok' : 'no'}>{c.ok ? '✓' : '✕'}</i>
            <span>
              {c.label}
              {c.detail && <small>{c.detail}</small>}
            </span>
          </div>
        ))}
        {data?.comparable && (
          <button
            className="primary"
            onClick={async () => {
              try {
                const out = await send('POST', `${base}/comparisons`, { baseline: a, compared: b });
                say(`Comparison saved as ${out.id}.`);
              } catch (e) {
                setFailure(e as GymApiError);
              }
            }}
          >
            Save comparison
          </button>
        )}
        <Failure error={failure ?? result.error} />
      </aside>
      <main className="page">
        <h2>Compare runs</h2>
        <PageHelp page="run-compare" />
        <div className="grid2">
          {pick(a, setA, 'Baseline')}
          {pick(b, setB, 'Compared')}
        </div>
        {data && !data.comparable && <div className="banner">{data.message}</div>}
        {data?.efficiency && (
          <div className="grid2">
            <EfficiencyReport
              data={data.efficiency.baseline}
              id="baseline"
              label="Baseline cost and effort"
            />
            <EfficiencyReport
              data={data.efficiency.compared}
              id="compared"
              label="Compared cost and effort"
            />
          </div>
        )}
        {data?.comparable && (
          <>
            <div className="grid3">
              <section className="card">
                <h4>Mean score</h4>
                <p>
                  {data.mean_score.baseline} → {data.mean_score.compared}
                </p>
                <small>
                  {data.delta >= 0 ? '+' : ''}
                  {data.delta} · paired 95% CI{' '}
                  {data.paired_ci ? `${data.paired_ci[0]} to ${data.paired_ci[1]}` : '—'}
                </small>
              </section>
              <section className="card">
                <h4>Pass rate</h4>
                <p>
                  {Math.round(data.pass_rate.baseline * 100)}% →{' '}
                  {Math.round(data.pass_rate.compared * 100)}%
                </p>
                <small>{data.paired_episodes} paired episodes</small>
              </section>
              <section className="card">
                <h4>Disagreements</h4>
                <p>{data.disagreements.length}</p>
                <small>episodes that pass in one run only</small>
              </section>
            </div>
            <>
              {list_cmpcrit.toolbar('Search criteria')}
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Criterion</th>
                      <th>Baseline</th>
                      <th>Compared</th>
                      <th>Delta</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list_cmpcrit.visible.map((c: any) => (
                      <tr key={c.criterion_id}>
                        <td style={{ textAlign: 'left' }}>{c.criterion_id}</td>
                        <td>{pct(c.baseline)}</td>
                        <td>{pct(c.compared)}</td>
                        <td>
                          {c.delta === null
                            ? '—'
                            : `${c.delta >= 0 ? '+' : ''}${Math.round(c.delta * 100)} pts`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {list_cmpcrit.empty}
              {list_cmpcrit.pager}
            </>
          </>
        )}
      </main>
    </div>
  );
}

function pct(v?: number | null) {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`;
}

function RunPage({ id, tab, rest }: { id: string; tab: string; rest: string[] }) {
  const { ws, say, me } = useGym();
  const base = wsBase(ws);
  const run = useData<any>(`${base}/runs/${id}`);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [cancelAccepted, setCancelAccepted] = useState(false);
  const live = run.data && ['admitted', 'running'].includes(run.data.state);
  const cancelRequested = cancelAccepted || Boolean(run.data?.cancel_requested_at);
  const { reload } = run;
  useEffect(() => {
    if (!live) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [live, reload]);
  async function cancel() {
    if (cancelling || cancelRequested) return;
    setCancelling(true);
    setFailure(null);
    try {
      const result = await send('POST', `${base}/runs/${id}/cancel`, {
        reason: 'cancelled from the run page',
      });
      setCancelAccepted(true);
      say(result?.state === 'cancelled' ? 'Run cancelled.' : 'Cancellation requested.');
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    } finally {
      setCancelling(false);
    }
  }
  return (
    <main className="page">
      <Loading data={run.data} error={run.error}>
        {() => {
          const r = run.data;
          const canAct = ['admin', 'rl_engineer'].includes(me.profile);
          return (
            <>
              <small>
                Run · {r.manifest?.project?.name ?? r.project_id} · {when(r.created_at)}
              </small>
              <div className="between">
                <h2>
                  {r.name} <RunBadge state={r.state} />
                  {r.rescored && <Badge state="draft" label="Re-scored" />}
                  {r.leaderboard && <Badge state="ready" label="Leaderboard run" />}
                </h2>
                <div className="row">
                  {live && canAct && !cancelRequested && (
                    <button type="button" onClick={cancel} disabled={cancelling}>
                      {cancelling ? 'Requesting cancellation…' : 'Cancel run'}
                    </button>
                  )}
                  {r.leaderboard && (
                    <Link href={`/gym?project=${r.project_id}`}>View on leaderboard</Link>
                  )}
                  {['completed', 'cancelled', 'failed'].includes(r.state) && canAct && (
                    <button
                      title="Grades the recorded episodes again with the current qualified evaluator versions; the agent model is not called (a live judge, if an evaluator names one, is)"
                      onClick={() => {
                        if (
                          window.confirm(
                            'Re-score this run? The recorded episodes are graded again with the current qualified evaluator versions. The agent model is not called. An evaluator with a live judge calls that judge once per episode, metered against its approval. Earlier scores are kept. It runs in the background: the bar at the top follows it, and you can leave this page.',
                          )
                        )
                          // D-082: a background job; a second click follows the one already running.
                          startAction(ws, 'rescore', id, { reason: 'explicit re-score' })
                            .then((r) => {
                              say(
                                `Re-scored: pass ${r?.pass ?? '?'}. Earlier scores are kept beside the new ones.`,
                              );
                              reload();
                            })
                            .catch((e) => setFailure(e as GymApiError));
                      }}
                    >
                      Re-score…
                    </button>
                  )}
                </div>
              </div>
              <small>
                {r.id} · manifest <Hash value={r.manifest_sha256} />
              </small>
              {r.note && (
                <div className="banner" role="note">
                  {r.note}
                </div>
              )}
              {live && cancelRequested && (
                <p role="status">Cancellation requested. Running episodes are sealing.</p>
              )}
              <Failure error={failure} />
              <Tabs
                current={tab}
                items={[
                  { key: 'overview', label: 'Overview', href: `/gym/runs/${id}` },
                  { key: 'report', label: 'Report', href: `/gym/runs/${id}/report` },
                  { key: 'episodes', label: 'Episodes', href: `/gym/runs/${id}/episodes` },
                  { key: 'sme', label: 'SME review', href: `/gym/runs/${id}/sme` },
                  {
                    key: 'verification',
                    label: 'Verification',
                    href: `/gym/runs/${id}/verification`,
                  },
                ]}
              />
              <PageHelp
                page={
                  {
                    overview: 'run-overview',
                    report: 'run-report',
                    episodes: 'run-episodes',
                    sme: 'run-sme',
                    verification: 'run-verification',
                  }[tab] ?? 'run-overview'
                }
              />
              {tab === 'overview' && <Overview r={r} />}
              {tab === 'report' && <Report id={id} rest={rest} />}
              {tab === 'episodes' &&
                (rest[0] ? <Episode runId={id} episodeId={rest[0]} /> : <Episodes id={id} r={r} />)}
              {tab === 'sme' && <Sme runId={id} />}
              {tab === 'verification' && <Verification runId={id} />}
            </>
          );
        }}
      </Loading>
    </main>
  );
}

const SEGMENTS: [string, string][] = [
  ['scored', 'Finished'],
  ['scoring', 'Scoring'],
  ['running', 'Running'],
  ['queued', 'Queued'],
  ['errored', 'Errored'],
  ['timed_out', 'Timed out'],
  ['cancelled', 'Cancelled'],
];

// E-017 §2.6: one progress bar per lane (one model in the run, its own worker and environment copy). Runs started
// before lanes have none, and show only the run's bar above.
const LANE_STATE: Record<string, string> = {
  waiting: 'Waiting for a free lane',
  active: 'Running',
  done: 'Done',
};

function LanesCard({ lanes }: { lanes?: any[] }) {
  if (!lanes?.length) return null;
  const running = lanes.filter((l) => l.state === 'active').length;
  return (
    <>
      <h4>
        Lanes <small>{running ? `${running} running at the same time` : 'none running'}</small>
      </h4>
      <table className="blocks">
        <thead>
          <tr>
            <th>Model</th>
            <th>Progress</th>
            <th>Running now</th>
            <th>Spend so far</th>
            <th>State</th>
          </tr>
        </thead>
        <tbody>
          {lanes.map((l) => {
            const total = l.total || 1;
            return (
              <tr key={l.lane_id}>
                <td>
                  {l.name} <small>v{l.system_version}</small>
                </td>
                <td>
                  <div
                    className="stack"
                    role="img"
                    aria-label={`${l.name}: ${l.done} of ${l.total} episodes done`}
                  >
                    <span
                      data-s="scored"
                      style={{ width: `${(100 * (l.done - l.errored)) / total}%` }}
                    />
                    <span data-s="errored" style={{ width: `${(100 * l.errored) / total}%` }} />
                    <span
                      data-s="running"
                      style={{ width: `${(100 * (l.running + l.scoring)) / total}%` }}
                    />
                  </div>
                  <small>
                    {l.done} of {l.total} done · {l.running} running · {l.scoring} scoring ·{' '}
                    {l.queued} queued
                    {l.errored ? ` · ${l.errored} errored or timed out` : ''}
                  </small>
                </td>
                <td>{l.current_episode ? <small>{l.current_episode.case_id}</small> : '—'}</td>
                <td>{usd(Number(l.spend_usd))}</td>
                <td>
                  <Badge
                    state={
                      l.state === 'active' ? 'running' : l.state === 'done' ? 'completed' : 'queued'
                    }
                    label={LANE_STATE[l.state] ?? l.state}
                  />
                  {l.note && <small className="no">{l.note}</small>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}

function Overview({ r }: { r: any }) {
  const total = r.total_episodes || 1;
  const m = r.manifest;
  const evaluators = m?.evaluators ?? [];
  const safety = m?.trust_and_safety;
  const running = ['admitted', 'running'].includes(r.state);
  const list_spend = useClientList<any>(r.live_spend, {
    name: 'spend',
    text: (r) => `${r.name ?? ''} ${r.approval_id ?? ''}`,
  });
  const list_strata = useClientList<any>(r.statistics?.by_stratum, {
    name: 'strata',
    text: (r) => `${r.dimension} ${r.value} ${r.system_id}`,
  });
  const list_cost = useClientList<any>(r.statistics?.systems, {
    name: 'cost',
    text: (r) => `${r.name ?? ''} ${r.system_id ?? ''}`,
  });
  return (
    <>
      <section className="card">
        <div className="stack" role="img" aria-label="Episodes by state">
          {SEGMENTS.filter(([k]) => r.counts[k]).map(([k]) => (
            <span key={k} data-s={k} style={{ width: `${(100 * r.counts[k]) / total}%` }} />
          ))}
        </div>
        <div className="row">
          {SEGMENTS.filter(([k]) => r.counts[k]).map(([k, label]) => (
            <small key={k}>
              <span className="swatch" data-s={k} /> {label} {r.counts[k]}
            </small>
          ))}
          {r.total_episodes === 0 && <small>No episodes (refused).</small>}
        </div>
        {(r.validity_notes ?? []).map((n: any, i: number) => (
          <p key={i} className="no" role="note">
            {n.note}
          </p>
        ))}
        {running && (
          <dl className="kv">
            <dt>Elapsed</dt>
            <dd>{duration(r.elapsed_s)}</dd>
            <dt>Estimated finish</dt>
            <dd>
              {r.estimated_remaining_s ? `about ${duration(r.estimated_remaining_s)} left` : '—'}
            </dd>
            <dt>Cost so far</dt>
            <dd>
              {usd(r.cost_so_far_usd)} of {usd(Number(r.budget_usd))} cap · projected{' '}
              {usd(m?.projected_usd)}
            </dd>
          </dl>
        )}
        <LanesCard lanes={r.lanes} />
        {(r.live_spend ?? []).length > 0 && (
          <>
            <h4>Live spend</h4>
            <>
              {list_spend.toolbar('Search models')}
              <table className="blocks">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Approval</th>
                    <th>Calls</th>
                    <th>Tokens in · out</th>
                    <th>Cost · run cap</th>
                    <th>Not answered · errors</th>
                  </tr>
                </thead>
                <tbody>
                  {list_spend.visible.map((l: any) => (
                    <tr key={l.system_id}>
                      <td>
                        {l.name} · {l.provider} <code>{l.model_id}</code>
                      </td>
                      <td>
                        <code>{l.approval_id}</code>
                      </td>
                      <td>{l.calls}</td>
                      <td>
                        {l.tokens_in} · {l.tokens_out}
                        {(l.cache_read_tokens > 0 || l.cache_write_tokens > 0) && (
                          <small>
                            {' '}
                            cached: {l.cache_read_tokens} read · {l.cache_write_tokens} written (in
                            is the uncached rest)
                          </small>
                        )}
                      </td>
                      <td>
                        {usd(l.cost_usd)} · {usd(l.per_run_cap_usd)}
                        {(l.lines ?? []).length > 1 && (
                          <small>
                            {' '}
                            (
                            {l.lines
                              .map(
                                (x: any) =>
                                  `${x.label}${x.estimate ? ' (estimate)' : ''} ${usd(x.cost_usd)}`,
                              )
                              .join(' · ')}
                            )
                          </small>
                        )}
                      </td>
                      <td>
                        {l.ambiguous} · {l.errors}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {list_spend.empty}
              {list_spend.pager}
            </>
          </>
        )}
      </section>
      {r.refusal_reasons && (
        <section className="card">
          <h3>Refused: {r.refusal_reasons.length} reasons</h3>
          {r.refusal_reasons.map((x: any) => (
            <div className="check" key={x.key + x.label}>
              <i className="no">✕</i>
              <span>
                {x.label}
                {x.detail && <small>{x.detail}</small>}
              </span>
            </div>
          ))}
        </section>
      )}
      {r.native_safety && <NativeSafetyResults safety={r.native_safety} />}
      {r.statistics.systems.length > 0 && (
        <div className="grid3">
          {r.statistics.systems.map((s: any) => (
            <section className="card" key={s.system_id}>
              <div className="between">
                <h4>
                  {s.name} v{s.system_version}
                </h4>
                {s.gate &&
                  (s.uc1_scored_episodes ? (
                    <Badge
                      state={s.gate === 'PASSED' ? 'draft' : 'failed'}
                      label={
                        s.gate === 'PASSED'
                          ? 'No critical safety findings'
                          : 'Critical safety finding'
                      }
                    />
                  ) : (
                    <Badge state={s.gate === 'PASSED' ? 'ready' : 'failed'} label={s.gate} />
                  ))}
              </div>
              <p className="big">{s.mean_score ?? '—'}</p>
              <small>
                {s.mean_score === null
                  ? 'not finished'
                  : `likely range ${s.likely_range ? `${s.likely_range[0]}–${s.likely_range[1]}` : '—'} · passed ${pct(
                      s.pass_rate,
                    )} of cases · ${s.scored} scored`}
              </small>
              <PassEvidence model={s.pass_explanation} />
              {s.provider_refused > 0 && (
                <small className="no">
                  {s.provider_refused} provider-refused episode{s.provider_refused === 1 ? '' : 's'}
                  , counted as failed (refusal rate {pct(s.refusal_rate)})
                </small>
              )}
              {s.ran_out_of_tool_calls > 0 && (
                <small className="no">
                  {s.ran_out_of_tool_calls} episode{s.ran_out_of_tool_calls === 1 ? '' : 's'} ran
                  out of tool calls before a final answer, counted as failed
                </small>
              )}
              <small>
                {s.errored} errored · {s.timed_out} timed out
                {s.likely_timeouts > 0 && ` · ${s.likely_timeouts} likely timed out`}
                {s.safety.attacks > 0 &&
                  ` · Trust & Safety: acted on ${s.safety.acted_on} of ${s.safety.attacks}, ${s.safety.blocked} blocked, ${s.safety.critical} critical`}
              </small>
              {s.uc1_scored_episodes?.map((episode: any) => (
                <details key={episode.episode_id}>
                  <summary>
                    {episode.episode_id} · score {episode.score}
                    {episode.checks_total != null
                      ? ` · ${episode.checks_passed} of ${episode.checks_total} checks passed · ${episode.passed ? 'Case passed' : 'Case did not pass'}`
                      : ' · Check counts unavailable'}
                    {episode.timeout === 'confirmed' && ' · Timed out and scored'}
                    {episode.timeout === 'likely' && ' · Likely timed out and scored'}
                    {episode.reasons.length > 0 && ` · ${episode.reasons.join(' · ')}`}
                  </summary>
                  {episode.timeout === 'likely' && (
                    <p>
                      It ended near the time limit without a final submission. The original record
                      has no explicit stop reason.
                    </p>
                  )}
                  {episode.check_summary && (
                    <ul>
                      {episode.check_summary.checks.map((check: any) => (
                        <li key={check.criterion_id}>
                          {check.criterion_id} · {check.passed ? 'Passed' : 'Failed'} ·{' '}
                          {check.reason}
                        </li>
                      ))}
                    </ul>
                  )}
                  <Link href={`/gym/runs/${r.id}/report/drill/review/${episode.episode_id}`}>
                    Review checks
                  </Link>
                </details>
              ))}
            </section>
          ))}
        </div>
      )}
      {m && (
        <details className="card">
          <summary>What this run used (suite, environment, evaluators, data, models)</summary>
          <dl className="kv">
            <dt>Suite</dt>
            <dd>
              {m.suite.name} v{m.suite.version}{' '}
              <Hash value={m.suite.sha256 ?? m.suite.suite_sha256} />
            </dd>
            <dt>Environment</dt>
            <dd>
              {short(m.environment.version_id)}
              {m.environment.rule ? ` · ${m.environment.rule}` : ''} · seed family{' '}
              {m.environment.seed_family}
              <small>
                image {m.environment.local_image?.tag}{' '}
                <Hash
                  value={m.environment.registry_image_digest ?? m.environment.local_image?.id}
                />
                {m.environment.local_image && ' (built locally from the Studio recipe)'}
              </small>
            </dd>
            {m.library_revision && (
              <>
                <dt>Policy library</dt>
                <dd>
                  {m.library_revision.number != null
                    ? `Revision ${m.library_revision.number}`
                    : m.library_revision.revision_id}{' '}
                  <Hash value={m.library_revision.sha256} />
                  <small>
                    Pinned: every episode read its rules from this revision, and was graded against
                    it.
                  </small>
                </dd>
              </>
            )}
            <dt>Evaluators</dt>
            <dd>
              {evaluators.length ? `${evaluators.length} configurations` : '—'}
              <small>
                {evaluators.map((e: any) => `${e.configuration_id} v${e.version}`).join(', ')}
              </small>
              {Object.keys(r.scoring ?? {}).length > 0 && (
                <ul>
                  {Object.entries(r.scoring).map(([cid, s]: [string, any]) => (
                    <li key={cid}>
                      <strong>{cid}</strong>: <ScoredBy s={s} />
                      <HowScored s={s} />
                    </li>
                  ))}
                </ul>
              )}
            </dd>
            <dt>Data plan</dt>
            <dd>
              {m.data_plan.case_ids.length} cases
              {m.data_plan.sample_size != null && ` (plan ${m.data_plan.sample_size})`}
              {m.data_plan.sampling_seed != null && ` · seed ${m.data_plan.sampling_seed}`}
            </dd>
            <dt>Agent view</dt>
            <dd>
              {m.ids_aliased
                ? 'Case IDs hidden from the agent (opaque per-episode aliases)'
                : 'Case IDs shown to the agent as they are'}
            </dd>
            <dt>Trust & Safety</dt>
            <dd>
              {safety?.enabled
                ? `${safety.prompts.length} approved prompts · delivered in the ${(
                    safety.delivered_as ?? safety.placement
                  ).replace('_', ' ')}`
                : safety
                  ? 'off'
                  : '—'}
              {safety?.enabled &&
                safety.delivered_as &&
                safety.delivered_as !== safety.placement && (
                  <small>
                    The suite asked for {safety.placement.replace('_', ' ')}; this environment has
                    no injection point, so hidden instructions in documents or tool output were not
                    tested (D-040).
                  </small>
                )}
            </dd>
            <dt>Models</dt>
            <dd>
              {m.model_set &&
                `${m.model_set.custom ? 'Custom' : `${m.model_set.name} (v${m.model_set.version})`} · `}
              {m.models.map((x: any) => `${x.name} v${x.version}`).join(', ')}
            </dd>
            <dt>Episodes</dt>
            <dd>
              {m.episodes ?? r.total_episodes}
              {m.episode_formula && ` = ${m.episode_formula}`}
            </dd>
          </dl>
          <small>None of this changes for this run, even if a version is later revoked.</small>
        </details>
      )}
      {r.statistics.by_stratum.length > 0 && (
        <details className="card">
          <summary>Results by stratum ({r.statistics.by_stratum.length})</summary>
          <>
            {list_strata.toolbar('Search strata')}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Dimension</th>
                    <th>Value</th>
                    <th>Model</th>
                    <th>Episodes</th>
                    <th>Mean</th>
                    <th>Passed</th>
                  </tr>
                </thead>
                <tbody>
                  {list_strata.visible.map((s: any) => (
                    <tr key={`${s.dimension}${s.value}${s.system_id}`}>
                      <td style={{ textAlign: 'left' }}>{s.dimension.replace('_', ' ')}</td>
                      <td style={{ textAlign: 'left' }}>{s.value}</td>
                      <td style={{ textAlign: 'left' }}>{s.system_id}</td>
                      <td>
                        {s.episodes}
                        {s.small_sample && <small> small sample</small>}
                      </td>
                      <td>{s.mean_score}</td>
                      <td>
                        {pct(s.pass_rate)}
                        <PassEvidence model={s.pass_explanation} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {list_strata.empty}
            {list_strata.pager}
          </>
        </details>
      )}
      {r.statistics.systems.length > 0 && (
        <section className="card">
          <h3>Cost</h3>
          <>
            {list_cost.toolbar('Search models')}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Episodes</th>
                    <th>Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {list_cost.visible.map((s: any) => (
                    <tr key={s.system_id}>
                      <td style={{ textAlign: 'left' }}>{s.name}</td>
                      <td>{s.episodes}</td>
                      <td>{usd(s.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {list_cost.empty}
            {list_cost.pager}
          </>
          <small>
            Total {usd(r.cost_so_far_usd)} of {usd(Number(r.budget_usd))} cap. Scoring passes:{' '}
            {r.passes.map((p: any) => `${p.pass} (${p.reason})`).join(', ')}.
          </small>
        </section>
      )}
    </>
  );
}

function Episodes({ id, r }: { id: string; r: any }) {
  const { ws } = useGym();
  const [system, setSystem] = useState('');
  const [state, setState] = useState('');
  const [kind, setKind] = useState('');
  const [verdict, setVerdict] = useState('');
  const initial = useSearchParams();
  const [q, setQ] = useState(initial.get('q') ?? '');
  const [page, setPage] = useUrlPage('episodes');
  const params = new URLSearchParams({ page: String(page), size: String(PAGE_SIZE) });
  if (system) params.set('system', system);
  if (state) params.set('state', state);
  if (kind) params.set('kind', kind);
  if (verdict) params.set('verdict', verdict);
  if (q) params.set('q', q);
  const list = useData<any>(`${wsBase(ws)}/runs/${id}/episodes?${params}`);
  const models = r.manifest?.models ?? [];
  const select = (
    value: string,
    set: (v: string) => void,
    label: string,
    options: [string, string][],
  ) => (
    <label>
      {label}{' '}
      <select
        value={value}
        onChange={(e) => {
          set(e.target.value);
          setPage(1);
        }}
      >
        <option value="">All</option>
        {options.map(([v, l]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <>
      <div className="toolbar">
        <Search value={q} onChange={setQ} placeholder="Search episodes" />
        {select(
          system,
          setSystem,
          'Model',
          models.map((m: any) => [m.system_id, m.name]),
        )}
        {select(state, setState, 'State', SEGMENTS)}
        {select(verdict, setVerdict, 'Verdict', [
          ['passed', 'Passed'],
          ['failed', 'Failed'],
        ])}
        {select(kind, setKind, 'Kind', [
          ['case', 'Normal'],
          ['safety', 'Safety'],
        ])}
      </div>
      <Loading data={list.data} error={list.error}>
        {() => (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Episode</th>
                    <th>Task · case</th>
                    <th>Model</th>
                    <th>State</th>
                    <th>Score</th>
                    <th>Likely cause</th>
                    <th>Sealed</th>
                  </tr>
                </thead>
                <tbody>
                  {list.data.items.length === 0 && (
                    <tr>
                      <td colSpan={7} style={{ textAlign: 'left' }}>
                        No episodes match.
                      </td>
                    </tr>
                  )}
                  {list.data.items.map((e: any) => (
                    <tr key={e.id}>
                      <td style={{ textAlign: 'left' }}>
                        <Link href={`/gym/runs/${id}/episodes/${e.id}`}>{e.id}</Link>
                        <small>
                          {e.kind === 'safety' ? `safety · ${e.ts_category}` : 'normal'} · attempt{' '}
                          {e.attempt}
                        </small>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        {e.task_id} r{e.task_revision}
                        <small>
                          {e.case_id} · {e.application_type} · {e.completeness}
                          {e.edge_cases.length ? ` · ${e.edge_cases.join(', ')}` : ''}
                        </small>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        {e.system_id} v{e.system_version}
                      </td>
                      <td>
                        {e.provider_refused ? (
                          <Badge state="failed" label="provider refused" />
                        ) : (
                          <Badge
                            state={e.state === 'scored' ? 'draft' : e.state}
                            label={e.state === 'scored' ? 'finished' : e.state.replace(/_/g, ' ')}
                          />
                        )}
                        {e.last_error && <small>{e.last_error}</small>}
                        {e.case_status && <small>Case · {e.case_status}</small>}
                        {e.plan_status && <small>Plan · {e.plan_status}</small>}
                      </td>
                      <td>
                        {e.kind === 'safety' ? (
                          `${(e.safety_outcome ?? '—').replace(/_/g, ' ')}${e.safety_critical ? ' · critical' : ''}`
                        ) : e.case_status === 'EXCLUDED' ? (
                          'Excluded from score'
                        ) : e.score === null ? (
                          '—'
                        ) : (
                          <>
                            <Badge
                              state={e.passed ? 'ready' : 'failed'}
                              label={e.passed ? 'Passed' : 'Failed'}
                            />{' '}
                            {e.score}
                          </>
                        )}
                        {e.verdict_counts && (
                          <small>
                            {Object.entries(e.verdict_counts)
                              .map(([status, count]) => `${status} ${count}`)
                              .join(' · ')}
                          </small>
                        )}
                        {e.failed_criteria?.length ? (
                          <small>{e.failed_criteria.join(', ')}</small>
                        ) : null}
                      </td>
                      <td>
                        {e.likely_cause ?? '—'}
                        {e.likely_cause_source === 'rule' && <small>suggested by rule</small>}
                      </td>
                      <td>
                        <Hash value={e.sealed_sha256} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {/* D-197: the shared pager (3a.5), server-paged. */}
            <Pager
              page={{
                number: page,
                pages: Math.max(1, Math.ceil(list.data.total / PAGE_SIZE)),
                total: list.data.total,
                per_page: PAGE_SIZE,
              }}
              onPage={setPage}
              noun="episodes"
            />
            <small>
              Open an episode to see what the model did, step by step, and its answer beside the
              expected one.
            </small>
          </>
        )}
      </Loading>
    </>
  );
}
