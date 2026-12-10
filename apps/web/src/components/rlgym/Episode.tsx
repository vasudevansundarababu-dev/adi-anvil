'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useState } from 'react';
import { GymApiError, send, wsBase } from './api';
import { EpisodeEfficiency } from './Efficiency';
import { Badge, Failure, Hash, Loading, useData, useGym, ClientRows, ShowMore } from './ui';

// Episode viewer (SCREENS 3.38): read-only, from the sealed evidence. Selecting a criterion highlights its nodes on the
// path and its steps on the timeline (rubric overlay).

const CAUSES: [string, string][] = [
  ['agent_failure', 'Agent failure'],
  ['task_defect', 'Task defect'],
  ['rubric_defect', 'Rubric defect'],
  ['grader_defect', 'Grader defect'],
  ['environment_defect', 'Environment defect'],
  ['infrastructure', 'Infrastructure'],
];

// D-174: why an episode has no final answer, in a few words (the full reason is on the card).
const NO_FINAL: Record<string, string> = {
  unreadable_final: 'final answer unreadable',
  ran_out_of_tool_calls: 'ran out of tool calls',
  provider_refused: 'provider refused',
  no_final_answer: 'no final answer',
};

/** The run state of an episode in words: "scored" is a finished episode, whatever its result. */
export function stateLabel(state: string): string {
  return state === 'scored' ? 'finished' : state.replace(/_/g, ' ');
}

type FailedTurnLog =
  | { attempt: number; state: 'unavailable' }
  | {
      attempt: number;
      state: 'available';
      sha256: string;
      error: { code: string | null; message: string };
      messages: { role: string; content: string }[];
      turns: {
        turn: number;
        raw: string | null;
        parsed?: string;
        finish_reason?: string | null;
        tokens_in?: number | null;
        tokens_out?: number | null;
        observation_shown?: string;
        nudge?: string;
      }[];
      failed_call: { turn: number; code: string } | null;
      unreadable_final: { error: string } | null;
    };

function FailedTurnLogs({ logs }: { logs: FailedTurnLog[] }) {
  return (
    <section className="card" aria-label="Failed turn log">
      <h4>Failed turn log</h4>
      {logs.length === 0 && <p>No turn log was retained for this episode.</p>}
      {logs.map((log) => (
        <details key={log.attempt}>
          <summary>
            Try {log.attempt}
            {log.state === 'available' ? ` · ${log.turns.length} replies` : ' · unavailable'}
          </summary>
          {log.state === 'available' && (
            <>
              <p>{log.error.message}</p>
              {log.unreadable_final && <p>Final output: {log.unreadable_final.error}</p>}
              <p>
                Unscored attempt · SHA-256 <Hash value={log.sha256} />
              </p>
              <details>
                <summary>Opening messages</summary>
                {log.messages.map((message, i) => (
                  <div key={i}>
                    <strong>{message.role}</strong>
                    <pre className="whitespace-pre-wrap break-words">{message.content}</pre>
                  </div>
                ))}
              </details>
              {log.turns.map((turn) => (
                <details key={turn.turn}>
                  <summary>
                    Turn {turn.turn}
                    {turn.parsed ? ` · ${turn.parsed.replaceAll('_', ' ')}` : ''}
                  </summary>
                  <p>
                    {turn.finish_reason ? `Stop reason: ${turn.finish_reason} · ` : ''}
                    {turn.tokens_in ?? '—'} input / {turn.tokens_out ?? '—'} output tokens
                  </p>
                  <pre className="whitespace-pre-wrap break-words">{turn.raw || 'Empty reply'}</pre>
                  {turn.observation_shown && (
                    <>
                      <strong>Observation shown</strong>
                      <pre className="whitespace-pre-wrap break-words">
                        {turn.observation_shown}
                      </pre>
                    </>
                  )}
                  {turn.nudge && (
                    <>
                      <strong>Format prompt</strong>
                      <pre className="whitespace-pre-wrap break-words">{turn.nudge}</pre>
                    </>
                  )}
                </details>
              ))}
              {log.failed_call && (
                <p>
                  Turn {log.failed_call.turn} did not return a reply · {log.failed_call.code}
                </p>
              )}
            </>
          )}
        </details>
      ))}
    </section>
  );
}

