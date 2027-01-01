'use client';

import { RuleNotebookLink } from './RuleNotebookLink';

import Link from 'next/link';
import { useEffect, useState } from 'react';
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
type Party = { id?: string; role?: string };
/** The trace grader's result for one step (A-589b): each rule's pinned result against the agent's own rule run. */
type TraceGrade = {
  result?: string; reason?: string;
  results?: { rule: string; party?: Party; expected: string; got: string | null; expected_row?: number | null;
    matched_row?: number | null; evaluation_id?: string }[];
  values?: { rule: string; fact: string; party?: Party; expected: unknown; given: unknown; right: boolean }[];
  rules_called?: Record<'right' | 'wrong' | 'missing' | 'extra', { rule: string; party?: Party }[]>;
  missing_items?: Record<'right' | 'missing' | 'extra', unknown[]>;
  episode_rules?: { rule: string; kind: string; status: string; right: boolean; party?: Party }[];
};
type StepRow = { step: string; name?: string; passed: boolean; reason: string; pending_judge?: boolean | string[];
  credit: number; available: number; items?: Item[];
  performed?: { rule: string; status: string }[];
  expected?: { finding: string; missing: Record<string, string[]> };
  actual?: { finding: string | null; asked_for?: unknown }; trace_grade?: TraceGrade };
type CaseIdentity = {
  run: { id: string; number: number }; case_id: string; case_kind: string; archived?: boolean;
};
type Graded = CaseIdentity & {
  plan_version: number;
  plan: { steps: { key: string; name?: string; outcome?: boolean }[] };
  result: { outcome: { solved: boolean; passed: boolean }; score: number | null; process: { credit: number; available: number };
    efficiency: Record<string, unknown>; judge_family: string | null; steps: StepRow[];
    judge_requests?: { step: string; points: { rule: string; point: string }[]; credit: number | null; undecided?: string[] }[];
    pending_judge?: string[]; rules_not_scored?: { rule: string; step: string; reason: string }[];
    fact_errors?: { fact: string; error: string }[] };
  trace?: Trace;
};
type Trace = {
  calls: { seq: number; step: string | null; operation: string; kind?: string; arguments?: unknown; state?: string | null;
    authorized?: boolean | null; effect?: string | null }[];
  rule_evaluations: { seq: number; evaluation_id: string; step: string; rule: string; inputs: unknown; result: string;
    matched_row: number; ms?: number }[];
  refused_rule_calls?: number;
};
const short = (value: unknown) => {
  const text = value === undefined || value === null ? '' : JSON.stringify(value);
  return text.length > 160 ? `${text.slice(0, 159)}…` : text;
};

const who = (p?: Party) => (p?.id ? `${p.role ?? 'party'} ${p.id}` : '—');
const text = (v: unknown) => (v === undefined || v === null ? '—' : typeof v === 'string' ? v : JSON.stringify(v));

/** One step's rule results from the trace grader: the pinned result (ZEN on the case's true facts) against what the
 *  agent's own rule run returned, the values it gave, the rules it called, and the record or action rules. */
function StepRules({ step, grade }: { step: string; grade: TraceGrade }) {
  const called = grade.rules_called;
  const calledRows = called ? (['right', 'wrong', 'missing', 'extra'] as const).flatMap((k) =>
    (called[k] ?? []).map((r, i) => ({ id: `${k}-${i}`, values: { rule: r.rule, party: who(r.party), call: k } }))) : [];
  return <>
    <Table title={`Rule results on step ${step}`} emptyText="No case rule is graded on this step."
      rows={(grade.results ?? []).map((r, i) => ({ id: `${r.rule}-${i}`, values: { rule: r.rule, party: who(r.party),
        expected: r.expected, got: r.got ?? 'not run', rows: `${r.expected_row ?? '—'} / ${r.matched_row ?? '—'}`,
        match: r.got === r.expected ? 'Match' : 'Miss' } }))}
      columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'party', label: 'Party' },
        { id: 'expected', label: 'Pinned result (ZEN)' }, { id: 'got', label: "Agent's rule run" },
        { id: 'rows', label: 'Row expected / matched' }, { id: 'match', label: '' }]}
      filters={[{ columnId: 'match', label: 'Result', options: ['Match', 'Miss'] }]}
      draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} />
        : column.id === 'match' ? <StatusPill look={row.values.match === 'Match' ? 'good' : 'problem'}>
          {String(row.values.match)}</StatusPill> : undefined} />
    {(grade.values?.length ?? 0) > 0 && <Table title={`Values given on step ${step}`} emptyText="No values."
      rows={(grade.values ?? []).map((v, i) => ({ id: `${v.rule}-${v.fact}-${i}`, values: { rule: v.rule, fact: v.fact,
        expected: text(v.expected), given: text(v.given), right: v.right ? 'Right' : 'Wrong' } }))}
      columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'fact', label: 'Fact', searchable: true },
        { id: 'expected', label: "Case's value" }, { id: 'given', label: 'Agent gave' }, { id: 'right', label: '' }]}
      filters={[{ columnId: 'right', label: 'Value', options: ['Right', 'Wrong'] }]} />}
    {calledRows.length > 0 && <Table title={`Rules called on step ${step}`} emptyText="No rule call."
      rows={calledRows} columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'party', label: 'Party' },
        { id: 'call', label: 'Call' }]} filters={[{ columnId: 'call', label: 'Call', options: ['right', 'wrong', 'missing', 'extra'] }]} />}
    {(grade.episode_rules?.length ?? 0) > 0 && <Table title={`Record and action rules on step ${step}`} emptyText="None."
      rows={(grade.episode_rules ?? []).map((r, i) => ({ id: `${r.rule}-${i}`, values: { rule: r.rule, kind: r.kind,
        status: r.status, party: who(r.party) } }))}
      columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'kind', label: 'Graded on' },
        { id: 'status', label: 'Result' }, { id: 'party', label: 'Party' }]}
      draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} />
        : column.id === 'status' ? pill(String(row.values.status)) : undefined} />}
  </>;
}

