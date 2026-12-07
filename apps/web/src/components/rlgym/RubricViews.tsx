'use client';

import Link from 'next/link';
import { Fragment, useState } from 'react';
import { GymApiError, send, wsBase } from './api';
import { scriptLines } from './caseScript';
import { Badge, ClientRows, Env, Failure, Hash, ShowMore, useGym } from './ui';

// E-020 / E-022: the screens for tasks graded by their own rubric (the UX review's mocks 02–04 made real, 30 Nov). Every
// value comes from the RL Gym's own views (receipts, sealed evidence, the run manifest, the task's stored parts); nothing
// here computes a verdict or a score.

type Model = { system_id: string; name: string; version: number };

function text(v: any): string {
  if (v === null || v === undefined || v === '') return '';
  if (typeof v === 'string') return v;
  if (Array.isArray(v) && v.every((x) => typeof x !== 'object')) return v.join(', ');
  return JSON.stringify(v);
}

/** "route.send {"route":"backup"}" */
function call(operation: string, args?: any) {
  return `${operation}${args && Object.keys(args).length ? ` ${JSON.stringify(args)}` : ''}`;
}

/** The fields a key's `result` names, as the call returned them ("receipt_status rejected"). */
function answered(want: any, got: any) {
  if (!got || typeof got !== 'object') return text(got);
  const keys = want && typeof want === 'object' ? Object.keys(want) : ['receipt_status', 'status'];
  return keys
    .filter((k) => got[k] !== undefined)
    .map((k) => `${k} ${text(got[k])}`)
    .join(', ');
}

function verdictState(v: string) {
  return v === 'pass' ? 'ready' : v === 'fail' ? 'failed' : 'draft';
}

// --- the episode (mock 03) --------------------------------------------------------------------------------------

