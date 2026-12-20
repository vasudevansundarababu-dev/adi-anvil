'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import LiveApprovals from './Live';
import PluginsPanel from './Plugins';
import { GymApiError, get, send, short, startAction, when, wsBase } from './api';
import { Keys, Models } from './Models';
import { PageHelp } from './help';
import { Judges } from './Judges';
import { CompiledChecks, type CompiledTemplateView } from './CompiledChecks';
import { CustomCodeList, CustomEvaluatorPage, CustomNotebook } from './CustomCode';
import { EnvironmentReadiness } from './EnvironmentReadiness';
import { labelOf } from './RLGym';
import { templateTitle } from './templateTitle';
import {
  NOT_EXERCISED,
  VERDICTS,
  fixCaseProblems,
  fixKnownCases,
  needsNotExercised,
  type FixCaseRow,
} from './fixCases';
import {
  Badge,
  Env,
  Failure,
  Hash,
  Loading,
  Pager,
  Search,
  Tabs,
  useData,
  useGym,
  useListQuery,
  useClientList,
  ClientRows,
} from './ui';

export default function Admin({ parts }: { parts: string[] }) {
  const section = parts[0] ?? 'models';
  const tabs = [
    ['models', 'Models'],
    ['keys', 'Keys'],
    ['live', 'Live approvals'],
    ['environments', 'Environments'],
    ['evaluators', 'Evaluators'],
    ['custom-code', 'Custom code'],
    ['templates', 'Templates'],
    ['judges', 'LLM judges'],
    ['users', 'Users'],
    ['runner', 'Runner'],
  ].map(([key, label]) => ({ key, label, href: `/gym/admin/${key}` }));
  let body: React.ReactNode;
  if (section === 'environments' && parts[1]) body = <EnvironmentPage vid={parts[1]} />;
  else if (section === 'environments') body = <Environments />;
  else if (section === 'evaluators' && parts[1])
    body = <EvaluatorPage cid={parts[1]} version={parts[2] ?? '1'} />;
  else if (section === 'evaluators') body = <Evaluators />;
  else if (section === 'custom-code' && parts[2] === 'notebook') body = <CustomNotebook eid={parts[1]} />;
  else if (section === 'custom-code' && parts[1]) body = <CustomEvaluatorPage eid={parts[1]} />;
  else if (section === 'custom-code') body = <CustomCodeList />;
  else if (section === 'templates' && parts[1])
    body = <TemplatePage tid={parts[1]} version={parts[2] ?? '1'} />;
  else if (section === 'templates') body = <Templates />;
  else if (section === 'judges') body = <Judges parts={parts.slice(1)} />;
  else if (section === 'users') body = <Users />;
  else if (section === 'runner') body = <Runner />;
  else if (section === 'keys') body = <Keys />;
  else if (section === 'live') body = <LiveApprovals />;
  else body = <Models parts={parts.slice(1)} />;
  return (
    <main className="page">
      <h2>Admin</h2>
      <Tabs items={tabs} current={section} />
      {section !== 'models' && section !== 'judges' && <PageHelp page={`admin-${section}`} />}
      {body}
    </main>
  );
}