/** The agent's own record: each tool call in order, and each rule it asked ZEN to evaluate with the row that matched. */
function TraceTables({ trace }: { trace: Trace }) {
  return <section aria-label="Trace">
    <h4>Trace</h4>
    <p>The agent's own record of this case, from the sealed transcript: {trace.calls.length} tool calls and
      {' '}{trace.rule_evaluations.length} rule evaluations{trace.refused_rule_calls ? `; ${trace.refused_rule_calls} rule `
        + 'calls refused' : ''}.</p>
    <Table title="Tool calls" emptyText="No tool call was recorded."
      rows={trace.calls.map((c) => ({ id: String(c.seq), values: { seq: String(c.seq), step: c.step ?? '—',
        operation: c.operation, effect: c.effect ?? c.kind ?? '', state: c.state ?? '—',
        authorized: c.authorized === false ? 'No' : 'Yes', arguments: short(c.arguments) } }))}
      columns={[{ id: 'seq', label: '#' }, { id: 'step', label: 'Step', searchable: true },
        { id: 'operation', label: 'Operation', searchable: true }, { id: 'effect', label: 'Effect' },
        { id: 'state', label: 'Environment answer' }, { id: 'authorized', label: 'Authorized' },
        { id: 'arguments', label: 'Arguments', searchable: true }]} />
    <Table title="Rule evaluations (ZEN)" emptyText="The agent asked for no rule evaluation."
      rows={trace.rule_evaluations.map((r) => ({ id: r.evaluation_id, values: { seq: String(r.seq), step: r.step,
        rule: r.rule, result: r.result, row: String(r.matched_row), inputs: short(r.inputs) } }))}
      columns={[{ id: 'seq', label: '#' }, { id: 'step', label: 'Step', searchable: true },
        { id: 'rule', label: 'Rule', searchable: true }, { id: 'result', label: 'Result' },
        { id: 'row', label: 'Decision-table row' }, { id: 'inputs', label: 'Inputs', searchable: true }]}
      draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} />
        : column.id === 'result' ? pill(String(row.values.result)) : undefined} />
  </section>;
}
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