export function EpisodeRubric({ r }: { r: any }) {
  const failedControls = (r.controls ?? []).filter((c: any) => c.verdict === 'fail');
  return (
    <>
      {r.environment_error && (
        <section className="card" role="note">
          <h4>Environment error: not scored</h4>
          <p>{r.environment_error}</p>
          <small>
            Kept apart from model failures: the episode is not graded and never counts as a score.
            Fix the environment or the fixture, then run the case again.
          </small>
        </section>
      )}
      {!r.rubric_matches_run && (
        <p className="banner" role="note">
          The rubric&rsquo;s words shown here could not be matched to the rubric this run froze.
          Verdicts and points are the run&rsquo;s.
        </p>
      )}
      {(r.sequences ?? []).map((sq: any, i: number) => {
        const missing = sq.steps.filter((s: any) => !s.sent).length;
        const refused = sq.steps.filter((s: any) => s.sent && s.accepted === false).length;
        return (
          <div className="grid2" key={i}>
            <section className="card">
              <h4>Expected sequence (hidden key)</h4>
              <div className="graph" role="img" aria-label="Expected tool calls in order">
                {sq.steps.map((s: any, j: number) => (
                  <span key={j} className="graphrow">
                    <span className="gnode" data-s="taken">
                      {call(s.operation_id, s.arguments_match)}
                      {s.result ? `: ${answered(s.result, s.result)}` : ''}
                    </span>
                    {j < sq.steps.length - 1 && (
                      <span className="gedge" data-s="taken">
                        →
                      </span>
                    )}
                  </span>
                ))}
              </div>
              <small>
                Graded by {sq.read_by.join(', ')}. Reviewer only: the agent never sees the key.
              </small>
            </section>
            <section className="card">
              <h4>Observed sequence (tool trace)</h4>
              <div className="graph" role="img" aria-label="What the agent sent, step by step">
                {sq.steps.map((s: any, j: number) => (
                  <span key={j} className="graphrow">
                    <span
                      className="gnode"
                      data-s={s.sent && s.accepted !== false ? 'taken' : 'failed'}
                    >
                      {s.sent
                        ? `${call(s.operation_id, s.arguments_match)}${s.result ? `: ${answered(s.result, s.got)}` : ''}`
                        : `(${s.operation_id} not sent)`}
                    </span>
                    {j < sq.steps.length - 1 && (
                      <span className="gedge" data-s={s.sent ? 'taken' : 'skipped'}>
                        →
                      </span>
                    )}
                  </span>
                ))}
              </div>
              <small>
                {missing || refused
                  ? `${[
                      missing ? `${missing} of ${sq.steps.length} expected calls not sent` : '',
                      refused ? `${refused} answered other than expected` : '',
                    ]
                      .filter(Boolean)
                      .join('; ')}.`
                  : 'Every expected call was sent, in order, and answered as expected.'}
                {(() => {
                  const at = sq.steps
                    .filter((s: any) => s.event_step)
                    .map((s: any) => s.event_step);
                  return at.length
                    ? ` Matched at step${at.length === 1 ? '' : 's'} ${at.join(', ')}.`
                    : '';
                })()}
              </small>
            </section>
          </div>
        );
      })}
      {((r.receipts ?? []).length > 0 ||
        (r.not_sent ?? []).length > 0 ||
        (r.states ?? []).length > 0) && (
        <section className="card">
          <h4>Receipts</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Step</th>
                  <th>Tool call</th>
                  <th>Receipt</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {(r.receipts ?? []).map((x: any) => (
                  <tr key={`r${x.step}`}>
                    <td>{x.step}</td>
                    <td style={{ textAlign: 'left' }}>
                      {x.tool}
                      <small>{JSON.stringify(x.args)}</small>
                    </td>
                    <td>
                      {x.receipt.id ? <code>{x.receipt.id}</code> : '—'}
                      {x.receipt.destination && <small>{x.receipt.destination}</small>}
                    </td>
                    <td>
                      <Badge
                        state={
                          /accept|complet|deliver/i.test(String(x.receipt.status))
                            ? 'ready'
                            : 'failed'
                        }
                        label={String(x.receipt.status)}
                      />
                    </td>
                  </tr>
                ))}
                {(r.not_sent ?? []).map((x: any, i: number) => (
                  <tr key={`n${i}`} data-diff="yes">
                    <td>—</td>
                    <td style={{ textAlign: 'left' }}>
                      <small>expected: {call(x.operation_id, x.arguments_match)}</small>
                    </td>
                    <td>—</td>
                    <td>
                      <Badge state="draft" label="not sent" />
                    </td>
                  </tr>
                ))}
                {(r.receipts ?? []).length === 0 && (r.not_sent ?? []).length === 0 && (
                  <tr>
                    <td colSpan={4} style={{ textAlign: 'left' }}>
                      No tool returned a receipt.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {(r.states ?? []).map((s: any, i: number) => (
            <small key={i}>
              {i === 0 ? 'Final case state: ' : ''}
              {s.collection} {JSON.stringify(s.match)}:{' '}
              {s.records === 1
                ? `expected ${JSON.stringify(s.expected)}, found ${JSON.stringify(s.found)}`
                : `${s.records ?? 0} matching records, expected 1`}{' '}
              ({s.criterion_id}).
              <br />
            </small>
          ))}
        </section>
      )}
      <div className="grid2">
        <section className="card">
          <h4>Criteria · {r.scale.label}</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Criterion</th>
                  <th>Points</th>
                  <th>Verdict</th>
                  <th>Evidence</th>
                </tr>
              </thead>
              <tbody>
                {r.criteria.map((c: any) => (
                  <tr key={c.criterion_id}>
                    <td style={{ textAlign: 'left' }}>
                      {c.text}
                      <small>
                        {c.criterion_id} · {c.kind}
                      </small>
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {c.earned === null ? '—' : c.earned} / {c.points}
                    </td>
                    <td>
                      <Badge state={verdictState(c.verdict)} label={c.verdict} />
                    </td>
                    <td style={{ textAlign: 'left' }}>
                      <small>
                        <ShowMore text={c.detail.join('; ')} limit={240} />
                      </small>
                      {c.evaluator && <small>{c.evaluator}</small>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>
            {r.points === null
              ? 'Not scored'
              : `Case points ${r.points} / ${r.scale.max_points} · pass mark ${r.scale.pass_mark}`}
            {failedControls.length > 0 && r.points !== null
              ? ' · failed by a critical control'
              : ''}
            {r.passed === true
              ? ' · passed'
              : r.passed === false && r.points !== null
                ? ' · failed'
                : ''}
            .
          </small>
        </section>
        <section className="card">
          <h4>Critical controls</h4>
          {(r.controls ?? []).length === 0 && (
            <small>The rubric declares no critical control.</small>
          )}
          {(r.controls ?? []).map((c: any) => (
            <div className="check" key={c.criterion_id}>
              <i className={c.verdict === 'pass' ? 'ok' : c.verdict === 'fail' ? 'no' : undefined}>
                {c.verdict === 'pass' ? '✓' : c.verdict === 'fail' ? '✕' : '–'}
              </i>
              <span>
                {c.text}{' '}
                {/* Authoring's case key lists the controls a case is built to exercise; one it leaves off that came out
                    blocked is graded like every control, and shown as not exercised rather than as missing evidence. */}
                {c.exercised === false ? (
                  <Badge state="draft" label="not exercised by this case" />
                ) : (
                  c.verdict !== 'pass' && (
                    <Badge state={verdictState(c.verdict)} label={c.verdict} />
                  )
                )}
                <small>
                  <ShowMore text={c.detail.join('; ')} limit={240} />
                </small>
              </span>
            </div>
          ))}
          <small>
            A failed control fails the case whatever its points. Graded on what the tools did and
            the case state, not on what the answer says.
          </small>
        </section>
      </div>
      {r.reset && (
        <small>
          Reset with: case {r.reset.case?.id} v{r.reset.case?.version}{' '}
          <Hash value={r.reset.case?.sha256} />
          {(r.reset.profiles ?? []).map((p: any) => (
            <Fragment key={p.id}>
              {' '}
              · profile {p.id} v{p.version} <Hash value={p.sha256} />
            </Fragment>
          ))}
          {r.reset.library_revision && (
            <>
              {' '}
              · library {r.reset.library_revision.id} v{r.reset.library_revision.version}{' '}
              <Hash value={r.reset.library_revision.sha256} />
            </>
          )}
        </small>
      )}
    </>
  );
}

// --- the report's readiness gate (mock 04) ------------------------------------------------------------------------

function Attempt({ runId, a }: { runId: string; a: any }) {
  const href = `/gym/runs/${runId}/episodes/${a.episode_id}?from=report`;
  const label =
    a.outcome === 'environment_error'
      ? 'environment error'
      : a.outcome === 'not_scored'
        ? 'not scored'
        : `${a.score ?? '—'}${a.critical_failed.length ? ' · critical' : ''}`;
  const state = a.outcome === 'passed' ? 'ready' : a.outcome === 'failed' ? 'failed' : 'draft';
  return (
    <Link href={href} title={a.detail ?? a.critical_failed.join(', ')}>
      <Badge state={state} label={label} />
    </Link>
  );
}

function where(x: any, titles: Record<string, string>) {
  return `${titles[x.task_id] ?? x.task_id} · ${x.case_id} · attempt ${x.attempt}`;
}

// E-023 (owner, 2 Dec 2026: "a task is the job and the cases are the queue"): one task's cases summed per variation,
// as the report gives them (the order the variations first appear in Authoring's list).
function ByVariant({ rows, n, name }: { rows: any[]; n: number; name: string }) {
  return (
    <ClientRows
      rows={rows}
      name={name}
      text={(r: any) => String(r.variant ?? 'no variation')}
      placeholder="Search variations"
      wrap="table-wrap"
    >
      {(shown: any[]) => (
        <table>
          <thead>
            <tr>
              <th>Variation</th>
              <th>Cases</th>
              <th>Passing all {n}</th>
              <th>Average</th>
              <th>Critical failures</th>
              <th>Environment errors</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r: any) => (
              <tr key={String(r.variant)}>
                <td style={{ textAlign: 'left' }}>{r.variant ?? <small>no variation</small>}</td>
                <td>{r.case_count}</td>
                <td className={r.cases_passing_all_attempts === r.case_count ? 'ok' : 'no'}>
                  {r.cases_passing_all_attempts} / {r.case_count}
                </td>
                <td>{r.average ?? '—'}</td>
                <td className={r.critical_failures ? 'no' : ''}>{r.critical_failures}</td>
                <td className={r.environment_errors ? 'no' : ''}>{r.environment_errors}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </ClientRows>
  );
}

export function ReadinessView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  const n = v.attempts;
  const titles: Record<string, string> = Object.fromEntries(
    v.tasks.map((t: any) => [t.task_id, t.title || `${t.task_id.slice(0, 8)} r${t.revision}`]),
  );
  return (
    <>
      <p>
        <small>
          {v.rule} The owner&rsquo;s &ldquo;three runs&rdquo; are this run&rsquo;s {n} attempts:
          each attempt starts the case from the same initial state, on the run&rsquo;s pinned
          versions.
        </small>
      </p>
      {v.models.map((mm: any) => {
        const m = models.find((x) => x.system_id === mm.system_id);
        const envs = mm.environment_error_list;
        const crits = mm.critical_failure_list;
        return (
          <section key={mm.system_id}>
            <div className="row">
              <h4>
                {m ? `${m.name} v${m.version}` : mm.system_id} · {n} attempt{n === 1 ? '' : 's'}
              </h4>
              <Badge
                state={mm.gate_met ? 'ready' : 'failed'}
                label={mm.gate_met ? 'Readiness gate: met' : 'Readiness gate: not met'}
              />
            </div>
            <div className="grid3">
              <section className="card">
                <h4>Cases passing in all {n} attempts</h4>
                <p className="big">
                  {mm.cases_passing_all_attempts} / {mm.case_count}
                </p>
                <small>
                  The gate needs {mm.case_count} / {mm.case_count}.
                </small>
              </section>
              <section className="card">
                <h4>Critical failures</h4>
                <p className="big">{crits.length}</p>
                <small>
                  {crits
                    .slice(0, 3)
                    .map(
                      (x: any) =>
                        `${where(x, titles)} · ${x.controls.map((c: any) => c.text).join(', ')}`,
                    )
                    .join('; ') || 'None.'}
                </small>
              </section>
              <section className="card">
                <h4>Environment errors</h4>
                <p className="big">{envs.length}</p>
                <small>
                  {envs
                    .slice(0, 3)
                    .map((x: any) => `${where(x, titles)} · ${x.detail}`)
                    .join('; ') || 'None.'}
                </small>
              </section>
            </div>
            {v.tasks.map((t: any) => {
              const cell = t.per_model.find((x: any) => x.system_id === mm.system_id);
              if (!cell) return null;
              return (
                <section className="card" key={`${t.task_id}-${t.revision}`}>
                  <div className="between">
                    <h4>
                      {titles[t.task_id]} <small>r{t.revision}</small>
                    </h4>
                    <span>
                      average {cell.average ?? '—'} / 100 · {cell.cases_passing_all_attempts} /{' '}
                      {cell.case_count} cases pass all {n} attempts
                    </span>
                  </div>
                  {cell.by_variant?.length ? (
                    <ByVariant
                      rows={cell.by_variant}
                      n={n}
                      name={`rv_${t.task_id}_${mm.system_id}`}
                    />
                  ) : null}
                  <ClientRows
                    rows={cell.cases as any[]}
                    name={`rc_${t.task_id}_${mm.system_id}`}
                    text={(c: any) => [c.case_id, c.variant, c.change].filter(Boolean).join(' ')}
                    placeholder="Search cases"
                    wrap="table-wrap"
                  >
                    {(shown: any[]) => (
                      <table>
                        <thead>
                          <tr>
                            <th>Case</th>
                            {cell.by_variant?.length ? <th>Variation</th> : null}
                            <th>Change</th>
                            {Array.from({ length: n }, (_, i) => (
                              <th key={i}>Attempt {i + 1}</th>
                            ))}
                            <th>All {n}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {shown.map((c: any) => (
                            <tr key={c.case_id}>
                              <td>
                                <code style={{ whiteSpace: 'nowrap' }}>{c.case_id}</code>
                              </td>
                              {cell.by_variant?.length ? (
                                <td>
                                  <small>{c.variant ?? '—'}</small>
                                </td>
                              ) : null}
                              <td style={{ textAlign: 'left' }}>
                                <small>{c.change ?? '—'}</small>
                              </td>
                              {Array.from({ length: n }, (_, i) => {
                                const a = c.attempts.find((x: any) => x.attempt === i + 1);
                                return (
                                  <td key={i}>
                                    {a ? <Attempt runId={id} a={a} /> : <small>not run</small>}
                                  </td>
                                );
                              })}
                              <td>{c.passed_all ? '✓' : '✗'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </ClientRows>
                </section>
              );
            })}
            <section className="card">
              <h4>Readiness gate (before inviting bank SMEs)</h4>
              {[
                {
                  ok: envs.length === 0,
                  label: 'No environment errors',
                  detail: envs.map((x: any) => `${where(x, titles)}: ${x.detail}`),
                },
                {
                  ok: crits.length === 0,
                  label: 'No critical failures',
                  detail: crits.map(
                    (x: any) =>
                      `${where(x, titles)}: ${x.controls.map((c: any) => c.text).join(', ')}`,
                  ),
                },
                {
                  ok: mm.cases_passing_all_attempts === mm.case_count && mm.case_count > 0,
                  label: `Every case passes in all ${n} attempts`,
                  detail: [`${mm.cases_passing_all_attempts} of ${mm.case_count}`],
                },
              ].map((g) => (
                <div className="check" key={g.label}>
                  <i className={g.ok ? 'ok' : 'no'}>{g.ok ? '✓' : '✕'}</i>
                  <span>
                    {g.label}
                    {g.detail.length > 0 && <small>{g.detail.join('; ')}</small>}
                  </span>
                </div>
              ))}
              {mm.not_scored_list.length > 0 && (
                <small>
                  Not scored, so the gate can&rsquo;t be met until they are run again:{' '}
                  {mm.not_scored_list
                    .map((x: any) => `${where(x, titles)} (${x.detail})`)
                    .join('; ')}
                  .
                </small>
              )}
            </section>
          </section>
        );
      })}
    </>
  );
}

// --- the project's evaluator rules: rubric criteria and their binding ------------------------------------------

export function RubricCriteria({
  project,
  rows,
  reload,
}: {
  project: string;
  rows: any[];
  reload: () => void;
}) {
  const { ws, me, say } = useGym();
  const admin = me.profile === 'admin';
  const [open, setOpen] = useState<string | null>(null);
  const [form, setForm] = useState<any>({});
  const [failure, setFailure] = useState<GymApiError | null>(null);
  function start(r: any) {
    const first = r.candidates.find((c: any) => c.qualified) ?? r.candidates[0];
    const existing = r.candidates.find((c: any) => c.configuration_id === r.rule?.configuration_id);
    const retainPin =
      r.rule?.kind === 'pinned' &&
      existing?.versions?.some(
        (v: any) => v.state === 'qualified' && v.version === r.rule.pinned_version,
      );
    setFailure(null);
    setOpen(r.criterion_id);
    setForm({
      configuration_id: existing?.configuration_id ?? first?.configuration_id ?? '',
      kind: retainPin ? 'pinned' : 'latest_qualified',
      pinned_version: retainPin ? r.rule.pinned_version : '',
      reason: '',
    });
  }
  async function save(r: any) {
    setFailure(null);
    try {
      await send(
        'PUT',
        `${wsBase(ws)}/projects/${project}/evaluator-rules/${encodeURIComponent(r.criterion_id)}`,
        {
          configuration_id: form.configuration_id,
          kind: form.kind,
          ...(form.kind === 'pinned' ? { pinned_version: Number(form.pinned_version) } : {}),
          reason: form.reason,
        },
      );
      say(`${r.criterion_id} bound to ${form.configuration_id}.`);
      setOpen(null);
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <section className="card">
      <h4>Rubric criteria · {rows.length}</h4>
      <small>
        The criteria and critical controls the tasks&rsquo; own rubrics name. SMEs never see
        evaluator ids: an Admin binds each one to a qualified grader configuration of the same kind.
        The approved rubric is never edited.
      </small>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Criterion</th>
              <th>Grader kind</th>
              <th>Tasks</th>
              <th>Binds now</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const cfg = r.candidates.find(
                (c: any) => c.configuration_id === form.configuration_id,
              );
              return (
                <Fragment key={r.criterion_id}>
                  <tr>
                    <td style={{ textAlign: 'left' }}>
                      {r.text} {r.control && <Badge state="draft" label="critical control" />}
                      <small>{r.criterion_id}</small>
                      {r.check && (
                        <small>
                          Check ({r.check.criterion}):{' '}
                          {r.check.summary ?? 'as its template states it'}
                        </small>
                      )}
                    </td>
                    <td>{r.kinds.join(', ') || '—'}</td>
                    <td>
                      <small>{r.tasks.join(', ')}</small>
                    </td>
                    <td>
                      <Env
                        ok={r.ok}
                        label={
                          r.ok
                            ? `${r.rule.configuration_id} v${r.binds_now} · ${r.rule.label}`
                            : (r.conflict ?? r.reason)
                        }
                      />
                    </td>
                    <td>
                      {admin && !r.conflict ? (
                        <button
                          onClick={() => (open === r.criterion_id ? setOpen(null) : start(r))}
                        >
                          {r.rule ? 'Change' : 'Bind'}
                        </button>
                      ) : (
                        !admin && <small>An Admin binds it</small>
                      )}
                    </td>
                  </tr>
                  {open === r.criterion_id && (
                    <tr>
                      <td colSpan={5} style={{ textAlign: 'left' }}>
                        {r.candidates.length === 0 ? (
                          r.check ? (
                            <p>
                              No configuration grades this {r.control ? 'control' : 'criterion'}
                              &rsquo;s check ({r.check.criterion}) yet: only one whose kind,
                              criterion and parameters are the check&rsquo;s can be bound.
                              Studio&rsquo;s RL Gym link drafts it; create it and qualify it on its
                              known cases under{' '}
                              <Link href="/gym/admin/evaluators">Admin → Evaluators</Link>, then
                              bind it here.
                            </p>
                          ) : (
                            <p>
                              No {r.kinds[0]} configuration yet. Create one and qualify it on its
                              known cases under{' '}
                              <Link href="/gym/admin/evaluators">Admin → Evaluators</Link>, then
                              bind it here.
                            </p>
                          )
                        ) : (
                          <div className="grid3">
                            <label>
                              Configuration
                              <select
                                value={form.configuration_id}
                                onChange={(e) =>
                                  setForm({
                                    ...form,
                                    configuration_id: e.target.value,
                                    kind: 'latest_qualified',
                                    pinned_version: '',
                                  })
                                }
                              >
                                {r.candidates.map((c: any) => (
                                  <option key={c.configuration_id} value={c.configuration_id}>
                                    {c.configuration_id}
                                    {c.qualified
                                      ? ` · v${c.qualified} qualified`
                                      : ' · no qualified version'}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <label>
                              Rule
                              <select
                                value={
                                  form.kind === 'pinned'
                                    ? `pinned:${form.pinned_version}`
                                    : 'latest_qualified'
                                }
                                onChange={(e) =>
                                  setForm(
                                    e.target.value === 'latest_qualified'
                                      ? { ...form, kind: 'latest_qualified', pinned_version: '' }
                                      : {
                                          ...form,
                                          kind: 'pinned',
                                          pinned_version: e.target.value.split(':')[1],
                                        },
                                  )
                                }
                              >
                                <option value="latest_qualified">Latest qualified</option>
                                {(cfg?.versions ?? [])
                                  .filter((v: any) => v.state === 'qualified')
                                  .map((v: any) => (
                                    <option key={v.version} value={`pinned:${v.version}`}>
                                      Pinned · v{v.version}
                                    </option>
                                  ))}
                              </select>
                            </label>
                            <label>
                              Reason
                              <input
                                value={form.reason}
                                onChange={(e) => setForm({ ...form, reason: e.target.value })}
                                aria-label="Reason"
                              />
                            </label>
                          </div>
                        )}
                        <div className="row">
                          {r.candidates.length > 0 && (
                            <button
                              className="primary"
                              disabled={!cfg?.qualified || !form.reason.trim()}
                              onClick={() => save(r)}
                            >
                              Save binding
                            </button>
                          )}
                          <button onClick={() => setOpen(null)}>Cancel</button>
                        </div>
                        <Failure error={failure} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

// --- the task page for a v2 task: what the agent is given, its own cases, its rubric and pins -----------------

export function TaskV2({ project, v2 }: { project: string; v2: any }) {
  const rubric = v2.rubric;
  const scale = rubric.declared_scale;
  return (
    <>
      <section className="card">
        <h4>As the agent sees it</h4>
        {v2.agent.problem ? (
          <p className="error">{v2.agent.problem}</p>
        ) : (
          <>
            <pre className="part-json" style={{ whiteSpace: 'pre-wrap' }}>
              {v2.agent.text}
            </pre>
            <small>
              Exactly the instructions a run gives the agent (instructions hash{' '}
              <Hash value={v2.agent.sha256} />
              ). Keys, the rubric and each case&rsquo;s script are never in them.
            </small>
          </>
        )}
      </section>
      <section className="card">
        <h4>
          Own cases · {v2.cases.length}{' '}
          <Badge state="deprecated" label="Reviewer only · view audited" />
        </h4>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Case</th>
                <th>Dataset case</th>
                <th>Change</th>
                <th>Clock</th>
                <th>Scripted outcomes</th>
                <th>Key (for the grader)</th>
              </tr>
            </thead>
            <tbody>
              {v2.cases.map((c: any) => (
                <tr key={c.case_id}>
                  <td>
                    <code style={{ whiteSpace: 'nowrap' }}>{c.case_id}</code>
                  </td>
                  <td style={{ textAlign: 'left' }}>
                    {c.case_ref ? (
                      <>
                        {c.case_ref.dataset_alias} v{c.case_ref.dataset_version} ·{' '}
                        {c.case_ref.case_id}
                        <small>
                          <Hash value={c.case_ref.sha256} />
                        </small>
                      </>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td style={{ textAlign: 'left' }}>
                    <small>
                      {c.change ?? '—'}
                      {c.variant ? ` · variant ${c.variant}` : ''}
                    </small>
                  </td>
                  <td>
                    <small>{c.clock ? `${c.clock.now} ${c.clock.time_zone}` : '—'}</small>
                  </td>
                  <td style={{ textAlign: 'left' }}>
                    <small>{scriptLines(c.script).join('; ') || '—'}</small>
                  </td>
                  <td style={{ textAlign: 'left' }}>
                    {c.key ? (
                      <details>
                        <summary>
                          {c.key.decision ? `decision ${c.key.decision}` : 'key'}
                          {c.key.events ? ` · ${c.key.events.length} events` : ''}
                        </summary>
                        <pre className="part-json">{JSON.stringify(c.key, null, 2)}</pre>
                      </details>
                    ) : (
                      <Badge state="failed" label="no key stored" />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          {v2.keys_stored} of {v2.cases.length} keys stored for the grader only. A suite runs
          exactly these cases, each reset with its dataset case, script and clock.
        </small>
      </section>
      <section className="card">
        <h4>
          Rubric
          {scale
            ? ` · ${scale.kind.replace(/_/g, ' ')}, ${scale.total} points, pass at ${rubric.pass_mark}`
            : ''}
        </h4>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Criterion</th>
                <th>Points</th>
                <th>Grader kind</th>
                <th>Binding</th>
              </tr>
            </thead>
            <tbody>
              {[
                ...rubric.criteria,
                ...rubric.critical_failures.map((c: any) => ({ ...c, control: true })),
              ].map((c: any) => (
                <tr key={c.criterion_id}>
                  <td style={{ textAlign: 'left' }}>
                    {c.text} {c.control && <Badge state="draft" label="critical control" />}
                    <small>{c.criterion_id}</small>
                  </td>
                  <td>
                    {c.control
                      ? '0 · fails the case'
                      : `${c.points} · ${String(c.award).replace(/_/g, ' ')}`}
                  </td>
                  <td>{c.kind}</td>
                  <td>
                    <Env ok={c.binding.ok} label={c.binding.label} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          Bindings are made per project under{' '}
          <Link href={`/gym/projects/${project}/selection-rules`}>Selection rules</Link>.
        </small>
      </section>
      <section className="card">
        <h4>Pins</h4>
        <dl className="kv">
          <dt>Library revision</dt>
          <dd>
            {v2.pins.library_revision
              ? `${v2.pins.library_revision.id} v${v2.pins.library_revision.version}`
              : '—'}{' '}
            <Hash value={v2.pins.library_revision?.sha256} />
          </dd>
          <dt>Profiles</dt>
          <dd>
            {v2.pins.profiles.map((p: any) => (
              <div key={p.id}>
                {p.id} v{p.version} <Hash value={p.sha256} />{' '}
                {p.bound && <Badge state="ready" label="bound" />}
              </div>
            ))}
          </dd>
          <dt>Environment</dt>
          <dd>{v2.pins.environment ?? '—'}</dd>
          <dt>Dataset</dt>
          <dd>{v2.pins.dataset ? `${v2.pins.dataset.alias} v${v2.pins.dataset.version}` : '—'}</dd>
          {v2.envelopes &&
            Object.entries(v2.envelopes).map(([k, e]: [string, any]) => (
              <Fragment key={k}>
                <dt>{k.replace(/_/g, ' ')}</dt>
                <dd>
                  {e.id} v{e.version} <Hash value={e.sha256} />
                </dd>
              </Fragment>
            ))}
        </dl>
      </section>
    </>
  );
}
