'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { LongTextBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Progress, type ProgressState } from '../../../vendor/screen-parts/src/widgets/progress';
import { RecordView } from '../../../vendor/screen-parts/src/widgets/showing';
import { StatusPill } from '../../../vendor/screen-parts/src/widgets/status-pill';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';

/** Data Studio (owner's design, 1 Jan 2027): two tabs, Data sets for run and Request data. */
export const DATA_VIEWS = [
  { key: 'sets', label: 'Data sets for run' },
  { key: 'request', label: 'Request data' },
] as const;

type Scalar = string | number | boolean;
type FactValue = Scalar | Scalar[] | { from: string; to: string } | null | undefined;
type BankCase = { case_id: string; case_kind: string; withdrawn: boolean };
type RequestMeta = { name: string; reason: string; scenario?: string; group: string; part: number; parts: number;
  remaining: unknown[] };
type RequestEntry = {
  id: string; summary: string; sent_at: string;
  state?: 'queued' | 'running' | 'succeeded' | 'failed';
  progress?: { stage: string; total?: number; completed?: number; next_part_refused?: string };
  receipt?: { added?: { case_ids: string[] }; refused?: Record<string, string | Record<string, string>>;
    dataset?: { version: number };
    cases?: { case_id: string; checks?: { fact: string; asked: unknown; read_back: unknown; ok: boolean }[] }[] };
  evidence: { description?: string; requested_by?: string; requested_by_id?: string; case_kind?: string;
    count?: number; estimated_seconds?: number; request?: RequestMeta };
};
type StudioView = {
  bank: { revision: number; cases: BankCase[]; case_kinds: string[] };
  proven_cases: string[];
  history: { requests: RequestEntry[] };
};
type Coverage = { rule: string; passing: number; failing_or_missing: number };
type DataSet = {
  id: string; version: number; name: string; reason: string | null; applications: number;
  usable_for_run: boolean; why_not: string | null; saved_by: string; saved_at: string;
  deciding_rule_coverage: Coverage[]; cases: { case_id: string; case_kind: string; split?: string }[];
};
type Fact = { fact: string; label: string; value: FactValue; quote?: string };
type Found = {
  valid: boolean; missing: string[]; note: string | null; case_ids: string[];
  asked: { case_kinds: string[]; count: number | null; facts: Fact[]; outside: { quote: string; why: string }[];
    model?: { model?: string; route?: string } };
  bank: { applications: number; candidates: number; matching: number; proven_solvable: number };
  cases: { case_id: string; case_kind: string; facts: Record<string, FactValue> }[];
  deciding_rule_coverage: Coverage[];
};
type Checked = {
  id: string; applications: number; model?: { model?: string; route?: string };
  situations: { case_kind: string; cases: number; facts: Fact[] }[];
};

const text = (value: unknown): string => value === null || value === undefined ? '—'
  : Array.isArray(value) ? value.map(text).join(', ') : value === true ? 'yes' : value === false ? 'no'
    : typeof value === 'object' ? `from ${(value as { from: string }).from} to ${(value as { to: string }).to}`
      : String(value).replace(/_/g, ' ');
const problem = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback;
const modelLine = (model?: { model?: string; route?: string }) =>
  `Read by ${model?.model ?? 'the in-app model'}${model?.route === 'mock' ? ' (a local mock, not a real model)' : ''}.`;