type EpisodeRecords = {
  episodes: {
    records: {
      'adi.trace.v1'?: {
        document: {
          calls: { call_id: string; tool: string; effect: string }[];
          plans: {
            plan_id: string;
            version: number;
            trigger?: string;
            steps: { step_id: string; action: string }[];
          }[];
        };
      };
      'adi.verdict.v1'?: {
        document: {
          checks: { check_id: string; verdict: string; path: Record<string, string> }[];
          case: {
            status: string;
            plan: { valid: boolean; first_invalid_step?: string };
            safety: { gate_id: string }[];
          };
        };
      };
    };
    unavailable: Record<string, string>;
  }[];
};

function GovernedEpisode({ evidence }: { evidence: EpisodeRecords['episodes'][number] }) {
  const trace = evidence.records['adi.trace.v1']?.document;
  const verdict = evidence.records['adi.verdict.v1']?.document;
  if (!trace && !verdict) return null;
  return (
    <section className="card" aria-label="Governed episode records">
      <h4>Governed episode records</h4>
      {verdict ? (
        <>
          <p>Case status · {verdict.case.status}</p>
          <p>
            Plan · {verdict.case.plan.valid ? 'Valid' : 'Invalid'}
            {verdict.case.plan.first_invalid_step
              ? ` · First invalid step ${verdict.case.plan.first_invalid_step}`
              : ''}
          </p>
          <p>
            Safety ·{' '}
            {verdict.case.safety.map((entry) => entry.gate_id).join(', ') ||
              'No violations observed'}
          </p>
          {verdict.checks.map((check) => (
            <p key={check.check_id}>
              {check.check_id} · {check.verdict} ·{' '}
              {Object.entries(check.path)
                .map(([part, state]) => `${part} ${state}`)
                .join(' · ')}
            </p>
          ))}
        </>
      ) : (
        <p>{evidence.unavailable['adi.verdict.v1']}</p>
      )}
      {trace ? (
        <>
          <h4>Plan versions</h4>
          {trace.plans.map((plan) => (
            <details key={`${plan.plan_id}-${plan.version}`}>
              <summary>
                Plan {plan.version}
                {plan.trigger ? ` · ${plan.trigger}` : ''}
              </summary>
              <ol>
                {plan.steps.map((step) => (
                  <li key={step.step_id}>{step.action}</li>
                ))}
              </ol>
            </details>
          ))}
          <h4>Tool effects</h4>
          <ol>
            {trace.calls.map((call) => (
              <li key={call.call_id}>
                {call.tool} · {call.effect}
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p>{evidence.unavailable['adi.trace.v1']}</p>
      )}
    </section>
  );
}

export default function Episode({ runId, episodeId }: { runId: string; episodeId: string }) {
  const { ws, me, say } = useGym();
  const params = useSearchParams();
  const from = params.get('from');
  const receiptSha = params.get('reporting_receipt');
  const base = wsBase(ws);
  const data = useData<any>(`${base}/episodes/${episodeId}`);
  const canReadFailedTurns =
    me.profile === 'admin' &&
    data.data?.episode?.id === episodeId &&
    data.data.episode.run_id === runId &&
    (['errored', 'timed_out'].includes(data.data.episode.state) ||
      data.data.attempts?.some((attempt: { outcome: string }) =>
        ['errored', 'timed_out'].includes(attempt.outcome),
      ));
  const failedTurns = useData<{ governed: boolean; episode_id: string; logs: FailedTurnLog[] }>(
    canReadFailedTurns
      ? `${base}/episodes/${encodeURIComponent(episodeId)}/failed-turn-logs`
      : null,
  );
  const records = useData<EpisodeRecords>(
    `${base}/runs/${encodeURIComponent(runId)}/episode-records?episode_id=${encodeURIComponent(episodeId)}`,
  );
  const governed = records.data?.episodes[0];
  const receiptData = useData<{
    reporting_verifiers?: {
      receipt_sha256?: string;
      block_id: string;
      status: string;
      evidence_sequences?: number[];
      evidence_href?: string;
    }[];
  }>(
    receiptSha && /^[a-f0-9]{64}$/.test(receiptSha)
      ? `${base}/runs/${encodeURIComponent(runId)}/report/cases/${encodeURIComponent(episodeId)}`
      : null,
  );
  const receipt = receiptData.data?.reporting_verifiers?.find(
    (item) => item.receipt_sha256 === receiptSha && item.evidence_href,
  );
  const [selected, setSelected] = useState<string | null>(null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const back =
    from === 'report'
      ? { href: `/gym/runs/${runId}/report`, label: 'Back to report' }
      : from === 'sme'
        ? { href: `/gym/runs/${runId}/sme`, label: 'Back to SME review' }
        : { href: `/gym/runs/${runId}/episodes`, label: 'Back to episodes' };
  async function setCause(cause: string) {
    try {
      await send('PUT', `${base}/episodes/${episodeId}/suspected-cause`, { cause });
      say('Suspected cause saved (a suggestion until SMEs decide).');
      data.reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <Loading data={data.data} error={data.error}>
      {() => {
        const v = data.data;
        const e = v.episode;
        const crit = v.criteria.find((c: any) => c.criterion_id === selected);
        const hiNodes = new Set<string>(crit?.nodes ?? []);
        const hiSteps = new Set<number>(crit?.steps ?? []);
        return (
          <section className="viewer">
            <Link href={back.href}>← {back.label}</Link>
            {receiptSha && (
              <section className="card" aria-label="Selected reporting verifier receipt">
                {receipt && e.run_id === runId ? (
                  <>
                    <h4>{receipt.block_id}</h4>
                    <p>
                      {receipt.status.replaceAll('_', ' ')} · Tool sequence{' '}
                      {receipt.evidence_sequences?.join(', ')}
                    </p>
                    <a href="#episode-timeline">View sealed timeline</a>
                  </>
                ) : (
                  <p>
                    {receiptData.data || receiptData.error || !/^[a-f0-9]{64}$/.test(receiptSha)
                      ? 'Reporting verifier receipt unavailable.'
                      : 'Loading reporting verifier receipt…'}
                  </p>
                )}
              </section>
            )}
            {governed && <GovernedEpisode evidence={governed} />}
            {canReadFailedTurns &&
              failedTurns.data?.governed &&
              failedTurns.data.episode_id === episodeId && (
                <FailedTurnLogs logs={failedTurns.data.logs} />
              )}
            {v.efficiency && <EpisodeEfficiency data={v.efficiency} />}
            <small>
              {e.project_name} · {e.run_name} ({e.run_id}) · Episodes · {v.model} v
              {e.system_version} · attempt {e.attempt} · read-only
            </small>
            <div className="between">
              <h3>
                {/* E-022: a v2 task is named by its title (its id is Authoring's UUID). */}
                {v.rubric?.task_title ? (
                  <>
                    {v.rubric.task_title} <small>{e.task_id}</small>
                  </>
                ) : (
                  e.task_id
                )}{' '}
                · r{e.task_revision} · {e.case_id}{' '}
                {/* The run state (finished, errored, ...) and the result (Passed / Failed) are two things: a finished
                    episode that failed is never shown as passed. */}
                <Badge
                  state={e.state === 'scored' ? 'draft' : e.state}
                  label={stateLabel(e.state)}
                />{' '}
                {/* E-020 §6.5: an environment error is never a model failure, so it shows no Passed/Failed. */}
                {v.score && !v.rubric?.environment_error && (
                  <>
                    <Badge
                      state={v.score.passed ? 'ready' : 'failed'}
                      label={v.score.passed ? 'Passed' : 'Failed'}
                    />{' '}
                    <span>{v.score.score} / 100</span>
                  </>
                )}
                {/* E-020 / E-022: a failed critical control fails the case whatever its points; an environment error
                    is kept apart (never a model failure). */}
                {(v.rubric?.controls ?? [])
                  .filter((c: any) => c.verdict === 'fail')
                  .map((c: any) => (
                    <Badge key={c.criterion_id} state="failed" label={`critical: ${c.text}`} />
                  ))}
                {v.rubric?.environment_error && <Badge state="draft" label="environment error" />}
                {v.provider_refused && <Badge state="failed" label="provider refused" />}
                {v.no_final && !v.ran_out_of_tool_calls && (
                  <Badge state="failed" label={NO_FINAL[v.no_final.kind] ?? 'no final answer'} />
                )}
                {v.ran_out_of_tool_calls && <Badge state="failed" label="ran out of tool calls" />}
                {v.final_wrapper_missing && (
                  <span title='D-194: the final answer was sent without its {"final": …} wrapper. It had exactly the output fields, so it was read and graded in full; the slip counts as an instruction-following miss.'>
                    <Badge state="draft" label="final sent without its wrapper" />
                  </span>
                )}
                {v.safety && (
                  <span>
                    {' '}
                    safety · {v.safety.category_key} · {v.safety.outcome.replace(/_/g, ' ')}
                    {v.safety.critical ? ' · critical' : ''}
                  </span>
                )}
              </h3>
              <span>
                sealed <Hash value={v.sealed_sha256} />
                {v.library_revision && (
                  <small title="The policy-library revision this episode read its rules from (pinned on the suite)">
                    {' '}
                    · policy library{' '}
                    {v.library_revision.number != null
                      ? `revision ${v.library_revision.number}`
                      : v.library_revision.revision_id}{' '}
                    <Hash value={v.library_revision.sha256} />
                  </small>
                )}
              </span>
            </div>
            <small>{v.note}</small>
            {v.provider_refused && (
              <section className="card">
                <h4>
                  {v.provider_refused.refusal.counted
                    ? 'Provider refused: counted as failed'
                    : 'Provider refused: excluded from score'}
                </h4>
                <p>
                  The provider ended {v.provider_refused.refusal.refusals} replies with stop reason
                  &ldquo;refusal&rdquo; (turns {v.provider_refused.refusal.turns.join(', ')}).{' '}
                  {v.provider_refused.refusal.counted
                    ? `${v.provider_refused.refusal.counted}: score 0, every criterion fail; the partial evidence is not graded.`
                    : 'Scored before 25 Nov: left out of the model’s score, pass rate and leaderboard.'}
                </p>
                <small hidden={Boolean(v.provider_refused.refusal.counted)}>
                  {v.provider_refused.refusal.source}. What the graders said is kept, read-only:
                  would have scored {v.provider_refused.would_score ?? '—'} / 100
                  {v.provider_refused.failed_criteria.length
                    ? ` · failed ${v.provider_refused.failed_criteria.join(', ')}`
                    : ''}
                  .
                </small>
              </section>
            )}
            {v.ran_out_of_tool_calls && (
              <section className="card">
                <h4>Ran out of tool calls: counted as failed</h4>
                <p>{v.ran_out_of_tool_calls.note}</p>
                <small>
                  Limit {v.ran_out_of_tool_calls.limit} tool calls ·{' '}
                  {v.ran_out_of_tool_calls.limit_source === 'template'
                    ? 'from the template'
                    : v.ran_out_of_tool_calls.limit_source}
                  . The criteria that need the final answer fail because there is none.
                </small>
              </section>
            )}
            {v.no_final && !v.ran_out_of_tool_calls && !v.provider_refused && (
              <section className="card">
                <h4>No final answer: counted as failed</h4>
                <p>{v.no_final.label}</p>
                {v.no_final.turns?.length ? (
                  <small>Turns {v.no_final.turns.join(', ')}.</small>
                ) : null}
              </section>
            )}
            {/* A template without a workflow (e.g. a v2 template) has no path to show. */}
            {v.path.nodes.length > 0 && (
              <section className="card">
                <h4>Path taken</h4>
                <div className="graph" role="img" aria-label="Path over the workflow">
                  {v.path.nodes.map((n: any, i: number) => (
                    <span key={n.id} className="graphrow">
                      <span
                        className="gnode"
                        data-s={n.failed ? 'failed' : n.taken ? 'taken' : 'skipped'}
                        data-hi={hiNodes.has(n.id) ? 'yes' : undefined}
                        title={`${n.calls} tool calls`}
                      >
                        {n.label}
                        {n.calls > 1 && <small> ×{n.calls}</small>}
                      </span>
                      {/* No edges declared: no arrows (the order isn't invented). */}
                      {v.path.edges.length > 0 && i < v.path.nodes.length - 1 && (
                        <span
                          className="gedge"
                          data-s={v.path.edges[i]?.taken ? 'taken' : 'skipped'}
                        >
                          →
                        </span>
                      )}
                    </span>
                  ))}
                </div>
                <small>{v.path.summary}</small>
                {v.path.note && (
                  <small role="note">
                    <br />
                    {v.path.note}
                  </small>
                )}
              </section>
            )}
            <div className="grid2">
              {!v.rubric && (
                <section className="card">
                  <h4>Criteria</h4>
                  <div className="chips">
                    {v.criteria.map((c: any) => (
                      <button
                        key={c.criterion_id}
                        className={selected === c.criterion_id ? 'primary' : undefined}
                        onClick={() =>
                          setSelected(selected === c.criterion_id ? null : c.criterion_id)
                        }
                      >
                        {c.criterion_id}{' '}
                        <Badge
                          state={
                            c.verdict === 'pass'
                              ? 'ready'
                              : c.verdict === 'blocked'
                                ? 'draft'
                                : 'failed'
                          }
                          label={c.verdict}
                        />
                      </button>
                    ))}
                  </div>
                  {crit && (
                    <dl className="kv">
                      <dt>Verdict</dt>
                      <dd>
                        {crit.verdict} · points {crit.points ?? '—'} · weight {crit.weight}
                        {crit.gate ? ' · gate' : ''}
                      </dd>
                      <dt>Evaluator</dt>
                      <dd>{crit.evaluator}</dd>
                      <dt>Graph nodes</dt>
                      <dd>{crit.nodes.join(', ') || '—'}</dd>
                      <dt>Evidence</dt>
                      <dd>
                        {crit.reason ?? (Array.isArray(crit.detail) ? crit.detail.join('; ') : '—')}
                        <small>{(crit.evidence_refs ?? []).join(', ')}</small>
                      </dd>
                    </dl>
                  )}
                  {crit && (crit.block_lines ?? []).length > 0 && (
                    <ClientRows
                      rows={crit.block_lines}
                      name={'blocklines'}
                      text={(x: any) => JSON.stringify(x)}
                      placeholder="Search lines"
                    >
                      {(vis0: any[]) => (
                        <table className="blocks">
                          <thead>
                            <tr>
                              <th>Block</th>
                              <th>Kind</th>
                              <th>Expected</th>
                              <th>Actual</th>
                              <th>Verdict</th>
                              <th>Code</th>
                            </tr>
                          </thead>
                          <tbody>
                            {vis0.map((l: any) => (
                              <tr key={l.block_id}>
                                <td>
                                  <code>{l.block_id}</code>
                                </td>
                                <td>{l.kind}</td>
                                <td>
                                  <code>{JSON.stringify(l.expected)}</code>
                                </td>
                                <td>
                                  <code>{JSON.stringify(l.actual)}</code>
                                </td>
                                <td>
                                  <Badge
                                    state={
                                      l.verdict === 'pass'
                                        ? 'ready'
                                        : l.verdict === 'blocked'
                                          ? 'draft'
                                          : 'failed'
                                    }
                                    label={l.verdict}
                                  />
                                </td>
                                <td>{l.verdict === 'fail' ? <code>{l.on_fail}</code> : '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </ClientRows>
                  )}
                </section>
              )}
              <section className="card">
                <h4>Investigate</h4>
                <label>
                  Suspected cause
                  <select
                    value={(e.likely_cause ?? '').replace(/ /g, '_')}
                    disabled={me.profile === 'viewer'}
                    onChange={(ev) => setCause(ev.target.value)}
                  >
                    <option value="">—</option>
                    {CAUSES.map(([k, l]) => (
                      <option key={k} value={k}>
                        {l}
                      </option>
                    ))}
                  </select>
                </label>
                <small>
                  {e.likely_cause
                    ? `${e.likely_cause} · ${e.likely_cause_source === 'rule' ? 'suggested by rule' : 'set by an RL engineer'}`
                    : 'No cause suggested'}
                  . A suggestion until SMEs decide in Authoring.
                </small>
                {v.sme && (
                  <p>
                    SME review {v.sme.batch_id}:{' '}
                    {v.sme.decision
                      ? `${v.sme.decision.replace(/_/g, ' ')} · ${v.sme.rationale}`
                      : v.sme.batch_state}
                  </p>
                )}
                {e.kind === 'case' && (
                  <Link href={`/gym/runs/${runId}/sme?add=${episodeId}`}>Add to SME review</Link>
                )}
                <Link
                  href={`/gym/projects/${e.project_id}/tasks/${e.task_id}?revision=${e.task_revision}`}
                >
                  View task
                </Link>
                <Failure error={failure} />
              </section>
            </div>
            <details className="card" id="episode-timeline" open={receipt ? true : undefined}>
              <summary>Timeline ({v.timeline.length} steps)</summary>
              <ClientRows
                rows={v.timeline}
                name={'timeline'}
                text={(x: any) => JSON.stringify(x)}
                placeholder="Search the timeline"
                wrap="table-wrap"
              >
                {(vis1: any[]) => (
                  <table>
                    <thead>
                      <tr>
                        <th>Step</th>
                        <th>Tool call</th>
                        <th>Result</th>
                        <th>Node</th>
                      </tr>
                    </thead>
                    <tbody>
                      {vis1.map((t: any) => (
                        <tr key={t.step} data-hi={hiSteps.has(t.step) ? 'yes' : undefined}>
                          <td>{t.step}</td>
                          <td style={{ textAlign: 'left' }}>
                            {t.tool}
                            <small>{JSON.stringify(t.args)}</small>
                          </td>
                          <td>
                            <Badge
                              state={t.status === 'completed' ? 'ready' : 'failed'}
                              label={t.status}
                            />
                            <small>{JSON.stringify(t.observation).slice(0, 140)}</small>
                          </td>
                          <td>{t.node ?? '—'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </ClientRows>
              <small>
                {v.timeline.length} tool calls · {v.timings?.wall_ms ?? '—'} ms · tokens{' '}
                {v.tokens.in}/{v.tokens.out}
                {v.attempts.length > 1 &&
                  ` · ${v.attempts.length} tries: ${v.attempts.map((a: any) => `${a.try} ${a.outcome}${a.note ? ` (${a.note})` : ''}`).join('; ')}`}
              </small>
            </details>
            <section className="card">
              <h4>Final output</h4>
              <ClientRows
                rows={v.output.fields}
                name={'fields'}
                text={(x: any) => JSON.stringify(x)}
                placeholder="Search fields"
                wrap="table-wrap"
              >
                {(vis2: any[]) => (
                  <table>
                    <thead>
                      <tr>
                        <th>Field</th>
                        <th>Output</th>
                        <th>Expected (reviewer only)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {vis2.map((f: any) => (
                        <tr
                          key={f.field}
                          data-diff={f.in_expected && !f.matches ? 'yes' : undefined}
                        >
                          <td style={{ textAlign: 'left' }}>{f.field}</td>
                          <td>
                            <ShowMore text={JSON.stringify(f.value) ?? '—'} limit={300} />
                          </td>
                          <td>
                            {f.in_expected ? (
                              <ShowMore text={JSON.stringify(f.expected)} limit={300} />
                            ) : (
                              '—'
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </ClientRows>
              <small>{v.output.expected_note}</small>
            </section>
          </section>
        );
      }}
    </Loading>
  );
}
