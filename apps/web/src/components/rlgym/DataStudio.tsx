'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { send, wsBase } from './api';
import { Loading, useData, useGym } from './ui';

type BankCase = {
  case_id: string;
  case_kind: string;
  subject_party_id: string | null;
  opened_on: string;
  trigger: string;
  status: string;
  withdrawn: boolean;
};

type Dataset = {
  id: string;
  version: number;
  actor_name: string;
  saved_at: string;
  suite_versions: number[];
  saved_suite_ids?: string[];
  document: { case_set_name: string; cases: { case_id: string }[]; bank: { revision: number } };
};

type CaseCheck = {
  answers: Record<string, { answer: unknown; trace: { id: string; node: string; row?: number }[] }>;
  failures: Record<string, string>;
  proof_sha256?: string;
  right_answer?: { ready: boolean; summary: string };
};
type RequestEntry = { id: string; summary: string; sent_at: string;
  state?: 'queued' | 'running' | 'succeeded' | 'failed';
  progress?: { stage: string; total: number; completed: number };
  receipt?: { added?: { case_ids: string[] }; refused?: Record<string, string | Record<string, string>>;
    dataset?: { version: number }; suite?: { version: number };
    cases?: SituationCase[] };
  evidence: {
    description?: string; requested_by?: string; requested_role?: string; records?: Record<string, number> | null;
    decision_preview?: { blocked: boolean; reason: string | null; limit: number;
      answers: { answer: string; share: number; decision_right: number; cases: number }[] };
    preview_id?: string; estimated_seconds?: number; rule?: string; expected?: unknown;
    situation?: { model: string; catalog_sha256: string;
      situations: { facts: { fact: string; value: unknown }[]; cases: number }[] };
  };
};
type SituationCase = { case_id: string; situation?: number; proof_sha256?: string; failures?: Record<string, string>;
  checks?: { fact: string; asked: unknown; read_back: unknown; ok: boolean }[]; rows?: Record<string, number> };
const shown = (value: unknown) => typeof value === 'string' ? value : JSON.stringify(value);
type Refinement = { model: string; proposal: {
  case_kind: string; count: number; rule: string; expected: Record<string, unknown>;
  required_records: string[]; required_tools: string[];
} };
type StudioView = {
  library_graded?: boolean;
  bank: { model_ref?: string; revision: number; cases: BankCase[]; case_kinds: string[] };
  proven_cases: string[];
  versions: Dataset[];
  history: { limit: number; requests: RequestEntry[]; withdrawals: {
    case_id: string; reason: string; at: string; details: { actor_name: string };
  }[] };
};
const tabs = ['Coverage and sample', 'Ask for data', 'Case browser', 'Dataset versions', 'Request record'] as const;

function CaseRecords({ path, library }: { path: string; library?: boolean }) {
  const records = useData<{ records: Record<string, Record<string, unknown>[]>; check: CaseCheck | null }>(path);
  return <Loading data={records.data} error={records.error}>
    {() => <>
      {records.data?.check ? <>
        {Object.entries(records.data.check.answers).map(([ref, result]) => <details key={ref}>
          <summary>Right answer · {ref}</summary>
          <pre>{JSON.stringify(result.answer, null, 2)}</pre>
          <ul>{result.trace.map((entry) => <li key={entry.id}>{entry.node}{entry.row ? ` · Row ${entry.row}` : ''}</li>)}</ul>
        </details>)}
        {Object.entries(records.data.check.failures).map(([ref, reason]) => <p key={ref}>{ref} · {reason}</p>)}
        {records.data.check.proof_sha256 && <p>Solvability proof <code>{records.data.check.proof_sha256}</code></p>}
        {records.data.check.right_answer && <p>{records.data.check.right_answer.summary}</p>}
      </> : <p>Case checks are pending. {library
          ? 'Use Dataset ready to make answers for the saved dataset version.'
          : 'Run Make evals ready on its saved dataset version.'}</p>}
      {Object.entries(records.data?.records ?? {}).map(([kind, rows]) =>
      <details key={kind}><summary>{kind} ({rows.length})</summary>
        <pre>{JSON.stringify(rows, null, 2)}</pre></details>)}
    </>}
  </Loading>;
}