export function DataStudio({ project, view, onReadinessChange }: {
  project: string; view: string; onReadinessChange: () => void;
}) {
  const { ws } = useGym();
  const current = DATA_VIEWS.some((item) => item.key === view) ? view : 'sets';
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const page = `/gym/projects/${encodeURIComponent(project)}/data`;
  const studio = useData<StudioView>(`${base}/data-studio`);
  const running = studio.data?.history.requests.some((item) => item.state === 'queued' || item.state === 'running');
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(studio.reload, 2000);
    return () => clearInterval(timer);
  }, [running, studio.reload]);
  return <section aria-label="Data Studio">
    <h3>Data Studio</h3>
    <nav className="tabs" aria-label="Data Studio views">
      {DATA_VIEWS.map((item) => <Link key={item.key} href={`${page}/${item.key}`}
        aria-current={item.key === current ? 'page' : undefined}>{item.label}</Link>)}
    </nav>
    <Loading data={studio.data} error={studio.error}>{() => {
      const data = studio.data!;
      return <div className="grid gap-4" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 2fr)' }}>
        <InTheBank data={data} />
        <div className="flex min-w-0 flex-col gap-4">
          {current === 'sets'
            ? <DataSetsForRun base={base} requestPage={`${page}/request`} onReadinessChange={onReadinessChange} />
            : <RequestData base={base} data={data} reload={studio.reload} />}
        </div>
      </div>;
    }}</Loading>
  </section>;
}

/** Left: what is in the bank. */
function InTheBank({ data }: { data: StudioView }) {
  const cases = data.bank.cases;
  const active = cases.filter((row) => !row.withdrawn);
  const proven = new Set(data.proven_cases);
  return <section aria-label="What is in the bank" className="flex min-w-0 flex-col gap-3">
    <RecordView title="What is in the bank" sections={[{ heading: `Bank revision ${data.bank.revision}`, items: [
      { label: 'Applications', value: active.length },
      { label: 'Proven solvable', value: `${active.filter((row) => proven.has(row.case_id)).length} of ${active.length}` },
      { label: 'Case kinds', value: data.bank.case_kinds.length },
      { label: 'Withdrawn', value: cases.length - active.length },
    ] }]} />
    <Table title="Applications per case kind" emptyText="The bank has no applications for this project yet."
      rows={data.bank.case_kinds.map((kind) => ({ id: kind, values: {
        kind, count: active.filter((row) => row.case_kind === kind).length,
        proven: active.filter((row) => row.case_kind === kind && proven.has(row.case_id)).length,
      } }))}
      columns={[{ id: 'kind', label: 'Case kind' }, { id: 'count', label: 'Applications', number: true },
        { id: 'proven', label: 'Proven solvable', number: true }]}
      note="More breakdowns (for example US citizens) come later." />
  </section>;
}

/** The collapsible sample-records viewer: five records, then more on "Show more". */
function Sample({ title, rows, columns }: { title: string;
  rows: { id: string; values: Record<string, string | number> }[]; columns: { id: string; label: string }[] }) {
  const [shown, setShown] = useState(5);
  return <div className="flex flex-col gap-2">
    <Table title={title} emptyText="No records." rows={rows.slice(0, shown)} columns={columns} />
    {rows.length > shown && <div className="actions">
      <Button onClick={() => setShown(shown + 10)}>Show more ({rows.length - shown} more)</Button></div>}
  </div>;
}

function CoverageInfo({ rows }: { rows: Coverage[] }) {
  if (!rows.length) return null;
  return <Table title="Deciding-rule coverage (information only)" emptyText="No deciding rules."
    rows={rows.map((row) => ({ id: row.rule, values: { rule: row.rule, passing: row.passing,
      failing: row.failing_or_missing } }))}
    columns={[{ id: 'rule', label: 'Rule', searchable: true }, { id: 'passing', label: 'Passing cases', number: true },
      { id: 'failing', label: 'Failing or missing cases', number: true }]}
    note="Not every case runs every rule, so a rule with no passing or failing case does not stop a run." />;
}

