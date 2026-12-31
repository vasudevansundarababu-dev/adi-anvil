'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import LiveApprovals from './Live';
import { GymApiError, get, send, short, startAction, when, wsBase } from './api';
import { Keys, Models } from './Models';
import { PageHelp } from './help';
import { Judges } from './Judges';
import { CompiledChecks, type CompiledTemplateView } from './CompiledChecks';
import { EnvironmentReadiness } from './EnvironmentReadiness';
import { labelOf } from './RLGym';
import { templateTitle } from './templateTitle';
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
    ['templates', 'Templates'],
    ['judges', 'LLM judges'],
    ['users', 'Users'],
    ['runner', 'Runner'],
  ].map(([key, label]) => ({ key, label, href: `/gym/admin/${key}` }));
  let body: React.ReactNode;
  if (section === 'environments' && parts[1]) body = <EnvironmentPage vid={parts[1]} />;
  else if (section === 'environments') body = <Environments />;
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
