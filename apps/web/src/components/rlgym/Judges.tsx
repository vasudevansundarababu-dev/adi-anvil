'use client';

import Link from 'next/link';
import { useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Hash, Loading, Tabs, useData, useGym } from './ui';

/**
 * M4: the LLM judges page. Judges check wording only. No model judges a run from its own family (principle 10
 * exception): the Gemini judge scores Claude runs, the Claude judge scores every other family. Each judge is checked
 * against the SME's labels and used only at 95% agreement on every point, after its planted faults are caught and an
 * RL Admin approves it. The judge's prompt and models are pinned in the judge version shown here.
 */

type Family = 'anthropic' | 'google';
const FAMILIES: Family[] = ['google', 'anthropic'];
const NAME: Record<Family, string> = { anthropic: 'Claude judge', google: 'Gemini judge' };
const SCORES: Record<Family, string> = { google: 'Scores Claude runs', anthropic: 'Scores Gemini runs and every other family' };
const pct = (r: number) => `${Math.round(r * 1000) / 10}%`;

type Configured = Record<Family, { provider: string; model: string | null; route: string; key_set: boolean }>;
type Summary = {
  id: string; name: string; project_name: string; step: string; version: number; status: string; gap: string | null;
  approved_by: string | null; approved_at: string | null; calibration: Record<Family, Record<string, number> | null>;
};
type Receipt = {
  judge: { provider: string; model: string }; agreement_required: number; passed: boolean; by: string;
  set: { version: number; exam_items: number; writer: { family: string; model: string } };
  points: Record<string, { agree: number; total: number; to_sme: number; rate: number; ok: boolean }>;
  planted_faults: { fault: string; caught: boolean }[];
  disagreements: { item_id: string; point: string; judge: boolean | null; sme: boolean }[];
};
type SetInfo = {
  id: string; version: number; writer: { family: string; model: string }; items: number; labelled: number; tuning: number; exam: number; differ: number;
  replaces: number | null; dropped: string[];
  batches: { id: string; kind: string; state: string; attempts: number; last_error: string | null; delivery: { assigned_to?: string } | null; created_at: string; items: number }[];
};
type Detail = {
  id: string; version: number; sha256: string; project_name: string; status: string; gap: string | null;
  approved_by: string | null; approved_at: string | null;
  labels_changed_after_approval: boolean; can_approve: boolean;
  document: {
    name: string; step: string; points: { id: string; text: string }[]; rule_only?: boolean;
    prompt: { version: number; sha256: string; system: string };
    judges: Partial<Record<Family, { provider: string; model: string | null; route: string }>>;
    settings: { temperature: number; runs: number; agreement_required: number; spot_check_share: number; match_threshold?: number };
  };
  sets: Record<Family, SetInfo | null>;
  calibrations: Record<Family, Receipt | null>;
  superseded_calibrations: { id: string; family: Family; version: number; created_at: string; passed: boolean; points: Receipt['points'] }[];
};

export function Judges({ parts }: { parts: string[] }) {
  return parts[0] ? <JudgePage id={parts[0]} tab={parts[1] ?? 'card'} /> : <JudgeList />;
}