/** Tab 1: the data sets made for this project, and New data set (Find in the bank, then Save). */
function DataSetsForRun({ base, requestPage, onReadinessChange }: {
  base: string; requestPage: string; onReadinessChange: () => void;
}) {
  const { me } = useGym();
  const sets = useData<{ data_sets: DataSet[] }>(`${base}/data-sets`);
  const [open, setOpen] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const canFind = me.profile === 'admin' || me.profile === 'rl_engineer';
  return <>
    <Loading data={sets.data} error={sets.error}>{() => {
      const rows = sets.data!.data_sets;
      const chosen = rows.find((row) => row.id === open);
      return <>
        <Table title="Data sets for this project" emptyText="No data sets yet. Make one with New data set."
          mainAction={canFind ? { label: making ? 'Close' : 'New data set', onAction: () => setMaking(!making) } : undefined}
          rows={rows.map((row) => ({ id: row.id, values: {
            version: row.version, name: row.name, reason: row.reason ?? '—', applications: row.applications,
            usable: row.usable_for_run ? 'Yes' : 'No',
          } }))}
          columns={[{ id: 'version', label: 'Version', number: true }, { id: 'name', label: 'Name', searchable: true },
            { id: 'reason', label: 'Reason' }, { id: 'applications', label: 'Applications', number: true },
            { id: 'usable', label: 'Usable for run' }]}
          draw={(row, column) => {
            if (column.id !== 'usable') return undefined;
            const set = rows.find((item) => item.id === row.id);
            return set?.usable_for_run ? <StatusPill look="good">Yes</StatusPill>
              : <StatusPill look="attention">No</StatusPill>;
          }}
          rowActions={[{ label: 'Show or hide sample', onAction: (row) => setOpen(open === row.id ? null : row.id) }]} />
        {chosen && <section aria-label={`Sample of ${chosen.name}`} className="flex flex-col gap-2">
          <h5>{chosen.name} · version {chosen.version} · sample records</h5>
          <p>Saved by {chosen.saved_by} · {when(chosen.saved_at)}{chosen.usable_for_run ? '' : ` · Not usable for run: ${chosen.why_not}`}</p>
          <Sample title={`Records of ${chosen.name}`}
            rows={chosen.cases.map((item) => ({ id: item.case_id, values: {
              case_id: item.case_id, kind: item.case_kind, split: item.split ?? '—' } }))}
            columns={[{ id: 'case_id', label: 'Application' }, { id: 'kind', label: 'Case kind' },
              { id: 'split', label: 'Split' }]} />
          <CoverageInfo rows={chosen.deciding_rule_coverage} />
        </section>}
      </>;
    }}</Loading>
    {making && canFind && <NewDataSet base={base} requestPage={requestPage} onFound={onReadinessChange}
      onSaved={() => { setMaking(false); sets.reload(); onReadinessChange(); }} />}
  </>;
}