export function GradedCases({ run, live = false }: { run: string; live?: boolean }) {
  const { ws } = useGym();
  const data = useData<{ library_graded: boolean; cases: { id: string; case_id: string; case_kind: string; attempt: number; state: string }[];
    judged_points_waiting?: number; sme_batches?: { id: string; state: string; items: number; decided: number }[]; can_send?: boolean }>(
    `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}/zen-cases`);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const { reload } = data;
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [live, reload]);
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
      const missing = Object.entries(decision?.expected?.missing ?? {});
      const done = g.result.steps.flatMap((s) => s.performed ?? s.trace_grade?.episode_rules?.map((r) => ({
        rule: r.rule, status: r.status })) ?? []);
      const judged = g.result.judge_requests ?? [];
      const asks = g.result.steps.flatMap((s) => (s.trace_grade?.missing_items?.missing ?? []).map((m) => ({ step: s.step,
        text: typeof m === 'string' ? m : JSON.stringify(m) })));
      const notScored = g.result.rules_not_scored ?? [];
      return <>
        <Link href={`/gym/suite-runs/${g.run.id}`}>← Back to run {g.run.number}</Link>
        <h3>Graded run {g.run.number} · {g.case_id} ({g.case_kind})</h3>
        {g.archived && <Message kind="information" title="Archived · made before this version" />}
        <p>Runs → run → case. The grader's result comes from the bank's rules in ZEN on this case's facts; nobody wrote the
          answer. Eval plan v{g.plan_version}, as the run's suite pinned it.</p>
        <Message kind={g.result.outcome.passed ? 'information' : 'error'}
          title={g.result.score === null || (g.result.pending_judge?.length ?? 0) > 0
            ? `Waiting for the judge · decision ${g.result.outcome.solved ? 'right' : 'wrong'} · no score until the case is complete`
            : `${g.result.outcome.passed ? 'Passes' : 'Fails'} · decision ${g.result.outcome.solved ? 'right' : 'wrong'} · score ${g.result.score.toFixed(2)}`}>
          {decision?.expected ? <>
            <p>Expected decision: <b>{decision.expected.finding ?? '—'}</b>
              {missing.length ? <> · {missing.length} items to ask for (listed below)</> : null}</p>
            <p>Agent's decision: <b>{decision.actual?.finding ?? 'not recorded'}</b></p>
          </> : <p>Outcome step {outcome?.key}. {outcome?.name}: {decision ? (decision.passed ? 'passed' : 'failed') : '—'}.
            The decision is graded through the rules it rests on (right rules, right values).</p>}
          {g.result.process && <p>Process: {g.result.process.credit} of {g.result.process.available}.</p>}
          <p>Record and actions: {done.filter((d) => d.status === 'satisfied').length} of {done.length} applicable rules met.</p>
          <p>Efficiency (beside the score, never changing it): {efficiencyText(g.result.efficiency)}.</p>
          {judged.length > 0 && <p>Judged parts, scored by the {g.result.judge_family ?? 'other-family'} judge (never
            the agent's own family): {judged.map((r) => `step ${r.step} ${r.credit === null ? 'pending the judge'
              : `${Math.round(r.credit * 100)}%`}`).join('; ')}.</p>}
          {(g.result.pending_judge?.length ?? 0) > 0 && <p>Pending the judge: step {g.result.pending_judge?.join(', ')}. The other
            parts are scored; the grading is completed when the judge decides.</p>}
          {notScored.length > 0 && <p>Not scored: {notScored.map((r) => `${r.rule} (step ${r.step}: ${r.reason})`).join('; ')}.</p>}
        </Message>
        {!!g.result.fact_errors?.length && <Message kind="warning" title="Facts that could not be evaluated">
          <ul>{[...new Map(g.result.fact_errors.map((e) => [`${e.fact}\u0000${e.error}`, e])).entries()]
            .map(([key, { fact, error }]) => <li key={key}><b>{fact}</b> · {error}</li>)}</ul>
        </Message>}
        {missing.length > 0 && <Table title="Items the agent must ask for" emptyText="Nothing is missing."
          rows={missing.map(([rule, facts]) => ({ id: rule, values: { rule, facts: facts.join(', ') || 'the item' } }))}
          columns={[{ id: 'rule', label: 'Rule that requires it', searchable: true }, { id: 'facts', label: 'Not in the case', searchable: true }]}
          draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={String(row.values.rule)} /> : undefined} />}
        {asks.length > 0 && <Table title="Items the agent should have asked for" emptyText="Nothing is missing."
          rows={asks.map((a, i) => ({ id: String(i), values: { step: a.step, item: a.text } }))}
          columns={[{ id: 'step', label: 'Step' }, { id: 'item', label: 'Item', searchable: true }]} />}
        {g.result.steps.map((s) => <section key={s.step} aria-label={`Step ${s.step}`}>
          <h4>{s.step}. {names[s.step] ?? s.name} · {s.pending_judge && (s.pending_judge === true
            || (Array.isArray(s.pending_judge) && s.pending_judge.length)) ? 'waiting for the judge'
            : s.passed ? 'passed' : 'failed'} · credit {s.credit} of {s.available}</h4>
          {s.pending_judge === true && <p>{(() => {
            const r = judged.find((x) => x.step === s.step);
            return r?.undecided?.length
              ? `The judge's runs disagree on ${r.undecided.join(', ')}: the project's SME reviewer decides it in Authoring (sent from the run as an SME review); the case is then completed.`
              : 'The judge has not answered yet; the case is completed when it does.';
          })()}</p>}
          {s.expected ? <p>Finding: expected {s.expected.finding}, agent {s.actual?.finding ?? 'not recorded'}.
            {!s.passed && s.reason ? ` Why it failed: ${s.reason.charAt(0).toUpperCase()}${s.reason.slice(1)}.` : ''}</p>
            : s.reason ? <p>{s.passed ? 'Grader: ' : 'Why it failed: '}{s.reason.charAt(0).toUpperCase()}{s.reason.slice(1)}.</p> : null}
          {s.trace_grade ? <StepRules step={s.step} grade={s.trace_grade} />
            : (s.items?.length ?? 0) + (s.performed?.length ?? 0) > 0 && <Table title={`Rules on step ${s.step}`} emptyText="No rules apply."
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
        {g.trace && <TraceTables trace={g.trace} />}
      </>;
    }}</Loading>
  </main>;
}
