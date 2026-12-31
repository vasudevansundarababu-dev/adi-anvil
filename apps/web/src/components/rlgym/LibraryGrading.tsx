'use client';

import { useState } from 'react';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { LongTextBox, NumberBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { JudgementControl, isJudged, type Judgement } from '../../../vendor/screen-parts/src/widgets/judgement';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { StatusPill, type StatusLook } from '../../../vendor/screen-parts/src/widgets/status-pill';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { RuleNotebookLink } from './RuleNotebookLink';
import { GymApiError, send, wsBase } from './api';
import { Failure, Loading, useData, useGym } from './ui';

type ScalarFactValue = string | number | boolean;
type FactValue = ScalarFactValue | ScalarFactValue[] | { from: string; to: string };
type ExportRequest = { task_id: string | null; situation: number | null; facts: { fact: string; value: FactValue }[];
  cases: number; problems?: string[]; sent?: boolean };
type ScenarioFact = { id: string; type: string; label: string | null; allowed_values: ScalarFactValue[] | null;
  cardinality?: 'one' | 'many' | null };
type CoverageLine = { rule: string; row: number; status: string; when: string[]; cases: Record<string, number>; total: number };
type CheckReceipt = {
  dataset_version_id: string; case_kinds: string[]; plan_version: number;
  solvability: { cases: { case_id: string; case_kind: string; outcome: string; missing_facts: string[];
    fact_errors?: { fact: string; error: string }[] }[];
    outcomes: Record<string, number>; unmapped: string[]; scorable: number };
  deciding_rule_coverage?: { rule: string; passing: number; failing_or_missing: number }[];
  coverage: CoverageLine[]; rule_coverage: { rule: string; kind: string; cases: number; rows_reached: number; rows: number }[];
  data_request: { rule: string; row: number; need: string }[];
  constant_answer: { limit: number; blocked: boolean; reason: string | null;
    answers: { answer: string; passed: number; decision_right: number; share?: number; mean_score: number; cases: number }[] };
};
type Status = {
  rule_status?: { received: number; executed: number; failures: { rule: string; reason: string }[] };
  steps?: { key: string; name?: string; judged: number }[];
  plan_version?: number;
  scenario_facts?: ScenarioFact[];
  case_kinds?: string[];
  blockers?: { name: string; gap: string }[];
  checks?: CheckReceipt | null;
  checks_stale?: boolean;
  datasets?: { id: string; version: number; cases: number }[];
  constant_answer_limit?: number;
  constant_answer_limit_note?: string;
  export_requests?: ExportRequest[];
};
type ViewProps = { s: Status; admin: boolean; busy: boolean; act: (action: string, body: unknown) => Promise<unknown> };

export function LibraryGrading({ project, view }: { project: string; view: 'rules' | 'data' | 'calibration' }) {
  const { ws, me } = useGym();
  const path = `${wsBase(ws)}/projects/${encodeURIComponent(project)}/zen-grading`;
  const admin = me.profile === 'admin';
  const status = useData<Status>(admin || me.profile === 'rl_engineer' ? path : null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [calibration, setCalibration] = useState<{ step: string; status: string; gap?: string }[] | null>(null);

  async function act(action: string, body: unknown) {
    setBusy(true);
    setFailure(null);
    try {
      const result = await send('POST', `${path}/${action}`, body);
      status.reload();
      return result;
    } catch (error) {
      setFailure(error as GymApiError);
      return null;
    } finally {
      setBusy(false);
    }
  }

  if (!admin && me.profile !== 'rl_engineer') return null;
  return <section>
    <Failure error={failure} />
    <Loading data={status.data} error={status.error}>{() => {
      const s = status.data!;
      if (view === 'rules') {
        const { received, executed, failures } = s.rule_status ?? { received: 0, executed: 0, failures: [] };
        return <>
          <p role="status">{received} rules received, {executed} compiled and executed, {failures.length} failed</p>
          {failures.length > 0 && <ul>{failures.map(({ rule, reason }) =>
            <li key={rule}><RuleNotebookLink rule={rule} /> · {reason}</li>)}</ul>}
        </>;
      }
      if (view === 'calibration') {
        if (!admin || !s.steps?.some((step) => step.judged > 0)) return null;
        return <section>
          <h4>Judge calibration</h4>
          <Button disabled={busy || !!s.blockers?.length} onClick={async () => {
            const result = await act('prepare-calibration', {}) as { work?: typeof calibration } | null;
            if (result?.work) setCalibration(result.work);
          }}>Prepare judge calibration</Button>
          {!!calibration?.length && <ul>{calibration.map((step) =>
            <li key={step.step}>{step.step} · {step.status} {step.gap}</li>)}</ul>}
        </section>;
      }
      return <>
        {!!s.blockers?.length && <Message kind="warning" title="Rules need work">
          <ul>{s.blockers.map((blocker, i) => <li key={i}>{blocker.gap}</li>)}</ul>
        </Message>}
        <SolvabilityView s={s} admin={admin} busy={busy} act={act} />
        {admin && !!s.steps?.length && <SendBackForm s={s} busy={busy} act={act} />}
      </>;
    }}</Loading>
  </section>;
}

function SendBackForm({ s, busy, act }: Pick<ViewProps, 's' | 'busy' | 'act'>) {
  const [step, setStep] = useState('');
  const [part, setPart] = useState('finding_values');
  const [reason, setReason] = useState('');
  return <section>
    <h4>Send back to Setup</h4>
    <PickList id="setup-step" label="Step" value={step} onChange={setStep}
      choices={(s.steps ?? []).map((value) => ({ value: value.key, label: value.name ?? value.key }))} />
    <PickList id="setup-part" label="What needs correction" value={part} onChange={setPart}
      choices={[{ value: 'finding_values', label: 'Finding values' }, { value: 'meaning', label: 'Meaning' },
        { value: 'values', label: 'Named values' }, { value: 'sop', label: 'SOP' }]} />
    <LongTextBox id="setup-reason" label="Reason" value={reason} onChange={setReason} limit={4000} />
    <Button disabled={busy || !step || !reason.trim()} onClick={async () => {
      if (await act('send-back', { reason, items: [{ step_key: step, part }] })) setReason('');
    }}>Send back to Setup</Button>
  </section>;
}

type Proposed = { fact: string; label: string; value: FactValue; quote: string };
type Situation = { facts: { fact: string; value: FactValue }[]; cases: number; case_kind: string; scenario_id?: string;
  source?: 'authoring'; task_id?: string | null };

function ValueControl({ id, fact, value, onChange }: { id: string; fact?: ScenarioFact; value: FactValue;
  onChange: (v: ScalarFactValue) => void }) {
  if (!fact) return null;
  const selected = Array.isArray(value) ? value[0] : typeof value === 'object' ? value.from : value;
  if (fact.type === 'boolean') return <PickList id={id} label="Value" value={selected === true ? 'yes' : selected === false ? 'no' : ''}
    onChange={(v) => onChange(v === 'yes')} choices={[{ value: 'yes', label: 'yes' }, { value: 'no', label: 'no' }]} />;
  if (fact.type === 'number') return <NumberBox id={id} label="Value" value={String(selected ?? '')} onChange={(v) => onChange(Number(v))} />;
  if (fact.allowed_values?.length) return <PickList id={id} label="Value" value={String(selected ?? '')} onChange={onChange}
    choices={fact.allowed_values.map((v) => ({ value: String(v), label: String(v).replace(/_/g, ' ') }))} />;
  return <TextBox id={id} label="Value" value={String(selected ?? '')} onChange={onChange} />;
}

function SolvabilityView({ s, admin, busy, act }: ViewProps) {
  const [dataset, setDataset] = useState('');
  const [text, setText] = useState('');
  const [proposal, setProposal] = useState<{ id?: string; facts: Proposed[]; outside: { quote: string; why: string }[]; model?: { model?: string; route?: string } } | null>(null);
  const [judged, setJudged] = useState<Record<number, Judgement>>({});
  const [values, setValues] = useState<Record<number, string | number | boolean>>({});
  const [situations, setSituations] = useState<Situation[]>([]);
  const [kind, setKind] = useState('');
  const [cases, setCases] = useState('3');
  const facts = s.scenario_facts ?? [];
  const byId = Object.fromEntries(facts.map((f) => [f.id, f]));
  const check = s.checks;
  const kinds = s.case_kinds ?? check?.case_kinds ?? [];
  const allJudged = proposal && proposal.facts.every((_, i) => isJudged(judged[i] ?? { choice: '', reason: '' },
    { replacementGiven: values[i] !== undefined }));
  return <>
    {admin && <>
      <PickList id="dataset" label="Dataset version" value={dataset} onChange={setDataset}
        help="A saved dataset version (Data Studio) to run every rule on."
        choices={(s.datasets ?? []).map((d) => ({ value: d.id, label: `Version ${d.version} · ${d.cases} cases` }))} />
      <p>Constant-answer limit: {Math.round((s.constant_answer_limit ?? 0.5) * 100)}%. {s.constant_answer_limit_note ?? ''}</p>
      <div className="actions"><Button look="main" disabled={busy || !dataset || !!s.blockers?.length}
        onClick={() => act('checks', { dataset_version_id: dataset })}>
        Make dataset ready</Button></div>
    </>}
    {check && <>
      {s.checks_stale && <Message kind="warning" title={`These results ran on eval plan v${check.plan_version}; the plan is now v${s.plan_version}. Run the checks again before making a suite.`} />}
      <Message kind={check.constant_answer.blocked ? 'error' : 'information'}
        title={check.constant_answer.blocked ? `Suite blocked: ${check.constant_answer.reason}`
          : `Constant-answer check passed: no single decision is right on more than ${Math.round(check.constant_answer.limit * 100)}% of cases. ${check.solvability.scorable} of ${check.solvability.cases.length} cases fully scorable. Eval plan v${check.plan_version}.`} />
      <Table title="Constant answers" emptyText="No outcome values."
        rows={check.constant_answer.answers.map((a) => ({ id: a.answer, values: { answer: a.answer,
          right: `${a.decision_right} / ${a.cases} (${Math.round((a.share ?? a.decision_right / (a.cases || 1)) * 100)}%)`,
          passed: `${a.passed} / ${a.cases}`, score: a.mean_score.toFixed(2) } }))}
        columns={[{ id: 'answer', label: 'Always decides' }, { id: 'right', label: 'Decision right (the check)' },
          { id: 'passed', label: 'Cases passed in full (information)' }, { id: 'score', label: 'Mean score (information)', number: true }]}
        note="A suite is blocked when one decision is right on more than the limit of its cases: the data is too uniform." />
      <Table title="Deciding rule coverage" emptyText="Run the dataset check to verify coverage."
        rows={(check.deciding_rule_coverage ?? []).map((r) => ({ id: r.rule, values: {
          rule: r.rule, passing: r.passing, failing: r.failing_or_missing,
          coverage: r.passing && r.failing_or_missing ? 'Complete' : 'Needs cases',
        } }))}
        columns={[{ id: 'rule', label: 'Rule', searchable: true },
          { id: 'passing', label: 'Passing cases', number: true },
          { id: 'failing', label: 'Failing or missing cases', number: true },
          { id: 'coverage', label: 'Coverage' }]}
        draw={(row, column) => column.id === 'rule' ? <RuleNotebookLink rule={row.id} /> : undefined} />
      <Table title="Cases" emptyText="No cases."
        rows={check.solvability.cases.map((c) => ({ id: c.case_id, values: { case_id: c.case_id, kind: c.case_kind ?? '',
          outcome: c.outcome ?? '', missing: c.missing_facts.join(', ') || '—',
          errors: (c.fact_errors ?? []).map((e) => `${e.fact}: ${e.error}`).join('; ') || '—' } }))}
        columns={[{ id: 'case_id', label: 'Case', searchable: true }, { id: 'kind', label: 'Case kind' },
          { id: 'outcome', label: 'Right answer (from the rules)' }, { id: 'missing', label: 'Not provided: the agent must ask for' },
          { id: 'errors', label: 'Facts that could not be worked out' }]} />
    </>}
    <h4>Describe a scenario</h4>
    <p>Write the situation in your own words. The in-app model turns it into facts from the case model, using only the
      facts and values the model allows. You judge each fact; only what you accept is kept. You never give the answer.
      Your wording stays here as a record; only the facts, values and number of cases go to Data Studio.</p>
    {admin && <>
      <LongTextBox id="scenario" label="Scenario" value={text} onChange={setText} limit={2000}
        example="An applicant applies online and gives only one of the identity documents the bank accepts." />
      <div className="actions"><Button disabled={busy || !text.trim()} onClick={async () => {
        const out = await act('describe-scenario', { text }) as typeof proposal;
        if (out) { setProposal(out); setJudged({}); setValues({}); }
      }}>Convert to facts</Button></div>
    </>}
    {proposal && <>
      <p>Proposed by {proposal.model?.model ?? 'the in-app model'}{proposal.model?.route === 'mock' ? ' (a local mock, not a real model)' : ''}. Judge each fact.</p>
      {proposal.facts.length === 0 && <Message kind="information" title="No case-model facts recognised. Name documents, the account type or the channel, or build the situation by hand." />}
      {proposal.facts.map((p, i) => <JudgementControl key={`${p.fact}-${i}`} id={`scenario-${i}`} what={p.label}
        value={valueText(values[i] ?? p.value)} source={`From your words: “${p.quote}”`} proposed
        judgement={judged[i] ?? { choice: '', reason: '' }} onJudge={(j) => setJudged({ ...judged, [i]: j })}
        changeField={<ValueControl id={`scenario-value-${i}`} fact={byId[p.fact]} value={values[i] ?? p.value}
          onChange={(v) => setValues({ ...values, [i]: v })} />}
        replacementGiven={values[i] !== undefined} />)}
      {proposal.outside.length > 0 && <Message kind="warning" title="Not in the case model, so it can't be tested">
        <ul>{proposal.outside.map((o, k) => <li key={k}>“{o.quote}” ({o.why})</li>)}</ul></Message>}
      <div className="actions"><Button disabled={!allJudged || !kind} onClick={() => {
        const kept = proposal.facts.map((p, i) => ({ p, i })).filter(({ i }) => judged[i]?.choice !== 'exclude')
          .map(({ p, i }) => ({ fact: p.fact, value: judged[i]?.choice === 'change' ? values[i] : p.value }));
        if (kept.length) setSituations([...situations, { facts: kept, cases: Number(cases) || 1, case_kind: kind,
          ...(proposal.id ? { scenario_id: proposal.id } : {}) }]);
        setProposal(null); setText('');
      }}>Add as a situation</Button></div>
    </>}
    {(s.export_requests ?? []).length > 0 && <Table title="Data requests from Authoring (the SME's)" emptyText="None."
      rows={(s.export_requests ?? []).map((r, k) => ({ id: String(k), values: {
        facts: r.facts.map((f) => `${(byId[f.fact]?.label ?? f.fact).replace(/[.]$/, '')}: ${valueText(f.value)}`).join('; '),
        cases: r.cases, state: r.sent ? 'Sent to Data Studio' : r.problems?.length ? r.problems.join('; ') : 'Not sent yet' } }))}
      columns={[{ id: 'facts', label: 'Situation', searchable: true }, { id: 'cases', label: 'Cases', number: true },
        { id: 'state', label: 'State' }]}
      draw={(row, column) => column.id === 'state'
        ? <StatusPill look={row.values.state === 'Sent to Data Studio' ? 'good' : row.values.state === 'Not sent yet' ? 'proposed' : 'problem'}>{String(row.values.state)}</StatusPill> : undefined}
      rowActions={admin && kind ? [{ label: 'Add to the request below', onAction: (row) => {
        const r = (s.export_requests ?? [])[Number(row.id)];
        if (r && kind && !r.problems?.length) setSituations([...situations, { facts: r.facts, cases: r.cases, case_kind: kind,
          source: 'authoring', task_id: r.task_id }]);
      } }] : undefined}
      note="Made by the SME in Authoring and carried by the export. Choose the case kind below first; then add it to the request and send it. Data Studio marks it as from Authoring." />}
    <h4>New data request · situations</h4>
    <p>Build each situation from the facts this project's rules use, choosing from their allowed values, and say how many
      cases. Data Studio makes the cases; each right answer is worked out by the rules, never typed.</p>
    {admin && <>
      <PickList id="situation-kind" label="Case kind" value={kind} onChange={setKind}
        choices={kinds.map((k) => ({ value: k, label: k }))} help="Run the checks on a dataset first to list the case kinds." />
      <NumberBox id="situation-cases" label="Cases" value={cases} onChange={setCases} min={1} max={50} />
      <div className="actions"><Button disabled={!kind || !facts.length}
        onClick={() => setSituations([...situations, { facts: [], cases: Number(cases) || 1, case_kind: kind }])}>Add a situation</Button></div>
    </>}
    {situations.map((sit, si) => <SituationEditor key={si} n={si + 1} situation={sit} facts={facts}
      onChange={(next) => setSituations(situations.map((x, k) => (k === si ? next : x)))}
      onRemove={() => setSituations(situations.filter((_, k) => k !== si))} />)}
    {admin && <div className="actions"><Button look="main"
      disabled={busy || !situations.length || situations.some((x) => !x.facts.length)}
      onClick={async () => {
        const typed = situations.map((sit) => ({ ...sit, facts: sit.facts.map((entry) => (
          byId[entry.fact]?.cardinality === 'many' && typeof entry.value !== 'object'
            ? { ...entry, value: [entry.value] } : entry
        )) }));
        if (await act('send-data-request', { situations: typed })) setSituations([]);
      }}>
      Send data request ({situations.reduce((a, x) => a + x.cases, 0)} cases)</Button></div>}
  </>;
}

const valueText = (v: FactValue): string => (Array.isArray(v) ? v.map(valueText).join(', ') : v === true ? 'yes' : v === false ? 'no'
  : typeof v === 'object' ? `from ${v.from} to ${v.to}` : String(v));

function SituationEditor({ n, situation, facts, onChange, onRemove }: { n: number; situation: Situation; facts: ScenarioFact[];
  onChange: (s: Situation) => void; onRemove: () => void }) {
  const byId = Object.fromEntries(facts.map((f) => [f.id, f]));
  const [pick, setPick] = useState('');
  const [draft, setDraft] = useState<string | number | boolean | null>(null);
  return <section aria-label={`Situation ${n}`}>
    <h5>Situation {n} · {situation.case_kind} · {situation.cases} cases</h5>
    <Table title={`Facts of situation ${n}`} emptyText="Add at least one fact."
      rows={situation.facts.map((f, k) => ({ id: String(k), values: { fact: byId[f.fact]?.label ?? f.fact,
        value: valueText(f.value) } }))}
      columns={[{ id: 'fact', label: 'Fact' }, { id: 'value', label: 'Value' }]}
      rowActions={[{ label: 'Remove', onAction: (row) => onChange({ ...situation, facts: situation.facts.filter((_, k) => String(k) !== row.id) }) }]} />
    <PickList id={`fact-${n}`} label="Add a fact" value={pick} onChange={(v) => { setPick(v); setDraft(null); }}
      choices={facts.filter((f) => !situation.facts.some((x) => x.fact === f.id)).map((f) => ({ value: f.id, label: f.label ?? f.id }))} />
    {pick && <>
      <ValueControl id={`fact-value-${n}`} fact={byId[pick]} value={draft ?? ''} onChange={setDraft} />
      <div className="actions"><Button disabled={draft === null || draft === ''}
        onClick={() => { onChange({ ...situation, facts: [...situation.facts, { fact: pick, value: draft as string | number | boolean }] }); setPick(''); setDraft(null); }}>
        Add fact</Button></div>
    </>}
    <div className="actions"><Button onClick={onRemove}>Remove situation {n}</Button></div>
  </section>;
}