function NewDataSet({ base, requestPage, onFound, onSaved }: {
  base: string; requestPage: string; onFound: () => void; onSaved: () => void;
}) {
  const { me } = useGym();
  const [name, setName] = useState('');
  const [reason, setReason] = useState('');
  const [description, setDescription] = useState('');
  const [found, setFound] = useState<Found | null>(null);
  const [progress, setProgress] = useState<ProgressState>({ state: 'idle' });
  const [pending, setPending] = useState(false);
  const words = { name, reason, description };
  const filled = name.trim() && reason.trim() && description.trim();
  const edit = (set: (value: string) => void) => (value: string) => { set(value); setFound(null); };

  async function find() {
    setPending(true); setFound(null);
    setProgress({ state: 'running', words: 'Reading the description and running the dataset-ready test in the bank' });
    try {
      const result = await send<Found>('POST', `${base}/data-sets/find`, words);
      setFound(result);
      setProgress({ state: 'done', produced: result.valid
        ? `${result.cases.length} applications found; every one proven solvable.` : 'The bank cannot give this data set yet.' });
      onFound();
    } catch (error) {
      setProgress({ state: 'failed', why: problem(error, 'Find in the bank did not finish.') });
    } finally { setPending(false); }
  }

  async function save() {
    if (!found) return;
    setPending(true);
    setProgress({ state: 'running', words: 'Saving the data set and running the dataset-ready test again' });
    try {
      await send('POST', `${base}/data-sets`, { ...words, case_ids: found.case_ids });
      setProgress({ state: 'done', produced: 'The data set is saved and usable for a run.' });
      onSaved();
    } catch (error) {
      setProgress({ state: 'failed', why: problem(error, 'The data set was not saved.') });
    } finally { setPending(false); }
  }

  const shownFacts = found?.asked.facts ?? [];
  return <section aria-label="New data set" className="card flex flex-col gap-3">
    <h4>New data set</h4>
    <TextBox id="data-set-name" label="Data set name" value={name} onChange={edit(setName)} limit={80} required />
    <LongTextBox id="data-set-reason" label="Reason for data set" value={reason} onChange={edit(setReason)} limit={2000}
      required />
    <LongTextBox id="data-set-description" label="Describe the data set" value={description}
      onChange={edit(setDescription)} limit={2000} required
      help="In your own words. The in-app model reads which case kinds, how many applications and which facts you mean; only facts in this project's case model are used."
      example="20 custodial applications, all made online." />
    <div className="actions"><Button look="main" disabled={pending || !filled} onClick={() => void find()}>
      Find in the bank</Button></div>
    <Progress progress={progress} />
    {found && <>
      <p>{modelLine(found.asked.model)} Case kinds: {found.asked.case_kinds.length ? found.asked.case_kinds.join(', ') : 'all'} ·
        applications: {found.asked.count ?? 'every matching one'}
        {shownFacts.length ? ` · facts: ${shownFacts.map((fact) => `${fact.label.replace(/[.]$/, '')} = ${text(fact.value)}`).join('; ')}` : ''}.</p>
      <p>The bank has {found.bank.applications} applications; {found.bank.matching} match; {found.bank.proven_solvable} of
        those are proven solvable.</p>
      {found.note && <Message kind="information" title={found.note} />}
      {found.valid
        ? <Message kind="information" title={`Valid: ${found.cases.length} applications, right answers worked out and every one proven solvable. It can be used for a run once saved.`} />
        : <Message kind="warning" title="The bank cannot give this data set yet">
          <ul>{found.missing.map((line) => <li key={line}>{line}</li>)}</ul>
          <Link href={`${requestPage}?scenario=${encodeURIComponent(description)}`}>Request data</Link>
        </Message>}
      {!!found.cases.length && <Sample title="Applications found"
        rows={found.cases.map((item) => ({ id: item.case_id, values: { case_id: item.case_id, kind: item.case_kind,
          ...Object.fromEntries(shownFacts.map((fact) => [fact.fact, text(item.facts[fact.fact])])) } }))}
        columns={[{ id: 'case_id', label: 'Application' }, { id: 'kind', label: 'Case kind' },
          ...shownFacts.map((fact) => ({ id: fact.fact, label: fact.label.replace(/[.]$/, '') }))]} />}
      <CoverageInfo rows={found.deciding_rule_coverage} />
      {me.profile === 'admin'
        ? <div className="actions"><Button look="main" disabled={pending || !found.valid} onClick={() => void save()}>
          Save data set</Button></div>
        : <p>An RL Admin saves the data set.</p>}
    </>}
  </section>;
}

