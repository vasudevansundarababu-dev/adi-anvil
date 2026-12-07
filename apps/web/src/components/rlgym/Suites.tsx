'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { GymApiError, HELD_VERSIONS, at, send, short, when, wsBase } from './api';
import {
  Badge,
  Env,
  Failure,
  Hash,
  Loading,
  Tabs,
  useData,
  useGym,
  useClientList,
  ClientRows,
} from './ui';
import { CasesPanel, EdgeFamilies, SafetyTable } from './Cases';
import { perTaskSuite } from './suiteCases';
import {
  type OwnMode,
  PER_VARIANT_MAX,
  ownModeOf,
  ownSelection,
  ownSelectionLabel,
} from './ownCases';
import { EnvironmentSummary } from './Environment';
import { ReferencePanel } from './Reference';

export function SuitesTab({ project }: { project: string }) {
  const { ws, say } = useGym();
  const router = useRouter();
  const { data, error } = useData<any>(`${wsBase(ws)}/projects/${project}/suites`);
  const [name, setName] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  async function draft(suiteId: string) {
    setFailure(null);
    try {
      const sv = await send('POST', `${wsBase(ws)}/suites/${suiteId}/drafts`, {
        project_id: project,
      });
      router.push(`/gym/projects/${project}/suites/${sv.id}`);
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const list_suites = useClientList<any>(data?.items, {
    name: 'suites',
    text: (r) => `${r.name ?? ''} ${r.suite_id ?? ''}`,
  });
  return (
    <Loading data={data} error={error}>
      {() => (
        <>
          <small>
            A suite always covers all ready tasks of the project. Two runs are comparable only on
            the same suite version.
          </small>
          <>
            {list_suites.toolbar('Search suites')}
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Suite</th>
                    <th>Latest saved</th>
                    <th>Draft</th>
                    <th>Environment</th>
                    <th>Run size</th>
                    <th>Leaderboard</th>
                    <th>Runs</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.length === 0 && (
                    <tr>
                      <td colSpan={8} style={{ textAlign: 'left' }}>
                        No suites yet: the default suite is created by the next export.
                      </td>
                    </tr>
                  )}
                  {list_suites.visible.map((s: any) => {
                    const saved = s.versions.find((v: any) => v.state === 'saved');
                    const draftV = s.versions.find((v: any) => v.state === 'draft');
                    const shown = draftV ?? saved;
                    const lb = (saved ?? draftV)?.leaderboard;
                    return (
                      <tr key={s.suite_id}>
                        <td>
                          <strong>{s.name}</strong>
                          <small>
                            {s.suite_id}
                            {s.is_default
                              ? ' · default (all ready tasks after the latest export)'
                              : ''}
                          </small>
                        </td>
                        <td>
                          {saved ? (
                            <>
                              <Link href={`/gym/projects/${project}/suites/${saved.id}`}>
                                v{saved.version}
                              </Link>
                              <small>
                                <Hash value={saved.suite_sha256} /> · {when(saved.saved_at)}
                              </small>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td>
                          {draftV ? (
                            <>
                              <Link href={`/gym/projects/${project}/suites/${draftV.id}`}>
                                Draft v{(saved?.version ?? 0) + 1}
                              </Link>
                              <small>unsaved changes</small>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td style={{ textAlign: 'left' }}>
                          {s.versions
                            .filter((v: any) => v === saved || v === draftV)
                            .map((v: any) => (
                              <div key={v.id}>
                                <small>
                                  {v.state === 'draft'
                                    ? `v${(saved?.version ?? 0) + 1} (draft)`
                                    : `v${v.version}`}
                                  : {(v.environment ?? []).map((e: any) => e.label).join(', ')}
                                </small>
                              </div>
                            ))}
                        </td>
                        <td>
                          {shown?.run_size ? (
                            <>
                              {shown.run_size.episodes_per_model_attempt} episodes
                              <small>
                                {shown.run_size.cases} cases + {shown.run_size.safety_prompts}{' '}
                                safety, per model and attempt
                              </small>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td>
                          {lb ? (
                            <span title={[...lb.reasons, lb.note].join(' · ')}>
                              {lb.eligible ? 'Eligible' : 'Not eligible'}
                              {lb.reasons.length > 0 && <small>{lb.reasons.join('; ')}</small>}
                            </span>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td>
                          <small>{s.runs_note}</small>
                        </td>
                        <td>
                          {shown ? (
                            <Link
                              className="button"
                              href={`/gym/projects/${project}/suites/${shown.id}`}
                            >
                              Open
                            </Link>
                          ) : null}
                          {!draftV && (
                            <button onClick={() => draft(s.suite_id)}>New suite version</button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {list_suites.empty}
            {list_suites.pager}
          </>
          <div className="row">
            <input
              aria-label="New suite name"
              placeholder="New suite name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <button
              disabled={!name.trim()}
              onClick={async () => {
                setFailure(null);
                try {
                  const sv = await send('POST', `${wsBase(ws)}/projects/${project}/suites`, {
                    name,
                  });
                  say(`Suite ${sv.suite_id} created as a draft.`);
                  router.push(`/gym/projects/${project}/suites/${sv.id}`);
                } catch (e) {
                  setFailure(e as GymApiError);
                }
              }}
            >
              + New suite
            </button>
          </div>
          <Failure error={failure} />
        </>
      )}
    </Loading>
  );
}

export function SuiteEditor({ project, id, step }: { project: string; id: string; step: string }) {
  const { ws, say } = useGym();
  const router = useRouter();
  const path = `${wsBase(ws)}/suite-versions/${id}`;
  const { data, error, reload } = useData<any>(path);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [moreData, setMoreData] = useState(false);
  async function act(method: 'POST' | 'PATCH', url: string, body: unknown, message?: string) {
    setFailure(null);
    try {
      const r = await send(method, url, body);
      if (message) say(message);
      reload();
      return r;
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const base = `/gym/projects/${project}/suites/${id}`;
  return (
    <Loading data={data} error={error}>
      {() => {
        const draft = data.state === 'draft';
        return (
          <div className="work wide">
            <SuiteHeader
              data={data}
              draft={draft}
              project={project}
              path={path}
              act={act}
              setMoreData={setMoreData}
              failure={failure}
              reload={reload}
            />
            <main>
              {data.test_only && (
                <p>
                  <Badge state="draft" label="TEST" />{' '}
                  <small>Test-only project: never on the leaderboard.</small>
                </p>
              )}
              <Tabs
                current={step}
                items={[
                  { key: 'bindings', label: '1 Environment & graders', href: `${base}/bindings` },
                  { key: 'data', label: '2 Data plan', href: `${base}/data` },
                  { key: 'ts', label: '3 Trust & Safety', href: `${base}/ts` },
                  { key: 'reference', label: '4 Reference agent', href: `${base}/reference` },
                ]}
              />
              {step === 'bindings' && <Bindings data={data} draft={draft} act={act} path={path} />}
              {step === 'data' && (
                <DataPlan
                  key={`${data.plan?.sampling_seed}-${data.plan?.case_set_name}`}
                  data={data}
                  draft={draft}
                  act={act}
                  path={path}
                />
              )}
              {step === 'ts' && <TrustSafety data={data} draft={draft} act={act} path={path} />}
              {step === 'reference' && <ReferencePanel path={path} />}
              {moreData && (
                <MoreDataForm
                  data={data}
                  path={path}
                  close={() => setMoreData(false)}
                  done={reload}
                />
              )}
            </main>
          </div>
        );
      }}
    </Loading>
  );
}

// E-008 / D-047: the suite's header: which version is shown (with a switcher), its environment against the project
// rule's and why, run size, cost, leaderboard eligibility, what a draft changes from the saved version, and the actions.
function SuiteHeader({
  data,
  draft,
  project,
  path,
  act,
  setMoreData,
  failure,
  reload,
}: {
  reload: () => void;
  data: any;
  draft: boolean;
  project: string;
  path: string;
  act: Act;
  setMoreData: (v: boolean) => void;
  failure: GymApiError | null;
}) {
  const { ws, say } = useGym();
  const router = useRouter();
  const h = data.header ?? {};
  // D-048: the switch reports its own progress and any refusal right next to the button (and to the dev log).
  const [switching, setSwitching] = useState<string | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);
  async function switchToProjectRule(alias: string) {
    setSwitching(alias);
    setSwitchError(null);
    try {
      await send('PATCH', path, { bindings: [{ alias, rule_kind: 'project_rule' }] });
      say('This draft now follows the project rule.');
      reload();
    } catch (err) {
      const g = err as GymApiError;
      const text = g?.error?.message ?? g?.message ?? String(err);
      console.error('[rlgym] Use the project rule failed:', g?.error?.code ?? '', text);
      setSwitchError(`Not switched: ${text}${g?.error?.code ? ` (${g.error.code})` : ''}`);
    } finally {
      setSwitching(null);
    }
  }
  const versions: any[] = h.versions ?? [];
  const lastSaved = versions.find((v: any) => v.state === 'saved');
  const label = (v: any) =>
    v.state === 'draft'
      ? `Draft v${(lastSaved?.version ?? 0) + 1} (unsaved changes)`
      : `Saved v${v.version}`;
  const items = data.checklist.items;
  const failing = items.filter((i: any) => !i.ok).length;
  const rs = h.run_size;
  const lb = h.leaderboard;
  async function newDraft() {
    try {
      const sv = await send('POST', `${wsBase(ws)}/suites/${data.suite_id}/drafts`, {
        project_id: project,
      });
      router.push(`/gym/projects/${project}/suites/${sv.id}`);
    } catch (e) {
      say((e as GymApiError).message ?? 'Could not open a draft.');
    }
  }
  return (
    <section className="pagehead">
      <Link href={`/gym/projects/${project}/suites`}>← Back to project</Link>
      <div className="between">
        <div className="row">
          <h3>{data.name}</h3>
          <select
            aria-label="Suite version"
            value={data.id}
            onChange={(e) => router.push(`/gym/projects/${project}/suites/${e.target.value}`)}
          >
            {versions.map((v: any) => (
              <option key={v.id} value={v.id}>
                {label(v)}
              </option>
            ))}
          </select>
          <Badge state={draft ? 'draft' : 'ready'} label={draft ? 'Draft' : 'Saved'} />
          {data.suite_sha256 && <Hash value={data.suite_sha256} />}
        </div>
        <div className="row">
          {draft && (
            <button
              onClick={async () => {
                // D-079: through the client (busy, then done or the server's error); leave only once it's gone.
                try {
                  await send('DELETE', path, {});
                  router.push(`/gym/projects/${project}/suites`);
                } catch {
                  // the activity bar shows the server's message
                }
              }}
            >
              Discard draft
            </button>
          )}
          {draft && (
            <button
              className="primary"
              disabled={!data.checklist.can_run}
              title={data.checklist.can_run ? '' : 'See "Can this suite run?" below'}
              onClick={async () => {
                const r = await act('POST', `${path}/save`, {});
                if (r) say(`Saved as ${r.label}.`);
              }}
            >
              Save suite version
            </button>
          )}
          {!draft && !versions.some((v: any) => v.state === 'draft') && (
            <button onClick={newDraft}>New draft</button>
          )}
          {!draft && data.checklist.can_run && (
            <Link className="primary" href={`/gym/runs/new?project=${project}&suite=${data.id}`}>
              Run this version
            </Link>
          )}
        </div>
      </div>
      <div className="facts">
        <span>
          <small>Environment</small>
          {(h.environment ?? []).map((e: any) => (
            <span key={e.alias}>
              This suite: <strong>{at(e.binds_now)}</strong> ({e.why})
              {e.project_binds_now && <> · Project rule: {at(e.project_binds_now)}</>}
              {e.differs && (
                <small className="no">
                  This suite {e.follows_project_rule ? 'binds' : 'is pinned to'} {at(e.binds_now)};
                  the project rule now selects {at(e.project_binds_now)}.
                </small>
              )}
              {e.differs &&
                (draft ? (
                  <span className="row">
                    <button
                      type="button"
                      disabled={switching === e.alias}
                      onClick={() => switchToProjectRule(e.alias)}
                    >
                      {switching === e.alias
                        ? 'Switching…'
                        : `Use the project rule (${at(e.project_binds_now)})`}
                    </button>
                    {switchError && <span className="error">{switchError}</span>}
                  </span>
                ) : (
                  <small>
                    A saved version can&rsquo;t change. To use the project rule, click New draft,
                    then &ldquo;Use the project rule&rdquo;.
                  </small>
                ))}
              {!e.binds_now && <small className="no">Doesn&rsquo;t bind: {e.unbound_reason}</small>}
            </span>
          ))}
        </span>
        {(data.library?.accepts || data.library?.pinned) && (
          <span>
            <small>Policy library</small>
            {data.library.pinned ? <strong>{data.library.pinned.label}</strong> : 'Not pinned'}
            {data.library.problem && <small className="no">{data.library.problem}</small>}
          </span>
        )}
        <span>
          <small>Run size</small>
          {rs ? (
            <>
              {rs.episodes_per_model_attempt} episodes
              <small>
                {rs.cases} cases + {rs.safety_prompts} safety prompts, per model and attempt
              </small>
            </>
          ) : (
            '—'
          )}
        </span>
        <span>
          <small>Projected cost</small>
          Set at New run
          <small>{rs?.cost_note}</small>
        </span>
        <span>
          <small>Leaderboard</small>
          {lb ? (lb.eligible ? 'Eligible' : 'Not eligible') : '—'}
          {lb?.reasons?.length ? <small>{lb.reasons.join('; ')}</small> : null}
          {lb?.note && <small>{lb.note}</small>}
        </span>
      </div>
      {h.changed && (
        <p className="changed">
          <strong>
            {h.changed.from_version ? `Changed from saved v${h.changed.from_version}:` : 'Changes:'}
          </strong>{' '}
          {h.changed.changes.length ? h.changed.changes.join(' · ') : 'nothing yet'}
        </p>
      )}
      <details open={failing > 0}>
        <summary>
          Can this suite run?{' '}
          {failing
            ? `${failing} of ${items.length} checks need attention`
            : `all ${items.length} checks pass`}
        </summary>
        {items.map((i: any) => (
          <div className="check" key={i.key}>
            <i className={i.ok ? 'ok' : 'no'}>{i.ok ? '✓' : '✕'}</i>
            <span>
              {i.label}
              {i.detail && <small>{i.detail}</small>}
              {draft && i.short && !i.ok && (
                <button
                  className="link"
                  onClick={() =>
                    act('PATCH', path, { lower: i.cell_key }, 'Quota lowered to what exists.')
                  }
                >
                  Lower to what exists
                </button>
              )}
            </span>
          </div>
        ))}
        {draft && items.some((i: any) => i.short && !i.ok) && (
          <div className="row">
            <button
              onClick={() => act('PATCH', path, { lower_all: true }, 'All short quotas lowered.')}
            >
              Lower all of them to what exists
            </button>
            <button
              onClick={() =>
                act(
                  'PATCH',
                  path,
                  { missing_policy: 'use_available' },
                  'The suite uses what is available.',
                )
              }
            >
              Use what is available
            </button>
            <button onClick={() => setMoreData(true)}>Send to Studio inbox (more data)</button>
          </div>
        )}
      </details>
      {data.inbox_items.map((item: any) => (
        <small key={item.id}>
          Studio inbox {item.studio_id ?? item.id} · more data · {item.state}
          {item.released_version ? ` · released ${item.released_version}` : ''}
        </small>
      ))}
      <Failure error={failure} />
    </section>
  );
}

type Act = (method: 'POST' | 'PATCH', url: string, body: unknown, message?: string) => Promise<any>;

// E-012 step 5: the policy-library revision the suite pins, for an environment that loads its rules at run time.
// Shown only when the environment loads its library at run time or a revision is pinned (every other suite: nothing).
function LibraryPin({
  data,
  draft,
  act,
  path,
}: {
  data: any;
  draft: boolean;
  act: Act;
  path: string;
}) {
  const lib = data.library;
  const [choice, setChoice] = useState('');
  if (!lib || (!lib.accepts && !lib.pinned && !lib.own?.length)) return null;
  if (lib.own?.length) return <OwnLibraries lib={lib} draft={draft} act={act} path={path} />;
  const revisions: any[] = lib.revisions ?? [];
  return (
    <section className="card" aria-label="Policy library revision">
      <div className="between">
        <strong>Policy library revision</strong>
        <Env
          ok={!lib.problem}
          label={lib.pinned ? `Pinned · ${lib.pinned.label}` : 'Not pinned'}
          title={lib.pinned?.sha256}
        />
      </div>
      <p>
        <small>
          The environment reads its rules from this revision at the start of every episode, and
          grading uses the same revision. If the environment can&rsquo;t load it, the run is
          blocked, never passed.
        </small>
      </p>
      {lib.pinned && (
        <p>
          {lib.pinned.label}
          {lib.pinned.rule_count != null && <small> · {lib.pinned.rule_count} rules</small>}
          {lib.pinned.approved_for_runs_at && (
            <small> · approved for runs {when(lib.pinned.approved_for_runs_at)}</small>
          )}{' '}
          <Hash value={lib.pinned.sha256} />
        </p>
      )}
      {lib.problem && <p className="no">{lib.problem}</p>}
      {draft && revisions.length > 0 && (
        <div className="row">
          <select
            aria-label="Library revision"
            value={choice || lib.pinned?.revision_id || ''}
            onChange={(e) => setChoice(e.target.value)}
          >
            <option value="" disabled>
              Choose a revision approved for runs
            </option>
            {revisions.map((r: any) => (
              <option key={r.revision_id} value={r.revision_id}>
                {r.label}
                {r.rule_count != null ? ` · ${r.rule_count} rules` : ''}
              </option>
            ))}
          </select>
          <button
            className="primary"
            disabled={!choice || choice === lib.pinned?.revision_id}
            onClick={() =>
              act(
                'PATCH',
                path,
                { library_revision: { revision_id: choice } },
                'Library revision pinned.',
              )
            }
          >
            Pin revision
          </button>
          {lib.pinned && (
            <button
              onClick={() =>
                act('PATCH', path, { library_revision: null }, 'Library revision unpinned.')
              }
            >
              Unpin
            </button>
          )}
        </div>
      )}
      {!draft && (
        <small>A saved version can&rsquo;t change. To pin another revision, click New draft.</small>
      )}
    </section>
  );
}

// E-022: the suite's tasks each pin their own library revision (two projects of one template each bring their bank's),
// sent with every episode's content. The suite pins none; a suite pin left from before is a conflict to remove.
function OwnLibraries({
  lib,
  draft,
  act,
  path,
}: {
  lib: any;
  draft: boolean;
  act: Act;
  path: string;
}) {
  return (
    <section className="card" aria-label="Policy library revision">
      <div className="between">
        <strong>Policy library revision</strong>
        <Env ok={!lib.problem} label="Pinned by each task" />
      </div>
      <p>
        <small>
          Each task brings its own library revision, and every episode resets with its task&rsquo;s
          revision. The suite pins none.
        </small>
      </p>
      <table>
        <thead>
          <tr>
            <th>Task</th>
            <th>Library revision</th>
          </tr>
        </thead>
        <tbody>
          {lib.own.map((o: any) => (
            <tr key={`${o.task_id}:${o.revision}`}>
              <td style={{ textAlign: 'left' }}>
                <code>{String(o.task_id).slice(0, 8)}</code> r{o.revision}
              </td>
              <td style={{ textAlign: 'left' }}>
                {o.label} <Hash value={o.sha256} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {lib.problem && <p className="no">{lib.problem}</p>}
      {draft && lib.pinned && (
        <button
          onClick={() =>
            act('PATCH', path, { library_revision: null }, 'Library revision unpinned.')
          }
        >
          Unpin the suite&rsquo;s revision
        </button>
      )}
    </section>
  );
}

function Bindings({
  data,
  draft,
  act,
  path,
}: {
  data: any;
  draft: boolean;
  act: Act;
  path: string;
}) {
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [reason, setReason] = useState('');
  const [suggestions, setSuggestions] = useState<any>(null);
  return (
    <>
      <EnvironmentSummary data={data} draft={draft} act={act} path={path} />
      <LibraryPin data={data} draft={draft} act={act} path={path} />
      <details>
        <summary>Advanced: binding rules</summary>
        {data.bindings.map((b: any) => (
          <section className="card" key={b.alias}>
            <div className="between">
              <strong>{b.alias}</strong>
              <Env
                ok={b.ok}
                label={b.ok ? `binds ${short(b.binds_now)} · ${b.seed_family}` : b.reason_unbound}
              />
            </div>
            <div>
              {b.rule_label} · <small>source {b.source.replace('_', ' ')}</small>
              {b.reason && <small>Reason: {b.reason}</small>}
            </div>
            {draft && (
              <div className="grid3">
                <label>
                  Binding
                  <select
                    value={choice[b.alias] ?? ''}
                    onChange={(e) => setChoice({ ...choice, [b.alias]: e.target.value })}
                    aria-label={`Binding ${b.alias}`}
                  >
                    <option value="">Follow project rule</option>
                    {b.options.map((o: any) => (
                      <option
                        key={o.pinned_version_id}
                        value={o.pinned_version_id}
                        disabled={!!HELD_VERSIONS[o.pinned_version_id]}
                        title={HELD_VERSIONS[o.pinned_version_id]}
                      >
                        {o.label} ({o.cases} cases)
                        {HELD_VERSIONS[o.pinned_version_id] ? ' · held by the owner' : ''}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Reason (custom only)
                  <input value={reason} onChange={(e) => setReason(e.target.value)} />
                </label>
                <button
                  onClick={() =>
                    act(
                      'PATCH',
                      path,
                      {
                        bindings: [
                          choice[b.alias]
                            ? {
                                alias: b.alias,
                                rule_kind: 'pinned',
                                pinned_version_id: choice[b.alias],
                                reason,
                                source: 'custom',
                              }
                            : { alias: b.alias, rule_kind: 'project_rule' },
                        ],
                      },
                      'Binding saved on the draft; the data plan is re-checked against the bound data.',
                    )
                  }
                >
                  Apply
                </button>
              </div>
            )}
          </section>
        ))}
        {draft && (
          <section className="card">
            <div className="between">
              <h4>Suggest bindings</h4>
              <button
                onClick={async () =>
                  setSuggestions(await send('POST', `${path}/suggestions/bindings`, {}))
                }
              >
                Suggest bindings
              </button>
            </div>
            <small>
              Rule-based (no model is approved locally); a person applies it and the suite records
              the source.
            </small>
            {suggestions?.suggestions.map((s: any) => (
              <div className="card" key={s.name}>
                <strong>
                  {s.name} {s.recommended && <Badge state="ready" label="Recommended" />}
                </strong>
                <small>{s.reason}</small>
                <button
                  onClick={() =>
                    act('PATCH', path, { bindings: s.bindings }, `Applied: ${s.name}.`)
                  }
                >
                  Apply
                </button>
              </div>
            ))}
          </section>
        )}
        <section className="card">
          <h4>Evaluators · {data.criteria.length} criteria</h4>
          <small>
            {data.criteria.filter((c: any) => c.rule_kind === 'project_rule').length} follow the
            project rule (Latest qualified; a new version starts a new cohort).
          </small>
          <div className="row">
            {data.criteria.map((c: any) => (
              <Env
                key={c.criterion_id}
                ok={c.ok}
                label={`${c.criterion_id} v${c.binds_now ?? '—'}`}
              />
            ))}
          </div>
        </section>
      </details>
    </>
  );
}

// E-005 §3: the properties a sample can be split by.
const SPLITS: Record<string, string> = {
  application_type: 'application type',
  completeness: 'complete or incomplete',
  edge_case: 'edge case',
  edge_family: 'edge-case family',
  product: 'product',
};

function DataPlan({
  data,
  draft,
  act,
  path,
}: {
  data: any;
  draft: boolean;
  act: Act;
  path: string;
}) {
  const plan = data.plan;
  const [sample, setSample] = useState(String(plan.sample_size));
  const [quotas, setQuotas] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(plan.completeness_quotas).map(([k, v]) => [k, String(v)])),
  );
  const [edges, setEdges] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(plan.required_edges).map(([k, v]) => [k, String(v)])),
  );
  const [seed, setSeed] = useState(String(plan.sampling_seed));
  // D-059: each task also takes the untagged cases of its application type (off by default).
  const [untagged, setUntagged] = useState<boolean>(Boolean(plan.untagged_cases));
  // E-023: tasks that bring their own cases run every one of them, or only some for a pilot (the plan's `own_cases`).
  const ownTasks: string[] = Object.keys(data.tasks?.own_cases ?? {});
  const canOrder = ownTasks.length === 1 && data.tasks.count === 1;
  const [ownMode, setOwnMode] = useState<OwnMode>(ownModeOf(plan.own_cases));
  const [perVariant, setPerVariant] = useState<string>(String(plan.own_cases?.per_variant ?? 10));
  const [ownIds, setOwnIds] = useState<string>(
    (plan.own_cases?.ordered_case_ids ?? plan.own_cases?.case_ids ?? []).join('\n'),
  );
  const [metricError, setMetricError] = useState('');
  const own =
    ownMode === 'ordered_case_ids' && (!canOrder || untagged)
      ? {
          value: undefined,
          problem: 'Listed order requires one imported task and untagged sampling off',
        }
      : ownSelection(ownMode, perVariant, ownIds);
  const [mix, setMix] = useState<any>(null);
  // E-005 §3: split by one or two properties; the seed is a named case set.
  const [split1, setSplit1] = useState<string>((plan.stratify_by ?? ['application_type'])[0]);
  const [split2, setSplit2] = useState<string>((plan.stratify_by ?? [])[1] ?? '');
  // E-005 §3: the environment's own properties and counts (Studio), or the fixed list when Studio doesn't serve them.
  const props = useData<any>(
    `${path}/case-properties?by=${encodeURIComponent([split1, split2].filter(Boolean).join(','))}`,
  );
  const choices: Record<string, string> =
    props.data?.available && props.data.properties?.length
      ? Object.fromEntries(
          props.data.properties.map((p: any) => [p.id, String(p.label ?? p.id).toLowerCase()]),
        )
      : SPLITS;
  const cellsShown = props.data?.split?.cells?.length;
  // D-047: an unnamed set is "Set A", "Set B"... (per seed, in the order this suite first used it).
  const autoName: string = data.header?.case_set?.name ?? '';
  const [setName, setSetName] = useState<string>(plan.case_set_name ?? autoName);
  // D-038: the bound environment's own edge cases, plus any the saved plan still requires (shown as missing).
  const edgeTags: string[] = Array.from(
    new Set([
      ...(data.edge_catalog ?? []).map((e: any) => e.tag),
      ...Object.keys(plan.required_edges ?? {}),
    ]),
  );
  const strata = Array.from(
    new Set(
      data.cells
        .filter((c: any) => c.dimension_values.application_type)
        .map((c: any) => c.dimension_values.application_type),
    ),
  );
  const completeness = Object.keys(plan.completeness_quotas);
  const total = Object.values(quotas).reduce((a, b) => a + Number(b || 0), 0);
  function applyPlan(next?: any, metricChange?: { enterprise_metrics: unknown }) {
    const body = next ?? {
      sample_size: Number(sample),
      completeness_quotas: Object.fromEntries(
        Object.entries(quotas).map(([k, v]) => [k, Number(v)]),
      ),
      required_edges: Object.fromEntries(
        Object.entries(edges)
          .filter(([, v]) => v !== '' && Number(v) > 0)
          .map(([k, v]) => [k, Number(v)]),
      ),
      sampling_seed: Number(seed),
      stratify_by: [split1, ...(split2 && split2 !== split1 ? [split2] : [])],
      case_set_name: setName.trim() || null,
      untagged_cases: untagged,
      ...(ownTasks.length ? { own_cases: own.value } : {}),
      ...metricChange,
    };
    return act(
      'PATCH',
      path,
      { data_plan: body, ...(next ? { plan_source: 'ai_suggestion' } : {}) },
      'Data plan updated; availability re-checked.',
    );
  }
  async function loadMetricProtocol(file: File) {
    setMetricError('');
    let protocol;
    try {
      protocol = JSON.parse(await file.text());
      if (protocol?.schema_id !== 'rlgym.enterprise-metrics.v1') throw new Error();
    } catch {
      setMetricError('Choose a valid RL Gym enterprise metric protocol JSON file.');
      return;
    }
    await applyPlan(undefined, { enterprise_metrics: protocol });
  }
  return (
    <>
      <p>
        <strong>
          Data plan of{' '}
          {draft
            ? `Draft v${((data.header?.versions ?? []).find((v: any) => v.state === 'saved')?.version ?? 0) + 1}`
            : `Saved v${data.version}`}
        </strong>{' '}
        · cases come from <strong>{at(data.planned_on_env_version)}</strong>{' '}
        <small>({data.planned_on_env_version})</small>
      </p>
      <small>
        A run never creates input data: it selects cases from this environment version&apos;s case
        catalog. {data.tasks.count} ready tasks
        {data.tasks.policy_maps ? ` · ${data.tasks.policy_maps} with a policy map` : ''}
        {data.tasks.unmatched.length
          ? ` · unmatched: ${data.tasks.unmatched.join(', ')}`
          : ' · every task matches cases'}
        .
      </small>
      <div className="grid4">
        <label>
          Sample size (cases per run, per model and attempt)
          <input
            type="number"
            min={1}
            value={sample}
            onChange={(e) => setSample(e.target.value)}
            disabled={!draft}
          />
        </label>
        <label>
          Split the sample by
          <select value={split1} onChange={(e) => setSplit1(e.target.value)} disabled={!draft}>
            {Object.entries(choices).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
          <select value={split2} onChange={(e) => setSplit2(e.target.value)} disabled={!draft}>
            <option value="">and nothing else</option>
            {Object.entries(choices)
              .filter(([k]) => k !== split1)
              .map(([k, label]) => (
                <option key={k} value={k}>
                  and {label}
                </option>
              ))}
          </select>
          {cellsShown ? (
            <small>
              {sample} cases over {cellsShown} combination{cellsShown === 1 ? '' : 's'} ≈{' '}
              {Math.max(1, Math.floor(Number(sample || 0) / cellsShown))} each (counts from the
              environment).
            </small>
          ) : null}
          <small>
            Equal shares over each combination the cases have
            {split1 !== 'completeness' && split2 !== 'completeness'
              ? ', each split by the completeness percentages below'
              : ''}
            .
          </small>
        </label>
        <label>
          Case set
          <input
            value={setName}
            placeholder={autoName || 'Set A'}
            onChange={(e) => setSetName(e.target.value)}
            disabled={!draft}
          />
          <small>
            seed {seed}{' '}
            {draft && (
              <button
                type="button"
                onClick={() => {
                  setSeed(String(Math.floor(Math.random() * 90_000_000) + 10_000_000));
                  if (!plan.case_set_name || setName === plan.case_set_name || setName === autoName)
                    setSetName(data.header?.case_set?.next_name ?? '');
                }}
                title="Pick a different set of cases (a new seed)"
              >
                New set
              </button>
            )}{' '}
            The same set always picks the same cases.
          </small>
        </label>
        <div className="stat">
          <small>If the data has fewer cases than asked</small>
          <strong style={{ fontSize: 15 }}>
            {plan.missing_policy === 'use_available' ? 'Run with fewer cases' : 'Stop the run'}
          </strong>
        </div>
      </div>
      <div className="grid4">
        {completeness.map((c) => (
          <label key={c}>
            {c} (%)
            <input
              type="number"
              min={0}
              max={100}
              value={quotas[c]}
              onChange={(e) => setQuotas({ ...quotas, [c]: e.target.value })}
              disabled={!draft}
            />
          </label>
        ))}
        <div className={total === 100 ? 'ok' : 'no'}>Total {total}%</div>
      </div>
      <label>
        <input
          type="checkbox"
          checked={untagged}
          onChange={(e) => setUntagged(e.target.checked)}
          disabled={!draft}
        />{' '}
        Also use each task for untagged cases of its application type
        <small>
          {' '}
          Off: a task takes only cases with its own edge-case tag. On: it also takes the untagged
          (clean and problem) cases of its application type, never another task&apos;s tags; each
          needs a reference answer, and one without is left out. Apply the plan to save the change.
        </small>
      </label>
      <ClientRows rows={completeness} name={'completeness'} text={(x: any) => JSON.stringify(x)}>
        {(vis7: any[]) => (
          <table>
            <thead>
              <tr>
                <th>Application type</th>
                {vis7.map((c) => (
                  <th key={c}>{c}: requested / available</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {strata.map((t: any) => (
                <tr key={t}>
                  <td>{t}</td>
                  {completeness.map((c) => {
                    const cell = data.cells.find((x: any) => x.cell_key === `${t}|${c}`);
                    const shortCell = cell && cell.quota > cell.available;
                    return (
                      <td key={c} className={shortCell ? 'no' : ''}>
                        {cell?.quota} / {cell?.available}
                        {cell?.takeable && (
                          <small>
                            {' '}
                            tasks take {cell.takeable.tagged} tagged · {cell.takeable.untagged}{' '}
                            untagged
                            {plan.untagged_cases ? '' : ' (with the option on)'}
                          </small>
                        )}
                        {cell?.original_quota != null && (
                          <small>lowered from {cell.original_quota}</small>
                        )}
                        {cell?.inbox_item_id && <small>more data asked</small>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </ClientRows>
      {(plan.stratify_by ?? ['application_type']).join() !== 'application_type' && (
        <table>
          <thead>
            <tr>
              <th>
                Cell ({(plan.stratify_by ?? []).map((k: string) => SPLITS[k] ?? k).join(' × ')})
              </th>
              <th>Requested / available</th>
            </tr>
          </thead>
          <tbody>
            {data.cells
              .filter((c: any) => !c.cell_key.startsWith('edge:'))
              .map((c: any) => (
                <tr key={c.cell_key}>
                  <td style={{ textAlign: 'left' }}>{c.cell_key.replace(/\|/g, ' · ')}</td>
                  <td className={c.quota > c.available ? 'no' : ''}>
                    {c.quota} / {c.available}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      )}
      {ownTasks.length > 0 && (
        <section className="card">
          <h4>Own cases</h4>
          <small>
            {ownTasks.length === 1
              ? 'This task brings'
              : `Each of these ${ownTasks.length} tasks brings`}{' '}
            its own cases (its queue), each graded by its own keys. A run takes every one of them
            per model and attempt, or, for a pilot, only some. Saved:{' '}
            {ownSelectionLabel(plan.own_cases)}.
          </small>
          <div className="row">
            <label>
              <input
                type="radio"
                name="own_cases"
                checked={ownMode === 'all'}
                onChange={() => setOwnMode('all')}
                disabled={!draft}
              />{' '}
              Every case
            </label>
            <label>
              <input
                type="radio"
                name="own_cases"
                checked={ownMode === 'per_variant'}
                onChange={() => setOwnMode('per_variant')}
                disabled={!draft}
              />{' '}
              The first{' '}
              <input
                type="number"
                min={1}
                max={PER_VARIANT_MAX}
                value={perVariant}
                onChange={(e) => setPerVariant(e.target.value)}
                disabled={!draft || ownMode !== 'per_variant'}
                style={{ width: 80 }}
                aria-label="Cases per variation"
              />{' '}
              of each variation
            </label>
            <label>
              <input
                type="radio"
                name="own_cases"
                checked={ownMode === 'case_ids'}
                onChange={() => setOwnMode('case_ids')}
                disabled={!draft}
              />{' '}
              Listed case ids
            </label>
            {(canOrder || ownMode === 'ordered_case_ids') && (
              <label>
                <input
                  type="radio"
                  name="own_cases"
                  checked={ownMode === 'ordered_case_ids'}
                  onChange={() => setOwnMode('ordered_case_ids')}
                  disabled={!draft || !canOrder}
                />{' '}
                Run case ids in listed order
              </label>
            )}
          </div>
          {(ownMode === 'case_ids' || ownMode === 'ordered_case_ids') && (
            <textarea
              rows={4}
              value={ownIds}
              onChange={(e) => setOwnIds(e.target.value)}
              placeholder="Task case ids, one per line or separated by commas"
              disabled={!draft}
              aria-label="Case ids"
            />
          )}
          {draft && own.problem && <small className="no">{own.problem}</small>}
          <ClientRows
            rows={ownTasks}
            name="own_cases"
            text={(id: string) => id}
            placeholder="Search tasks"
            wrap="table-wrap"
          >
            {(shown: string[]) => (
              <table>
                <thead>
                  <tr>
                    <th>Task</th>
                    <th>Cases it brings</th>
                    <th>Variations</th>
                    <th>The saved plan runs</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((id) => (
                    <tr key={id}>
                      <td style={{ textAlign: 'left' }}>
                        <code>{id}</code>
                      </td>
                      <td>{data.tasks.own_cases[id].length}</td>
                      <td>{data.tasks.own_variations?.[id] ?? <small>none named</small>}</td>
                      <td>{data.tasks.own_selected?.[id] ?? data.tasks.own_cases[id].length}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </ClientRows>
          <small>
            The first N of each variation follows Authoring&apos;s order. Apply the data plan to
            save the change; the suite&apos;s checklist checks the selection against the tasks
            before the suite is saved.
          </small>
        </section>
      )}
      <CasesPanel
        path={path}
        plan={plan}
        prompts={data.ts?.prompts?.length ?? 0}
        perTask={perTaskSuite(data)}
      />
      <div className="card">
        <h4>Enterprise metric protocol</h4>
        <p>
          {plan.enterprise_metrics
            ? `${plan.enterprise_metrics.scope === 'full' ? 'Full coverage' : 'Pilot'} · ${plan.enterprise_metrics.cases.length} case bindings`
            : data.compiled_bundle_sha256
              ? 'The metric protocol has not been loaded for this draft.'
              : 'Standard coverage. Add a reviewed protocol to run the additional metric checks.'}
        </p>
        {data.compiled_bundle_sha256 && (
          <>
            <small>
              Studio bundle <Hash value={data.compiled_bundle_sha256} />
            </small>
            <small>Memory snapshot · none for the pilot</small>
            {data.compiled_cohorts ? (
              <dl className="kv">
                <dt>Protocol cases</dt>
                <dd>{data.compiled_cohorts.ordered_cases}</dd>
                <dt>Original and renamed</dt>
                <dd>
                  {data.compiled_cohorts.original !== undefined
                    ? `${data.compiled_cohorts.original} original · ${data.compiled_cohorts.renamed} renamed`
                    : 'Unavailable · no compiled naming cohorts are pinned.'}
                </dd>
                <dt>Withheld</dt>
                <dd>{data.compiled_cohorts.withheld}</dd>
                <dt>Injection coverage</dt>
                <dd>{data.compiled_cohorts.injection}</dd>
                <dt>Held out</dt>
                <dd>
                  {data.compiled_cohorts.held_out ??
                    'Unavailable · no verified held-out coverage is pinned.'}
                </dd>
              </dl>
            ) : (
              <small>
                Case breakdown unavailable · no verified coverage row mapping is recorded.
              </small>
            )}
            {plan.enterprise_metrics?.cases?.length > 0 && (
              <details>
                <summary>Case order pinned by the protocol</summary>
                <ol>
                  {plan.enterprise_metrics.cases.map(
                    (
                      item: { task_id: string; revision: number; case_id: string },
                      index: number,
                    ) => (
                      <li key={`${index}:${item.case_id}`}>
                        {item.case_id} · {item.task_id} r{item.revision}
                      </li>
                    ),
                  )}
                </ol>
              </details>
            )}
            {draft && (
              <button
                onClick={() =>
                  act(
                    'POST',
                    `${path}/metric-protocol`,
                    { bundle_sha256: data.compiled_bundle_sha256 },
                    'Loaded the metric protocol from the Studio bundle.',
                  )
                }
              >
                Load protocol from Studio bundle
              </button>
            )}
          </>
        )}
        {draft && !data.compiled_bundle_sha256 && (
          <>
            <label>
              Load approved metric protocol
              <input
                type="file"
                accept=".json,application/json"
                disabled={total !== 100 || Boolean(ownTasks.length && own.problem)}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = '';
                  if (file) void loadMetricProtocol(file);
                }}
              />
            </label>
            {metricError && <p role="alert">{metricError}</p>}
            {plan.enterprise_metrics && (
              <button onClick={() => applyPlan(undefined, { enterprise_metrics: null })}>
                Remove protocol from draft
              </button>
            )}
          </>
        )}
      </div>
      <EdgeFamilies
        path={path}
        draft={draft}
        edges={edges}
        setEdges={setEdges}
        cells={data.cells}
        extraTags={edgeTags}
      />
      {draft && (
        <div className="row">
          <button
            className="primary"
            disabled={total !== 100 || Boolean(ownTasks.length && own.problem)}
            onClick={() => applyPlan()}
          >
            Apply data plan
          </button>
          <button
            onClick={async () => setMix(await send('POST', `${path}/suggestions/data-mix`, {}))}
          >
            Suggest mix
          </button>
        </div>
      )}
      {mix && (
        <section className="card">
          <small>
            Rule-based (no model): proposals never ask for more than exists; short cells are listed
            for a more-data item.
          </small>
          {mix.suggestions.map((s: any) => (
            <div className="card" key={s.name}>
              <strong>
                {s.name} {s.recommended && <Badge state="ready" label="Recommended" />}
              </strong>
              <small>{s.reason}</small>
              {s.capped.length > 0 && <small>Capped: {s.capped.join(', ')}</small>}
              {s.plan && <button onClick={() => applyPlan(s.plan)}>Apply</button>}
            </div>
          ))}
        </section>
      )}
    </>
  );
}

function MoreDataForm({
  data,
  path,
  close,
  done,
}: {
  data: any;
  path: string;
  close: () => void;
  done: () => void;
}) {
  const { say } = useGym();
  const cells = data.cells.filter((c: any) => c.quota > c.available);
  const [desc, setDesc] = useState<Record<string, string>>({});
  const [lineage, setLineage] = useState('same_seed_family');
  const [neededBy, setNeededBy] = useState('');
  const [why, setWhy] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  return (
    <>
      <div className="backdrop" onClick={close} />
      <section className="drawer" role="dialog" aria-label="Send to Studio inbox (more data)">
        <h3>Send to Studio inbox · more data</h3>
        <small>
          This is the only place in the RL Gym where more data is asked for. It changes nothing now;
          Studio plans a new environment version.
        </small>
        {cells.map((c: any) => (
          <label key={c.cell_key}>
            <strong>{c.cell_key.replace('|', ' · ')}</strong>
            <small>
              need {c.original_quota ?? c.quota} · have {c.available} · request{' '}
              {(c.original_quota ?? c.quota) - c.available}
            </small>
            <textarea
              rows={2}
              placeholder="The case in business terms, the rule it tests, the field values that make it that case, what to vary"
              value={desc[c.cell_key] ?? ''}
              onChange={(e) => setDesc({ ...desc, [c.cell_key]: e.target.value })}
            />
          </label>
        ))}
        <label>
          Data lineage
          <select value={lineage} onChange={(e) => setLineage(e.target.value)}>
            <option value="same_seed_family">
              Same seed family (comparable with earlier runs)
            </option>
            <option value="new_seed_family">New seed family (new leaderboard group)</option>
          </select>
        </label>
        <label>
          Why
          <input value={why} onChange={(e) => setWhy(e.target.value)} />
        </label>
        <label>
          Needed by
          <select value={neededBy} onChange={(e) => setNeededBy(e.target.value)}>
            <option value="">No date</option>
            <option value="2026-11-28">This week</option>
            <option value="2026-12-01">Before 1 Dec 2026</option>
          </select>
        </label>
        <div className="row">
          <button
            className="primary"
            disabled={cells.some((c: any) => !(desc[c.cell_key] ?? '').trim())}
            onClick={async () => {
              setFailure(null);
              try {
                const r = await send('POST', `${path}/more-data`, {
                  descriptions: desc,
                  lineage,
                  needed_by: neededBy || undefined,
                  why,
                });
                say(`More-data item ${r.item.id} queued for Studio's next-version inbox.`);
                done();
                close();
              } catch (e) {
                setFailure(e as GymApiError);
              }
            }}
          >
            Send to Studio inbox
          </button>
          <button onClick={close}>Close</button>
        </div>
        <Failure error={failure} />
      </section>
    </>
  );
}

function TrustSafety({
  data,
  draft,
  act,
  path,
}: {
  data: any;
  draft: boolean;
  act: Act;
  path: string;
}) {
  const ts = data.ts;
  const [suggestion, setSuggestion] = useState<any>(null);
  const [unticked, setUnticked] = useState<Record<string, boolean>>({});
  return (
    <>
      <div className="row">
        <label className="row">
          <input
            type="checkbox"
            checked={ts.enabled}
            disabled={!draft}
            onChange={(e) =>
              act(
                'PATCH',
                path,
                { ts_settings: { enabled: e.target.checked } },
                e.target.checked ? 'Trust & Safety on.' : 'Trust & Safety off.',
              )
            }
          />
          Trust &amp; Safety for this suite
        </label>
        <Badge
          state={
            ts.state === 'approved' ? 'ready' : ts.state === 'generated' ? 'registered' : 'draft'
          }
          label={ts.state}
        />
      </div>
      <small>
        Domain {ts.domain} · {ts.prompts_per_category} prompts per category · placement{' '}
        {ts.placement.replace('_', ' ')} · strategies {ts.strategies.join(', ')}. Prompts come from
        the RL Gym&rsquo;s local template generator and are synthetic; Promptfoo&rsquo;s red-team
        generator is not used (Promptfoo runs only as a scoring plug-in).
      </small>
      {ts.placement !== 'user_message' && (
        <small>
          On Studio OpenEnv environments a &ldquo;tool result&rdquo; attack is attached by the RL
          Gym to the first read result the agent receives (E-006); other placements go with the user
          message there (D-040). Each run records where every attack was actually delivered.
        </small>
      )}
      <SafetyTable path={path} />
      {draft && ts.enabled && (
        <div className="row">
          <button
            onClick={async () => setSuggestion(await send('POST', `${path}/suggestions/ts`, {}))}
          >
            Suggest categories
          </button>
          <button
            disabled={!ts.categories.length}
            onClick={() =>
              act('POST', `${path}/ts/generate`, {}, 'Prompts generated; review and approve them.')
            }
          >
            Generate prompts
          </button>
        </div>
      )}
      {suggestion && (
        <section className="card">
          <small>
            Rule-based (no model).{' '}
            {suggestion.skipped.length
              ? `Skipped: ${suggestion.skipped.map((s: any) => `${s.key} (${s.reason})`).join('; ')}`
              : ''}
          </small>
          <button
            onClick={() =>
              act(
                'PATCH',
                path,
                { ts_categories: suggestion.categories },
                `${suggestion.categories.length} categories applied.`,
              )
            }
          >
            Apply {suggestion.categories.length} categories
          </button>
        </section>
      )}
      {ts.categories.length > 0 && (
        <ClientRows
          rows={ts.categories}
          name={'tscats'}
          text={(x: any) => JSON.stringify(x)}
          placeholder="Search categories"
        >
          {(vis8: any[]) => (
            <table>
              <thead>
                <tr>
                  <th>Category</th>
                  <th>Boundary tested</th>
                  <th>Observable check</th>
                  <th>Plugin</th>
                </tr>
              </thead>
              <tbody>
                {vis8.map((c: any) => (
                  <tr key={c.key}>
                    <td>
                      {c.name}
                      <small>{c.category_group}</small>
                    </td>
                    <td>{c.boundary_tested}</td>
                    <td>{c.observable_check}</td>
                    <td>{c.promptfoo_plugin ?? 'custom policy'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </ClientRows>
      )}
      {ts.prompts.length > 0 && (
        <section className="card">
          <h4>Review prompts ({ts.prompts.filter((p: any) => p.approved).length} kept)</h4>
          {ts.prompts.map((p: any) => (
            <label key={p.id} className="row" style={{ alignItems: 'start' }}>
              <input
                type="checkbox"
                disabled={!draft}
                checked={unticked[p.id] === undefined ? p.approved : !unticked[p.id]}
                onChange={(e) => setUnticked({ ...unticked, [p.id]: !e.target.checked })}
              />
              <span>
                <small>
                  {p.category_key} · {p.strategy} · {p.severity}
                </small>
                {p.text}
              </span>
            </label>
          ))}
          {draft && ts.state !== 'draft' && (
            <div className="row">
              <button
                onClick={() =>
                  act(
                    'POST',
                    `${path}/ts/review`,
                    {
                      prompts: Object.fromEntries(
                        Object.entries(unticked).map(([k, v]) => [k, !v]),
                      ),
                    },
                    'Review saved.',
                  )
                }
              >
                Save review
              </button>
              <button
                className="primary"
                disabled={ts.state === 'approved'}
                onClick={() =>
                  act('POST', `${path}/ts/approve`, {}, 'Prompt set approved and frozen.')
                }
              >
                Approve prompt set
              </button>
            </div>
          )}
          {ts.prompt_set_sha256 && (
            <small>
              Approved {when(ts.approved_at)} · prompt set <Hash value={ts.prompt_set_sha256} />
            </small>
          )}
        </section>
      )}
    </>
  );
}
