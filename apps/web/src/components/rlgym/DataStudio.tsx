'use client';

import { useState } from 'react';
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
  document: { case_set_name: string; cases: { case_id: string }[]; bank: { revision: number } };
};

type RequestEntry = { id: string; summary: string; sent_at: string; evidence: {
  description?: string; requested_by?: string; records?: Record<string, number>;
} };
type StudioView = {
  bank: { revision: number; cases: BankCase[] };
  versions: Dataset[];
  history: { limit: number; requests: RequestEntry[]; withdrawals: {
    case_id: string; reason: string; at: string; details: { actor_name: string };
  }[] };
};
const tabs = ['Coverage and sample', 'Ask for data', 'Case browser', 'Dataset versions', 'Request record'] as const;

function CaseRecords({ path }: { path: string }) {
  const records = useData<Record<string, Record<string, unknown>[]>>(path);
  return <Loading data={records.data} error={records.error}>
    {() => Object.entries(records.data ?? {}).map(([kind, rows]) =>
      <details key={kind}><summary>{kind} ({rows.length})</summary>
        <pre>{JSON.stringify(rows, null, 2)}</pre></details>)}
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
  const [inspection, setInspection] = useState<string | null>(null);

  function inspect(row: BankCase | null, revision: number) {
    setSelected(row);
    setReason('');
    setInspection(row && !row.withdrawn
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
        const kinds = [...new Set(cases.map((row) => row.case_kind))];
        if (tab === 'Ask for data') return <form className="card" onSubmit={(event) => {
          event.preventDefault();
          void act('/data-studio/requests', {
            case_kind: requestKind, count: requestCount, description: requestText,
          });
        }}>
          <label>Case kind <select required value={requestKind} onChange={(event) => setRequestKind(event.target.value)}>
            <option value="">Choose a case kind</option>
            {kinds.map((kind) => <option key={kind} value={kind}>{kind}</option>)}
          </select></label>
          <label>Number of cases <input type="number" required min={1} max={view.history.limit} value={requestCount}
            onChange={(event) => setRequestCount(event.target.valueAsNumber)} /></label>
          <label>What synthetic cases are missing? <textarea required maxLength={2000} value={requestText}
            onChange={(event) => setRequestText(event.target.value)} /></label>
          <Button type="submit" look="main" disabled={pending}>Preview request</Button>
        </form>;
        if (tab === 'Request record') return <section>
          {view.history.requests.map((entry) => <article className="card" key={entry.id}>
            <h4>{entry.summary}</h4><p>{entry.evidence.description}</p>
            <small>{entry.evidence.requested_by} · {new Date(entry.sent_at).toLocaleString()}</small>
            {entry.evidence.records && <ul>{Object.entries(entry.evidence.records).map(([kind, count]) =>
              <li key={kind}>{kind} · {count}</li>)}</ul>}
          </article>)}
          {view.history.withdrawals.map((entry) => <article className="card" key={`${entry.case_id}:${entry.at}`}>
            <h4>Withdrew {entry.case_id}</h4><p>{entry.reason}</p>
            <small>{entry.details.actor_name} · {new Date(entry.at).toLocaleString()}</small>
          </article>)}
          {!view.history.requests.length && !view.history.withdrawals.length && <p>No requests or withdrawals.</p>}
        </section>;
        if (tab === 'Dataset versions') return <table>
          <thead><tr><th>Version</th><th>Case set</th><th>Case count</th><th>New cases</th><th>Bank revision</th><th>Saved by</th></tr></thead>
          <tbody>{view.versions.map((version, index) => {
            const prior = new Set(view.versions[index + 1]?.document.cases.map((row) => row.case_id));
            return <tr key={version.id}><td>{version.version}</td><td>{version.document.case_set_name}</td>
              <td>{version.document.cases.length}</td>
              <td>{version.document.cases.filter((row) => !prior.has(row.case_id)).length}</td>
              <td>{version.document.bank.revision}</td><td>{version.actor_name}</td></tr>;
          })}</tbody>
        </table>;
        if (tab === 'Case browser') return <>
          <label>Case <select value={selected?.case_id ?? ''} onChange={(event) => {
            inspect(cases.find((row) => row.case_id === event.target.value) ?? null, view.bank.revision);
          }}>
            <option value="">Choose a case</option>
            {cases.map((row) => <option key={row.case_id} value={row.case_id}>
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
            {inspection && <CaseRecords key={inspection} path={inspection} />}
            {me.profile === 'admin' && !selected.withdrawn && <form onSubmit={(event) => {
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
        return <>
          <table>
            <thead><tr><th>Case kind</th><th>In the bank</th><th>Withdrawn</th></tr></thead>
            <tbody>{kinds.map((kind) => <tr key={kind}><td>{kind}</td>
              <td>{cases.filter((row) => row.case_kind === kind).length}</td>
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
