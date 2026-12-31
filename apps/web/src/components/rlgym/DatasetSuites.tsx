'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { send, wsBase } from './api';
import { Loading, useData, useGym } from './ui';

type TaskPin = { task_id: string; revision: number };
type Part = {
  ready: boolean;
  pin: Record<string, unknown> | TaskPin[] | null;
  work?: { name?: string; gap?: string }[];
};
type Parts = Record<string, Part>;
type Correction = {
  marked: string;
  published_by: { name: string };
  published_at: string;
  changed_results: Record<
    string,
    {
      confirmed: { by: string; words: string };
      cases: { case: string; before: string; after: string }[];
    }
  >;
};
type SuiteVersion = {
  id: string;
  version: number;
  document: Record<string, Part['pin']> & { 'rule correction'?: Correction };
};
type SuiteStatus = {
  parts: Parts;
  versions: SuiteVersion[];
  safety: { enabled: boolean; revision: number };
};
const safetyPart = 'Trust & Safety';
const fields = ['key', 'version', 'id', 'release_id', 'image_digest', 'sha256', 'export_sha256'];

function pinText(pin: Part['pin']) {
  if (!pin) return 'Unavailable';
  if (Array.isArray(pin))
    return pin.map((task) => `${task.task_id} · r${task.revision}`).join(', ');
  if (typeof pin.prompt_set_sha256 === 'string') return pin.prompt_set_sha256;
  return (
    fields
      .filter((field) => pin[field] != null)
      .map((field) => String(pin[field]))
      .join(' · ') || 'Unavailable'
  );
}

type Props = { project: string; onSaved: (id: string) => void };

export function DatasetSuites({ project, onSaved }: Props) {
  const dataset = useSearchParams().get('dataset') ?? '';
  return <DatasetSuiteParts key={dataset} dataset={dataset} project={project} onSaved={onSaved} />;
}