// E-017: Admin → Runner. Maximum lanes at once (one lane per model, each with its own environment copy) and the
// requests per minute each provider account allows, shared by every lane on it. Only an Admin changes them.
function Runner() {
  const { ws, me, say } = useGym();
  const path = `${wsBase(ws)}/runner-settings`;
  const { data, error, reload } = useData<any>(path);
  const [lanes, setLanes] = useState<string>('');
  const [rpm, setRpm] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const admin = me.profile === 'admin';
  async function save() {
    setFailure(null);
    try {
      await send('PATCH', path, {
        ...(lanes ? { max_lanes: Number(lanes) } : {}),
        provider_rpm: Object.fromEntries(
          Object.entries(rpm).map(([k, v]) => [k, v === '' ? null : Number(v)]),
        ),
      });
      setLanes('');
      setRpm({});
      say('Runner settings saved. New lanes start under the new maximum.');
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <Loading data={data} error={error}>
      {() => (
        <section className="card">
          <h3>Runner</h3>
          <dl className="kv">
            <dt>Maximum lanes at once</dt>
            <dd>
              {data.max_lanes}
              <small>
                {data.active_lanes} running now, {data.waiting_lanes} waiting. Default{' '}
                {data.default_max_lanes}. One lane per model.
              </small>
            </dd>
            <dt>Lane workers in this process</dt>
            <dd>
              {data.lane_workers} <small>runner mode: {data.runner_mode}</small>
            </dd>
          </dl>
          <h4>Requests per minute per provider</h4>
          <p>
            <small>
              Every lane on one provider account shares this rate (Opus and Haiku share one
              Anthropic account). A provider without a value is paced at the calling model&rsquo;s
              own rate, else {data.default_rpm} a minute. After a &ldquo;too many requests&rdquo;
              answer, every lane on that provider waits, then sends again.
            </small>
          </p>
          <table className="blocks">
            <thead>
              <tr>
                <th>Provider</th>
                <th>Requests per minute</th>
              </tr>
            </thead>
            <tbody>
              {[
                'anthropic',
                'openai',
                'google',
                'vertex',
                'huggingface',
                'together',
                'fireworks',
                'groq',
                'openrouter',
              ].map((p) => (
                <tr key={p}>
                  <td>{p}</td>
                  <td>
                    {admin ? (
                      <input
                        type="number"
                        min={1}
                        aria-label={`Requests per minute for ${p}`}
                        placeholder={
                          data.provider_rpm[p] ? String(data.provider_rpm[p]) : 'model rate'
                        }
                        value={rpm[p] ?? ''}
                        onChange={(e) => setRpm({ ...rpm, [p]: e.target.value })}
                      />
                    ) : (
                      (data.provider_rpm[p] ?? 'model rate')
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {admin ? (
            <div className="row">
              <label>
                <small>Maximum lanes at once</small>
                <input
                  type="number"
                  min={1}
                  max={32}
                  placeholder={String(data.max_lanes)}
                  value={lanes}
                  onChange={(e) => setLanes(e.target.value)}
                />
              </label>
              <button
                className="primary"
                onClick={save}
                disabled={!lanes && !Object.keys(rpm).length}
              >
                Save runner settings
              </button>
            </div>
          ) : (
            <small>Only an Admin changes these.</small>
          )}
          <Failure error={failure} />
        </section>
      )}
    </Loading>
  );
}

function Environments() {
  const { ws } = useGym();
  // B: search, state filter and page kept in the URL; 25 per page.
  const lq = useListQuery(['state']);
  const state = lq.get('state');
  const { data, error } = useData<any>(`${wsBase(ws)}/catalog/environments?${lq.params}`);
  return (
    <>
      <EnvironmentReadiness />
      <div className="toolbar">
        <Search value={lq.q} onChange={(v) => lq.set('q', v)} placeholder="Search environments" />
        <label>
          <small>State</small>
          <select
            value={state}
            onChange={(e) => lq.set('state', e.target.value)}
            aria-label="State"
          >
            <option value="">All</option>
            <option value="qualified">Qualified</option>
            <option value="failed">Failed</option>
            <option value="revoked">Revoked</option>
          </select>
        </label>
        <small>
          Read-only copy of Studio&apos;s environment list. You cannot add, withdraw or delete here.
        </small>
      </div>
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Environment</th>
                  <th>Version</th>
                  <th>Seed family</th>
                  <th>State</th>
                  <th>Selected by</th>
                  <th>Instances · 30-day cost</th>
                </tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={6} style={{ textAlign: 'left' }}>
                      No environment versions mirrored yet.
                    </td>
                  </tr>
                )}
                {data.items.map((v: any) => (
                  <tr key={v.id}>
                    <td>
                      <Link className="link" href={`/gym/admin/environments/${v.id}`}>
                        {v.contract_id}
                      </Link>
                      <small>
                        Studio release {v.release_id} · {when(v.released_at)}
                      </small>
                    </td>
                    <td>v{v.version}</td>
                    <td>
                      <code>{v.seed_family}</code>
                      <small>{v.case_catalog?.cases ?? v.case_catalog?.total ?? '—'} cases</small>
                    </td>
                    <td>
                      <Badge
                        state={
                          v.selectable
                            ? v.state
                            : v.qualification?.result === 'failed'
                              ? 'failed'
                              : v.state
                        }
                      />
                      {!v.selectable && v.qualification?.result === 'failed' && (
                        <small>Failed re-qualification · not selected</small>
                      )}
                    </td>
                    <td>
                      {v.selected_by.length
                        ? v.selected_by.map((p: any) => (
                            <small key={p.project_id}>
                              {p.name} ({p.kind.replace('_', ' ')},{' '}
                              {p.change_cause.replace(/_/g, ' ')})
                            </small>
                          ))
                        : '—'}
                    </td>
                    <td>
                      <small>{v.instances.note}</small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loading>
      <Pager page={data?.page} onPage={lq.setPage} />
    </>
  );
}

function EnvironmentPage({ vid }: { vid: string }) {
  const { ws, say, refreshTodo } = useGym();
  const { data, error, reload } = useData<any>(
    `${wsBase(ws)}/catalog/environments/${encodeURIComponent(vid)}`,
  );
  const [summary, setSummary] = useState('');
  const [neededBy, setNeededBy] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const projects = useData<any>(`${wsBase(ws)}/projects`);
  async function report() {
    setFailure(null);
    try {
      const project =
        projects.data?.items?.find((p: any) =>
          p.environments.some((e: any) => e.version_id === vid),
        ) ?? projects.data?.items?.[0];
      const item = await send('POST', `${wsBase(ws)}/inbox-items`, {
        kind: 'environment_defect',
        template_id: project?.template_id,
        version: project?.template_version,
        environment_version: vid,
        project_id: project?.project_id,
        summary,
        needed_by: neededBy || undefined,
      });
      say(`Environment defect ${item.id} queued for Studio's next-version inbox.`);
      setSummary('');
      reload();
      refreshTodo();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  async function requalify() {
    try {
      await send(
        'POST',
        `${wsBase(ws)}/catalog/environments/${encodeURIComponent(vid)}/requalify`,
        {},
      );
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <Loading data={data} error={error}>
      {() => {
        const cat = data.case_catalog ?? {};
        const types = cat.dimensions?.application_type ?? {};
        const completeness = Object.keys(cat.dimensions?.completeness ?? {});
        const q = data.qualification;
        const failed = (q?.checks ?? []).filter((c: any) => c.result === 'fail');
        const open = data.inbox_items.find((i: any) => !['closed', 'declined'].includes(i.state));
        return (
          <div className="work">
            <aside>
              <Link href="/gym/admin/environments">← Back to environments</Link>
              <h4>Qualification</h4>
              {q ? (
                <>
                  {q.checks.map((c: any) => (
                    <div className="check" key={c.name}>
                      <i className={c.result === 'pass' ? 'ok' : 'no'}>
                        {c.result === 'pass' ? '✓' : '✕'}
                      </i>
                      <span>
                        {c.name}
                        <small>{JSON.stringify(c.evidence)}</small>
                        {c.likely_cause && (
                          <small>Likely cause (suggestion): {c.likely_cause}</small>
                        )}
                      </span>
                    </div>
                  ))}
                  <small>
                    Receipt {q.receipt_id} · {when(q.issued_at)} · {q.result}
                    {q.failure_class ? ` · ${q.failure_class.replace('_', ' ')}` : ''} · mode{' '}
                    {q.mode.replace(/_/g, ' ')}
                  </small>
                  {q.receipt_sha256 && (
                    <small>
                      Receipt SHA-256 <Hash value={q.receipt_sha256} />
                    </small>
                  )}
                  {data.can_requalify && <button onClick={requalify}>Re-qualify</button>}
                </>
              ) : (
                <small>Not qualified by the RL Gym yet.</small>
              )}
            </aside>
            <main>
              <div className="row">
                <h3>
                  {data.contract_id} · v{data.version}
                </h3>
                <Badge
                  state={
                    data.selectable ? data.state : q?.result === 'failed' ? 'failed' : data.state
                  }
                />
                <small>From Studio&apos;s registry</small>
              </div>
              <dl className="kv">
                <dt>Environment specification</dt>
                <dd>
                  <Hash value={data.spec_sha256} />
                </dd>
                <dt>Image</dt>
                <dd>
                  <Hash value={data.image_digest} />
                </dd>
                <dt>Seed snapshot</dt>
                <dd>
                  <Hash value={data.seed_sha256} /> <code>{data.seed_ref}</code>
                </dd>
                <dt>Seed family</dt>
                <dd>
                  <code>{data.seed_family}</code>
                </dd>
                <dt>Runtime profile</dt>
                <dd>{data.runtime_profile}</dd>
                <dt>Operations</dt>
                <dd>
                  {data.tools} declared (
                  {(data.operations ?? [])
                    .slice(0, 5)
                    .map((o: string | { operation_id: string }) =>
                      typeof o === 'string' ? o : o.operation_id,
                    )
                    .join(', ')}
                  , …)
                </dd>
                <dt>Schema</dt>
                <dd>
                  {(data.schema_tables ?? [])
                    .map((t: any) => (typeof t === 'string' ? t : `${t.name} (private)`))
                    .join(', ')}
                </dd>
                <dt>Reset strategy</dt>
                <dd>{data.reset_strategy}</dd>
                <dt>Selected by</dt>
                <dd>{data.selected_by.map((p: any) => p.name).join(', ') || '—'}</dd>
                <dt>Used by</dt>
                <dd>
                  {data.used_by.templates.map((t: any) => `${t.name}`).join(', ') || '—'} ·{' '}
                  {data.used_by.tasks_bound} tasks bound · {data.used_by.runs} runs
                </dd>
              </dl>
              <section className="card">
                <h4>Data · case catalog</h4>
                <small>
                  Dataset {cat.dataset} · generator {cat.generator} · seed {cat.seed}. Counts only:
                  private reference answers are never shown. Information only; asking for data
                  belongs to a suite&apos;s data plan (2.6).
                </small>
                <div className="grid4">
                  <div className="stat">
                    <small>Cases</small>
                    <strong>{cat.cases ?? cat.total ?? '—'}</strong>
                  </div>
                  <div className="stat">
                    <small>Application types</small>
                    <strong>{Object.keys(types).length}</strong>
                  </div>
                  <div className="stat">
                    <small>Edge cases</small>
                    <strong>
                      {
                        Object.values(cat.dimensions?.edge_cases ?? {}).reduce(
                          (a: number, b: any) => a + b,
                          0,
                        ) as number
                      }
                    </strong>
                  </div>
                  <div className="stat">
                    <small>Open more-data items</small>
                    <strong>
                      {
                        data.more_data_items.filter(
                          (i: any) => !['closed', 'declined', 'released'].includes(i.state),
                        ).length
                      }
                    </strong>
                  </div>
                </div>
                {Object.values(types).some(
                  (n: any) => n < (cat.minimum_per_application_type ?? 0),
                ) && (
                  <small className="wait">
                    This version predates Golden KYC&apos;s coverage minimum of{' '}
                    {cat.minimum_per_application_type} per product.
                  </small>
                )}
                <div
                  className="grid-cells"
                  style={{ gridTemplateColumns: `140px repeat(${completeness.length + 1}, 1fr)` }}
                >
                  <span />
                  <strong>Total</strong>
                  {completeness.map((c) => (
                    <strong key={c}>{c}</strong>
                  ))}
                  {Object.entries(types).map(([t, n]: any) => (
                    <span key={t} style={{ display: 'contents' }}>
                      <span>{t}</span>
                      <span className="cell">{n}</span>
                      {completeness.map((c) => {
                        const v = cat.cells?.[`${t}|${c}`] ?? 0;
                        return (
                          <span key={c} className={`cell ${v < 3 ? 'low' : ''}`}>
                            {v}
                          </span>
                        );
                      })}
                    </span>
                  ))}
                </div>
                <ClientRows
                  rows={Object.entries(cat.dimensions?.edge_cases ?? {})}
                  name={'envedges'}
                  text={(x: any) => JSON.stringify(x)}
                  placeholder="Search edge cases"
                >
                  {(vis13: any[]) => (
                    <table>
                      <thead>
                        <tr>
                          <th>Edge case</th>
                          <th>Rule it tests</th>
                          <th>Count</th>
                        </tr>
                      </thead>
                      <tbody>
                        {vis13.map(([tag, n]: any) => (
                          <tr key={tag}>
                            <td>
                              <code>{tag}</code>
                            </td>
                            <td>{cat.edge_case_rules?.[tag]}</td>
                            <td className={n >= 3 ? 'ok' : 'no'}>{n}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </ClientRows>
              </section>
              <section className="card">
                <h4>Studio inbox · environment defect</h4>
                <small>
                  A released version never changes; the fix is a new version from Studio. The RL Gym
                  sends an inbox item and tracks it.
                </small>
                {data.inbox_items.map((i: any) => (
                  <div key={i.id} className="card">
                    <div className="between">
                      <strong>
                        {i.studio_id ?? i.id} · {i.kind.replace('_', ' ')}
                      </strong>
                      {i.urgent && <Badge state="failed" label="Urgent" />}
                    </div>
                    <small>{i.summary}</small>
                    <div className="timeline">
                      {i.timeline.map((t: any, n: number) => (
                        <span key={n} className="on">
                          {t.state}
                          {t.planned_version ? ` ${t.planned_version}` : ''}
                          {t.released_version ? ` ${t.released_version}` : ''} · {when(t.at)}
                        </span>
                      ))}
                    </div>
                    {i.decline_reason && <small>Declined: {i.decline_reason}</small>}
                  </div>
                ))}
                {!open && (
                  <>
                    {failed.length > 0 && (
                      <dl className="kv">
                        <dt>What needs fixing</dt>
                        <dd>
                          {failed
                            .map((c: any) => `${c.name}: ${JSON.stringify(c.evidence)}`)
                            .join('; ')}
                          {failed[0]?.likely_cause ? (
                            <small>Likely cause (suggestion): {failed[0].likely_cause}</small>
                          ) : null}
                        </dd>
                      </dl>
                    )}
                    <label>
                      Summary and note to Studio
                      <textarea
                        value={summary}
                        onChange={(e) => setSummary(e.target.value)}
                        rows={3}
                      />
                    </label>
                    <label>
                      Needed by
                      <select value={neededBy} onChange={(e) => setNeededBy(e.target.value)}>
                        <option value="">No date</option>
                        <option value="2026-11-28">This week</option>
                        <option value="2026-12-01">Before 1 Dec 2026</option>
                      </select>
                    </label>
                    <button className="primary" disabled={!summary.trim()} onClick={report}>
                      Report to Studio inbox (environment defect)
                    </button>
                  </>
                )}
                <Failure error={failure} />
              </section>
            </main>
          </div>
        );
      }}
    </Loading>
  );
}

// D-106: a Studio-authored template's edge-case recipe is a list of conditions ({collection, field, op, value or
// value_ref}), an older one a sentence. Rendering the list as a React child crashed the template page.
export function recipeText(recipe: unknown): string {
  if (recipe == null) return '—';
  if (typeof recipe === 'string') return recipe;
  if (Array.isArray(recipe))
    return recipe
      .map((c: any) =>
        c && typeof c === 'object'
          ? `${c.collection ? `${c.collection}.` : ''}${c.field ?? '?'} ${String(c.op ?? '').replace(/_/g, ' ')} ${
              c.value_ref ? `(${c.value_ref})` : JSON.stringify(c.value ?? null)
            }`
          : String(c),
      )
      .join('; ');
  return JSON.stringify(recipe);
}

function knownCases(row: any) {
  const checks = row.known_case_checks;
  if (!checks) return 'Not run';
  return checks
    .map((c: any) => `${c.name.replace('_', ' ')} ${c.result === 'pass' ? '✓' : '✕'}`)
    .join(' · ');
}

// D-197 (owner, 29 Nov 2026): Admin → Evaluators as three tabs, Eval configurations first. The tab is kept in the URL
// (?tab=configs|frameworks|plugins; Eval configurations when absent). Each tab's list follows UI standard 3a: toolbar
// (search at the left, filters as dropdowns, the one primary action at the right), the table, then "Showing 1–10 of
// N" with Previous / Next under it, the page kept in the URL, and the same empty and loading states. Layout only: the
// calls, the fix-version flow and the known-case runs are unchanged.
const EVALUATOR_TABS = [
  { key: 'configs', label: 'Eval configurations' },
  { key: 'frameworks', label: 'Framework versions' },
  { key: 'plugins', label: 'Plugins' },
] as const;
type EvaluatorTab = (typeof EVALUATOR_TABS)[number]['key'];

function useEvaluatorTab(): [EvaluatorTab, (t: EvaluatorTab) => void] {
  const [tab, setTabState] = useState<EvaluatorTab>('configs');
  useEffect(() => {
    const t = new URLSearchParams(window.location.search).get('tab');
    if (EVALUATOR_TABS.some((x) => x.key === t)) setTabState(t as EvaluatorTab);
  }, []);
  const setTab = (t: EvaluatorTab) => {
    // Another tab's list keeps its own search and page in the URL (configs: q, page, state; the others: <tab>_…).
    const p = new URLSearchParams(window.location.search);
    p.set('tab', t);
    window.history.replaceState(
      window.history.state,
      '',
      `${window.location.pathname}?${p.toString()}`,
    );
    setTabState(t);
  };
  return [tab, setTab];
}

// The same empty state on every tab: what creates the first row, or the search/filter that hid them all.
function ListEmpty({
  q,
  filtered,
  clear,
  first,
}: {
  q: string;
  filtered: boolean;
  clear: () => void;
  first: string;
}) {
  if (q || filtered)
    return (
      <p className="wait">
        {q ? <>No matches for &lsquo;{q}&rsquo;.</> : 'Nothing in this state.'}{' '}
        <button className="link" onClick={clear}>
          {q ? 'Clear search' : 'Clear filter'}
        </button>
      </p>
    );
  return <p className="wait">{first}</p>;
}

function StateFilter({
  value,
  onChange,
  label,
  states,
}: {
  value: string;
  onChange: (v: string) => void;
  label: string;
  states: readonly string[];
}) {
  return (
    <label>
      <small>State</small>
      <select value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
        <option value="">All</option>
        {states.map((s) => (
          <option key={s} value={s}>
            {s[0].toUpperCase() + s.slice(1)}
          </option>
        ))}
      </select>
    </label>
  );
}

// A client-side state filter kept in the URL as ?<name>_state=…; changing it goes back to page 1.
function useUrlFilter(name: string): [string, (v: string) => void] {
  const key = `${name}_state`;
  const [value, setValue] = useState('');
  useEffect(() => {
    setValue(new URLSearchParams(window.location.search).get(key) ?? '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const set = (v: string) => {
    const p = new URLSearchParams(window.location.search);
    if (v) p.set(key, v);
    else p.delete(key);
    p.delete(`${name}_page`);
    const qs = p.toString();
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + (qs ? `?${qs}` : ''),
    );
    setValue(v);
  };
  return [value, set];
}

function Evaluators() {
  const { ws } = useGym();
  const registry = useData<{
    registry_version: number;
    registry_sha256: string;
    evaluator_kinds: { kind: string; major_version: number }[];
  }>(`${wsBase(ws)}/catalog/execution-capabilities`);
  const [tab, setTab] = useEvaluatorTab();
  return (
    <>
      <small>
        The RL Gym owns evaluator configurations, framework versions and verifier plug-ins. First
        configuration versions arrive from Studio&apos;s S7 bindings; fix versions are made on a
        configuration&apos;s page. A run binds configurations by its project&apos;s rules.
      </small>
      <section className="card">
        <h4>Evaluator kind registry</h4>
        <Loading data={registry.data} error={registry.error}>
          {() =>
            registry.data && (
              <>
                <p>
                  Version {registry.data.registry_version} ·{' '}
                  <Hash value={registry.data.registry_sha256} />
                </p>
                <ul>
                  {registry.data.evaluator_kinds.map((kind) => (
                    <li key={kind.kind}>
                      <code>{kind.kind}</code> · major version {kind.major_version}
                    </li>
                  ))}
                </ul>
              </>
            )
          }
        </Loading>
      </section>
      <nav className="tabs" aria-label="Evaluator sections">
        {EVALUATOR_TABS.map((t) => (
          <a
            key={t.key}
            href={`?tab=${t.key}`}
            aria-current={t.key === tab ? 'page' : undefined}
            onClick={(e) => {
              e.preventDefault();
              setTab(t.key);
            }}
          >
            {t.label}
          </a>
        ))}
      </nav>
      {tab === 'configs' && <ConfigurationsTab key={ws} />}
      {tab === 'frameworks' && <FrameworksTab />}
      {tab === 'plugins' && <PluginsPanel />}
    </>
  );
}

const CONFIG_STATES = ['qualified', 'registered', 'failed', 'deprecated', 'revoked'] as const;

type StandardVector = {
  input: Record<string, unknown>;
  expected_pass: boolean;
  expected_failures?: number[];
};

type StandardCheck = {
  passed: boolean;
  result: { passed: boolean | null };
};

type ExampleConfirmation = { actor_name: string; confirmed_at: string; evaluator_sha256: string };

type StandardEvaluator = {
  id: number;
  version: number;
  sha256: string;
  card: { name: string; purpose: string; passes_when: string; fails_when: string; inputs: string[]; output: string };
  examples: StandardVector[];
  planted_faults: StandardVector[];
  qualification: { passed: boolean; checks: StandardCheck[] };
  confirmation: ExampleConfirmation | null;
};

function StandardVectors({ title, vectors, checks }: {
  title: string;
  vectors: StandardVector[];
  checks: StandardCheck[];
}) {
  return (
    <details>
      <summary>{title} ({vectors.length})</summary>
      <ol>
        {vectors.map((vector, index) => {
          const check = checks[index];
          return (
            <li key={index}>
              <p>
                Expected {vector.expected_pass ? 'pass' : 'fail'} · Returned{' '}
                {check.result.passed === null ? 'no verdict' : check.result.passed ? 'pass' : 'fail'}
                {!check.passed && <strong> · Result differs from expectation</strong>}
                {vector.expected_failures && ` · Expected failure codes ${vector.expected_failures.join(', ')}`}
              </p>
              <details>
                <summary>Input and returned result</summary>
                <p>Input</p>
                <pre>{JSON.stringify(vector.input, null, 2)}</pre>
                <p>Returned result</p>
                <pre>{JSON.stringify(check.result, null, 2)}</pre>
              </details>
            </li>
          );
        })}
      </ol>
    </details>
  );
}

function StandardEvaluatorCard({ item }: { item: StandardEvaluator }) {
  const { ws, me } = useGym();
  const [saved, setSaved] = useState<ExampleConfirmation | null>(null);
  const [reviewing, setReviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const { id, version, sha256, card, examples, planted_faults, qualification } = item;
  const confirmation = item.confirmation ?? saved;
  const canConfirm = me.profile === 'admin' && !confirmation && qualification.passed;

  async function confirmExamples() {
    setBusy(true);
    setFailure(null);
    try {
      setSaved(await send<ExampleConfirmation>('POST', `${wsBase(ws)}/catalog/evaluators/confirm-examples`, {
        evaluator_sha256: sha256,
      }));
      setReviewing(false);
    } catch (error) {
      setFailure(error as GymApiError);
    } finally {
      setBusy(false);
    }
  }

  return (
    <details>
      <summary>{id}. {card.name} v{version}</summary>
      <p>{card.purpose}</p>
      <dl>
        <dt>Pass condition</dt><dd>{card.passes_when}</dd>
        <dt>Fail condition</dt><dd>{card.fails_when}</dd>
        <dt>Inputs</dt><dd>{card.inputs.join(', ')}</dd>
        <dt>Output</dt><dd>{card.output}</dd>
        <dt>Confirmed examples</dt><dd>{confirmation ? examples.length : 0} of {examples.length}</dd>
        <dt>Fingerprint</dt><dd><Hash value={sha256} /></dd>
      </dl>
      <StandardVectors title="Examples" vectors={examples} checks={qualification.checks.slice(0, examples.length)} />
      <StandardVectors title="Planted faults" vectors={planted_faults} checks={qualification.checks.slice(examples.length)} />
      {!qualification.passed && <p className="error">An example or planted fault returned a different result than expected.</p>}
      {confirmation && <p>Confirmed by {confirmation.actor_name} · {when(confirmation.confirmed_at)}</p>}
      {me.profile === 'admin' && (
        <Button disabled={reviewing || !canConfirm} onClick={() => setReviewing(true)}>Confirm examples</Button>
      )}
      {reviewing && canConfirm && (
        <div className="card" role="group" aria-label="Confirm evaluator examples">
          <p>Confirm these {examples.length} examples under your name?</p>
          <Button disabled={busy} onClick={confirmExamples}>{busy ? 'Confirming…' : 'Confirm'}</Button>{' '}
          <Button disabled={busy} onClick={() => setReviewing(false)}>Cancel</Button>
        </div>
      )}
      <Failure error={failure} />
    </details>
  );
}

function StandardEvaluators({ items }: { items: StandardEvaluator[] }) {
  if (!items.length) return null;
  return (
    <section className="card">
      <h4>Standard evaluators</h4>
      {items.map((item) => (
        <StandardEvaluatorCard key={item.sha256} item={item} />
      ))}
    </section>
  );
}

function ConfigurationsTab() {
  const { ws } = useGym();
  // Server-paged (10 a page): search, state and page kept in the URL (?q=…&state=…&page=…).
  const lq = useListQuery(['state']);
  const state = lq.get('state');
  const configs = useData<any>(`${wsBase(ws)}/catalog/evaluators?${lq.params}`);
  // The V4 standard evaluators have their own list, apart from the older S7 configurations (owner, 20 Dec).
  const standard = useData<any>(`${wsBase(ws)}/catalog/standard-evaluators`);
  return (
    <>
      <StandardEvaluators items={standard.data?.items ?? []} />
      <div className="toolbar">
        <Search value={lq.q} onChange={(v) => lq.set('q', v)} placeholder="Search configurations" />
        <StateFilter
          value={state}
          onChange={(v) => lq.set('state', v)}
          label="Configuration state"
          states={CONFIG_STATES}
        />
        <small>New versions are made on a configuration&apos;s page (New version… (fix)).</small>
      </div>
      <Loading data={configs.data} error={configs.error}>
        {() => (
          <>
            {configs.data.items.length === 0 ? (
              <ListEmpty
                q={lq.q}
                filtered={!!state}
                clear={() => (lq.q ? lq.set('q', '') : lq.set('state', ''))}
                first="No evaluator configurations yet. First versions arrive from Studio's S7 bindings when a template is activated."
              />
            ) : (
              <div className="table-wrap scroll">
                <table>
                  <thead>
                    <tr>
                      <th>Configuration</th>
                      <th>Framework</th>
                      <th>Evidence</th>
                      <th>State</th>
                      <th>Known-case tests</th>
                      <th>Required for release</th>
                      <th>Used by</th>
                    </tr>
                  </thead>
                  <tbody>
                    {configs.data.items.map((e: any) => (
                      <tr key={`${e.id}@${e.version}`}>
                        <td>
                          <Link
                            className="link"
                            href={`/gym/admin/evaluators/${e.id}/${e.version}`}
                          >
                            {e.id} · v{e.version}
                          </Link>
                          <small>criterion {e.criterion_id}</small>
                        </td>
                        <td>
                          {e.runtime_id} {e.framework_version}
                        </td>
                        <td>
                          <code>{e.evidence_type}</code>
                        </td>
                        <td>
                          <Badge state={e.state} />
                        </td>
                        <td>
                          <small>{knownCases(e)}</small>
                        </td>
                        <td>
                          {templateTitle(e)}
                          <small>{e.source_template_id}</small>
                        </td>
                        <td>
                          {e.used_by.map((p: any) => p.name).join(', ') ||
                            (e.replaced_by_version ? `replaced by v${e.replaced_by_version}` : '—')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <Pager page={configs.data.page} onPage={lq.setPage} />
          </>
        )}
      </Loading>
    </>
  );
}

const FRAMEWORK_STATES = ['qualified', 'registered', 'deprecated', 'revoked'] as const;

function FrameworksTab() {
  const { ws, say } = useGym();
  const frameworks = useData<any>(`${wsBase(ws)}/catalog/frameworks`);
  const [stateFilter, setStateFilter] = useUrlFilter('frameworks');
  const [dialog, setDialog] = useState<{ fid: string; action: 'deprecate' | 'revoke' } | null>(
    null,
  );
  const rows = (frameworks.data?.items ?? []).filter(
    (f: any) => !stateFilter || f.state === stateFilter,
  );
  const list = useClientList<any>(rows, {
    name: 'frameworks',
    text: (r) => `${r.runtime_id ?? ''} ${r.id ?? ''} ${r.version ?? ''}`,
    alwaysSearch: true,
  });
  return (
    <>
      <div className="toolbar">
        {list.search('Search framework versions')}
        <StateFilter
          value={stateFilter}
          onChange={(v) => {
            setStateFilter(v);
            list.setPage(1);
          }}
          label="Framework state"
          states={FRAMEWORK_STATES}
        />
        <small>
          Framework versions are installed with the RL Gym; you can deprecate or revoke one here.
        </small>
      </div>
      <Loading data={frameworks.data} error={frameworks.error}>
        {() => (
          <>
            {list.visible.length === 0 ? (
              <ListEmpty
                q={list.q}
                filtered={!!stateFilter}
                clear={() => (list.q ? list.setSearch('') : setStateFilter(''))}
                first="No framework versions yet. They are installed with the RL Gym."
              />
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Framework</th>
                      <th>Version</th>
                      <th>State</th>
                      <th>Reads evidence</th>
                      <th>Configurations</th>
                      <th>Image</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.visible.map((f: any) => (
                      <tr key={f.id}>
                        <td>
                          {f.runtime_id === 'python'
                            ? 'Sandboxed Python'
                            : f.runtime_id.toUpperCase()}
                          <small>{f.install_note}</small>
                        </td>
                        <td>{f.version}</td>
                        <td>
                          <Badge state={f.state} />
                          {!f.installed_locally && <small>not installed locally</small>}
                        </td>
                        <td>{f.evidence_types.join(', ')}</td>
                        <td>{f.configurations}</td>
                        <td>
                          <Hash value={f.image_digest} />
                        </td>
                        <td>
                          {['qualified', 'registered'].includes(f.state) && (
                            <button onClick={() => setDialog({ fid: f.id, action: 'deprecate' })}>
                              Deprecate
                            </button>
                          )}
                          {f.state === 'deprecated' && (
                            <button onClick={() => setDialog({ fid: f.id, action: 'revoke' })}>
                              Revoke…
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {list.pager}
          </>
        )}
      </Loading>
      {dialog && (
        <ImpactDialog
          subject={dialog.fid}
          impactPath={`${wsBase(ws)}/frameworks/${dialog.fid}/impact`}
          action={dialog.action}
          close={() => setDialog(null)}
          submit={async (reason) => {
            await send('POST', `${wsBase(ws)}/frameworks/${dialog.fid}/${dialog.action}`, {
              reason,
            });
            say(
              `Framework ${dialog.fid} ${dialog.action === 'revoke' ? 'revoked' : 'deprecated'}; Studio is told by event.`,
            );
            frameworks.reload();
          }}
        />
      )}
    </>
  );
}

function ImpactDialog({
  subject,
  impactPath,
  action,
  close,
  submit,
}: {
  subject: string;
  impactPath: string;
  action: 'deprecate' | 'revoke';
  close: () => void;
  submit: (reason: string) => Promise<void>;
}) {
  const impact = useData<any>(impactPath);
  const [reason, setReason] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  return (
    <>
      <div className="backdrop" onClick={close} />
      <section
        className="drawer"
        role="dialog"
        aria-label={`${action === 'revoke' ? 'Revoke' : 'Deprecate'} ${subject}`}
      >
        <h3>
          {action === 'revoke' ? 'Revoke' : 'Deprecate'} {impact.data?.subject ?? subject}
        </h3>
        <Loading data={impact.data} error={impact.error}>
          {() => (
            <dl className="kv">
              {'replacement' in impact.data && (
                <>
                  <dt>Replacement</dt>
                  <dd>
                    {impact.data.replacement ? (
                      <Env
                        ok
                        label={`v${impact.data.replacement.version} · qualified · known-case tests passed`}
                      />
                    ) : (
                      <Env
                        ok={false}
                        label="None: admission will refuse runs that need this criterion (B4)"
                      />
                    )}
                  </dd>
                </>
              )}
              <dt>Templates</dt>
              <dd>
                {(impact.data.templates ?? [])
                  .map((t: any) => (typeof t === 'string' ? t : `${t.name}`))
                  .join(', ') || '—'}
              </dd>
              {impact.data.projects && (
                <>
                  <dt>Projects</dt>
                  <dd>{impact.data.projects.map((p: any) => p.name).join(', ') || '—'}</dd>
                </>
              )}
              {impact.data.configurations && (
                <>
                  <dt>Configurations on it</dt>
                  <dd>
                    {impact.data.configurations
                      .map((c: any) => `${c.id} v${c.version}`)
                      .join(', ') || 'None'}
                  </dd>
                </>
              )}
              {impact.data.runs && (
                <>
                  <dt>Runs</dt>
                  <dd>
                    {impact.data.runs.completed_flagged} completed flagged ·{' '}
                    {impact.data.runs.running} running
                    <small>{impact.data.runs.note}</small>
                  </dd>
                </>
              )}
            </dl>
          )}
        </Loading>
        <label>
          Reason (required)
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={3}
            aria-label="Reason"
          />
        </label>
        <div className="row">
          <button
            className="primary"
            disabled={!reason.trim()}
            onClick={async () => {
              setFailure(null);
              try {
                await submit(reason);
                close();
              } catch (e) {
                setFailure(e as GymApiError);
              }
            }}
          >
            {action === 'revoke' ? 'Revoke' : 'Deprecate'}
          </button>
          <button onClick={close}>Cancel</button>
        </div>
        <Failure error={failure} />
      </section>
    </>
  );
}

// The Fix version form's known cases (owner, 3 Dec 2026): the version's own are kept; a case is added as a server-side
// copy of one of them under a new name with its expected verdict (fixCases.ts). Only names and expectations are shown.
function FixKnownCases({
  base,
  version,
  rows,
  setRows,
  needed,
}: {
  base: Record<string, { case_id?: string; expect?: string }>;
  version: number;
  rows: FixCaseRow[];
  setRows: (r: FixCaseRow[]) => void;
  needed: boolean;
}) {
  const names = Object.keys(base);
  const missing =
    needed && !names.includes(NOT_EXERCISED) && !rows.some((r) => r.name.trim() === NOT_EXERCISED);
  const set = (i: number, part: Partial<FixCaseRow>) =>
    setRows(rows.map((r, j) => (j === i ? { ...r, ...part } : r)));
  const problems = fixCaseProblems(rows, names);
  return (
    <fieldset className="card">
      <legend>Known cases</legend>
      <small>
        Kept from v{version}:{' '}
        {names.map((n) => `${n} → ${base[n]?.expect ?? '—'}`).join(', ') || 'none'}. An added case
        is a copy of one of them, made by the RL Gym, under a new name with its expected verdict.
      </small>
      {missing && (
        <div className="banner">
          This configuration needs a known case named <code>{NOT_EXERCISED}</code>: a run on a case
          where the condition doesn&apos;t apply (for searched_before_gap, a key without
          expected_search), which passes.{' '}
          <button
            onClick={() =>
              setRows([
                ...rows,
                {
                  name: NOT_EXERCISED,
                  copyOf: names.includes('allowed') ? 'allowed' : (names[0] ?? ''),
                  expect: 'pass',
                },
              ])
            }
          >
            Add {NOT_EXERCISED}
          </button>
        </div>
      )}
      {rows.map((r, i) => (
        <div className="row" key={i}>
          <label>
            Name
            <input
              value={r.name}
              list="fix-case-names"
              onChange={(e) => set(i, { name: e.target.value })}
              aria-label={`Known case ${i + 1} name`}
            />
          </label>
          <label>
            Copy of
            <select value={r.copyOf} onChange={(e) => set(i, { copyOf: e.target.value })}>
              <option value="">Choose…</option>
              {names.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <label>
            Expect
            <select value={r.expect} onChange={(e) => set(i, { expect: e.target.value })}>
              {VERDICTS.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <button onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button>
        </div>
      ))}
      <datalist id="fix-case-names">
        <option value={NOT_EXERCISED} />
      </datalist>
      <button onClick={() => setRows([...rows, { name: '', copyOf: '', expect: 'pass' }])}>
        Add a known case
      </button>
      {problems.map((p) => (
        <small key={p}>{p}</small>
      ))}
    </fieldset>
  );
}

function EvaluatorPage({ cid, version }: { cid: string; version: string }) {
  const { ws, say, refreshTodo } = useGym();
  const path = `${wsBase(ws)}/catalog/evaluators/${encodeURIComponent(cid)}/versions/${version}`;
  const { data, error, reload } = useData<any>(path);
  const [dialog, setDialog] = useState<'revoke' | 'deprecate' | null>(null);
  const [fixOpen, setFixOpen] = useState(false);
  const [config, setConfig] = useState('');
  const [fixReason, setFixReason] = useState('');
  const [caseRows, setCaseRows] = useState<FixCaseRow[]>([]);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const after = () => {
    reload();
    refreshTodo();
  };
  async function test() {
    setFailure(null);
    try {
      // D-082: a background job (a live judge is called per known case).
      const r = await startAction(ws, 'evaluator_test', cid, { version: Number(version) });
      say(`Known-case tests: ${r.result} (receipt ${r.receipt_id}).`);
      after();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  async function fix() {
    setFailure(null);
    try {
      // D-082: a background job (qualification calls the live judge).
      const r = await startAction(ws, 'evaluator_fix', cid, {
        fix_of: Number(version),
        config: config.trim() ? JSON.parse(config) : undefined,
        reason: fixReason,
        known_cases: fixKnownCases(caseRows),
        source:
          data?.suggested_fix && fixReason === data.suggested_fix.reason
            ? data.suggested_fix.source
            : undefined,
      });
      say(
        `Fix version v${r.configuration.version} created; known-case tests ${r.known_case_test.result}.`,
      );
      window.location.href = `/gym/admin/evaluators/${cid}/${r.configuration.version}`;
    } catch (e) {
      setFailure(
        e instanceof SyntaxError
          ? ({ error: { message: 'Configuration must be JSON', code: 'VALIDATION_FAILED' } } as any)
          : (e as GymApiError),
      );
    }
  }
  return (
    <Loading data={data} error={error}>
      {() => {
        const receipt = data.receipts[0];
        return (
          <div className="work">
            <aside>
              <Link href="/gym/admin/evaluators">← Back to evaluators</Link>
              <h4>Known-case tests</h4>
              {receipt ? (
                <>
                  {receipt.checks.map((c: any) => (
                    <div className="check" key={c.name}>
                      <i className={c.result === 'pass' ? 'ok' : 'no'}>
                        {c.result === 'pass' ? '✓' : '✕'}
                      </i>
                      <span>
                        {c.name.replace('_', ' ')} → {c.expected}
                        <small>
                          {c.case_id} · verdict {c.verdict}
                        </small>
                        {(c.detail ?? []).map((d: string) => (
                          <small key={d}>{d}</small>
                        ))}
                      </span>
                    </div>
                  ))}
                  <small>
                    Receipt {receipt.receipt_id} · {when(receipt.issued_at)} · {receipt.result} ·{' '}
                    {receipt.mode.replace(/_/g, ' ')}
                  </small>
                </>
              ) : (
                <small>Not run</small>
              )}
              <small>All three must pass (and be distinct) before release.</small>
            </aside>
            <main>
              <div className="row">
                <h3>
                  {data.id} · v{data.version}
                </h3>
                <Badge state={data.state} />
              </div>
              {data.state_reason && <small>Reason: {data.state_reason}</small>}
              <dl className="kv">
                <dt>Criterion</dt>
                <dd>
                  {data.criterion_id} · weight {data.weight}
                </dd>
                <dt>Framework</dt>
                <dd>
                  {data.framework.runtime_id} {data.framework.version} ·{' '}
                  <Hash value={data.framework.image_digest} />
                </dd>
                <dt>Reads</dt>
                <dd>
                  <code>{data.evidence_type}</code>
                </dd>
                <dt>Verdicts</dt>
                <dd>{data.verdict_vocabulary.join(', ')}</dd>
                <dt>Configuration hash</dt>
                <dd>
                  <Hash value={data.config_sha256} />
                </dd>
                <dt>Configuration</dt>
                <dd>
                  <pre>{JSON.stringify(data.config, null, 1)}</pre>
                </dd>
                <dt>Created from</dt>
                <dd>
                  {data.created_by === 'studio'
                    ? `Studio S7 binding · ${templateTitle(data)} (${data.source_template_id}) · via A-06 · ${when(data.created_at)}`
                    : `Fix version created by the RL Gym · fix of v${data.fix_of_version} · ${data.fix_reason}`}
                </dd>
                <dt>Used by</dt>
                <dd>
                  {data.used_by
                    .map(
                      (u: any) =>
                        `${u.name} (${u.kind.replace('_', ' ')}, binds v${u.resolved_version ?? '—'})`,
                    )
                    .join(', ') || '—'}
                  <small>
                    A run that used it lists it on the run page, under What this run used.
                  </small>
                </dd>
              </dl>
              <details className="card">
                <summary>Version history ({data.history.length})</summary>
                {data.history.map((h: any) => (
                  <div key={h.version} className="between">
                    <Link href={`/gym/admin/evaluators/${cid}/${h.version}`}>v{h.version}</Link>
                    <Badge state={h.state} />
                    <small>
                      {h.created_by === 'rlgym'
                        ? `fix of v${h.fix_of_version}: ${h.fix_reason}`
                        : 'from Studio S7'}
                      {h.replaced_by_version ? ` · replaced by v${h.replaced_by_version}` : ''}
                      {h.state_reason ? ` · ${h.state_reason}` : ''}
                    </small>
                  </div>
                ))}
              </details>
              <div className="row">
                {data.state !== 'revoked' && <button onClick={test}>Run known-case tests</button>}
                {data.state !== 'revoked' && (
                  <button onClick={() => setFixOpen(!fixOpen)}>New version… (fix)</button>
                )}
                {data.state === 'qualified' && (
                  <button onClick={() => setDialog('deprecate')}>Deprecate</button>
                )}
                {data.state !== 'revoked' && (
                  <button onClick={() => setDialog('revoke')}>Revoke…</button>
                )}
              </div>
              {fixOpen && (
                <section className="card">
                  <h4>New version (fix) · same evaluator contract</h4>
                  <small>
                    A fix keeps the criterion, evidence type and verdicts. It is qualified by its
                    known-case tests and starts a new leaderboard cohort for Latest-qualified rules.
                    No Studio inbox item unless the S7 criterion itself must change.
                  </small>
                  {data.suggested_fix && (
                    <div className="banner">
                      The RL Gym suggests a fix ({data.suggested_fix.defect}):{' '}
                      {data.suggested_fix.reason}.{' '}
                      <button
                        onClick={() => {
                          setConfig(JSON.stringify(data.suggested_fix.config, null, 2));
                          setFixReason(data.suggested_fix.reason);
                        }}
                      >
                        Use suggested fix
                      </button>
                      <small>
                        Fills the form; nothing is created until you click Create fix version.
                      </small>
                    </div>
                  )}
                  <label>
                    Changed configuration (JSON; leave empty to keep it)
                    <textarea
                      value={config}
                      onChange={(e) => setConfig(e.target.value)}
                      rows={5}
                      placeholder={JSON.stringify(data.config)}
                    />
                  </label>
                  <label>
                    Reason (required)
                    <input
                      value={fixReason}
                      onChange={(e) => setFixReason(e.target.value)}
                      aria-label="Fix reason"
                    />
                  </label>
                  <FixKnownCases
                    base={data.known_cases ?? {}}
                    version={data.version}
                    rows={caseRows}
                    setRows={setCaseRows}
                    needed={needsNotExercised(config, data.config)}
                  />
                  <button
                    className="primary"
                    disabled={
                      !fixReason.trim() ||
                      fixCaseProblems(caseRows, Object.keys(data.known_cases ?? {})).length > 0
                    }
                    onClick={fix}
                  >
                    Create fix version
                  </button>
                </section>
              )}
              <Failure error={failure} />
            </main>
            {dialog && (
              <ImpactDialog
                subject={`${data.id} v${data.version}`}
                impactPath={`${wsBase(ws)}/evaluators/${encodeURIComponent(cid)}/impact?version=${version}`}
                action={dialog}
                close={() => setDialog(null)}
                submit={async (reason) => {
                  await send(
                    'POST',
                    `${wsBase(ws)}/evaluators/${encodeURIComponent(cid)}/${dialog}`,
                    { version: Number(version), reason },
                  );
                  say(
                    `${data.id} v${data.version} ${dialog === 'revoke' ? 'revoked' : 'deprecated'}; Studio is told by event.`,
                  );
                  after();
                }}
              />
            )}
          </div>
        );
      }}
    </Loading>
  );
}

function Templates() {
  const { ws } = useGym();
  // B: search, state filter and page kept in the URL; 25 per page.
  const lq = useListQuery(['state']);
  const state = lq.get('state');
  const { data, error } = useData<any>(`${wsBase(ws)}/templates?${lq.params}`);
  return (
    <>
      <div className="toolbar">
        <Search value={lq.q} onChange={(v) => lq.set('q', v)} placeholder="Search templates" />
        <label>
          <small>State</small>
          <select
            value={state}
            onChange={(e) => lq.set('state', e.target.value)}
            aria-label="Template state"
          >
            <option value="">All</option>
            <option value="active">Active</option>
            <option value="blocked">Blocked</option>
            <option value="revoked">Revoked</option>
          </select>
        </label>
        <small>Read-only: templates change only in Studio.</small>
      </div>
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Template</th>
                  <th>Version</th>
                  <th>Environments</th>
                  <th>Used by</th>
                  <th>Fingerprints</th>
                </tr>
              </thead>
              <tbody>
                {data.items.length === 0 && (
                  <tr>
                    <td colSpan={5} style={{ textAlign: 'left' }}>
                      No templates in this state.
                    </td>
                  </tr>
                )}
                {data.items.map((t: any) => (
                  <tr key={`${t.template_id}@${t.version}`}>
                    <td>
                      <Link
                        className="link"
                        href={`/gym/admin/templates/${t.template_id}/${t.version}`}
                      >
                        {t.name}
                      </Link>
                      <small>
                        {t.template_key} · Template ID {t.template_id} ·{' '}
                        {t.compiled
                          ? 'Compiled bundle'
                          : t.mode === 'single_agent'
                            ? 'Single agent'
                            : 'Multi agent'}{' '}
                        · {t.criteria_count} criteria
                      </small>
                    </td>
                    <td>
                      V{t.version} <Badge state={t.state} />
                    </td>
                    <td>
                      {(t.environments ?? []).map((e: any) => (
                        <Env
                          key={e.alias}
                          ok={e.ok}
                          label={`${e.alias} · ${e.rule} → ${short(e.binds_now)}`}
                        />
                      ))}
                    </td>
                    <td>
                      {(t.used_by ?? [])
                        .map((p: any) => `${p.name} (${p.project_id})`)
                        .join(', ') || '—'}
                    </td>
                    <td>
                      <small>
                        {t.compiled ? 'Bundle' : 'Studio'}{' '}
                        <Hash value={t.bundle_sha256 ?? t.spec_sha256} />
                      </small>
                      <small>
                        Template <Hash value={t.template_sha256} />
                      </small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loading>
      <Pager page={data?.page} onPage={lq.setPage} />
    </>
  );
}

function TemplatePage({ tid, version }: { tid: string; version: string }) {
  const { ws } = useGym();
  const { data, error } = useData<any>(`${wsBase(ws)}/templates/${tid}/versions/${version}`);
  const list_tcrit = useClientList<any>(data?.criteria, {
    name: 'tcrit',
    text: (r) => `${r.criterion_id ?? ''} ${r.rule ?? ''}`,
  });
  if (data?.activation_id) return <CompiledTemplatePage view={data} />;
  return (
    <Loading data={data} error={error}>
      {() => (
        <div className="work">
          <aside>
            <Link href="/gym/admin/templates">← Back to templates</Link>
            <h4>Activation</h4>
            <dl className="kv">
              <dt>Template ID</dt>
              <dd>
                <code>{data.template_id}</code>
              </dd>
              <dt>Authoring</dt>
              <dd>
                {data.forge_template_id} v{data.forge_version}
              </dd>
              <dt>Studio fingerprint</dt>
              <dd>
                <Hash value={data.spec_sha256} />
              </dd>
              <dt>Studio release</dt>
              <dd>{data.studio_release}</dd>
            </dl>
            {[
              ['fingerprints_match', 'Fingerprints match'],
              ['environments_can_bind', 'Every environment can bind'],
              ['criteria_can_bind', 'Every criterion can bind'],
              [
                'known_case_tests_passed',
                `Known-case tests passed (${data.checks?.known_case_tests ?? 'unavailable'})`,
              ],
            ].map(([k, label]) => (
              <div className="check" key={k}>
                <i className={data.checks?.[k] ? 'ok' : 'no'}>{data.checks?.[k] ? '✓' : '✕'}</i>
                <span>{label}</span>
              </div>
            ))}
          </aside>
          <main>
            <div className="row">
              <h3>
                {data.name} · {data.template_key}
              </h3>
              <Badge state={data.state} />
              <small>From Studio</small>
            </div>
            <section className="card">
              <h4>Environments</h4>
              {(data.environments ?? []).map((e: any) => (
                <Env
                  key={e.alias}
                  ok={e.ok}
                  label={`${e.alias} · ${e.rule} → ${short(e.binds_now)}`}
                />
              ))}
            </section>
            <section className="card">
              <h4>Criteria and evaluators · pass at {data.pass_mark}</h4>
              <>
                {list_tcrit.toolbar('Search criteria')}
                <div className="table-wrap scroll" style={{ maxHeight: 320 }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Criterion</th>
                        <th>Weight</th>
                        <th>Rule</th>
                        <th>Binds now</th>
                      </tr>
                    </thead>
                    <tbody>
                      {list_tcrit.visible.map((c: any) => (
                        <tr key={c.criterion_id}>
                          <td>
                            {c.criterion_id}
                            <small>{c.skill_group}</small>
                          </td>
                          <td>{c.weight}</td>
                          <td>{c.rule}</td>
                          <td>
                            <Env ok={!!c.binds_now} label={c.binds_now ?? 'nothing (B4)'} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {list_tcrit.empty}
                {list_tcrit.pager}
              </>
            </section>
            <section className="card">
              <h4>Case dimensions</h4>
              <dl className="kv">
                <dt>Application type</dt>
                <dd>{data.case_dimensions?.application_type?.join(', ') || 'Unavailable'}</dd>
                <dt>Completeness</dt>
                <dd>{data.case_dimensions?.completeness?.join(', ') || 'Unavailable'}</dd>
                <dt>Edge cases</dt>
                <dd>
                  {Object.entries(data.case_dimensions?.edge_cases ?? {}).map(([k, v]: any) => (
                    <small key={k}>
                      <code>{k}</code> · {v}
                    </small>
                  ))}
                </dd>
              </dl>
            </section>
            <section className="card">
              <h4>Used by</h4>
              {(data.used_by ?? []).map((p: any) => (
                <div key={p.project_id}>
                  <Link href={`/gym/projects/${p.project_id}`}>{p.name}</Link> ·{' '}
                  <code>{p.project_id}</code> · <Badge state={p.state} />
                </div>
              ))}
            </section>
            <section className="card">
              <h4>Inbox items for this template</h4>
              {!data.inbox_items?.length && <small>None.</small>}
              {(data.inbox_items ?? []).map((i: any) => (
                <small key={i.id}>
                  {i.studio_id ?? i.id} · {i.kind} · {i.summary} · {i.state}
                </small>
              ))}
              {(data.edge_cases ?? []).length > 0 && (
                <>
                  <h4>S4 edge cases</h4>
                  {data.edge_cases.map((e: any) => (
                    <small key={e.tag}>
                      <code>{e.tag}</code> · {e.archetype} · {e.complexity} · minimum{' '}
                      {typeof e.minimum === 'object'
                        ? Object.values(e.minimum as Record<string, number>).reduce(
                            (a, b) => a + b,
                            0,
                          )
                        : e.minimum}{' '}
                      · {recipeText(e.recipe)}
                    </small>
                  ))}
                </>
              )}
            </section>
          </main>
        </div>
      )}
    </Loading>
  );
}

function CompiledTemplatePage({ view }: { view: CompiledTemplateView }) {
  return (
    <div className="work">
      <aside>
        <Link href="/gym/admin/templates">← Back to templates</Link>
        <h4>Activation receipt</h4>
        <dl className="kv">
          <dt>Activation</dt>
          <dd>
            <code>{view.activation_id}</code>
          </dd>
          <dt>State</dt>
          <dd>
            <Badge state={view.state} />
          </dd>
          <dt>Template</dt>
          <dd>
            <code>
              {view.template_id}@{view.version}
            </code>
          </dd>
          <dt>Template SHA-256</dt>
          <dd>
            <Hash value={view.template_sha256} />
          </dd>
          <dt>Bundle SHA-256</dt>
          <dd>
            <Hash value={view.bundle_sha256} />
          </dd>
          <dt>Protocol SHA-256</dt>
          <dd>
            <Hash value={view.metric_protocol_ref.sha256} />
          </dd>
        </dl>
      </aside>
      <main>
        <h3>
          {view.template_key} · version {view.version}
        </h3>
        {view.checks.length > 0 && (
          <section className="card">
            <h4>Release checks</h4>
            <ul>
              {view.checks.map((issue, i) => (
                <li key={i}>
                  {issue.path ? `${issue.path} · ` : ''}
                  {issue.message}
                </li>
              ))}
            </ul>
          </section>
        )}
        <CompiledChecks view={view} />
      </main>
    </div>
  );
}

function Users() {
  const { ws, me, say } = useGym();
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/users`);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [q, setQ] = useState('');
  const [profile, setProfile] = useState('');
  const [inviting, setInviting] = useState(false);
  const [form, setForm] = useState({
    username: '',
    email: '',
    name: '',
    profile: 'viewer',
    binding_approver: false,
  });
  const [invited, setInvited] = useState<any>(null);
  const [history, setHistory] = useState<{ id: string; items: any[] } | null>(null);
  const admin = me.profile === 'admin';
  const profiles: string[] = data?.profile_options ?? [];
  const legacy = profiles.includes('viewer');
  const profileOptions = profiles.map((value) => (
    <option key={value} value={value}>
      {labelOf(value)}
    </option>
  ));
  async function patch(u: any, body: object, message?: string) {
    try {
      await send('PATCH', `${wsBase(ws)}/users/${u.id}`, body);
      if (message) say(message);
      reload();
    } catch (err) {
      setFailure(err as GymApiError);
    }
  }
  const rows = (data?.items ?? []).filter(
    (u: any) =>
      (!q || `${u.name} ${u.email}`.toLowerCase().includes(q.toLowerCase())) &&
      (!profile || u.profile === profile),
  );
  const list_users = useClientList<any>(rows, {
    name: 'users',
    text: (r) => `${r.name ?? ''} ${r.email ?? ''}`,
  });
  return (
    <>
      <small>
        Members sign in through Keycloak. The binding-approver grant lets an Admin or RL Engineer
        approve rule overrides. SME review happens in Authoring. Changes are recorded in the audit
        log.
      </small>
      <div className="toolbar">
        <Search value={q} onChange={setQ} placeholder="Search people" />
        <label>
          Profile{' '}
          <select value={profile} onChange={(e) => setProfile(e.target.value)}>
            <option value="">All</option>
            {profileOptions}
          </select>
        </label>
        {admin && profiles.length > 0 && (
          <button
            className="primary"
            onClick={() => {
              setForm({ ...form, profile: legacy ? 'viewer' : 'rl_engineer' });
              setInviting(true);
              setInvited(null);
            }}
          >
            Invite user
          </button>
        )}
      </div>
      {inviting && (
        <section className="card" role="dialog" aria-label="Invite user">
          <h4>Invite user</h4>
          {invited ? (
            <>
              <p>
                {invited.username} can now sign in to this workspace as {labelOf(invited.profile)}.
              </p>
              {invited.temporary_password && (
                <p>
                  Temporary password: <code>{invited.temporary_password}</code>
                </p>
              )}
              <small>{invited.note}</small>
              <button onClick={() => (setInviting(false), setInvited(null))}>Done</button>
            </>
          ) : (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                try {
                  const out = await send('POST', `${wsBase(ws)}/users/invitations`, form);
                  setInvited(out);
                  setFailure(null);
                  say(`${out.username} invited.`);
                  reload();
                } catch (err) {
                  setFailure(err as GymApiError);
                }
              }}
            >
              <div className="grid2">
                <label>
                  Username
                  <input
                    value={form.username}
                    onChange={(e) => setForm({ ...form, username: e.target.value })}
                  />
                </label>
                <label>
                  Email
                  <input
                    value={form.email}
                    onChange={(e) => setForm({ ...form, email: e.target.value })}
                  />
                </label>
                <label>
                  Full name
                  <input
                    value={form.name}
                    onChange={(e) => setForm({ ...form, name: e.target.value })}
                  />
                </label>
                <label>
                  Profile
                  <select
                    value={form.profile}
                    onChange={(e) => setForm({ ...form, profile: e.target.value })}
                  >
                    {profileOptions}
                  </select>
                </label>
              </div>
              <label className="row">
                <input
                  type="checkbox"
                  checked={form.binding_approver}
                  onChange={(e) => setForm({ ...form, binding_approver: e.target.checked })}
                />
                Binding approver
              </label>
              <div className="row">
                <button className="primary" type="submit">
                  Invite
                </button>
                <button type="button" onClick={() => setInviting(false)}>
                  Cancel
                </button>
              </div>
              <small>
                Creates the person&apos;s sign-in with a temporary password they change at first
                sign-in, and their access to this workspace.
              </small>
            </form>
          )}
        </section>
      )}
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap">
            <>
              <table>
                <thead>
                  <tr>
                    <th>Person</th>
                    <th>Workspace profile</th>
                    <th>Binding approver</th>
                    <th>Access record</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {list_users.visible.map((u: any) => (
                    <tr key={u.id}>
                      <td>
                        {u.name}
                        <small>{u.email}</small>
                      </td>
                      <td>
                        {admin && u.status === 'active' ? (
                          <select
                            aria-label={`Profile of ${u.name}`}
                            value={u.profile}
                            onChange={(e) =>
                              patch(
                                u,
                                { profile: e.target.value },
                                `${u.name} is now ${labelOf(e.target.value)}.`,
                              )
                            }
                          >
                            {!profiles.includes(u.profile) && (
                              <option value={u.profile} disabled>
                                Inactive profile
                              </option>
                            )}
                            {profileOptions}
                          </select>
                        ) : (
                          labelOf(u.profile)
                        )}
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Binding approver: ${u.name}`}
                          checked={u.binding_approver}
                          disabled={!admin || u.status !== 'active'}
                          onChange={(e) => patch(u, { binding_approver: e.target.checked })}
                        />
                      </td>
                      <td>
                        <Badge
                          state={u.status === 'active' ? 'ready' : u.status}
                          label={u.status}
                        />
                        <small>last seen {when(u.last_seen_at)}</small>
                      </td>
                      <td>
                        {admin && (
                          <div className="row">
                            <button
                              className="link"
                              onClick={async () => {
                                // D-079: through the client, so a failure shows a message, not a parse error.
                                try {
                                  const out = await get(`${wsBase(ws)}/users/${u.id}/history`);
                                  setHistory({ id: u.id, items: out?.items ?? [] });
                                } catch (e) {
                                  setFailure(e as GymApiError);
                                }
                              }}
                            >
                              Access history
                            </button>
                            {u.status === 'active' && u.id !== me.id && (
                              <button
                                className="link"
                                onClick={async () => {
                                  if (
                                    !window.confirm(
                                      `Remove ${u.name}'s access to this workspace? Their account and history are kept.`,
                                    )
                                  )
                                    return;
                                  try {
                                    await send('POST', `${wsBase(ws)}/users/${u.id}/remove`, {
                                      reason: 'removed by an Admin',
                                    });
                                    say(`${u.name}'s access removed.`);
                                    reload();
                                  } catch (err) {
                                    setFailure(err as GymApiError);
                                  }
                                }}
                              >
                                Remove access
                              </button>
                            )}
                          </div>
                        )}
                        {history?.id === u.id && (
                          <ul>
                            {history!.items.length === 0 && <li>No recorded changes.</li>}
                            {history!.items.map((h: any, n: number) => (
                              <li key={n}>
                                <small>
                                  {when(h.created_at)} · {h.action} · {JSON.stringify(h.details)}
                                </small>
                              </li>
                            ))}
                          </ul>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {list_users.empty}
              {list_users.pager}
            </>
          </div>
        )}
      </Loading>
      <Failure error={failure} />
    </>
  );
}
