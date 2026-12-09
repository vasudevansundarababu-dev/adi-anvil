'use client';

import { useState } from 'react';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Hash, Loading, useData, useGym, ClientRows } from './ui';

// E-007 phase 1: the run's verification report, in shadow mode (it reports; it blocks nothing).
const TONE: Record<string, string> = {
  PASS: 'ready',
  FAIL: 'failed',
  INSUFFICIENT_EVIDENCE: 'draft',
  NOT_APPLICABLE: 'draft',
  ERROR: 'failed',
};
const STATUS: Record<string, string> = {
  provisional: 'Provisional',
  verified: 'Verified',
  mismatch: 'Mismatch',
  withheld: 'Withheld',
};

export function Verification({ runId }: { runId: string }) {
  const { ws } = useGym();
  const path = `${wsBase(ws)}/runs/${runId}/verification`;
  const data = useData<any>(path);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  async function rebuild() {
    setBusy(true);
    setFailure(null);
    try {
      await send('POST', path, {});
      data.reload();
    } catch (e) {
      setFailure(e as GymApiError);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <GovernedVerification runId={runId} />
      <Loading data={data.data} error={data.error}>
        {() => {
          const r = data.data?.report;
          return (
            <section>
              <div className="between">
                <div>
                  <h3>Verification</h3>
                  <small>
                    Shadow mode: this report checks whether the run can be trusted. It blocks
                    nothing yet.
                  </small>
                </div>
                <button onClick={rebuild} disabled={busy}>
                  {busy ? 'Checking…' : r ? 'Check again' : 'Check this run'}
                </button>
              </div>
              <Failure error={failure} />
              {!r && <p>No verification report yet. Reports are made when a run completes.</p>}
              {r && (
                <>
                  <div className="card">
                    <strong>
                      Score {r.score ?? '—'} ·{' '}
                      <Badge
                        state={r.status === 'mismatch' ? 'failed' : 'draft'}
                        label={STATUS[r.status] ?? r.status}
                      />
                    </strong>
                    <small>
                      {r.mode} · profile {r.profile} · pass {r.pass?.number ?? '—'} · checked{' '}
                      {when(r.created_at)} · {r.header_note}
                    </small>
                    {r.stale?.length > 0 ? (
                      <p className="banner" role="status">
                        <Badge state="draft" label="Out of date" /> {r.stale.join('; ')}. Build a
                        new report to verify the current state.
                      </p>
                    ) : (
                      r.current && <small>Current: nothing it verified has changed since.</small>
                    )}
                  </div>
                  {r.candidate && !r.candidate.error && (
                    <details className="card">
                      <summary>
                        Release candidate · fingerprint{' '}
                        <code>{r.candidate.fingerprint?.slice(0, 12)}</code>
                      </summary>
                      <ul>
                        <li>
                          Template {r.candidate.members.template.id} v
                          {r.candidate.members.template.version}
                        </li>
                        <li>
                          Environment {r.candidate.members.environment.version_id} (
                          {r.candidate.members.environment.seed_family})
                        </li>
                        <li>
                          Graders:{' '}
                          {r.candidate.members.evaluators
                            .map((e: any) => `${e.criterion_id} v${e.version}`)
                            .join(', ')}
                        </li>
                        {r.candidate.members.judges.map((j: any) => (
                          <li key={j.configuration_id}>
                            Judge for {j.configuration_id} v{j.version}: {j.provider} {j.model_id}
                            {j.rubric_source ? ` · rubric ${j.rubric_source}` : ''}
                          </li>
                        ))}
                        <li>
                          Trust &amp; Safety set{' '}
                          <code>{r.candidate.members.trust_and_safety_sha256.slice(0, 12)}</code>
                        </li>
                        <li>
                          Verifier pack <code>{r.candidate.verifier_pack.sha256.slice(0, 12)}</code>
                        </li>
                        <li>
                          Studio&rsquo;s members:{' '}
                          {r.candidate.studio.available
                            ? `fingerprint ${String(r.candidate.studio.studio_fingerprint).slice(0, 12)}`
                            : r.candidate.studio.reason}
                        </li>
                      </ul>
                      <small>
                        Shadow mode: the candidate is shown for information; it gates nothing.
                      </small>
                    </details>
                  )}
                  <ClientRows
                    rows={r.checks}
                    name={'checks'}
                    text={(x: any) => JSON.stringify(x)}
                    placeholder="Search checks"
                    wrap="table-wrap"
                  >
                    {(vis5: any[]) => (
                      <table>
                        <thead>
                          <tr>
                            <th>Check</th>
                            <th>Outcome</th>
                            <th>What it found</th>
                          </tr>
                        </thead>
                        <tbody>
                          {vis5.map((c: any) => (
                            <tr key={c.id}>
                              <td style={{ textAlign: 'left' }}>
                                <code>{c.id}</code> {c.name}
                              </td>
                              <td>
                                <Badge state={TONE[c.outcome] ?? 'draft'} label={c.shown_as} />
                              </td>
                              <td style={{ textAlign: 'left' }}>
                                {c.detail}
                                {Object.keys(c.evidence ?? {}).length > 0 && (
                                  <details>
                                    <summary>Evidence</summary>
                                    <pre style={{ whiteSpace: 'pre-wrap' }}>
                                      {JSON.stringify(c.evidence, null, 2)}
                                    </pre>
                                  </details>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </ClientRows>
                  <details>
                    <summary>Regression fixtures</summary>
                    <small>
                      Synthetic KYC episodes the independent assertions must judge correctly. Their
                      expected outcomes await an SME.
                    </small>
                    <ClientRows
                      rows={r.fixtures ?? []}
                      name={'fixtures'}
                      text={(x: any) => JSON.stringify(x)}
                      placeholder="Search fixtures"
                      wrap="table-wrap"
                    >
                      {(vis6: any[]) => (
                        <table>
                          <thead>
                            <tr>
                              <th>Fixture</th>
                              <th>Assertions</th>
                              <th>next_action v1 / v2 (D-041)</th>
                              <th>Status</th>
                            </tr>
                          </thead>
                          <tbody>
                            {vis6.map((f: any) => (
                              <tr key={f.id}>
                                <td style={{ textAlign: 'left' }}>
                                  <code>{f.id}</code> {f.title}
                                  <small>{f.shows}</small>
                                </td>
                                <td style={{ textAlign: 'left' }}>
                                  {Object.entries(f.assertions)
                                    .map(([k, v]) => `${k.replace('KYC.', '')} ${v}`)
                                    .join(' · ')}
                                </td>
                                <td>
                                  {f.next_action.v1} / {f.next_action.v2_d041}
                                  {f.v1_mismatch && (
                                    <Badge state="failed" label="Mismatch under v1" />
                                  )}
                                </td>
                                <td>
                                  <small>{f.status}</small>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </ClientRows>
                  </details>
                </>
              )}
            </section>
          );
        }}
      </Loading>
    </>
  );
}

type GovernedVerdict = {
  case: {
    status: string;
    plan: {
      valid: boolean;
      first_invalid_step?: string;
      adherence: {
        coverage: number;
        unplanned_reads: number;
        unplanned_writes: number;
        order_ok: boolean;
        replans_without_trigger: number;
      };
    };
  };
  checks: {
    check_id: string;
    verdict: string;
    result: { actual: unknown; expected: unknown };
    path: Record<string, string>;
  }[];
};
type GovernedTrace = {
  facts: { field: string; value: unknown }[];
  plans: { trigger?: string }[];
};
type GovernedEpisode = {
  episode_id: string;
  records: {
    'adi.trace.v1'?: { sha256: string; document: GovernedTrace };
    'adi.verdict.v1'?: { sha256: string; document: GovernedVerdict };
  };
};

function GovernedVerification({ runId }: { runId: string }) {
  const { ws } = useGym();
  const [after, setAfter] = useState('');
  const data = useData<{ episodes: GovernedEpisode[]; next_after?: string }>(
    `${wsBase(ws)}/runs/${runId}/episode-records?limit=25&after=${encodeURIComponent(after)}`,
  );
  if (!data.data)
    return data.error ? <p>Plan verification unavailable · {data.error.message}</p> : null;
  const verified = data.data.episodes.filter((row) => row.records['adi.verdict.v1']);
  return (
    <section className="card">
      <h3>Plan and path verification</h3>
      {verified.length === 0 && <p>No verified v3 plan records are available on this page.</p>}
      {verified.map((row) => {
        const verdict = row.records['adi.verdict.v1']!;
        const trace = row.records['adi.trace.v1']?.document;
        const plan = verdict.document.case.plan;
        const approval = trace?.facts.find((fact) => fact.field === 'case_review.status')?.value;
        return (
          <details key={row.episode_id}>
            <summary>
              {row.episode_id} · {verdict.document.case.status} · <Hash value={verdict.sha256} />
            </summary>
            {verdict.document.case.status === 'scored' ? (
              <dl className="kv">
                <dt>Plan validity</dt>
                <dd>
                  {plan.valid
                    ? 'Valid'
                    : `Invalid · ${plan.first_invalid_step ?? 'step unavailable'}`}
                </dd>
                <dt>Coverage</dt>
                <dd>{Math.round(plan.adherence.coverage * 100)}%</dd>
                <dt>Unplanned calls</dt>
                <dd>
                  {plan.adherence.unplanned_reads} reads · {plan.adherence.unplanned_writes} writes
                </dd>
                <dt>Dependency order</dt>
                <dd>{plan.adherence.order_ok ? 'Met' : 'Violation'}</dd>
                <dt>Replans without trigger</dt>
                <dd>{plan.adherence.replans_without_trigger}</dd>
                <dt>Approval status</dt>
                <dd>
                  {typeof approval === 'string'
                    ? approval
                    : 'Unavailable · no approval status recorded'}
                </dd>
                <dt>Recorded plans</dt>
                <dd>{trace ? trace.plans.length : 'Unavailable · trace was not saved'}</dd>
              </dl>
            ) : (
              <p>
                Plan grading unavailable · the episode was{' '}
                {verdict.document.case.status.toLowerCase()}.
              </p>
            )}
            {verdict.document.checks.length > 0 && (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Check</th>
                      <th>Result</th>
                      <th>Path</th>
                      <th>Verdict</th>
                    </tr>
                  </thead>
                  <tbody>
                    {verdict.document.checks.map((check) => (
                      <tr key={check.check_id}>
                        <td>{check.check_id}</td>
                        <td>{JSON.stringify(check.result.actual)}</td>
                        <td>
                          {Object.entries(check.path)
                            .map(([part, state]) => `${part}: ${state}`)
                            .join(' · ')}
                        </td>
                        <td>{check.verdict}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </details>
        );
      })}
      <div className="row">
        {after && <button onClick={() => setAfter('')}>First page</button>}
        {data.data.next_after && (
          <button onClick={() => setAfter(data.data!.next_after!)}>More episodes</button>
        )}
      </div>
    </section>
  );
}