function DatasetSuiteParts({ dataset, project, onSaved }: Props & { dataset: string }) {
  const { ws, me, refreshTodo } = useGym();
  const router = useRouter();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const page = `/gym/projects/${encodeURIComponent(project)}/run`;
  const suitePath = `${base}/dataset-suite/${encodeURIComponent(dataset)}`;
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const [toggling, setToggling] = useState<boolean | null>(null);
  const inputs = useData<{ id: string; version: number; document: { case_set_name: string } }[]>(
    `${base}/dataset-versions`,
  );
  const suites = useData<SuiteStatus>(
    `${base}/dataset-suite${dataset ? `?dataset_id=${encodeURIComponent(dataset)}` : ''}`,
  );
  const [updatedSafety, setUpdatedSafety] = useState<SuiteStatus['safety'] | null>(null);
  const serverSafety = suites.data?.safety;
  const updating = updatedSafety && serverSafety && updatedSafety.revision > serverSafety.revision;
  const safety = updating ? updatedSafety : serverSafety;

  async function change(enabled?: boolean) {
    if (!safety) return;
    setIssue('');
    setPending(true);
    setToggling(enabled ?? null);
    try {
      const revision = { expected_revision: safety.revision };
      if (enabled === undefined) {
        const saved = await send<{ id: string }>('POST', suitePath, revision);
        onSaved(saved.id);
      } else {
        setUpdatedSafety(
          await send<SuiteStatus['safety']>('POST', `${suitePath}/trust-safety`, {
            ...revision,
            action: 'toggle',
            enabled,
          }),
        );
      }
      suites.reload();
      refreshTodo();
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'The suite could not be updated.');
      suites.reload();
    } finally {
      setPending(false);
      setToggling(null);
    }
  }

  function chooseDataset(id: string) {
    router.replace(id ? `${page}?dataset=${encodeURIComponent(id)}` : page);
  }

  return (
    <section>
      <h3>Suites</h3>
      <Link href={`/gym/projects/${encodeURIComponent(project)}/data-studio`}>
        Choose data in Data Studio
      </Link>
      <Loading data={inputs.data} error={inputs.error}>
        {() => (
          <PickList
            id="suite-dataset-version"
            label="Dataset version"
            value={dataset}
            offReason={pending ? 'Saving suite settings…' : undefined}
            onChange={chooseDataset}
            choices={(inputs.data ?? []).map((row) => ({
              value: row.id,
              label: `Version ${row.version} · ${row.document.case_set_name}`,
            }))}
          />
        )}
      </Loading>
      {issue && <Message kind="error" title={issue} />}
      <Loading data={suites.data} error={suites.error}>
        {() => {
          const parts = Object.entries(suites.data?.parts ?? {});
          const visibleParts = parts.filter(([name]) => name !== 'constant answer');
          const admin = me.profile === 'admin';
          const disabled = !dataset || pending || !safety;
          const safetyReady = !updating && suites.data?.parts[safetyPart]?.ready;
          return (
            <>
              <table>
                <thead>
                  <tr>
                    <th>Part</th>
                    <th>Version or pin</th>
                    <th>Readiness</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleParts.map(([name, item]) =>
                    name === safetyPart ? (
                      <tr key={name}>
                        <th scope="row">{name}</th>
                        <td>
                          <div className="row">
                            <label className="row">
                              <input
                                type="checkbox"
                                checked={toggling ?? safety?.enabled ?? false}
                                disabled={!admin || disabled}
                                onChange={(event) => void change(event.target.checked)}
                              />{' '}
                              Trust &amp; Safety for this suite
                            </label>
                            {admin && (
                              <Button
                                disabled={disabled || !safety?.enabled}
                                onClick={() =>
                                  router.push(`${page}/trust-safety/${encodeURIComponent(dataset)}`)
                                }
                              >
                                Set up Trust &amp; Safety
                              </Button>
                            )}
                          </div>
                        </td>
                        <td>
                          {!safety?.enabled ? 'Not included' : safetyReady ? 'Ready' : 'Needs work'}
                        </td>
                      </tr>
                    ) : (
                      <tr key={name}>
                        <th scope="row">{name}</th>
                        <td>{pinText(item.pin)}</td>
                        <td>
                          {item.ready ? 'Ready' : 'Needs work'}
                          {item.work?.map((work, index) => (
                            <div key={index}>
                              {[work.name, work.gap].filter(Boolean).join(' · ')}
                            </div>
                          ))}
                        </td>
                      </tr>
                    ),
                  )}
                </tbody>
              </table>
              {admin && (
                <Button
                  look="main"
                  disabled={
                    disabled ||
                    parts.some(([name, part]) =>
                      name === safetyPart ? safety?.enabled && !safetyReady : !part.ready,
                    )
                  }
                  onClick={() => void change()}
                >
                  Create suite
                </Button>
              )}
              <h4>Saved suites</h4>
              {!suites.data?.versions.length && <p>No saved suites.</p>}
              {suites.data?.versions.map((version) => (
                <details key={version.id}>
                  <summary>Suite version {version.version}</summary>
                  <dl>
                    {Object.entries(version.document)
                      .filter(([name]) => name !== 'rule correction')
                      .map(([name, pin]) => (
                        <div key={name}>
                          <dt>{name}</dt>
                          <dd>{pinText(pin)}</dd>
                        </div>
                      ))}
                  </dl>
                  {version.document['rule correction'] && (
                    <CorrectionDetails correction={version.document['rule correction']} />
                  )}
                </details>
              ))}
            </>
          );
        }}
      </Loading>
    </section>
  );
}

function CorrectionDetails({ correction }: { correction: Correction }) {
  return (
    <section aria-label="Rule correction">
      <p>
        Published as {correction.marked} by {correction.published_by.name}{' '}
        <time dateTime={correction.published_at}>{correction.published_at}</time>
      </p>
      {Object.entries(correction.changed_results).map(([rule, change]) => (
        <details key={rule}>
          <summary>
            {rule} · {change.cases.length} changed results
          </summary>
          <blockquote>
            {change.confirmed.words} — {change.confirmed.by}
          </blockquote>
          <table>
            <thead>
              <tr>
                <th scope="col">Case</th>
                <th scope="col">Before</th>
                <th scope="col">After</th>
              </tr>
            </thead>
            <tbody>
              {change.cases.map((row) => (
                <tr key={row.case}>
                  <th scope="row">{row.case}</th>
                  <td>{row.before}</td>
                  <td>{row.after}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ))}
    </section>
  );
}