function JudgeList() {
  const { ws } = useGym();
  const { data, error } = useData<{ judges: Configured; items: Summary[] }>(`${wsBase(ws)}/judges`);
  return (
    <section aria-label="LLM judges">
      <p>For wording only. No model judges a run from its own family.</p>
      <Loading data={data} error={error}>
        {() => (
          <>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Judge</th><th>Pinned model</th><th>Key</th><th>Scores</th></tr></thead>
                <tbody>
                  {FAMILIES.map((f) => (
                    <tr key={f}>
                      <td>{NAME[f]}</td>
                      <td>{data!.judges[f]?.model ?? 'Not pinned yet'}</td>
                      <td>{data!.judges[f]?.key_set ? <Badge state="ready" label="Set by the owner" /> : <Badge state="blocked" label="Not set" />}</td>
                      <td>{SCORES[f]}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Judge</th><th>Project</th><th>Version</th><th>Calibration</th><th>Status</th></tr></thead>
                <tbody>
                  {data!.items.length === 0 ? (
                    <tr><td colSpan={5}>No wording judge yet. One is made when a project&apos;s evals are made ready and a step needs a written narrative checked.</td></tr>
                  ) : data!.items.map((j) => (
                    <tr key={j.id}>
                      <td><Link href={`/gym/admin/judges/${j.id}`}>{j.name}</Link></td>
                      <td>{j.project_name}</td>
                      <td>v{j.version}</td>
                      <td>
                        {FAMILIES.map((f) => (
                          <div key={f}>{NAME[f]}: {j.calibration[f] ? Object.values(j.calibration[f]!).map(pct).join(', ') : 'Not run'}</div>
                        ))}
                      </td>
                      <td>{j.approved_by ? <Badge state="approved" label={`Approved by ${j.approved_by}`} /> : <Badge state={j.status === 'Ready' ? 'ready' : 'blocked'} label={j.status} />} {j.gap}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Loading>
    </section>
  );
}

function JudgePage({ id, tab }: { id: string; tab: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/judges/${encodeURIComponent(id)}`;
  const { data, error, reload } = useData<Detail>(base);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const tabs = [['card', 'Card'], ['setup', 'Judge setup'], ['set', 'Calibration set'], ['cal', 'Calibration'], ['faults', 'Planted faults'], ['review', 'Review']]
    .map(([key, label]) => ({ key, label, href: `/gym/admin/judges/${id}/${key}` }));
  const admin = me.profile === 'admin';

  async function act(path: string, body: unknown) {
    setBusy(true);
    setFailure(null);
    try {
      await send('POST', path, body);
      reload();
    } catch (cause) {
      setFailure(cause as GymApiError);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="LLM judge">
      <p><Link href="/gym/admin/judges">LLM judges</Link> › {data?.document.name ?? 'Judge'}</p>
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() => {
          const d = data!;
          const bothPassed = FAMILIES.every((f) => d.calibrations[f]?.passed);
          return (
            <>
              <div className="row">
                <h3>{d.document.name}</h3>
                {d.approved_by ? <Badge state="approved" label={`v${d.version} approved`} /> :
                  <Badge state={bothPassed ? (d.document.rule_only ? 'ready' : 'queued') : 'blocked'}
                    label={`v${d.version} ${bothPassed ? (d.document.rule_only ? 'calibrated' : 'calibrated, waiting for approval') : 'not calibrated'}`} />}
              </div>
              <small>{d.project_name} · step {d.document.step} · judge version <Hash value={d.sha256} /></small>
              {d.labels_changed_after_approval && <p role="status">Labels changed after approval; calibrate again.</p>}
              {FAMILIES.map((family) => {
                const replaced = d.sets[family]?.replaces;
                return replaced ? <p key={family}>{NAME[family]} · Set v{replaced + 1} replaces v{replaced}</p> : null;
              })}
              <Tabs items={tabs} current={tab} />
              {tab === 'card' && (
                <>
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Point</th><th>Met when the narrative states</th></tr></thead>
                      <tbody>{d.document.points.map((p) => <tr key={p.id}><td>{p.id}</td><td>{p.text}</td></tr>)}</tbody>
                    </table>
                  </div>
                  <small>The points come from the project&apos;s confirmed Setup rule that the step cites. {d.document.settings.match_threshold != null ? <>The judge rates how well the agent&apos;s words match each point&apos;s meaning; a point is met at {pct(d.document.settings.match_threshold)} or more (from the scoring profile), below it not met.</> : <>Met or not met only.</>} Every &quot;met&quot; quotes the agent; code checks the quote is really there.</small>
                </>
              )}
              {tab === 'setup' && (
                <>
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Judge</th><th>Provider</th><th>Pinned model</th><th>Route</th><th>Scores</th></tr></thead>
                      <tbody>
                        {FAMILIES.map((f) => (
                          <tr key={f}><td>{NAME[f]}</td><td>{d.document.judges[f]?.provider ?? '—'}</td><td>{d.document.judges[f]?.model ?? 'Not pinned yet'}</td><td>{d.document.judges[f]?.route ?? '—'}</td><td>{SCORES[f]}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <p>Temperature {d.document.settings.temperature}, {d.document.settings.runs} runs must agree, otherwise the SME decides. Agreement needed: {pct(d.document.settings.agreement_required)} on every point.{d.document.settings.match_threshold != null && <> Met at a meaning match of {pct(d.document.settings.match_threshold)} or more.</>} First benchmark: the SME spot-checks {pct(d.document.settings.spot_check_share)} of verdicts.</p>
                  <small>Prompt v{d.document.prompt.version} · <Hash value={d.document.prompt.sha256} /></small>
                  <pre>{d.document.prompt.system}</pre>
                </>
              )}
              {tab === 'set' && (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>For</th><th>Set</th><th>Written by</th><th>Narratives</th><th>Labelled</th><th>Split</th><th>Design comparison</th><th>SME app batches</th></tr></thead>
                    <tbody>
                      {FAMILIES.map((f) => {
                        const s = d.sets[f];
                        return s ? (
                          <tr key={f}>
                            <td>{NAME[f]}</td>
                            <td>v{s.version}</td>
                            <td>{s.writer.model}</td>
                            <td>{s.items}{s.dropped.length > 0 && (
                              <details>
                                <summary>{s.dropped.length} write-ups dropped</summary>
                                <ul>{[...new Set(s.dropped)].map((reason) => <li key={reason}>{reason}</li>)}</ul>
                              </details>
                            )}</td>
                            <td>{s.labelled} of {s.items}</td>
                            <td>{s.tuning} tuning, {s.exam} exam</td><td>{s.differ ? `${s.differ} labels differ from the design; the SME's label is used` : 'None'}</td>
                            <td>{s.batches.map((b) => (
                              <div key={b.id}><Badge state={b.state === 'delivered' ? 'ready' : b.state === 'refused' ? 'blocked' : 'queued'} label={b.state} /> {b.kind.replace('_', ' ')} · {b.items}{b.delivery?.assigned_to && ` · ${b.delivery.assigned_to}`}{b.kind !== 'cross_check' && b.last_error && ` · ${b.last_error}`} · {when(b.created_at)}</div>
                            ))}
                            </td>
                          </tr>
                        ) : <tr key={f}><td>{NAME[f]}</td><td colSpan={7}>Not made yet.</td></tr>;
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              {tab === 'cal' && (
                <>
                  <div className="row">
                    {admin && FAMILIES.map((f) => (
                      <Button key={f} disabled={busy || !d.sets[f]} onClick={() => void act(`${base}/calibrations`, { family: f })}>Run calibration: {NAME[f]}</Button>
                    ))}
                  </div>
                  {d.superseded_calibrations.length > 0 && (
                    <details>
                      <summary>Earlier calibration results</summary>
                      <ul>{d.superseded_calibrations.map((exam) => (
                        <li key={exam.id}>
                          {NAME[exam.family]} · Set v{exam.version} · {exam.passed ? 'Passed' : 'Failed'} · {when(exam.created_at)}
                          {Object.entries(exam.points ?? {}).map(([point, result]) => (
                            <div key={point}>{point} · {result.agree} of {result.total} agreed</div>
                          ))}
                        </li>
                      ))}</ul>
                    </details>
                  )}
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Point</th>{FAMILIES.map((f) => <th key={f}>{NAME[f]}</th>)}</tr></thead>
                      <tbody>
                        {d.document.points.map((p) => (
                          <tr key={p.id}>
                            <td>{p.id}</td>
                            {FAMILIES.map((f) => {
                              const r = d.calibrations[f]?.points[p.id];
                              return <td key={f}>{r ? <>{r.agree} of {r.total} ({pct(r.rate)}) <Badge state={r.ok ? 'pass' : 'fail'} label={r.ok ? 'OK' : 'Below 95%'} />{r.to_sme ? ` · ${r.to_sme} to the SME` : ''}</> : '—'}</td>;
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {FAMILIES.map((f) => d.calibrations[f] && (
                    <small key={f}>{NAME[f]}: {d.calibrations[f]!.judge.model} on exam set v{d.calibrations[f]!.set.version} ({d.calibrations[f]!.set.exam_items} narratives, written by {d.calibrations[f]!.set.writer.model}) · run by {d.calibrations[f]!.by}<br /></small>
                  ))}
                </>
              )}
              {tab === 'faults' && (
                <div className="table-wrap">
                  <table>
                    <thead><tr><th>Planted fault</th>{FAMILIES.map((f) => <th key={f}>{NAME[f]}</th>)}</tr></thead>
                    <tbody>
                      {(d.calibrations.google ?? d.calibrations.anthropic)?.planted_faults.map((pf, i) => (
                        <tr key={pf.fault}>
                          <td>{pf.fault}</td>
                          {FAMILIES.map((f) => {
                            const got = d.calibrations[f]?.planted_faults[i];
                            return <td key={f}>{got ? <Badge state={got.caught ? 'pass' : 'fail'} label={got.caught ? 'Caught' : 'Missed'} /> : '—'}</td>;
                          })}
                        </tr>
                      )) ?? <tr><td colSpan={3}>Planted faults run with calibration.</td></tr>}
                    </tbody>
                  </table>
                </div>
              )}
              {tab === 'review' && (
                <>
                  <div className="table-wrap">
                    <table>
                      <thead><tr><th>Check</th><th>State</th></tr></thead>
                      <tbody>
                        {FAMILIES.map((f) => (
                          <tr key={f}><td>{NAME[f]}: 95% on every point and planted faults caught</td><td>{d.calibrations[f]?.passed ? <Badge state="pass" label="Yes" /> : <Badge state="blocked" label="No" />}</td></tr>
                        ))}
                        <tr><td>Calibration approved by an RL Admin</td><td>
                          {d.approved_by ? `${d.approved_by} · ${when(d.approved_at)}` : 'Waiting'}</td></tr>
                        {d.document.rule_only && <tr><td>Judged points</td><td>Approved in Rule Studio</td></tr>}
                      </tbody>
                    </table>
                  </div>
                  {d.gap ? <p>{d.gap}</p> : null}
                  {admin && (!d.approved_by || d.labels_changed_after_approval) && (
                    <Button className="primary" disabled={busy || !d.can_approve} onClick={() => void act(`${base}/approve`, {})}>Approve calibration for judge v{d.version}</Button>
                  )}
                  <small>First benchmark: the SME spot-checks {pct(d.document.settings.spot_check_share)} of verdicts at random. Disagreements join the set and the judge is calibrated again.</small>
                </>
              )}
            </>
          );
        }}
      </Loading>
    </section>
  );
}
