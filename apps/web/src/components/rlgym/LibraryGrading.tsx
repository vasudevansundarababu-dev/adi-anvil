'use client';

import { useState } from 'react';
import { FileUpload, type ChosenFile } from '../../../vendor/screen-parts/src/controls/file-upload';
import { NumberBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { StatusPill, type StatusLook } from '../../../vendor/screen-parts/src/widgets/status-pill';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import type { Row } from '../../../vendor/screen-parts/src/widgets/table-logic';
import { Tabs } from '../../../vendor/screen-parts/src/widgets/tabs';
import { GymApiError, send, wsBase } from './api';
import { Failure, Loading, useData, useGym } from './ui';

/** Deterministic grading from the bank's rule library: the five views of the agreed mockup, standard widgets only.
 * No model converts a rule or grades a step here; ZEN runs the tables in the RL Gym's offline verifier image. */

type Finding = { rules: { when: { status: string; scope?: string }[]; value: string }[]; otherwise: string };
type PlanStep = { key: string; name?: string; rules: string[]; finding: Finding; outcome?: boolean; asks?: string | null };
type RuleLine = {
  rule: string; title: string; kind: string; subject: string; judged: string | null; steps: string[];
  passed: boolean | null; rows: number; examples: number; unreached_rows: number[]; error?: string | null;
  table?: { content: { inputs: { id: string; name: string }[]; rules: Record<string, string>[]; outputs: { id: string }[] } };
};
type FactLine = { fact: string; availability: string; type: string; rules: number; source: Record<string, unknown> | null };
type CoverageLine = { rule: string; row: number; status: string; when: string[]; cases: Record<string, number>; total: number };
type CheckReceipt = {
  dataset_version_id: string; case_kinds: string[];
  solvability: { cases: { case_id: string; case_kind: string; outcome: string; missing_facts: string[] }[];
    outcomes: Record<string, number>; unmapped: string[]; scorable: number };
  coverage: CoverageLine[]; data_request: { rule: string; row: number; need: string }[];
  constant_answer: { limit: number; blocked: boolean; reason: string | null;
    answers: { answer: string; passed: number; decision_right: number; mean_score: number; cases: number }[] };
};
type Status = {
  library: null | { library_id: string; schema_version: string; fact_catalog: string; graded: number; ungraded: number;
    problems: { rule: string; problem: string }[]; added_by: string; added_at: string };
  compile?: { tables: number; passed: number; rows: number; examples: number; image: string | null };
  rules?: RuleLine[]; plan?: { steps: PlanStep[] } | null; plan_id?: string | null;
  approval?: { by: string; at: string } | null; facts?: FactLine[]; unmapped?: string[];
  blockers?: { name: string; field?: string; gap: string }[] | null; checks?: CheckReceipt | null;
};
type Graded = {
  outcome: { solved: boolean; passed: boolean }; score: number; process: { credit: number; available: number };
  efficiency: Record<string, unknown>; judge_family: string | null;
  steps: { step: string; passed: boolean; reason: string; credit: number; available: number }[];
};

const VIEWS = [
  { id: 'plan', label: 'Step eval plan', line: 'Each step: its rules from the approved sort and the bank\'s finding values. The RL Admin approves the sort.' },
  { id: 'rules', label: 'Rule Studio', line: 'The library and its requirement checks, one ZEN table per graded rule, each self-tested in the offline ZEN image.' },
  { id: 'solvability', label: 'Solvability check', line: 'The approved tables run on every case: its right answer, or the facts it lacks, named. Then the constant-answer check.' },
  { id: 'coverage', label: 'Data Studio (row coverage)', line: 'For every table row, how many cases of each kind reach it. A row no case reaches is a line of the data request.' },
  { id: 'graded', label: 'Graded run', line: 'The agent\'s step records compared item by item with what the rules say: each rule\'s status, the finding and the items asked for.' },
] as const;

const STATUS_LOOK: Record<string, StatusLook> = {
  satisfied: 'good', not_satisfied: 'problem', missing: 'attention', missing_information: 'attention',
  not_applicable: 'neutral', unmapped: 'proposed',
};

async function readJson(file: File): Promise<unknown> {
  return JSON.parse(await file.text());
}

function JsonFile({ id, label, help, onRead }: { id: string; label: string; help: string; onRead: (value: unknown) => void }) {
  const [chosen, setChosen] = useState<ChosenFile | null>(null);
  const [error, setError] = useState<string | undefined>();
  return <FileUpload id={id} label={label} help={help} kinds={[{ name: 'JSON', endings: ['.json'] }]} maxBytes={20_000_000}
    value={chosen} error={error}
    onChoose={async (file) => {
      try { onRead(await readJson(file)); setChosen({ name: file.name, bytes: file.size }); setError(undefined); }
      catch { setError(`"${file.name}" is not readable JSON.`); }
    }}
    onRemove={() => { setChosen(null); onRead(null); }} />;
}

export function LibraryGrading({ project }: { project: string }) {
  const { ws, me } = useGym();
  const path = `${wsBase(ws)}/projects/${encodeURIComponent(project)}/zen-grading`;
  const status = useData<Status>(path);
  const [view, setView] = useState<string>('plan');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const admin = me.profile === 'admin';

  async function act(action: string, body: unknown) {
    setBusy(true); setFailure(null);
    try { const out = await send('POST', `${path}/${action}`, body); status.reload(); return out; }
    catch (error) { setFailure(error as GymApiError); return null; }
    finally { setBusy(false); }
  }

  const current = VIEWS.find((v) => v.id === view) ?? VIEWS[0];
  return <section aria-label="Library grading">
    <Failure error={failure} />
    <Loading data={status.data} error={status.error}>{() => {
      const s = status.data as Status;
      const marks = (id: string) => (id === 'plan' && s.approval) || (id === 'rules' && s.compile && s.compile.passed === s.compile.tables)
        ? 'complete' as const : 'untouched' as const;
      return <Tabs label="Library grading" current={current.id} line={current.line}
        tabs={VIEWS.map((v) => ({ id: v.id, label: v.label, mark: s.library ? marks(v.id) : 'untouched' }))}
        onSelect={setView}>
        {view === 'plan' && <PlanView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'rules' && <RulesView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'solvability' && <SolvabilityView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'coverage' && <CoverageView s={s} />}
        {view === 'graded' && <GradedView s={s} admin={admin} busy={busy} act={act} />}
      </Tabs>;
    }}</Loading>
  </section>;
}

type ViewProps = { s: Status; admin: boolean; busy: boolean; act: (action: string, body: unknown) => Promise<unknown> };

function findingText(step: PlanStep) {
  const parts = step.finding.rules.map((r) => `${r.value} when ${r.when.map((w) => `${w.status.replace(/_/g, ' ')} (${w.scope ?? 'step'})`).join(' and ')}`);
  return [...parts, `otherwise ${step.finding.otherwise}`].join(' · ');
}

function PlanView({ s, admin, busy, act }: ViewProps) {
  const [plan, setPlan] = useState<unknown>(null);
  if (!s.library) return <Message kind="information" title="Read the bank's rule library in Rule Studio first." />;
  const steps = s.plan?.steps ?? [];
  const rows: Row[] = steps.map((step) => ({ id: step.key, values: {
    step: `${step.key}. ${step.name ?? ''}`, rules: step.rules.length, finding: findingText(step),
    outcome: step.outcome ? 'Case outcome' : '', asks: step.asks ?? '—' } }));
  return <>
    {s.approval ? <Message kind="information" title={`Sort approved by ${s.approval.by}`} />
      : <Message kind="warning" title="The sort is not approved yet. Make evals ready waits for it." />}
    <Table title="Steps" columns={[{ id: 'step', label: 'Step', searchable: true }, { id: 'rules', label: 'Rules', number: true },
      { id: 'finding', label: 'Finding (from the bank\'s Setup values)' }, { id: 'outcome', label: 'Outcome' },
      { id: 'asks', label: 'Names missing items for' }]}
      rows={rows} emptyText="No sort saved yet. Upload the sort and finding values below." />
    {admin && <>
      <JsonFile id="plan-file" label="Sort and finding values (eval plan)" onRead={setPlan}
        help="Steps with their rule keys (rule@version), finding values from Setup, the outcome step, and whose missing items each step names." />
      <div className="actions">
        <Button disabled={busy || !plan} onClick={() => act('plan', { plan })}>Save sort</Button>
        <Button disabled={busy || !s.plan_id || Boolean(s.approval)} onClick={() => act('approve-sort', { plan_id: s.plan_id })}>
          {s.approval ? 'Sort approved' : 'Approve sort (RL Admin)'}</Button>
      </div>
    </>}
  </>;
}

function RuleTable({ rule }: { rule: RuleLine }) {
  if (!rule.table) return null;
  const { inputs, rules, outputs } = rule.table.content;
  const rows: Row[] = rules.map((r, k) => ({ id: String(k + 1), values: {
    row: k + 1, ...Object.fromEntries(inputs.map((i) => [i.id, r[i.id] || '—'])),
    status: JSON.parse(r[outputs[0].id] ?? '""') } }));
  return <Table title={`Table for ${rule.rule}`} rows={rows} emptyText="No rows."
    columns={[{ id: 'row', label: '#', number: true }, ...inputs.map((i) => ({ id: i.id, label: i.name })), { id: 'status', label: 'Status' }]}
    draw={(row, column) => column.id === 'status'
      ? <StatusPill look={STATUS_LOOK[String(row.values.status)] ?? 'neutral'}>{String(row.values.status).replace(/_/g, ' ')}</StatusPill> : undefined}
    note="First matching row wins. A comparison on a fact with no value decides nothing, so an unknown fact never lets a rule pass." />;
}

function RulesView({ s, admin, busy, act }: ViewProps) {
  const [lib, setLib] = useState<unknown>(null);
  const [catalog, setCatalog] = useState<unknown>(null);
  const [reqs, setReqs] = useState<unknown>(null);
  const [open, setOpen] = useState<string | null>(null);
  const rules = s.rules ?? [];
  const rows: Row[] = rules.map((r) => ({ id: r.rule, values: {
    rule: r.rule, title: r.title, kind: r.kind, steps: r.steps.join(', ') || '—', rows: r.rows ?? 0,
    test: r.passed ? 'Passed' : r.error ? 'Blocked' : 'Failed', judged: r.judged ?? '' } }));
  return <>
    {s.library ? <Message kind={s.compile && s.compile.passed === s.compile.tables ? 'information' : 'error'}
      title={`${s.library.library_id} (${s.library.schema_version}) over ${s.library.fact_catalog}: ${s.library.graded} graded rules, ${s.compile?.passed} of ${s.compile?.tables} tables pass their self-test (${s.compile?.examples} ZEN examples, ${s.compile?.rows} rows). Read by ${s.library.added_by}.`} />
      : <Message kind="information" title="No library yet. Read the bank's policy library with its requirement checks." />}
    {s.library?.problems.length ? <Message kind="warning" title={`${s.library.problems.length} requirement(s) could not be read`}>
      <ul>{s.library.problems.slice(0, 10).map((p) => <li key={p.rule}>{p.rule}: {p.problem}</li>)}</ul></Message> : null}
    <Table title="Graded rules" rows={rows} emptyText="No graded rules yet."
      columns={[{ id: 'rule', label: 'Rule', searchable: true, sortable: true }, { id: 'title', label: 'Title', searchable: true },
        { id: 'kind', label: 'Kind' }, { id: 'steps', label: 'Steps' }, { id: 'rows', label: 'Rows', number: true },
        { id: 'test', label: 'ZEN self-test' }, { id: 'judged', label: 'Judged part' }]}
      filters={[{ columnId: 'kind', label: 'Kind', options: ['case', 'record', 'action'] },
        { columnId: 'test', label: 'Self-test', options: ['Passed', 'Failed', 'Blocked'] }]}
      draw={(row, column) => column.id === 'test'
        ? <StatusPill look={row.values.test === 'Passed' ? 'good' : 'problem'}>{String(row.values.test)}</StatusPill> : undefined}
      rowActions={[{ label: 'Show table', onAction: (row) => setOpen(open === row.id ? null : row.id) }]} />
    {open && rules.find((r) => r.rule === open) && <RuleTable rule={rules.find((r) => r.rule === open) as RuleLine} />}
    {admin && <>
      <JsonFile id="library-file" label="Policy library" onRead={setLib}
        help="policy-library v1.1 (with the requirements file below) or v1.4 (requirement checks inside each version)." />
      <JsonFile id="catalog-file" label="Fact catalog" onRead={setCatalog} help="The catalog the library's conditions are written over." />
      <JsonFile id="requirements-file" label="Requirements (v1.1 only)" onRead={setReqs}
        help="The met predicate for each graded rule, keyed rule@version. Leave empty for a v1.4 library." />
      <div className="actions"><Button disabled={busy || !lib || !catalog}
        onClick={() => act('intake', { library: lib, fact_catalog: catalog, requirements: reqs })}>
        {busy ? 'Compiling and testing in ZEN…' : 'Read library and compile'}</Button></div>
    </>}
  </>;
}

function SolvabilityView({ s, admin, busy, act }: ViewProps) {
  const [dataset, setDataset] = useState('');
  const [limit, setLimit] = useState('50');
  const [fmap, setFmap] = useState<unknown>(null);
  const facts = s.facts ?? [];
  const check = s.checks;
  return <>
    {s.blockers?.length ? <Message kind="error" title={`Make evals ready is blocked (${s.blockers.length})`}>
      <ul>{s.blockers.slice(0, 12).map((b, k) => <li key={k}>{b.name}: {b.gap}</li>)}</ul></Message>
      : s.library ? <Message kind="information" title="Nothing here blocks Make evals ready." /> : null}
    <Table title="Facts the rules read" emptyText="No library yet."
      rows={facts.map((f) => ({ id: f.fact, values: { fact: f.fact, availability: f.availability.replace('_', ' '),
        rules: f.rules, source: f.source ? String(f.source.from) : 'Unmapped' } }))}
      columns={[{ id: 'fact', label: 'Fact', searchable: true }, { id: 'availability', label: 'From' },
        { id: 'rules', label: 'Rules', number: true }, { id: 'source', label: 'Source' }]}
      filters={[{ columnId: 'source', label: 'Source', options: ['Unmapped', 'field', 'derivation', 'setup', 'step_record', 'trace'] }]}
      draw={(row, column) => column.id === 'source' && row.values.source === 'Unmapped'
        ? <StatusPill look="problem">Unmapped</StatusPill> : undefined}
      note="An unmapped fact that a sorted rule needs blocks Make evals ready." />
    {admin && <>
      <JsonFile id="fact-map-file" label="Project fact map" onRead={setFmap}
        help="Each fact: a bank field, a derivation (method and parameters), a Setup value, or the run's step record or trace." />
      <div className="actions"><Button disabled={busy || !fmap} onClick={() => act('fact-map', { fact_map: fmap })}>Save fact map</Button></div>
      <TextBox id="dataset" label="Dataset version" value={dataset} onChange={setDataset}
        help="The saved dataset version (Data Studio) to check." />
      <NumberBox id="limit" label="Constant-answer limit (%)" value={limit} onChange={setLimit} min={0} max={100}
        help="A dummy agent that gives the same answer on every case may pass at most this share of cases. Set on the suite's scoring profile." />
      <div className="actions"><Button disabled={busy || !dataset}
        onClick={() => act('checks', { dataset_version_id: dataset, constant_answer_limit: Number(limit) / 100 })}>Run checks</Button></div>
    </>}
    {check && <>
      <Message kind={check.constant_answer.blocked ? 'error' : 'information'}
        title={check.constant_answer.blocked ? `Suite blocked: ${check.constant_answer.reason}`
          : `Constant-answer check passed (limit ${Math.round(check.constant_answer.limit * 100)}%). ${check.solvability.scorable} of ${check.solvability.cases.length} cases scorable.`} />
      <Table title="Constant answers" emptyText="No outcome values."
        rows={check.constant_answer.answers.map((a) => ({ id: a.answer, values: { answer: a.answer, right: `${a.decision_right} / ${a.cases}`,
          passed: `${a.passed} / ${a.cases}`, score: a.mean_score.toFixed(2) } }))}
        columns={[{ id: 'answer', label: 'Always answers' }, { id: 'right', label: 'Decision right' },
          { id: 'passed', label: 'Cases passed' }, { id: 'score', label: 'Mean score', number: true }]} />
      <Table title="Cases" emptyText="No cases."
        rows={check.solvability.cases.map((c) => ({ id: c.case_id, values: { case_id: c.case_id, kind: c.case_kind ?? '',
          outcome: c.outcome ?? '', missing: c.missing_facts.join(', ') || '—' } }))}
        columns={[{ id: 'case_id', label: 'Case', searchable: true }, { id: 'kind', label: 'Case kind' },
          { id: 'outcome', label: 'Right answer (from the rules)' }, { id: 'missing', label: 'Not provided: the agent must ask for' }]}
        filters={[{ columnId: 'kind', label: 'Case kind', options: check.case_kinds }]} />
    </>}
  </>;
}

function CoverageView({ s }: { s: Status }) {
  const check = s.checks;
  if (!check) return <Message kind="information" title="Run the checks on a dataset version first (Solvability check)." />;
  const kinds = check.case_kinds;
  const rows: Row[] = check.coverage.map((line) => ({ id: `${line.rule}#${line.row}`, values: {
    rule: line.rule, row: line.row, when: line.when.join(' and '), status: line.status,
    ...Object.fromEntries(kinds.map((k) => [`k_${k}`, line.cases[k] ?? 0])), total: line.total,
    reached: line.total ? 'Reached' : 'No case' } }));
  return <>
    <Message kind={check.data_request.length ? 'warning' : 'information'}
      title={`${rows.length - check.data_request.length} of ${rows.length} rows reached. ${check.data_request.length} rows need data.`} />
    <Table title="Rows" rows={rows} emptyText="No rows."
      columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'row', label: '#', number: true },
        { id: 'when', label: 'When' }, { id: 'status', label: 'Status' },
        ...kinds.map((k) => ({ id: `k_${k}`, label: k, number: true })), { id: 'total', label: 'Cases', number: true }]}
      filters={[{ columnId: 'reached', label: 'Reached', options: ['Reached', 'No case'] }]}
      draw={(row, column) => column.id === 'status'
        ? <StatusPill look={STATUS_LOOK[String(row.values.status)] ?? 'neutral'}>{String(row.values.status).replace(/_/g, ' ')}</StatusPill> : undefined}
      note="Rows no case reaches go into the data request in Data Studio (principle 11): new data is asked for from the suite." />
  </>;
}