export function DataStudio({ project }: { project: string }) {
  const { ws, me, refreshTodo } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const { data, error, reload } = useData<StudioView>(`${base}/data-studio`);
  const [tab, setTab] = useState<(typeof tabs)[number]>(tabs[0]);
  const [selected, setSelected] = useState<BankCase | null>(null);
  const [reason, setReason] = useState('');
  const [name, setName] = useState('');
  const [size, setSize] = useState(10);
  const [seed, setSeed] = useState(20261121);
  const [check, setCheck] = useState(15);
  const [test, setTest] = useState(15);
  const [firstProperty, setFirstProperty] = useState('application_type');
  const [secondProperty, setSecondProperty] = useState('');
  const [chosen, setChosen] = useState<string[]>([]);
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const [requestKind, setRequestKind] = useState('');
  const [requestCount, setRequestCount] = useState(1);
  const [requestText, setRequestText] = useState('');
  const [requestSuite, setRequestSuite] = useState('');
  const [design, setDesign] = useState('');
  const [inspection, setInspection] = useState<string | null>(null);
  const [caseVersion, setCaseVersion] = useState('');
  const [suggestion, setSuggestion] = useState<Refinement | null>(null);
  const [useSuggestion, setUseSuggestion] = useState(false);
  const making = data?.history.requests.some((item) => item.state === 'queued' || item.state === 'running');
  useEffect(() => {
    if (!making) return;
    const timer = setInterval(reload, 1000);
    return () => clearInterval(timer);
  }, [making, reload]);

  function inspect(row: BankCase | null, revision: number) {
    setSelected(row);
    setReason('');
    setInspection(row && (!row.withdrawn || revision !== data?.bank.revision)
      ? `${base}/data-studio/cases/${encodeURIComponent(row.case_id)}?${new URLSearchParams({
        case_kind: row.case_kind, revision: String(revision),
      })}` : null);
  }

  async function act(path: string, body: Record<string, unknown>) {
    setPending(true);
    setIssue('');
    try {
      await send('POST', base + path, body);
      setReason('');
      setSelected(null);
      setInspection(null);
      reload();
      refreshTodo();
      if (path === '/dataset-versions') setTab('Dataset versions');
      if (path === '/data-studio/requests') setTab('Request record');
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The action could not be completed.');
    } finally {
      setPending(false);
    }
  }

  async function refine() {
    setPending(true);
    setIssue('');
    setUseSuggestion(false);
    try {
      setSuggestion(await send<Refinement>('POST', base + '/data-studio/refine', { description: requestText }));
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The request could not be refined.');
    } finally {
      setPending(false);
    }
  }

  return (
    <section aria-label="Data Studio">
      <h3>Data Studio</h3>
      <nav className="row" aria-label="Data Studio views">
        {tabs.map((value) => <Button key={value} onClick={() => { setTab(value); setIssue(''); }}
          look={tab === value ? 'main' : undefined} aria-pressed={tab === value}>{value}</Button>)}
      </nav>
      {issue && <Message kind="error" title={issue} />}
      <Loading data={data} error={error}>{() => {
        if (!data) return null;
        const view = data;
        const cases = view.bank.cases;
        const active = cases.filter((row) => !row.withdrawn);
        const kinds = view.bank.case_kinds;
        const snapshotBank = view.bank.model_ref === 'synthetic-bank@1';
        if (tab === 'Ask for data') return <form className="card" onSubmit={(event) => {
          event.preventDefault();
          let caseDesign: unknown;
          if (snapshotBank) {
            try {
              caseDesign = JSON.parse(design);
            } catch {
              setIssue('Enter the case design as valid JSON.');
              return;
            }
          }
          void act('/data-studio/requests', {
            case_kind: requestKind, count: requestCount, description: requestText,
            ...(useSuggestion && suggestion ? {
              ...suggestion.proposal, case_kind: requestKind, count: requestCount, refinement: suggestion.model,
            } : {}),
            ...(snapshotBank ? { case_design: caseDesign,
              ...(view.library_graded ? {} : { suite_version_id: requestSuite }) } : {}),
          });
        }}>
          {snapshotBank && !view.library_graded && <label>Saved suite <select required value={requestSuite}
            onChange={(event) => setRequestSuite(event.target.value)}>
            <option value="">Choose the suite that needs data</option>
            {view.versions.flatMap((version) => (version.saved_suite_ids ?? []).map((id, index) =>
              <option key={id} value={id}>Suite {version.suite_versions[index]} · {version.document.case_set_name}</option>))}
          </select></label>}
          <label>Case kind <select required value={requestKind} onChange={(event) => setRequestKind(event.target.value)}>
            <option value="">Choose a case kind</option>
            {kinds.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
          </select></label>
          <label>Number of cases <input type="number" required min={1} max={view.history.limit} value={requestCount}
            onChange={(event) => setRequestCount(event.target.valueAsNumber)} /></label>
          <label>What synthetic cases are missing? <textarea required maxLength={2000} value={requestText}
            onChange={(event) => {
              setRequestText(event.target.value);
              setSuggestion(null);
              setUseSuggestion(false);
            }} /></label>
          {snapshotBank && <label>Case design (JSON) <textarea required value={design}
            onChange={(event) => setDesign(event.target.value)} /></label>}
          <Button type="button" onClick={() => void refine()} disabled={pending || !requestText.trim()}>Refine with AI</Button>
          {suggestion && <section>
            <p>{suggestion.proposal.count} cases · {suggestion.proposal.case_kind} · {suggestion.proposal.rule}</p>
            <p>Requested outcome {JSON.stringify(suggestion.proposal.expected)}</p>
            <p>Records {suggestion.proposal.required_records.join(', ')} · Tools {suggestion.proposal.required_tools.join(', ')}</p>
            <label><input type="checkbox" checked={useSuggestion} onChange={(event) => {
              setUseSuggestion(event.target.checked);
              if (event.target.checked) {
                setRequestKind(suggestion.proposal.case_kind);
                setRequestCount(suggestion.proposal.count);
              }
            }} /> Use this proposal</label>
          </section>}
          <Button type="submit" look="main" disabled={pending}>Preview request</Button>
        </form>;
        if (tab === 'Request record') return <section>
          {view.history.requests.map((entry) => <article className="card" key={entry.id}>
            <h4>{entry.summary}</h4><p>{entry.evidence.description}</p>
            <small>{entry.evidence.requested_by} {entry.evidence.requested_role &&
              (entry.evidence.requested_role === 'admin' ? '· RL Admin' : '· RL Engineer')} · {new Date(entry.sent_at).toLocaleString()}</small>
            {entry.evidence.records && <ul>{Object.entries(entry.evidence.records).map(([kind, count]) =>
              <li key={kind}>{kind} · {count}</li>)}</ul>}
            {entry.evidence.situation && <section>
              <p>Studio makes these cases on {entry.evidence.situation.model} from the situation's facts.</p>
              <ul>{entry.evidence.situation.situations.map((item, index) => <li key={index}>
                {item.cases} {item.cases === 1 ? 'case' : 'cases'}: {item.facts.map((fact) =>
                  `${fact.fact} = ${shown(fact.value)}`).join(' · ')}
              </li>)}</ul>
            </section>}
            {entry.evidence.estimated_seconds && <p>Estimated time about {entry.evidence.estimated_seconds} seconds</p>}
            {entry.evidence.rule && <p>{entry.evidence.rule} · {JSON.stringify(entry.evidence.expected)}</p>}
            {entry.evidence.decision_preview && <section aria-label="Projected decisions">
              <p>Projected decisions · {(entry.evidence.decision_preview.limit * 100).toLocaleString()}% limit</p>
              <ul>{entry.evidence.decision_preview.answers.map((answer) => <li key={answer.answer}>
                {answer.answer} · {answer.decision_right} of {answer.cases} · {(answer.share * 100).toLocaleString()}%
              </li>)}</ul>
              {entry.evidence.decision_preview.reason && <Message kind="error"
                title={entry.evidence.decision_preview.reason} />}
            </section>}
            {!entry.state && entry.evidence.estimated_seconds && !entry.evidence.decision_preview?.blocked &&
              <Button disabled={pending} onClick={() => void act(
                `/data-studio/requests/${encodeURIComponent(entry.id)}/make`, {},
              )}>Make the cases</Button>}
            {entry.state === 'queued' && <p>Waiting to make the cases</p>}
            {entry.progress && <div><p>{entry.progress.stage}</p>
              <progress aria-label="Case generation progress" max={entry.progress.total} value={entry.progress.completed} />
            </div>}
            {entry.receipt?.added && <p>Added {entry.receipt.added.case_ids.join(', ')}</p>}
            {entry.receipt?.suite && <p>Dataset version {entry.receipt.dataset?.version} · Suite version {entry.receipt.suite.version}</p>}
            {view.library_graded && entry.receipt?.dataset && !entry.receipt.suite && <p>
              Dataset version {entry.receipt.dataset.version} · <Link
                href={`/gym/projects/${encodeURIComponent(project)}/library?step=dataset`}>Make dataset ready</Link>
            </p>}
            {!!entry.receipt?.cases?.length && <table>
              <thead><tr><th>Case</th><th>{entry.evidence.decision_preview ? 'Solvability' : 'Facts as asked and as read back from the bank'}</th>
                {!entry.evidence.decision_preview && <th>Rows added</th>}</tr></thead>
              <tbody>{entry.receipt.cases.map((made) => <tr key={made.case_id}>
                <td>{made.case_id}</td>
                <td>{entry.evidence.decision_preview
                  ? made.proof_sha256 ? 'Proven solvable' : Object.values(made.failures ?? {}).join(' · ')
                    || (view.library_graded ? 'Waiting for Dataset ready' : 'Proof unavailable')
                  : (made.checks ?? []).map((check) =>
                  `${check.fact}: ${shown(check.asked)} → ${shown(check.read_back)} ${check.ok ? '✓' : '✗'}`).join(' · ')}</td>
                {!entry.evidence.decision_preview && <td>{Object.entries(made.rows ?? {}).map(([kind, count]) => `${kind} ${count}`).join(' · ')}</td>}
              </tr>)}</tbody>
            </table>}
            {Object.entries(entry.receipt?.refused ?? {}).map(([caseId, reason]) =>
              <p key={caseId}>{caseId} · {typeof reason === 'string' ? reason : Object.entries(reason)
                .map(([rule, detail]) => `${rule} · ${detail}`).join(' · ')}</p>)}
          </article>)}
          {view.history.withdrawals.map((entry) => <article className="card" key={`${entry.case_id}:${entry.at}`}>
            <h4>Withdrew {entry.case_id}</h4><p>{entry.reason}</p>
            <small>{entry.details.actor_name} · {new Date(entry.at).toLocaleString()}</small>
          </article>)}
          {!view.history.requests.length && !view.history.withdrawals.length && <p>No requests or withdrawals.</p>}
        </section>;
        if (tab === 'Dataset versions') return <table>
          <thead><tr><th>Version</th><th>Case set</th><th>Case count</th><th>New cases</th><th>Bank revision</th><th>Saved by</th><th>Suite versions</th></tr></thead>
          <tbody>{view.versions.map((version, index) => {
            const prior = new Set(view.versions[index + 1]?.document.cases.map((row) => row.case_id));
            return <tr key={version.id}><td>{version.version}</td><td>{version.document.case_set_name}</td>
              <td>{version.document.cases.length}</td>
              <td>{version.document.cases.filter((row) => !prior.has(row.case_id)).length}</td>
              <td>{version.document.bank.revision}</td><td>{version.actor_name}</td>
              <td>{version.suite_versions.length ? version.suite_versions.join(', ') : '—'}</td></tr>;
          })}</tbody>
        </table>;
        if (tab === 'Case browser') {
          const version = view.versions.find((entry) => entry.id === caseVersion);
          const revision = version?.document.bank.revision ?? view.bank.revision;
          const historicalIds = new Set(version?.document.cases.map((entry) => entry.case_id));
          const catalog = version ? cases.filter((entry) => historicalIds.has(entry.case_id)) : cases;
          return <>
          {view.versions.length > 0 && <label>Bank snapshot <select value={caseVersion} onChange={(event) => {
            setCaseVersion(event.target.value);
            inspect(null, view.bank.revision);
          }}>
            <option value="">Current bank</option>
            {view.versions.map((entry) => <option key={entry.id} value={entry.id}>
              Dataset {entry.version} · {entry.document.case_set_name}
            </option>)}
          </select></label>}
          <label>Case <select value={selected?.case_id ?? ''} onChange={(event) => {
            inspect(catalog.find((row) => row.case_id === event.target.value) ?? null, revision);
          }}>
            <option value="">Choose a case</option>
            {catalog.map((row) => <option key={row.case_id} value={row.case_id}>
              {row.case_id} · {row.case_kind}{row.withdrawn ? ' · Withdrawn' : ''}
            </option>)}
          </select></label>
          {selected && <div className="card">
            <dl>
              <dt>Subject customer</dt><dd>{selected.subject_party_id ?? 'Missing'}</dd>
              <dt>Opened</dt><dd>{selected.opened_on}</dd>
              <dt>Trigger</dt><dd>{selected.trigger}</dd>
              <dt>Status</dt><dd>{selected.withdrawn ? 'Withdrawn' : selected.status}</dd>
            </dl>
            {inspection && <CaseRecords key={inspection} path={inspection} library={view.library_graded} />}
            {me.profile === 'admin' && !version && !selected.withdrawn && <form onSubmit={(event) => {
              event.preventDefault();
              void act(`/data-studio/cases/${encodeURIComponent(selected.case_id)}/withdraw`,
                { case_kind: selected.case_kind, reason: reason.trim() });
            }}>
              <label>Withdrawal reason <textarea required maxLength={2000} value={reason}
                onChange={(event) => setReason(event.target.value)} /></label>
              <Button type="submit" disabled={pending || !reason.trim()}>Withdraw case</Button>
            </form>}
          </div>}
          </>;
        }
        return <>
          <table>
            <thead><tr><th>Case kind</th><th>In the bank</th><th>Proven solvable</th><th>Withdrawn</th></tr></thead>
            <tbody>{kinds.map((kind) => <tr key={kind}><td>{kind}</td>
              <td>{cases.filter((row) => row.case_kind === kind).length}</td>
              <td>{active.filter((row) => row.case_kind === kind && view.proven_cases.includes(row.case_id)).length}</td>
              <td>{cases.filter((row) => row.case_kind === kind && row.withdrawn).length}</td>
            </tr>)}</tbody>
          </table>
          <form className="card" onSubmit={(event) => {
            event.preventDefault();
            void act('/dataset-versions', { case_ids: chosen.length ? chosen : null, sample_size: size, case_set_name: name,
              sampling_seed: seed, check_share: check, test_share: test,
              stratify_by: [firstProperty, secondProperty].filter(Boolean) });
          }}>
            <label>Case set name <input autoComplete="off" required maxLength={80} value={name}
              onChange={(event) => setName(event.target.value)} /></label>
            <label>Sample size <input type="number" required min={10} max={active.length} value={size}
              onChange={(event) => setSize(event.target.valueAsNumber)} /></label>
            <label>Sampling seed <input type="number" required value={seed}
              onChange={(event) => setSeed(event.target.valueAsNumber)} /></label>
            {[{ label: 'Split by', value: firstProperty, set: setFirstProperty, other: secondProperty },
              { label: 'Second property', value: secondProperty, set: setSecondProperty, other: firstProperty }].map((field, index) =>
              <label key={field.label}>{field.label} <select value={field.value} onChange={(event) => field.set(event.target.value)}>
                {index === 1 && <option value="">None</option>}
                {[['application_type', 'Case kind'], ['completeness', 'Completeness'], ['product', 'Product'],
                  ['edge_case', 'Edge case'], ['edge_family', 'Edge-case family']].map(([value, label]) =>
                    <option key={value} value={value} disabled={value === field.other}>{label}</option>)}
              </select></label>)}
            <label>Check share (%) <input type="number" required min={1} max={98} value={check}
              onChange={(event) => setCheck(event.target.valueAsNumber)} /></label>
            <label>Locked test share (%) <input type="number" required min={1} max={98} value={test}
              onChange={(event) => setTest(event.target.valueAsNumber)} /></label>
            <label>Own cases (optional) <select multiple value={chosen} onChange={(event) =>
              setChosen(Array.from(event.target.selectedOptions, (option) => option.value))}>
              {active.map((row) => <option key={row.case_id} value={row.case_id}>{row.case_id}</option>)}
            </select></label>
            {me.profile === 'admin' && <Button look="main" type="submit"
              disabled={pending || active.length < 10}>Save dataset version</Button>}
          </form>
          <Link href={`/gym/projects/${encodeURIComponent(project)}/suites`}>View suites</Link>
        </>;
      }}</Loading>
    </section>
  );
}
