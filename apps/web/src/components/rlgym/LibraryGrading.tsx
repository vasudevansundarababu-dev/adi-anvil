'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { FileUpload, type ChosenFile } from '../../../vendor/screen-parts/src/controls/file-upload';
import { SearchablePickList } from '../../../vendor/screen-parts/src/controls/searchable';
import { LongTextBox, NumberBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { JudgementControl, isJudged, type Judgement } from '../../../vendor/screen-parts/src/widgets/judgement';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { StatusPill, type StatusLook } from '../../../vendor/screen-parts/src/widgets/status-pill';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import type { Row } from '../../../vendor/screen-parts/src/widgets/table-logic';
import { Tabs } from '../../../vendor/screen-parts/src/widgets/tabs';
import { GymApiError, send, when, wsBase } from './api';
import { Failure, Loading, useData, useGym } from './ui';

/** Evals from the bank's rule library (mockup r4.1): Step eval plan, Rule Studio, Fact map, Solvability and Data
 * Studio, and the Graded run (inside Runs). Standard widgets only. No model converts a rule or grades a step: ZEN
 * runs the tables in the RL Gym's offline verifier image. The in-app model only proposes facts for a scenario, and the
 * RL Admin judges each one. Rules come only from the library (Authoring); nothing here creates or edits a rule. */

type Predicate = Record<string, unknown> | null;
type FindingCondition = { status?: string; scope?: string; fact?: string; op?: string; value?: unknown };
type Finding = { rules: { when: FindingCondition[]; value: string | null }[]; otherwise: string | null;
  assigned?: { row: number | 'otherwise'; value: string; by: string; at: string }[] };
type SendBackItem = { part: 'meaning' | 'finding_values' | 'values' | 'sop'; step_key: string; step_name?: string; note?: string };
type SendBack = { send_back_id: string; reason: string; items: SendBackItem[]; setup_revision: number; by: string; at: string;
  delivery: 'delivered' | 'refused' | 'retrying' | 'queued'; delivery_error: string | null; state: 'waiting' | 'answered';
  answered: { export_sha256: string; at: string } | null; authoring_url: string | null };
type NamedValue = { name: string; value: unknown; unit: string; source: string };
type BriefStep = { meaning: string; finding_values: string[]; named_values: NamedValue[]; not_in_sop: boolean };
type Step = { key: string; name?: string; rules: string[]; finding: Finding; outcome?: boolean; asks?: string | null;
  graded: number; judged: number; no_rules: boolean; brief?: BriefStep | null; values_not_in_brief?: string[] };
type ScalarFactValue = string | number | boolean;
type FactValue = ScalarFactValue | ScalarFactValue[] | { from: string; to: string };
type ExportRequest = { task_id: string | null; situation: number | null; facts: { fact: string; value: FactValue }[];
  cases: number; problems?: string[]; sent?: boolean };
type ExportIntake = { arrived: string | null; taken: string | null; current?: boolean; by?: string; at?: string;
  result?: { library: 'read' | 'unchanged' | 'refused' | 'none'; message?: string; passed?: number; tables?: number;
    steps?: number; data_requests?: number; plan?: { carried: boolean; from_version?: number; version?: number; dropped?: string[]; message?: string };
    catalog?: { from: 'export' | 'upload'; sha256: string };
    fact_map?: { saved: boolean; unchanged?: boolean; message?: string; sha256?: string };
    sort?: SortCheck & { made?: boolean; added?: number; version?: number; message?: string } };
  brief?: { steps: Record<string, BriefStep>; time_zone: string | null; revision: number | null } | null;
  data_requests?: ExportRequest[] };
type SortCheck = { passed: boolean; problems: string[]; rules?: number; steps?: number };
type ActionMapping = { trigger: 'decision' | 'rule'; value: string; tools: string[]; supports: string[] };
type RuleLine = {
  rule: string; title: string; graded: boolean; kind: string | null; judged: string | null; text: string | null;
  applies_when: Predicate; when: Predicate; met_when: Predicate; facts: string[]; steps: string[];
  used_by: { project: string; step: string }[]; passed: boolean | null; rows: number | null; examples: number | null;
  unreached_rows: number[]; error?: string | null;
  table?: { content: { inputs: { id: string; name: string }[]; rules: Record<string, string>[]; outputs: { id: string }[] } };
};
type FactLine = { fact: string; label: string; availability: string; type: string; rules: number;
  source: Record<string, unknown> | null; group: 'mapped' | 'needs_canonical_field' | 'known_gap' | 'run'; reason?: string };
type ScenarioFact = { id: string; type: string; label: string | null; allowed_values: ScalarFactValue[] | null;
  cardinality?: 'one' | 'many' | null };
type CoverageLine = { rule: string; row: number; status: string; when: string[]; cases: Record<string, number>; total: number };
type CheckReceipt = {
  dataset_version_id: string; case_kinds: string[]; plan_version: number;
  solvability: { cases: { case_id: string; case_kind: string; outcome: string; missing_facts: string[];
    fact_errors?: { fact: string; error: string }[] }[];
    outcomes: Record<string, number>; unmapped: string[]; scorable: number };
  coverage: CoverageLine[]; rule_coverage: { rule: string; kind: string; cases: number; rows_reached: number; rows: number }[];
  data_request: { rule: string; row: number; need: string }[];
  constant_answer: { limit: number; blocked: boolean; reason: string | null;
    answers: { answer: string; passed: number; decision_right: number; share?: number; mean_score: number; cases: number }[] };
};
type Status = {
  library: null | { library_id: string; schema_version: string; fact_catalog: string; graded: number; ungraded: number;
    problems: { rule: string; problem: string }[]; added_by: string };
  compile?: { tables: number; passed: number; rows: number; examples: number };
  catalogue?: { rule: string; title: string; graded: boolean; kind: string | null }[];
  rules?: RuleLine[]; steps?: Step[]; plan_id?: string | null; plan_version?: number | null; plan_changed?: boolean;
  plan?: { action_mapping?: ActionMapping[] } | null; write_tools?: string[];
  approvals?: Record<string, { by: string; at: string }>;
  sort_check?: SortCheck;
  changes?: { action: string; rule_key: string; from_step: string | null; to_step: string | null; actor_name: string;
    created_at: string; version: number }[];
  facts?: FactLine[]; scenario_facts?: ScenarioFact[];
  blockers?: { name: string; field?: string; gap: string }[] | null; checks?: CheckReceipt | null; checks_stale?: boolean;
  datasets?: { id: string; version: number; cases: number }[];
  constant_answer_limit?: number; constant_answer_limit_note?: string;
  export?: ExportIntake | null; export_requests?: ExportRequest[]; send_backs?: SendBack[]; finding_problems?: string[];
};
type ViewProps = { s: Status; admin: boolean; busy: boolean; act: (action: string, body: unknown) => Promise<unknown> };

const VIEWS = [
  { id: 'plan', label: 'Step eval plan', line: 'Each step of this project and the library rules that govern it. Steps with no rules can only be judged.' },
  { id: 'rules', label: 'Rule Studio', line: "The library rules for this project, sorted by the SME's step associations from the export and checked automatically. Associate or disassociate existing rules on a step if needed." },
  { id: 'facts', label: 'Fact map', line: 'Every fact the rules use and where its value comes from.' },
  { id: 'solvability', label: 'Dataset ready', line: 'Make case answers and check that one decision cannot answer too many cases.' },
  { id: 'scenarios', label: 'Scenario review', line: 'Review the catalog and ZEN results for a dataset version.' },
  { id: 'run', label: 'Graded run', line: 'Graded runs open from Runs → run → case. SME review opens the same page.' },
] as const;
const KIND: Record<string, string> = { case: 'case data', record: "agent's record", action: "agent's actions" };
const LOOK: Record<string, StatusLook> = { satisfied: 'good', not_satisfied: 'problem', missing: 'attention',
  missing_information: 'attention', not_applicable: 'neutral', unmapped: 'proposed' };

/** A predicate in plain words: "governing_state is CA and product is custodial". */
export function words(p: Predicate): string {
  if (!p) return 'always';
  if ('fact' in p) {
    const op = String(p.op);
    const say: Record<string, string> = { eq: 'is', ne: 'is not', in: 'is one of', not_in: 'is none of', lt: '<',
      lte: '≤', gt: '>', gte: '≥', between: 'is between', present: 'is present', absent: 'is absent' };
    return op === 'present' || op === 'absent' ? `${p.fact} ${say[op]}` : `${p.fact} ${say[op] ?? op} ${JSON.stringify(p.value)}`;
  }
  if ('not' in p) return `not (${words(p.not as Predicate)})`;
  const key = 'all' in p ? 'all' : 'any';
  const parts = (p[key] as Predicate[]).map(words);
  return parts.length === 1 ? parts[0] : `(${parts.join(key === 'all' ? ' and ' : ' or ')})`;
}

function JsonFile({ id, label, help, onRead }: { id: string; label: string; help: string; onRead: (value: unknown) => void }) {
  const [chosen, setChosen] = useState<ChosenFile | null>(null);
  const [error, setError] = useState<string | undefined>();
  return <FileUpload id={id} label={label} help={help} kinds={[{ name: 'JSON', endings: ['.json'] }]} maxBytes={20_000_000}
    value={chosen} error={error}
    onChoose={async (file) => {
      try { onRead(JSON.parse(await file.text())); setChosen({ name: file.name, bytes: file.size }); setError(undefined); }
      catch { setError(`"${file.name}" is not readable JSON.`); }
    }}
    onRemove={() => { setChosen(null); onRead(null); }} />;
}

export function LibraryGrading({ project }: { project: string }) {
  const { ws, me } = useGym();
  const path = `${wsBase(ws)}/projects/${encodeURIComponent(project)}/zen-grading`;
  const status = useData<Status>(path);
  const params = useSearchParams();
  const [view, setView] = useState<string>(params.get('step') === 'dataset' ? 'solvability' : 'plan');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [calibration, setCalibration] = useState<{ step: string; status: string; gap?: string }[] | null>(null);
  const admin = me.profile === 'admin';

  async function act(action: string, body: unknown) {
    setBusy(true); setFailure(null);
    try { const out = await send('POST', `${path}/${action}`, body); status.reload(); return out; }
    catch (error) { setFailure(error as GymApiError); return null; }
    finally { setBusy(false); }
  }

  const current = VIEWS.find((v) => v.id === view) ?? VIEWS[0];
  return <section aria-label="Evals from the rule library" style={{ minWidth: 0, maxWidth: '100%' }}>
    <Failure error={failure} />
    <Loading data={status.data} error={status.error}>{() => {
      const s = status.data as Status;
      const done = (id: string) => (id === 'plan' && s.approvals?.plan) || (id === 'rules' && s.sort_check?.passed)
        || (id === 'facts' && s.library && !s.blockers?.some((b) => b.name === 'Fact map'));
      return <Tabs label="Evals from the rule library" current={current.id} line={current.line}
        tabs={VIEWS.filter((v) => admin || v.id !== 'scenarios').map((v) => ({ id: v.id, label: v.label, mark: v.id === 'run' ? 'read_only' as const
          : done(v.id) ? 'complete' as const : 'untouched' as const }))}
        onSelect={setView}>
        {/* Keep each view inside the panel: a wide table scrolls in its own box instead of widening the page. */}
        <div style={{ minWidth: 0, maxWidth: '100%', overflowX: 'auto' }}>
        <ExportPanel s={s} admin={admin} busy={busy} act={act} />
        {s.plan_id && <>
          <Message kind={s.blockers?.length ? 'warning' : 'information'}
            title={s.blockers?.length ? 'Rules need work' : 'Rules ready'}>
            {!!s.blockers?.length && <ul>{s.blockers.map((item, index) => <li key={index}>{item.gap}</li>)}</ul>}
          </Message>
          {view === 'solvability' && <div className="actions">
            <Link href={`/gym/projects/${encodeURIComponent(project)}/data-studio`}>Choose cases in Data Studio</Link>
            <Link href={`/gym/projects/${encodeURIComponent(project)}/suites`}>Create suite and run</Link>
          </div>}
        </>}
        {s.library && <p>{s.library.library_id} ({s.library.schema_version}) · {s.library.graded} graded rules ·
          eval plan v{s.plan_version ?? '—'}{s.plan_changed ? ' (changed since v1; suites already made stay pinned to their version)' : ''}</p>}
        {view === 'plan' && <>
          <PlanView s={s} admin={admin} busy={busy} act={act} />
          {admin && s.steps?.some((step) => step.judged > 0) && <section>
            <h4>Judge calibration</h4>
            <p>Judged parts are scored after both judges pass SME calibration.</p>
            <Button disabled={busy || !!s.blockers?.length} onClick={async () => {
              const result = await act('prepare-calibration', {}) as { work?: typeof calibration } | null;
              if (result?.work) setCalibration(result.work);
            }}>Prepare judge calibration</Button>
            {!!calibration?.length && <ul>{calibration.map((step) =>
              <li key={step.step}>{step.step} · {step.status} {step.gap}</li>)}</ul>}
          </section>}
        </>}
        {view === 'rules' && <RulesView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'facts' && <FactsView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'solvability' && <SolvabilityView s={s} admin={admin} busy={busy} act={act} />}
        {view === 'scenarios' && admin && <ScenarioView s={s} busy={busy} act={act} path={path} />}
        {view === 'run' && <Message kind="information" title="Open a graded run from Runs: choose a run, then a case. SME review opens the same page." />}
        </div>
      </Tabs>;
    }}</Loading>
  </section>;
}

type ScenarioReview = {
  plan_id?: string;
  catalog: { scenario_id: string; title: string; rule_key: string; status: string; requirement: string }[];
  variations: { id: string; scenario_id: string | null; broken_rules: string[]; verdict: string; facts: Record<string, unknown>;
    decision?: 'approved' | 'rejected'; by?: string }[];
  labelled_cases: { id: string; owner_verdict: string; case_rules_failing: string[];
    action_rules_that_apply: string[] }[];
};

function ScenarioView({ s, busy, act, path }: Pick<ViewProps, 's' | 'busy' | 'act'> & { path: string }) {
  const [dataset, setDataset] = useState('');
  return <>
    <PickList id="scenario-dataset" label="Dataset version" value={dataset} onChange={setDataset}
      choices={(s.datasets ?? []).map((d) => ({ value: d.id, label: `Version ${d.version} · ${d.cases} cases` }))} />
    {dataset && <ScenarioReviewTables key={`${dataset}:${s.plan_id}`}
      path={path} dataset={dataset} busy={busy} act={act} />}
  </>;
}

function ScenarioReviewTables({ path, dataset, busy, act }: Pick<ViewProps, 'busy' | 'act'>
  & { path: string; dataset: string }) {
  const source = useData<ScenarioReview>(`${path}/scenario-review?dataset_version_id=${encodeURIComponent(dataset)}`);
  const [selected, setSelected] = useState<string | null>(null);
  return <Loading data={source.data} error={source.error}>{() => {
    const result = source.data!;
    if (!result.plan_id) return <Message kind="information" title="This dataset has no scenario review for the current plan." />;
    const current = result.variations.find((row) => row.id === selected && !row.decision);
    const variationRows = (candidates: boolean) => result.variations
      .filter((row) => (row.verdict === 'candidate new scenario') === candidates)
      .map((row) => ({ id: row.id, values: { id: row.id, scenario: row.scenario_id ?? '—',
        verdict: row.verdict, rules: row.broken_rules.join(', ') || '—',
        review: row.decision ? `${row.decision} · ${row.by}` : 'Pending review' } }));
    const columns = [{ id: 'id', label: 'Variation', searchable: true }, { id: 'scenario', label: 'Catalog scenario' },
      { id: 'verdict', label: 'ZEN verdict' }, { id: 'rules', label: 'Failing rules' }];
    async function decide(decision: 'approved' | 'rejected') {
      if (await act('review-scenario', { dataset_version_id: dataset, plan_id: result.plan_id,
        variation_id: current?.id, decision })) {
        setSelected(null);
        source.reload();
      }
    }
    return <>
      <Table title="Scenario catalog" emptyText="No catalog scenarios match this plan." columns={[
        { id: 'id', label: 'Scenario', searchable: true }, { id: 'title', label: 'Title' },
        { id: 'rule', label: 'Rule' }, { id: 'requirement', label: 'Requirement' }, { id: 'status', label: 'Status' },
      ]} rows={result.catalog.map((row) => ({ id: row.scenario_id, values: { id: row.scenario_id, title: row.title,
        rule: row.rule_key, requirement: row.requirement, status: row.status } }))} />
      <Table title="Variations" emptyText="No variations checked." columns={columns} rows={variationRows(false)} />
      <Table title="Candidate scenarios" emptyText="No candidates to review."
        columns={[...columns, { id: 'review', label: 'Review' }]} rows={variationRows(true)}
        draw={(row, column) => column.id === 'review' && row.values.review === 'Pending review'
          ? <Button disabled={busy} onClick={() => setSelected(row.id)}>Review {row.id}</Button>
          : undefined} />
      {current && <Message kind="information" title={`Review ${current.id}`}>
        <p>ZEN found these failing rules: {current.broken_rules.join(', ')}.</p>
        <Table title="Candidate facts" emptyText="No facts recorded."
          columns={[{ id: 'fact', label: 'Fact' }, { id: 'value', label: 'Value' }]}
          rows={Object.entries(current.facts).map(([fact, value]) => ({
            id: fact, values: { fact, value: JSON.stringify(value) },
          }))} />
        <div className="actions">
          <Button look="main" disabled={busy} onClick={() => decide('approved')}>Approve candidate</Button>
          <Button disabled={busy} onClick={() => decide('rejected')}>Reject candidate</Button>
          <Button disabled={busy} onClick={() => setSelected(null)}>Cancel</Button>
        </div>
      </Message>}
      <Table title="Labelled-case check" emptyText="No owner-labelled cases for this project."
        columns={[{ id: 'id', label: 'Case', searchable: true }, { id: 'verdict', label: 'Owner verdict' },
          { id: 'rules', label: 'New failing case rules' }, { id: 'actions', label: 'Agent rules triggered' }]}
        rows={result.labelled_cases.map((row) => ({ id: row.id, values: { id: row.id, verdict: row.owner_verdict,
          rules: row.case_rules_failing.join(', ') || '—', actions: row.action_rules_that_apply.join(', ') || '—' } }))} />
    </>;
  }}</Loading>;
}

const short = (sha?: string | null) => (sha ? sha.slice(0, 12) : '—');

/** What the RL Gym took from the arrived Authoring export: the library, the Setup brief and the SME's data requests. */
function ExportPanel({ s, admin, busy, act }: ViewProps) {
  const e = s.export;
  if (!e) return s.library ? null
    : <Message kind="information" title="No Authoring export has arrived for this project yet. When one arrives, its library, catalog, fact map, Setup brief and data requests are read here." />;
  const r = e.result;
  if (!r && !e.arrived) return null;
  // Read on arrival under the person who pressed Export (owner, 20 Dec 2026). The RL Admin reads it here only when
  // the export names no exporter, or when reading it failed.
  const again = admin && e.arrived && (!e.taken || !e.current || e.result?.library === 'refused');
  const fresh = Boolean(e.arrived && (!e.taken || !e.current));
  const said = fresh ? `New export arrived (${short(e.arrived)}); it was not read on arrival (it names no exporter, or it is still being read).`
    : !r ? `Export ${short(e.arrived)}: nothing taken yet.`
    : r.library === 'read' ? `Library read from the Authoring export ${short(e.taken)}: ${r.passed} of ${r.tables} rule tables pass.`
    : r.library === 'unchanged' ? `Authoring export ${short(e.taken)}: the project already has its library.`
    : r.library === 'none' ? `Authoring export ${short(e.taken)} carries no rule library.`
    : `The library in Authoring export ${short(e.taken)} was not read: ${r.message ?? ''}`;
  const brief = e.brief ? ` Setup brief: ${Object.keys(e.brief.steps).length} steps${e.brief.time_zone ? `, time zone ${e.brief.time_zone}` : ''}.` : ' No Setup brief.';
  const asks = ` ${(e.data_requests ?? []).length} data request(s) from the SME.`;
  const carried = r?.plan ? (r.plan.carried ? ` Eval plan v${r.plan.from_version} carried to the new library as v${r.plan.version}${r.plan.dropped?.length ? `; not in the new library: ${r.plan.dropped.join(', ')}` : ''}; approve it again.` : ` The eval plan was not carried: ${r.plan.message ?? ''}`) : '';
  const fromExport = [
    r?.catalog ? ` Fact catalog ${short(r.catalog.sha256)} ${r.catalog.from === 'export' ? 'from the export' : 'as uploaded before'}.` : '',
    r?.fact_map ? (r.fact_map.saved ? ' Fact map saved from the export.' : r.fact_map.unchanged ? ' Fact map unchanged.'
      : ` Fact map not saved: ${r.fact_map.message ?? ''}`) : '',
    r?.sort ? (r.sort.made ? ` Eval plan v${r.sort.version} made from the SME's step associations.`
      : r.sort.added ? ` ${r.sort.added} association(s) added as eval plan v${r.sort.version}.` : '') : '',
  ].join('');
  const waiting = (s.send_backs ?? []).filter((b) => b.state === 'waiting');
  return <>
    {waiting.length > 0 && <Message kind="warning" title={`Sent back to Setup: waiting for the PM (${waiting.length} sent back by ${waiting[0].by}, ${when(waiting[0].at)}). When the corrected export arrives, the eval plan moves to its next version and needs approval again.`}>
      {waiting.some((b) => b.authoring_url) && <ul>{waiting.filter((b) => b.authoring_url).map((b) => <li key={b.send_back_id}>
        <a href={b.authoring_url ?? undefined} target="_blank" rel="noreferrer">Open on Authoring's Setup screen</a> ({b.items.map((i) => `${i.step_key}. ${SEND_PART[i.part]}`).join('; ')})</li>)}</ul>}
    </Message>}
    <Message kind={fresh ? 'warning' : r?.library === 'refused' ? 'error' : 'information'}
      title={fresh ? `${said}${e.taken ? ` Last taken: ${short(e.taken)} by ${e.by}, ${when(e.at ?? '')}.` : ''}`
        : `${said}${fromExport}${brief}${asks}${carried}${e.by ? ` Read for ${e.by}, ${when(e.at ?? '')}.` : ''}`} />
    {again && <div className="actions"><Button look="main" disabled={busy} onClick={() => act('take-export', {})}>
      {busy ? 'Reading and testing in ZEN…' : 'Read the arrived export'}</Button></div>}
  </>;
}

function findingText(step: Step) {
  const parts = step.finding.rules.map((r) => `${r.value} when ${r.when.map((w) => (w.fact
    ? words(w as Predicate) : (w.status ?? '').replace(/_/g, ' '))).join(' and ')}`);
  return [...parts, `otherwise ${step.finding.otherwise ?? '(to choose)'}`].join(' · ').replace(/null when/g, '(to choose) when');
}

function PlanView({ s, admin, busy, act }: ViewProps) {
  const [plan, setPlan] = useState<unknown>(null);
  const [open, setOpen] = useState<string | null>(null);
  if (!s.library) return <Message kind="information" title="No library yet: take the arrived Authoring export above (or, as a fallback, upload a library in the Rule Studio tab)." />;
  const steps = s.steps ?? [];
  const empty = steps.filter((st) => st.no_rules);
  const rules = Object.fromEntries((s.rules ?? []).map((r) => [r.rule, r]));
  const chosen = steps.find((st) => st.key === open);
  return <>
    {empty.length > 0 && <Message kind="warning" title={`${empty.length} step(s) have no governing rules yet: ${empty.map((st) => `${st.key}. ${st.name ?? ''}`).join('; ')}. Curate the bank's own SOP for them, or the step can only be judged.`} />}
    {s.approvals?.plan ? <Message kind="information" title={`Eval plan v${s.plan_version} approved by ${s.approvals.plan.by}, ${when(s.approvals.plan.at)}`} />
      : <Message kind="warning" title={`Eval plan v${s.plan_version ?? '—'} is awaiting approval.`} />}
    {(s.finding_problems ?? []).length > 0 && <Message kind="error"
      title="Finding values come only from the Setup brief. Approval waits until each step's values are chosen from it">
      <ul>{(s.finding_problems ?? []).map((p, k) => <li key={k}>{p}</li>)}</ul></Message>}
    <Table title="Steps" emptyText="No draft sort yet. Upload it below."
      rows={steps.map((st) => ({ id: st.key, values: { step: `${st.key}. ${st.name ?? ''}`, rules: st.rules.length,
        graded: st.graded, judged: st.judged, finding: findingText(st),
        brief: st.brief ? (st.brief.finding_values.join(' · ') || '—') : 'not in the brief',
        state: st.no_rules ? 'No rules' : 'Has rules' } }))}
      columns={[{ id: 'step', label: 'Step', searchable: true }, { id: 'rules', label: 'Rules', number: true },
        { id: 'graded', label: 'Graded', number: true }, { id: 'judged', label: 'Judged part', number: true },
        { id: 'finding', label: 'Finding (eval plan)' }, { id: 'brief', label: 'Finding values (Setup brief)' },
        { id: 'state', label: 'Governing rules' }]}
      draw={(row, column) => column.id === 'state'
        ? <StatusPill look={row.values.state === 'No rules' ? 'problem' : 'good'}>{String(row.values.state)}</StatusPill> : undefined}
      rowActions={[{ label: 'Show rules and finding', onAction: (row) => setOpen(open === row.id ? null : row.id) }]} />
    {chosen && <Table title={`Rules on step ${chosen.key}`} emptyText="No rules on this step."
      rows={chosen.rules.map((key) => ({ id: key, values: { rule: key, title: rules[key]?.title ?? key,
        on: rules[key]?.graded ? KIND[rules[key].kind ?? ''] : 'not graded' } }))}
      columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'title', label: 'Title', searchable: true },
        { id: 'on', label: 'Graded on' }]}
      note={`${chosen.brief?.meaning ? `Step meaning (Setup brief): ${chosen.brief.meaning.replace(/[.]+$/, '')}. ` : ''}What to record on every step: the finding, the evidence cited, the rules applied, the rules judged not to apply and why, and the items to ask for.`} />}
    {chosen && admin && s.plan_id && <FindingChooser key={`${s.plan_id}-${chosen.key}`} step={chosen} planId={s.plan_id} busy={busy} act={act} />}
    {s.plan_id && (admin || Boolean(s.plan?.action_mapping?.length)) &&
      <ActionMappingView key={s.plan_id} s={s} admin={admin} busy={busy} act={act} />}
    {admin && s.plan_id && <SendBackForm s={s} busy={busy} act={act} />}
    {(s.send_backs ?? []).length > 0 && <Table title="Sent back to Setup" emptyText="Nothing sent back."
      rows={(s.send_backs ?? []).map((b) => ({ id: b.send_back_id, values: { when: when(b.at), by: b.by,
        items: b.items.map((i) => `${i.step_key}. ${i.step_name ?? ''}: ${SEND_PART[i.part]}${i.note ? ` (${i.note})` : ''}`).join('; '),
        reason: b.reason, delivery: DELIVERY[b.delivery], link: b.authoring_url ?? '', state: b.state === 'answered'
          ? `Answered by export ${(b.answered?.export_sha256 ?? '').slice(0, 12)}` : 'Waiting for the PM' } }))}
      columns={[{ id: 'when', label: 'When' }, { id: 'by', label: 'Sent by' }, { id: 'items', label: 'What', searchable: true },
        { id: 'reason', label: 'Reason' }, { id: 'delivery', label: 'To Authoring' }, { id: 'link', label: 'In Authoring' },
        { id: 'state', label: 'State' }]}
      draw={(row, column) => column.id === 'link'
        ? (row.values.link ? <a href={String(row.values.link)} target="_blank" rel="noreferrer">Open its Setup</a> : '—')
        : column.id === 'state' || column.id === 'delivery'
        ? <StatusPill look={String(row.values[column.id]).startsWith('Answered') || row.values[column.id] === DELIVERY.delivered ? 'good'
          : row.values[column.id] === DELIVERY.refused ? 'problem' : 'proposed'}>{String(row.values[column.id])}</StatusPill> : undefined} />}
    {admin && <>
      <div className="actions"><Button look="main" disabled={busy || !s.plan_id || Boolean(s.approvals?.plan) || Boolean(s.finding_problems?.length)}
        onClick={() => act('approve-plan', { plan_id: s.plan_id })}>
        {s.approvals?.plan ? 'Eval plan approved' : 'Approve eval plan (RL Admin)'}</Button></div>
      <JsonFile id="plan-file" label="Draft sort" onRead={setPlan}
        help="Steps with their library rules (rule@version), each finding's rows, the outcome step, and whose missing items each step names. Finding values come only from the Setup brief: any value it does not list is left to choose above." />
      <div className="actions"><Button disabled={busy || !plan} onClick={() => act('plan', { plan })}>Save as a new eval-plan version</Button>
        <Button disabled={busy || !s.plan_id} onClick={() => act('plan-from-export', {})}>
          Add the SME tasks' step associations from the Authoring export</Button></div>
    </>}
  </>;
}

function ActionMappingView({ s, admin, busy, act }: ViewProps) {
  const saved = s.plan?.action_mapping ?? [];
  const [rows, setRows] = useState(saved);
  const outcome = s.steps?.find((step) => step.outcome);
  const decisions = [...new Set([
    ...(outcome?.finding?.rules ?? []).map((row) => row.value), outcome?.finding?.otherwise,
  ].filter((value): value is string => Boolean(value)))];
  const toChoice = (value: string) => ({ value, label: value });
  const actionRules = (s.rules ?? []).filter((rule) => rule.kind === 'action').map((rule) => toChoice(rule.rule));
  const supportingRules = (s.rules ?? []).filter((rule) => rule.kind === 'case').map((rule) => toChoice(rule.rule));
  const tools = (s.write_tools ?? []).map(toChoice);
  const editable = admin && Boolean(tools.length);
  return <section aria-label="Required actions">
    <Table title="Required actions" emptyText="No write tools have been mapped on this eval plan."
      columns={[{ id: 'trigger', label: 'Decision or rule' }, { id: 'tools', label: 'Write tools (any one)' },
        { id: 'supports', label: 'Supporting rules' }]}
      rows={saved.map((row, index) => ({ id: String(index), values: {
        trigger: row.value, tools: row.tools.join(', '), supports: row.supports.join(', '),
      } }))} />
    {admin && !editable && <Message kind="information" title="No write tools are available from the fitted environment." />}
    {admin && <>
      {rows.map((row, index) => {
        const id = `action-mapping-${index}`;
        const triggers = row.trigger === 'decision' ? decisions.map(toChoice) : actionRules;
        const update = (change: Partial<ActionMapping>) =>
          setRows(rows.map((entry, j) => j === index ? { ...entry, ...change } : entry));
        return <div key={id}>
          <PickList id={`${id}-trigger`} label="Required by" value={row.trigger}
            choices={[{ value: 'decision', label: 'Procedure decision' }, { value: 'rule', label: 'Action rule' }]}
            onChange={(trigger) => update({ trigger: trigger === 'rule' ? 'rule' : 'decision', value: '' })} />
          <SearchablePickList id={`${id}-value`} label={row.trigger === 'decision' ? 'Decision' : 'Action rule'}
            choices={triggers} value={[row.value]} onChange={([value]) => update({ value })} />
          <SearchablePickList id={`${id}-tools`} label="Write tools (any one)" several
            choices={withSavedChoices(tools, row.tools)} value={row.tools} onChange={(values) => update({ tools: values })} />
          <SearchablePickList id={`${id}-supports`} label="Supporting rules" several
            choices={withSavedChoices(supportingRules, row.supports)} value={row.supports}
            onChange={(values) => update({ supports: values })} />
          <Button disabled={busy} onClick={() => setRows(rows.filter((_, j) => j !== index))}>Remove action</Button>
        </div>;
      })}
      <div className="actions">
        <Button disabled={busy || !editable} onClick={() => setRows([...rows, {
          trigger: 'decision', value: '', tools: [], supports: [],
        }])}>Add required action</Button>
        <Button look="main" disabled={busy || rows === saved
          || rows.some((row) => !row.value || !row.tools.length || !row.supports.length)}
          onClick={() => act('action-mapping', { plan_id: s.plan_id, action_mapping: rows })}>
          Save required actions as a new eval-plan version
        </Button>
      </div>
    </>}
  </section>;
}

function withSavedChoices(choices: { value: string; label: string }[], saved: string[]) {
  return [...choices, ...saved.filter((value) => !choices.some((choice) => choice.value === value))
    .map((value) => ({ value, label: `${value} (unavailable)` }))];
}

const SEND_PART: Record<string, string> = { meaning: 'the step meaning', finding_values: 'the finding values', values: 'the named values', sop: 'the SOP' };
const DELIVERY: Record<string, string> = { delivered: 'Delivered', refused: 'Refused by Authoring', retrying: 'Retrying', queued: 'Sending' };

const RESULT: Record<string, string> = { satisfied: 'All satisfied', not_satisfied: 'Not satisfied',
  missing_information: 'Information missing', not_applicable: 'Not applicable' };

/** The RL Admin assigns each of the Setup brief's values for the step to a rule result. Every value must be used;
 * nothing is typed. A value that fits no result goes back to Setup. */
function FindingChooser({ step, planId, busy, act }: { step: Step; planId: string; busy: boolean; act: ViewProps['act'] }) {
  const allowed = step.brief?.finding_values ?? [];
  const [values, setValues] = useState<string[]>(step.finding.rules.map((r) => (r.value && allowed.includes(r.value) ? r.value : '')));
  const [otherwise, setOtherwise] = useState(step.finding.otherwise && allowed.includes(step.finding.otherwise) ? step.finding.otherwise : '');
  const [added, setAdded] = useState<{ status: string; value: string }[]>([]);
  if (!allowed.length) return <Message kind="warning" title={`The Setup brief gives step ${step.key} no finding values. Send it back to Setup below.`} />;
  const choices = allowed.map((v) => ({ value: v, label: v }));
  const cond = (w: FindingCondition[]) => w.map((c) => (c.fact ? words(c as Predicate) : `${RESULT[c.status ?? ''] ?? c.status} (${c.scope ?? 'step'})`)).join(' and ');
  const used = [...values, ...added.map((x) => x.value), otherwise];
  const unused = allowed.filter((v) => !used.includes(v));
  const last = step.finding.assigned?.[0];
  return <>
    <h4>Finding values for step {step.key}: assign each of the Setup brief's values to a result</h4>
    {last && <p>Assigned by {last.by}, {when(last.at)}.</p>}
    {step.finding.rules.map((r, i) => <PickList key={i} id={`finding-${step.key}-${i}`} label={`When ${cond(r.when)}`}
      value={values[i]} onChange={(v) => setValues(values.map((x, k) => (k === i ? v : x)))} choices={choices} />)}
    {added.map((x, i) => <div key={`a${i}`}>
      <PickList id={`finding-${step.key}-added-${i}-result`} label="When (added row): result" value={x.status}
        onChange={(v) => setAdded(added.map((y, k) => (k === i ? { ...y, status: v } : y)))}
        choices={Object.entries(RESULT).map(([value, label]) => ({ value, label }))} />
      <PickList id={`finding-${step.key}-added-${i}-value`} label="Value" value={x.value}
        onChange={(v) => setAdded(added.map((y, k) => (k === i ? { ...y, value: v } : y)))} choices={choices} />
      <div className="actions"><Button onClick={() => setAdded(added.filter((_, k) => k !== i))}>Remove this row</Button></div>
    </div>)}
    <PickList id={`finding-${step.key}-otherwise`} label="Otherwise" value={otherwise} onChange={setOtherwise} choices={choices} />
    {unused.length > 0 && <Message kind="warning" title={`Not yet assigned: ${unused.join(', ')}. Every value the Setup brief lists must be assigned to a result; if one fits none, send it back to Setup.`} />}
    <div className="actions">
      <Button onClick={() => setAdded([...added, { status: '', value: '' }])}>Add a row for a result</Button>
      <Button disabled={busy || values.some((v) => !v) || !otherwise || unused.length > 0 || added.some((x) => !x.status || !x.value)}
        onClick={() => act('finding', { plan_id: planId, step: step.key, values, otherwise, added })}>Save as a new eval-plan version</Button></div>
  </>;
}

/** "Send back to Setup": steps, finding values or step meanings go back to the PM in Authoring, with a reason. */
function SendBackForm({ s, busy, act }: { s: Status; busy: boolean; act: ViewProps['act'] }) {
  const [items, setItems] = useState<SendBackItem[]>([]);
  const [part, setPart] = useState<string>('finding_values');
  const [step, setStep] = useState('');
  const [note, setNote] = useState('');
  const [reason, setReason] = useState('');
  const steps = s.steps ?? [];
  const chosen = steps.find((st) => st.key === step);
  return <>
    <h4>Send back to Setup</h4>
    <p>Send a step's meaning, finding values, named values or SOP back to the PM in Authoring, with your reason. It goes
      under your name; the project waits until you take an export whose Setup addresses it, and the eval plan then moves
      to its next version.</p>
    <PickList id="send-back-part" label="What" value={part} onChange={setPart}
      choices={Object.entries(SEND_PART).map(([value, label]) => ({ value, label: label.replace(/^the /, '').replace(/^./, (c) => c.toUpperCase()) }))} />
    <PickList id="send-back-step" label="Step" value={step} onChange={setStep}
      choices={steps.map((st) => ({ value: st.key, label: `${st.key}. ${st.name ?? ''}` }))} />
    <TextBox id="send-back-note" label="Note (optional)" value={note} onChange={setNote} limit={500} />
    <div className="actions"><Button disabled={!step} onClick={() => {
      setItems([...items, { part: part as SendBackItem['part'], step_key: step, step_name: chosen?.name, ...(note ? { note } : {}) }]);
      setNote('');
    }}>Add to what is sent back</Button></div>
    {items.length > 0 && <ul>{items.map((i, k) => <li key={k}>{i.step_key}. {i.step_name}: {SEND_PART[i.part]}{i.note ? ` (${i.note})` : ''}</li>)}</ul>}
    <LongTextBox id="send-back-reason" label="Reason" value={reason} onChange={setReason} limit={4000}
      example="The brief gives Met / Not met / Not applicable, but this step decides between Complete and Incomplete." />
    <div className="actions"><Button look="main" disabled={busy || !items.length || !reason.trim()}
      onClick={async () => { if (await act('send-back', { reason, items: items.map(({ step_name: _n, ...rest }) => rest) })) { setItems([]); setReason(''); } }}>
      Send back to Setup ({items.length})</Button></div>
  </>;
}

function RuleTable({ rule }: { rule: RuleLine }) {
  if (!rule.table) return null;
  const { inputs, rules, outputs } = rule.table.content;
  const rows: Row[] = rules.map((r, k) => ({ id: String(k + 1), values: {
    row: k + 1, ...Object.fromEntries(inputs.map((i) => [i.id, r[i.id] || '—'])),
    status: JSON.parse(r[outputs[0].id] ?? '""') } }));
  return <Table title={`ZEN table for ${rule.rule}`} rows={rows} emptyText="No rows."
    columns={[{ id: 'row', label: '#', number: true }, ...inputs.map((i) => ({ id: i.id, label: i.name })), { id: 'status', label: 'Status' }]}
    draw={(row, column) => column.id === 'status'
      ? <StatusPill look={LOOK[String(row.values.status)] ?? 'neutral'}>{String(row.values.status).replace(/_/g, ' ')}</StatusPill> : undefined}
    note={`First matching row wins. An unknown fact never lets a rule pass.${rule.unreached_rows.length ? ` Rows no case can reach: ${rule.unreached_rows.join(', ')} (shown for the RL Admin; not a failure).` : ''}`} />;
}

function RuleDetail({ rule, s, admin, busy, act, step }: ViewProps & { rule: RuleLine; step: string }) {
  const [target, setTarget] = useState('');
  return <section aria-label={`Rule ${rule.rule}`}>
    <h4>{rule.title}</h4>
    <Table title="Rule detail" titleHidden emptyText="—"
      rows={[
        ['Rule', rule.rule], ['Text', rule.text ?? 'Not graded: no requirement in the library.'],
        ['Applies when', words(rule.applies_when)], ['Met when', rule.met_when ? words(rule.met_when) : '—'],
        ['Graded on', rule.graded ? `${KIND[rule.kind ?? '']}${rule.judged ? ` · judged part: ${rule.judged}` : ''}` : 'not graded'],
        ['Facts', rule.facts.join(', ') || '—'],
        ['ZEN self-test', rule.graded ? `${rule.passed ? 'passed' : 'failed'} · ${rule.rows} rows · ${rule.examples} examples` : '—'],
        ['On steps', rule.steps.join(', ') || '—'],
        ['Used by', rule.used_by.map((u) => `${u.project} step ${u.step}`).join(', ') || 'this project only'],
      ].map(([k, v]) => ({ id: k, values: { what: k, value: v } }))}
      columns={[{ id: 'what', label: 'What' }, { id: 'value', label: 'Value' }]} />
    {rule.graded && <RuleTable rule={rule} />}
    {admin && step && rule.steps.includes(step) && <div className="actions">
      <Button disabled={busy} onClick={() => act('disassociate', { plan_id: s.plan_id, step, rule: rule.rule })}>
        Disassociate from step {step}</Button>
      <PickList id="move-to" label="Move to step" value={target} onChange={setTarget}
        choices={(s.steps ?? []).filter((st) => st.key !== step).map((st) => ({ value: st.key, label: `${st.key}. ${st.name ?? ''}` }))} />
      <Button disabled={busy || !target} onClick={() => act('move', { plan_id: s.plan_id, rule: rule.rule, from_step: step, to_step: target })}>
        Move</Button>
    </div>}
  </section>;
}

function RulesView({ s, admin, busy, act }: ViewProps) {
  const [lib, setLib] = useState<unknown>(null);
  const [catalog, setCatalog] = useState<unknown>(null);
  const [reqs, setReqs] = useState<unknown>(null);
  const [upload, setUpload] = useState(false);
  const [step, setStep] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState<string[]>([]);
  const rules = (s.rules ?? []).filter((r) => !step || r.steps.includes(step));
  const chosen = (s.rules ?? []).find((r) => r.rule === open);
  const have = new Set(((s.steps ?? []).find((st) => st.key === step)?.rules) ?? []);
  return <>
    {s.library ? <Message kind={s.compile && s.compile.passed === s.compile.tables ? 'information' : 'error'}
      title={`${s.compile?.passed} of ${s.compile?.tables} rule tables pass their self-test in the offline ZEN image (${s.compile?.examples} examples). Read by ${s.library.added_by}.`} />
      : <Message kind="information" title="No library yet. Read the bank's policy library and its requirement checks." />}
    {s.library?.problems.length ? <Message kind="warning" title={`${s.library.problems.length} requirement note(s)`}>
      <ul>{s.library.problems.slice(0, 10).map((p) => <li key={p.rule}>{p.rule}: {p.problem}</li>)}</ul></Message> : null}
    {s.library && <PickList id="step-filter" label="Step" value={step} onChange={(v) => { setStep(v); setOpen(null); }}
      choices={[{ value: '', label: 'All steps' }, ...(s.steps ?? []).map((st) => ({ value: st.key, label: `${st.key}. ${st.name ?? ''}` }))]} />}
    <Table title="Library rules for this project" rows={rules.map((r) => ({ id: r.rule, values: {
      rule: r.rule, title: r.title, kind: r.graded ? (r.kind ?? '') : 'not graded', steps: r.steps.join(', '),
      test: !r.graded ? '—' : r.passed ? 'Passed' : 'Failed' } }))} emptyText="No rules on this step."
      columns={[{ id: 'rule', label: 'Rule', searchable: true, sortable: true }, { id: 'title', label: 'Title', searchable: true },
        { id: 'kind', label: 'Graded on' }, { id: 'steps', label: 'Steps' }, { id: 'test', label: 'ZEN self-test' }]}
      filters={[{ columnId: 'kind', label: 'Kind', options: ['case', 'record', 'action', 'not graded'] }]}
      draw={(row, column) => column.id === 'test' && row.values.test !== '—'
        ? <StatusPill look={row.values.test === 'Passed' ? 'good' : 'problem'}>{String(row.values.test)}</StatusPill> : undefined}
      rowActions={[{ label: 'Open', onAction: (row) => setOpen(open === row.id ? null : row.id) }]} />
    {chosen && <RuleDetail rule={chosen} s={s} admin={admin} busy={busy} act={act} step={step} />}
    {admin && s.plan_id && <>
      {step ? <>
        <SearchablePickList id="associate" label={`Associate a library rule with step ${step}`} value={adding} onChange={setAdding}
          help="Rules come only from the library (Authoring). Nothing is created or edited here."
          choices={(s.catalogue ?? []).filter((c) => !have.has(c.rule)).map((c) => ({ value: c.rule,
            label: `${c.rule} · ${c.title}${c.graded ? '' : ' (not graded)'}` }))} />
        <div className="actions"><Button disabled={busy || !adding[0]}
          onClick={async () => { await act('associate', { plan_id: s.plan_id, step, rule: adding[0] }); setAdding([]); }}>
          Associate with step {step}</Button></div>
      </> : <p>Pick a step to associate or disassociate rules.</p>}
    </>}
    {s.sort_check && <Message kind={s.sort_check.passed ? 'information' : 'error'}
      title={s.sort_check.passed
        ? `Sort check passed: the SME's associations put ${s.sort_check.rules} rules on ${s.sort_check.steps} steps, every one a library rule whose table passes its ZEN self-test.`
        : `Sort check: ${s.sort_check.problems.join(' ')}`} />}
    {(s.changes ?? []).length > 0 && <Table title="Change log" emptyText="No changes."
      rows={(s.changes ?? []).map((c, k) => ({ id: String(k), values: { when: when(c.created_at), who: c.actor_name,
        what: c.action, rule: c.rule_key, steps: [c.from_step, c.to_step].filter(Boolean).join(' → '), version: c.version } }))}
      columns={[{ id: 'when', label: 'When' }, { id: 'who', label: 'Who' }, { id: 'what', label: 'Change' },
        { id: 'rule', label: 'Rule', searchable: true }, { id: 'steps', label: 'Step' }, { id: 'version', label: 'Plan version', number: true }]} />}
    {admin && !upload && <div className="actions"><Button onClick={() => setUpload(true)}>
      Upload a library instead (only when the Authoring export carries none, or for a fact catalog the RL Gym does not have yet)</Button></div>}
    {admin && upload && <>
      <JsonFile id="library-file" label="Policy library" onRead={setLib}
        help="From Authoring. Requirement checks inside each version, or in the requirements file below." />
      <JsonFile id="catalog-file" label="Fact catalog" onRead={setCatalog} help="The catalog the library is written over." />
      <JsonFile id="requirements-file" label="Requirements file (when the library has none inside)" onRead={setReqs}
        help="The met predicate (and optional when) for each graded rule, keyed rule@version or rule id." />
      <div className="actions"><Button disabled={busy || !lib || !catalog}
        onClick={() => act('intake', { library: lib, fact_catalog: catalog, requirements: reqs })}>
        {busy ? 'Compiling and testing in ZEN…' : 'Read library and compile'}</Button></div>
    </>}
  </>;
}

function FactsView({ s, admin, busy, act }: ViewProps) {
  const [fmap, setFmap] = useState<unknown>(null);
  const facts = s.facts ?? [];
  const count = (g: string) => facts.filter((f) => f.group === g).length;
  const label = { mapped: 'Mapped to a bank field', needs_canonical_field: 'Needs a canonical-model field', known_gap: 'Known gap', run: 'Read from the run' };
  const look: Record<string, StatusLook> = {
    [label.mapped]: 'good', [label.needs_canonical_field]: 'problem',
    [label.known_gap]: 'proposed', [label.run]: 'proposed',
  };
  const named = Object.entries(s.export?.brief?.steps ?? {}).flatMap(([step, b]) => b.named_values.map((n) => ({ ...n, step })));
  return <>
    <p>{count('mapped')} mapped to a bank field · {count('needs_canonical_field')} need a canonical-model field · {count('known_gap')} known gaps · {count('run')} read from the run</p>
    {s.blockers?.some((b) => b.name === 'Fact map')
      ? <Message kind="error" title="Resolve fact map issues before approving the rules." />
      : s.library && !count('known_gap') ? <Message kind="information" title="Every case fact the rules use has a source." /> : null}
    <Table title="Facts the rules use" emptyText="No library yet."
      rows={facts.map((f) => ({ id: f.fact, values: { fact: f.fact, label: f.label, group: label[f.group],
        rules: f.rules, source: f.source ? `${String(f.source.from)}${f.source.path ? `: ${String(f.source.path)}` : ''}${f.source.method ? `: ${String(f.source.method)}` : ''}` : f.reason ?? 'not mapped yet' } }))}
      columns={[{ id: 'fact', label: 'Fact', searchable: true }, { id: 'label', label: 'Label', searchable: true },
        { id: 'group', label: 'Where it comes from' }, { id: 'rules', label: 'Rules', number: true }, { id: 'source', label: 'Source or gap reason' }]}
      filters={[{ columnId: 'group', label: 'Where it comes from', options: Object.values(label) }]}
      draw={(row, column) => column.id === 'group'
        ? <StatusPill look={look[String(row.values.group)]}>{String(row.values.group)}</StatusPill> : undefined}
      note="Known gaps and unsourced run facts leave their rules out of scoring. Map each case fact or record a reason." />
    {named.length > 0 && <Table title="Named values in the Setup brief" emptyText="None."
      rows={named.map((n, k) => ({ id: String(k), values: { name: n.name, value: `${String(n.value)}${n.unit ? ` ${n.unit}` : ''}`, step: n.step, source: n.source } }))}
      columns={[{ id: 'name', label: 'Named value', searchable: true }, { id: 'value', label: 'Value' },
        { id: 'step', label: 'Step' }, { id: 'source', label: 'Source' }]}
      note={`A Setup source can name one of these ({"from": "setup", "named": "<named value>"}); its value is copied when the map is saved.${s.export?.brief?.time_zone ? ` The calendar takes the brief's time zone (${s.export.brief.time_zone}) when the map gives none.` : ''}`} />}
    {admin && <>
      <JsonFile id="fact-map-file" label="Project fact map" onRead={setFmap}
        help="Each fact: a bank field, a derivation (method and parameters), a Setup value (or a named value of the Setup brief), or the run's step record or trace." />
      <div className="actions"><Button disabled={busy || !fmap} onClick={() => act('fact-map', { fact_map: fmap })}>Save fact map</Button></div>
    </>}
  </>;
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
  const kinds = check?.case_kinds ?? [];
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
      <Table title="Rule coverage from cases" emptyText="No graded rules."
        rows={check.rule_coverage.map((r) => ({ id: r.rule, values: { rule: r.rule, kind: r.kind, cases: r.cases,
          rows: `${r.rows_reached} / ${r.rows}`, reached: r.cases ? 'Reached' : 'No case' } }))}
        columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'kind', label: 'Graded on' },
          { id: 'cases', label: 'Cases where it applies', number: true }, { id: 'rows', label: 'Rows reached' }]}
        filters={[{ columnId: 'reached', label: 'Reached', options: ['Reached', 'No case'] }]}
        note="A graded rule no case reaches is a coverage gap: describe or build a situation for it below." />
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