/** Tab 2: the project's data requests (with the progress of one running), and New data request. */
function RequestData({ base, data, reload }: { base: string; data: StudioView; reload: () => void }) {
  const { me } = useGym();
  const [open, setOpen] = useState<string | null>(null);
  const [making, setMaking] = useState(false);
  const [issue, setIssue] = useState('');
  const [scenario, setScenario] = useState('');
  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get('scenario');
    if (asked) { setScenario(asked); setMaking(true); }
  }, []);
  const groups = new Map<string, RequestEntry[]>();
  for (const entry of [...data.history.requests].reverse()) {
    const key = entry.evidence.request?.group ?? entry.id;
    groups.set(key, [...(groups.get(key) ?? []), entry]);
  }
  const requests = [...groups.entries()].reverse().map(([key, parts]) => {
    const meta = parts[0].evidence.request;
    const refused = parts.find((part) => part.state === 'failed') ?? null;
    const nextRefused = parts.map((part) => part.progress?.next_part_refused).find(Boolean);
    const waiting = parts.find((part) => !part.state);
    const state = refused || nextRefused ? 'Refused'
      : parts.some((part) => part.state === 'queued' || part.state === 'running') ? 'Being made'
        : waiting ? 'Checked, not sent'
          : meta && parts.length < meta.parts ? 'Being made' : 'Added to the bank';
    return { key, parts, meta, state, waiting, refused, nextRefused };
  });
  const active = data.history.requests.filter((item) => item.state === 'queued' || item.state === 'running');
  const chosen = requests.find((item) => item.key === open);

  async function sendRequest(id: string) {
    setIssue('');
    try {
      await send('POST', `${base}/data-studio/requests/${encodeURIComponent(id)}/make`, {});
      reload();
    } catch (error) { setIssue(problem(error, 'The request was not sent.')); }
  }

  const canAsk = me.profile === 'admin' || me.profile === 'rl_engineer';
  return <>
    {active.map((item) => <Progress key={item.id} progress={{ state: 'running',
      words: `${item.evidence.request?.name ?? item.summary}${item.evidence.request
        ? ` (part ${item.evidence.request.part} of ${item.evidence.request.parts})` : ''}: ${item.progress?.stage ?? 'Waiting for Studio'}` }} />)}
    {issue && <Message kind="error" title={issue} />}
    <Table title="Data requests for this project" emptyText="No data requests yet."
      mainAction={canAsk ? { label: making ? 'Close' : 'New data request', onAction: () => setMaking(!making) } : undefined}
      rows={requests.map((item) => ({ id: item.key, values: {
        name: item.meta?.name ?? item.parts[0].summary, reason: item.meta?.reason ?? item.parts[0].evidence.description ?? '—',
        applications: item.parts.reduce((sum, part) => sum + (part.evidence.count ?? 0), 0),
        parts: item.meta ? `${item.parts.length} of ${item.meta.parts}` : '1 of 1',
        state: item.state, by: `${item.parts[0].evidence.requested_by ?? '—'} · ${when(item.parts[0].sent_at)}`,
      } }))}
      columns={[{ id: 'name', label: 'Request', searchable: true }, { id: 'reason', label: 'Reason' },
        { id: 'applications', label: 'Applications', number: true }, { id: 'parts', label: 'Situations' },
        { id: 'state', label: 'State' }, { id: 'by', label: 'Asked by' }]}
      draw={(row, column) => column.id === 'state' ? <StatusPill look={row.values.state === 'Added to the bank' ? 'good'
        : row.values.state === 'Refused' ? 'problem' : 'proposed'}>{String(row.values.state)}</StatusPill> : undefined}
      rowActions={[
        { label: 'Show or hide sample', onAction: (row) => setOpen(open === row.id ? null : row.id) },
        ...(canAsk ? [{ label: 'Send', onAction: (row: { id: string }) => {
          const item = requests.find((request) => request.key === row.id);
          if (item?.waiting && item.waiting.evidence.requested_by_id === me.id) void sendRequest(item.waiting.id);
          else setIssue('Only a checked request you asked for yourself, not yet sent, can be sent.');
        } }] : []),
      ]} />
    {chosen && <RequestSample request={chosen} />}
    {making && canAsk && <NewDataRequest base={base} initial={scenario}
      onChecked={() => reload()} onSent={() => { setMaking(false); reload(); }} />}
  </>;
}

function RequestSample({ request }: { request: { meta?: RequestMeta; parts: RequestEntry[]; refused: RequestEntry | null;
  nextRefused?: string } }) {
  const facts = [...new Set(request.parts.flatMap((part) => (part.receipt?.cases ?? [])
    .flatMap((made) => (made.checks ?? []).map((check) => check.fact))))];
  const rows = request.parts.flatMap((part) => (part.receipt?.cases ?? []).map((made) => ({ id: made.case_id, values: {
    case_id: made.case_id, kind: part.evidence.case_kind ?? '—',
    ...Object.fromEntries((made.checks ?? []).map((check) => [check.fact,
      `${text(check.read_back)}${check.ok ? '' : ` (asked ${text(check.asked)})`}`])),
  } })));
  const refusals = request.parts.flatMap((part) => Object.entries(part.receipt?.refused ?? {}).map(([key, reason]) =>
    `${key}: ${typeof reason === 'string' ? reason : Object.values(reason).join('; ')}`));
  return <section aria-label="Sample of the request" className="flex flex-col gap-2">
    <h5>{request.meta?.name ?? request.parts[0].summary} · sample records</h5>
    {request.meta?.scenario && <p>Scenario: {request.meta.scenario}</p>}
    {!!refusals.length && <Message kind="error" title="Refused"><ul>{refusals.map((line) => <li key={line}>{line}</li>)}</ul></Message>}
    {request.nextRefused && <Message kind="error" title={`The next situation was not sent: ${request.nextRefused}`} />}
    <Sample title="Applications made" rows={rows}
      columns={[{ id: 'case_id', label: 'Application' }, { id: 'kind', label: 'Case kind' },
        ...facts.map((fact) => ({ id: fact, label: fact.replace(/_/g, ' ') }))]} />
  </section>;
}