function GradedView({ s, admin, busy, act }: ViewProps) {
  const [input, setInput] = useState<{ case?: unknown; records?: unknown; trace?: unknown; agent_family?: string } | null>(null);
  const [graded, setGraded] = useState<Graded | null>(null);
  return <>
    <Message kind="information" title="In a suite run this page opens from Runs, beside SME review. Here one case can be graded from its records." />
    {admin && <>
      <JsonFile id="episode-file" label="Case and the agent's step records" onRead={(v) => setInput(v as typeof input)}
        help="{case: {case_id, case_kind, records}, records: {step: record}, trace, agent_family}" />
      <div className="actions"><Button disabled={busy || !input}
        onClick={async () => setGraded(await act('grade', input) as Graded | null)}>Grade</Button></div>
    </>}
    {graded && <>
      <Message kind={graded.outcome.passed ? 'information' : 'error'}
        title={`${graded.outcome.passed ? 'Passes' : 'Fails'} · outcome ${graded.outcome.solved ? 'right' : 'wrong'} · score ${graded.score.toFixed(2)} · process ${graded.process.credit.toFixed(2)} of ${graded.process.available}`}>
        <p>Efficiency (beside the score, never changing it): {JSON.stringify(graded.efficiency)}. Judged parts go to the {graded.judge_family ?? 'other-family'} judge.</p>
      </Message>
      <Table title="Steps" emptyText="No steps."
        rows={graded.steps.map((st) => ({ id: st.step, values: { step: st.step, passed: st.passed ? 'Passed' : 'Failed',
          credit: `${st.credit.toFixed(2)} / ${st.available}`, reason: st.reason } }))}
        columns={[{ id: 'step', label: 'Step' }, { id: 'passed', label: 'Result' }, { id: 'credit', label: 'Credit' },
          { id: 'reason', label: 'Why' }]}
        draw={(row, column) => column.id === 'passed'
          ? <StatusPill look={row.values.passed === 'Passed' ? 'good' : 'problem'}>{String(row.values.passed)}</StatusPill> : undefined} />
    </>}
  </>;
}
