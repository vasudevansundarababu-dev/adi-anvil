'use client';

import Link from 'next/link';
import { useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { send, wsBase } from './api';
import { Loading, useData, useGym } from './ui';

type Part = { ready: boolean; pin: Record<string, unknown> | unknown[] | null; work?: { name?: string; gap?: string }[] };
type Parts = Record<string, Part>;
type SuiteVersion = { id: string; version: number; document: Record<string, Part['pin']> };
const fields = ['key', 'version', 'id', 'image_digest', 'sha256'];

function pinText(pin: Part['pin']) {
  if (!pin) return 'Unavailable';
  if (Array.isArray(pin)) return `${pin.length} approved tasks`;
  return fields.filter((field) => pin[field] != null).map((field) => String(pin[field])).join(' · ');
}

export function DatasetSuites({ project }: { project: string }) {
  const { ws, me, refreshTodo } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const [dataset, setDataset] = useState('');
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const inputs = useData<{ id: string; version: number; document: { case_set_name: string } }[]>(`${base}/dataset-versions`);
  const suites = useData<{ parts: Parts; versions: SuiteVersion[] }>(
    `${base}/dataset-suite${dataset ? `?dataset_id=${encodeURIComponent(dataset)}` : ''}`,
  );

  async function create() {
    setIssue('');
    setPending(true);
    try {
      await send('POST', `${base}/dataset-suite/${encodeURIComponent(dataset)}`, {});
      suites.reload();
      refreshTodo();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The suite could not be created.');
    } finally {
      setPending(false);
    }
  }

  return <section>
    <h3>Suites</h3>
    <Link href={`/gym/projects/${encodeURIComponent(project)}/data-studio`}>Choose data in Data Studio</Link>
    <Loading data={inputs.data} error={inputs.error}>{() =>
      <label>Dataset version <select value={dataset} onChange={(event) => {
        setDataset(event.target.value);
        setIssue('');
      }}>
        <option value="">Choose a saved dataset version</option>
        {inputs.data?.map((row) => <option key={row.id} value={row.id}>
          Version {row.version} · {row.document.case_set_name}
        </option>)}
      </select></label>
    }</Loading>
    {issue && <Message kind="error" title={issue} />}
    <Loading data={suites.data} error={suites.error}>{() => {
      const parts = Object.entries(suites.data?.parts ?? {});
      return <>
        <table>
          <thead><tr><th>Part</th><th>Version or pin</th><th>Readiness</th></tr></thead>
          <tbody>{parts.map(([name, item]) => <tr key={name}>
            <th scope="row">{name}</th><td>{pinText(item.pin)}</td>
            <td>{item.ready ? 'Ready' : 'Needs work'}
              {item.work?.map((work, index) => <div key={index}>{[work.name, work.gap].filter(Boolean).join(' · ')}</div>)}
            </td>
          </tr>)}</tbody>
        </table>
        {me.profile === 'admin' && <Button look="main" disabled={!dataset || pending || parts.some(([, part]) => !part.ready)}
          onClick={() => void create()}>Create suite</Button>}
        {suites.data?.versions.map((version) => <details key={version.id}>
          <summary>Suite version {version.version}</summary>
          <dl>{Object.entries(version.document).map(([name, pin]) =>
            <div key={name}><dt>{name}</dt><dd>{pinText(pin)}</dd></div>)}</dl>
        </details>)}
      </>;
    }}</Loading>
  </section>;
}
