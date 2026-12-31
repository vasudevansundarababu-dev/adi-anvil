'use client';

import { RuleNotebookLink } from './RuleNotebookLink';

import Link from 'next/link';
import { useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { StatusPill, type StatusLook } from '../../../vendor/screen-parts/src/widgets/status-pill';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { GymApiError, send, wsBase } from './api';
import { Failure, Loading, useData, useGym } from './ui';

/** Runs → run → case: the grader's result per step and rule beside the agent's record, the expected decision with the
 * items to ask for, and the record and action score. SME review opens this page. Nobody wrote the answer: it comes
 * from the bank's rules run in ZEN on the case's facts. */

type Item = { rule: string; expected: string; agent: string; match: boolean; facts: string[] };
type StepRow = { step: string; passed: boolean; reason: string; pending_judge?: boolean; credit: number; available: number; items?: Item[];
  performed?: { rule: string; status: string }[];
  expected: { finding: string; missing: Record<string, string[]> };
  actual: { finding: string | null; asked_for?: unknown } };
type CaseIdentity = {
  run: { id: string; number: number }; case_id: string; case_kind: string; archived?: boolean;
};
type Graded = CaseIdentity & {
  plan_version: number;
  plan: { steps: { key: string; name?: string; outcome?: boolean }[] };
  result: { outcome: { solved: boolean; passed: boolean }; score: number | null; process: { credit: number; available: number };
    efficiency: Record<string, unknown>; judge_family: string | null; steps: StepRow[];
    judge_requests: { step: string; points: { rule: string; point: string }[]; credit: number | null; undecided?: string[] }[];
    pending_judge?: string[] };
};
const LOOK: Record<string, StatusLook> = { satisfied: 'good', not_satisfied: 'problem', missing_information: 'attention',
  not_applicable: 'neutral' };
const pill = (status: string) => <StatusPill look={LOOK[status] ?? 'neutral'}>{status.replace(/_/g, ' ')}</StatusPill>;

function efficiencyText(e: Record<string, unknown> | undefined) {
  if (!e) return 'not reported';
  const n = (k: string) => (typeof e[k] === 'number' ? (e[k] as number) : null);
  const parts = [
    n('tool_calls') !== null ? `${n('tool_calls')} tool calls` : null,
    n('tokens_in') !== null ? `${n('tokens_in')!.toLocaleString()} tokens in, ${(n('tokens_out') ?? 0).toLocaleString()} out` : null,
    n('time_ms') !== null ? `${Math.round(n('time_ms')! / 1000)} s` : null,
    n('cost_usd') !== null ? `$${n('cost_usd')!.toFixed(2)}` : null,
  ].filter(Boolean);
  return parts.length ? parts.join(' · ') : 'not reported';
}

export function GradedCases({ run }: { run: string }) {
  const { ws } = useGym();
  const data = useData<{ library_graded: boolean; cases: { id: string; case_id: string; case_kind: string; attempt: number; state: string }[];
    judged_points_waiting?: number; sme_batches?: { id: string; state: string; items: number; decided: number }[]; can_send?: boolean }>(
    `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}/zen-cases`);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  return <Loading data={data.data} error={data.error}>{() => data.data?.library_graded ? <section>
    <h4>Cases graded from the bank's rules</h4>
    <Failure error={failure} />
    {(data.data.judged_points_waiting ?? 0) > 0 && <Message kind="warning"
      title={`${data.data.judged_points_waiting} judged point(s) the LLM judge could not decide wait for the project's SME reviewer. Those cases are not counted until the SME decides, in Authoring.`}>
      {data.data.can_send && <div className="actions"><Button look="main" disabled={busy} onClick={async () => {
        setBusy(true); setFailure(null);
        try { await send('POST', `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}/judged-points/sme-review`, {}); data.reload(); }
        catch (error) { setFailure(error as GymApiError); }
        finally { setBusy(false); }
      }}>Send judge disagreements to the SME</Button></div>}
    </Message>}
    {(data.data.sme_batches ?? []).map((b) => <p key={b.id}>SME review {b.id}: {b.decided} of {b.items} judged points decided ({b.state.replace(/_/g, ' ')}).</p>)}
    <ul>{data.data.cases.map((c) => <li key={c.id}>
      <Link href={`/gym/suite-runs/${run}/episodes/${c.id}`}>{c.case_id} · {c.case_kind} · attempt {c.attempt}</Link> ({c.state})
    </li>)}</ul>
  </section> : null}</Loading>;
}

export function GradedCase({ run, episode }: { run: string; episode: string }) {
  const { ws } = useGym();
  const data = useData<Graded | CaseIdentity>(`${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}/episodes/${encodeURIComponent(episode)}/zen-grading`);
  return <main aria-label="Graded case">
    <Loading data={data.data} error={data.error}>{() => {
      const g = data.data;
      if (!g) return null;
      if (!('result' in g)) return <Message kind="information" title="Archived · made before this version">
        {g.case_id} · {g.case_kind}
      </Message>;
      const names = Object.fromEntries(g.plan.steps.map((s) => [String(s.key), s.name ?? '']));
      const outcome = g.plan.steps.find((s) => s.outcome);
      const decision = g.result.steps.find((s) => s.step === String(outcome?.key));
      const missing = Object.entries(decision?.expected.missing ?? {});
      const done = g.result.steps.flatMap((s) => s.performed ?? []);
      return <>
        <h3>Graded run {g.run.number} · {g.case_id} ({g.case_kind})</h3>
        {g.archived && <Message kind="information" title="Archived · made before this version" />}
        <p>Runs → run → case. The grader's result comes from the bank's rules in ZEN on this case's facts; nobody wrote the
          answer. Eval plan v{g.plan_version}, as the run's suite pinned it.</p>
        <Message kind={g.result.outcome.passed ? 'information' : 'error'}
          title={g.result.score === null || (g.result.pending_judge?.length ?? 0) > 0
            ? `Waiting for the judge · decision ${g.result.outcome.solved ? 'right' : 'wrong'} · no score until the case is complete`
            : `${g.result.outcome.passed ? 'Passes' : 'Fails'} · decision ${g.result.outcome.solved ? 'right' : 'wrong'} · score ${g.result.score.toFixed(2)}`}>
          <p>Expected decision: <b>{decision?.expected.finding ?? '—'}</b>
            {missing.length ? <> · {missing.length} items to ask for (listed below)</> : null}</p>
          <p>Agent's decision: <b>{decision?.actual.finding ?? 'not recorded'}</b></p>
          <p>Record and actions: {done.filter((d) => d.status === 'satisfied').length} of {done.length} applicable rules met.</p>
          <p>Efficiency (beside the score, never changing it): {efficiencyText(g.result.efficiency)}.</p>
          {g.result.judge_requests.length > 0 && <p>Judged parts, scored by the {g.result.judge_family ?? 'other-family'} judge (never
            the agent's own family): {g.result.judge_requests.map((r) => `step ${r.step} ${r.credit === null ? 'pending the judge'
              : `${Math.round(r.credit * 100)}%`}`).join('; ')}.</p>}
          {(g.result.pending_judge?.length ?? 0) > 0 && <p>Pending the judge: step {g.result.pending_judge?.join(', ')}. The other
            parts are scored; the grading is completed when the judge decides.</p>}
        </Message>
        {missing.length > 0 && <Table title="Items the agent must ask for" emptyText="Nothing is missing."
          rows={missing.map(([rule, facts]) => ({ id: rule, values: { rule, facts: facts.join(', ') || 'the item' } }))}
          columns={[{ id: 'rule', label: 'Rule that requires it', searchable: true }, { id: 'facts', label: 'Not in the case', searchable: true }]}
          draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} /> : undefined} />}
        {g.result.steps.map((s) => <section key={s.step} aria-label={`Step ${s.step}`}>
          <h4>{s.step}. {names[s.step]} · {s.pending_judge ? 'waiting for the judge' : s.passed ? 'passed' : 'failed'}</h4>
          {s.pending_judge && <p>{(() => {
            const r = g.result.judge_requests.find((x) => x.step === s.step);
            return r?.undecided?.length
              ? `The judge's runs disagree on ${r.undecided.join(', ')}: the project's SME reviewer decides it in Authoring (sent from the run as an SME review); the case is then completed.`
              : 'The judge has not answered yet; the case is completed when it does.';
          })()}</p>}
          <p>Finding: expected {s.expected.finding}, agent {s.actual.finding ?? 'not recorded'}.
            {!s.passed && s.reason ? ` Why it failed: ${s.reason.charAt(0).toUpperCase()}${s.reason.slice(1)}.` : ''}</p>
          {(s.items?.length ?? 0) + (s.performed?.length ?? 0) > 0 && <Table title={`Rules on step ${s.step}`} emptyText="No rules apply."
            rows={[...(s.items ?? []).map((i) => ({ id: i.rule, values: { rule: i.rule, on: 'case data', grader: i.expected,
              agent: i.agent.replace(/_/g, ' '), match: i.match ? 'Match' : 'Miss' } })),
            ...(s.performed ?? []).map((p) => ({ id: `${p.rule}-done`, values: { rule: p.rule, on: "agent's record or actions",
              grader: p.status, agent: p.status === 'satisfied' ? 'done' : 'not done', match: p.status === 'satisfied' ? 'Match' : 'Miss' } }))]}
            columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'on', label: 'Graded on' },
              { id: 'grader', label: 'Grader (ZEN)' }, { id: 'agent', label: 'Agent recorded' }, { id: 'match', label: '' }]}
            filters={[{ columnId: 'match', label: 'Result', options: ['Match', 'Miss'] }]}
            draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} />
              : column.id === 'grader' ? pill(String(row.values.grader))
              : column.id === 'match' ? <StatusPill look={row.values.match === 'Match' ? 'good' : 'problem'}>{String(row.values.match)}</StatusPill> : undefined} />}
        </section>)}
      </>;
    }}</Loading>
  </main>;
}