function NewDataRequest({ base, initial, onChecked, onSent }: { base: string; initial: string; onChecked: () => void;
  onSent: () => void }) {
  const [name, setName] = useState('');
  const [reason, setReason] = useState('');
  const [scenario, setScenario] = useState(initial);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [progress, setProgress] = useState<ProgressState>({ state: 'idle' });
  const [pending, setPending] = useState(false);
  useEffect(() => { if (initial) setScenario(initial); }, [initial]);
  const edit = (set: (value: string) => void) => (value: string) => { set(value); setChecked(null); };

  async function check() {
    setPending(true); setChecked(null);
    setProgress({ state: 'running', words: 'Reading the scenario and checking it against the case model' });
    try {
      const result = await send<Checked>('POST', `${base}/data-requests/check`, { name, reason, description: scenario });
      setChecked(result);
      setProgress({ state: 'done', produced: `The request is fine: ${result.applications} applications. Nothing is made until you send it.` });
      onChecked();
    } catch (error) {
      setProgress({ state: 'failed', why: problem(error, 'The request could not be checked.') });
    } finally { setPending(false); }
  }

  async function sendIt() {
    if (!checked) return;
    setPending(true);
    try {
      await send('POST', `${base}/data-studio/requests/${encodeURIComponent(checked.id)}/make`, {});
      setProgress({ state: 'done', produced: 'Sent. Studio\'s generator is making the applications; they are added to the bank.' });
      onSent();
    } catch (error) {
      setProgress({ state: 'failed', why: problem(error, 'The request was not sent.') });
    } finally { setPending(false); }
  }

  return <section aria-label="New data request" className="card flex flex-col gap-3">
    <h4>New data request</h4>
    <TextBox id="request-name" label="Request name" value={name} onChange={edit(setName)} limit={80} required />
    <LongTextBox id="request-reason" label="Reason" value={reason} onChange={edit(setReason)} limit={2000} required />
    <LongTextBox id="request-scenario" label="Describe the scenario" value={scenario} onChange={edit(setScenario)}
      limit={2000} required
      help="In your own words. The in-app model works out the kinds of application, how many, and the facts they must have. You never give the right answer; the rules work it out."
      example="Ten teen joint applications where the adult has no proof of parenthood." />
    <div className="actions"><Button look="main" disabled={pending || !name.trim() || !reason.trim() || !scenario.trim()}
      onClick={() => void check()}>Check request</Button></div>
    <Progress progress={progress} />
    {checked && <>
      <p>{modelLine(checked.model)} {checked.applications} applications in {checked.situations.length}
        {checked.situations.length === 1 ? ' situation' : ' situations'}.</p>
      <Table title="What will be made" emptyText="No situations."
        rows={checked.situations.map((item, index) => ({ id: String(index), values: { kind: item.case_kind,
          cases: item.cases, facts: item.facts.map((fact) => `${fact.label.replace(/[.]$/, '')} = ${text(fact.value)}`).join('; ') } }))}
        columns={[{ id: 'kind', label: 'Case kind' }, { id: 'cases', label: 'Applications', number: true },
          { id: 'facts', label: 'Facts' }]}
        note="Studio's generator gives no preview before it makes the applications. New data is only added to the bank." />
      <div className="actions"><Button look="main" disabled={pending} onClick={() => void sendIt()}>Send</Button></div>
    </>}
  </section>;
}
