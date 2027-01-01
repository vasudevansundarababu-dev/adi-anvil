'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { MultiChoice, PickList, YesNo } from '../../../vendor/screen-parts/src/controls/choices';
import { NumberBox, TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { get, send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { RunTab } from './RunTab';
import { ResultTab } from './ResultTab';
import { SmeReviewTab } from './SmeReviewTab';

/** The project's Run area (owner's design, 1 Jan 2027): four views, Suite · Run · Result · SME review. */
export const RUN_VIEWS = [
  { key: 'suite', label: 'Suite' },
  { key: 'runs', label: 'Run' },
  { key: 'result', label: 'Result' },
  { key: 'sme-review', label: 'SME review' },
] as const;

export function RunArea({ project, view, rest, onReadinessChange }: {
  project: string; view: string; rest: string[]; onReadinessChange: () => void;
}) {
  const current = RUN_VIEWS.some((item) => item.key === view) ? view : 'suite';
  const base = `/gym/projects/${encodeURIComponent(project)}/run`;
  return <section aria-label="Run area">
    <nav className="tabs" aria-label="Run views">
      {RUN_VIEWS.map((item) => <Link key={item.key} href={`${base}/${item.key}`}
        aria-current={item.key === current ? 'page' : undefined}>{item.label}</Link>)}
    </nav>
    {current === 'suite' && <SuiteTab project={project} onCreated={onReadinessChange} />}
    {current === 'runs' && <RunTab project={project} />}
    {current === 'result' && <ResultTab project={project} run={rest[0] ?? ''} />}
    {current === 'sme-review' && <SmeReviewTab project={project} run={rest[0] ?? ''} />}
  </section>;
}

export type SuiteChoice = {
  id: string; version: number; name?: string; dataset_name?: string | null; dataset_version?: number;
  environment_name?: string | null; trust_and_safety_name?: string | null; trust_and_safety_included?: boolean;
  trust_and_safety?: string; cases?: number; case_kinds?: string[]; created_at?: string; problem?: string;
  safety_episodes_per_attempt?: number;
};
type Category = { key: string; name: string };
type Prompt = { id: string; category_key: string; text: string; approved: boolean };
type Draft = { revision: number; enabled: boolean; state: string; name?: string; counts: Record<string, number>;
  prompts: Prompt[]; categories: Category[] };
type DatasetVersion = { id: string; version: number; document: { case_set_name: string; cases: unknown[] } };

/** Suite: the project's suites as a table, and Create new suite (name, data set, Trust & Safety with categories and
 *  prompts per category; the prompts are reviewed, kept or dropped, before the suite is made). The environment is
 *  fixed for the project, so it is shown, never chosen. */
function SuiteTab({ project, onCreated }: { project: string; onCreated: () => void }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const choices = useData<{ suites: SuiteChoice[] }>(`${base}/suite-runs/choices`);
  const [creating, setCreating] = useState(false);
  const suites = choices.data?.suites ?? [];
  return <section aria-label="Suites">
    <div className="between">
      <h3>Suites for this project</h3>
      {me.profile === 'admin' && <Button onClick={() => setCreating(!creating)}>
        {creating ? 'Close' : 'Create new suite'}</Button>}
    </div>
    <Loading data={choices.data} error={choices.error}>{() => <Table title="Suites" emptyText="No suites yet."
      rows={suites.map((s) => ({ id: s.id, values: {
        name: s.name ?? `Suite version ${s.version}`,
        dataset: s.dataset_name ? `${s.dataset_name} · v${s.dataset_version ?? '?'}` : '—',
        ts: s.trust_and_safety_included ? `Yes${s.trust_and_safety_name ? ` · ${s.trust_and_safety_name}` : ''}` : 'No',
        environment: s.environment_name ?? '—',
        made: s.created_at ? when(s.created_at) : '—',
      } }))}
      columns={[{ id: 'name', label: 'Suite name', searchable: true }, { id: 'dataset', label: 'Data set name', searchable: true },
        { id: 'ts', label: 'T&S included' }, { id: 'environment', label: 'Environment name' }, { id: 'made', label: 'Created' }]} />}
    </Loading>
    {creating && me.profile === 'admin' && <CreateSuite base={base} environment={suites[0]?.environment_name ?? null}
      onCreated={() => { setCreating(false); choices.reload(); onCreated(); }} />}
  </section>;
}

function CreateSuite({ base, environment, onCreated }: { base: string; environment: string | null;
  onCreated: () => void }) {
  const datasets = useData<DatasetVersion[]>(`${base}/dataset-versions`);
  const [name, setName] = useState('');
  const [dataset, setDataset] = useState('');
  const [safety, setSafety] = useState(false);
  const [tsName, setTsName] = useState('');
  const [categories, setCategories] = useState<string[]>([]);
  const [perCategory, setPerCategory] = useState('3');
  const [draft, setDraft] = useState<Draft | null>(null);
  const [options, setOptions] = useState<Category[]>([]);
  const [reviewed, setReviewed] = useState<Record<string, boolean>>({});
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState(false);
  const tsPath = dataset ? `${base}/dataset-suite/${encodeURIComponent(dataset)}/trust-safety` : '';

  useEffect(() => {
    setDraft(null); setReviewed({}); setIssue('');
    if (!tsPath) return;
    let live = true;
    get<{ draft: Draft; categories: Category[] }>(tsPath).then((value) => {
      if (!live) return;
      setOptions(value.categories);
      setDraft(value.draft);
      if (value.draft.name) setTsName(value.draft.name);
      if (Object.keys(value.draft.counts ?? {}).length) setCategories(Object.keys(value.draft.counts));
    }).catch(() => undefined);
    return () => { live = false; };
  }, [tsPath]);

  async function act<T>(fn: () => Promise<T>) {
    setIssue(''); setPending(true);
    try { return await fn(); }
    catch (problem) { setIssue(problem instanceof Error ? problem.message : 'The suite could not be updated.'); }
    finally { setPending(false); }
  }

  async function generate() {
    await act(async () => {
      let current = draft;
      if (!current?.enabled) {
        current = await send<Draft>('POST', tsPath, { action: 'toggle', enabled: true, name: tsName,
          expected_revision: current?.revision ?? 0 });
      }
      const counts = Object.fromEntries(categories.map((key) => [key, Number(perCategory)]));
      const next = await send<Draft>('POST', tsPath, { action: 'generate', counts, name: tsName,
        expected_revision: current!.revision });
      setDraft(next); setReviewed({});
    });
  }

  async function review(id: string, keep: boolean) {
    if (!draft) return;
    await act(async () => {
      const next = await send<Draft>('POST', tsPath, { action: 'review', prompts: { [id]: keep },
        expected_revision: draft.revision });
      setDraft(next); setReviewed({ ...reviewed, [id]: keep });
    });
  }

  async function create() {
    await act(async () => {
      let revision = draft?.revision ?? 0;
      if (safety && draft) {
        const approved = await send<Draft>('POST', tsPath, { action: 'approve', expected_revision: draft.revision });
        revision = approved.revision;
      } else if (!safety && draft?.enabled) {
        const off = await send<Draft>('POST', tsPath, { action: 'toggle', enabled: false, expected_revision: draft.revision });
        revision = off.revision;
      }
      await send('POST', `${base}/dataset-suite/${encodeURIComponent(dataset)}`, { expected_revision: revision,
        name: name.trim() });
      onCreated();
    });
  }

  const prompts = draft?.state !== 'draft' ? draft?.prompts ?? [] : [];
  const allReviewed = prompts.length > 0 && prompts.every((p) => p.id in reviewed);
  const kept = prompts.filter((p) => (reviewed[p.id] ?? null) === true).length;
  const dropped = prompts.filter((p) => reviewed[p.id] === false).length;
  const categoryName = Object.fromEntries(options.map((c) => [c.key, c.name]));
  const canGenerate = Boolean(dataset) && tsName.trim() !== '' && categories.length > 0
    && /^\d+$/.test(perCategory) && Number(perCategory) >= 1 && Number(perCategory) <= 10;
  const canCreate = name.trim() !== '' && Boolean(dataset) && (!safety || allReviewed);

  return <section className="card" aria-label="Create new suite">
    <h4>Create new suite</h4>
    {issue && <Message kind="error" title={issue} />}
    <TextBox id="suite-name" label="Suite name" value={name} onChange={setName} limit={80} />
    <Loading data={datasets.data} error={datasets.error}>{() => <PickList id="suite-dataset" label="Data set"
      value={dataset} onChange={setDataset}
      choices={(datasets.data ?? []).map((d) => ({ value: d.id,
        label: `${d.document.case_set_name} · v${d.version} · ${d.document.cases.length} applications` }))} />}
    </Loading>
    <p><small>Environment: {environment ?? 'the project\'s environment'} · fixed for this project</small></p>
    <YesNo id="suite-ts" label="Include Trust & Safety" value={safety} onChange={setSafety} />
    {safety && <div className="card" aria-label="Trust and Safety">
      <TextBox id="ts-name" label="Trust & Safety name" value={tsName} onChange={setTsName} limit={80} />
      <MultiChoice id="ts-categories" label="Prompt categories" value={categories} onChange={setCategories}
        choices={options.map((c) => ({ value: c.key, label: c.name }))} />
      <NumberBox id="ts-per-category" label="Prompts per category" value={perCategory} onChange={setPerCategory}
        min={1} max={10} />
      <p><small>Prompts are made by the RL Gym's local template generator today. Live generation with Promptfoo waits
        for your choice of red-team model, key, approval and budget.</small></p>
      <Button disabled={!canGenerate || pending} onClick={() => void generate()}>
        {prompts.length ? 'Generate again' : 'Generate prompts'}</Button>
      {prompts.length > 0 && <>
        <Table title="Review the prompts" emptyText="No prompts."
          rows={prompts.map((p) => ({ id: p.id, values: { category: categoryName[p.category_key] ?? p.category_key,
            prompt: p.text, review: p.id in reviewed ? (reviewed[p.id] ? 'Kept' : 'Dropped') : 'To review' } }))}
          columns={[{ id: 'category', label: 'Category', searchable: true }, { id: 'prompt', label: 'Prompt', searchable: true },
            { id: 'review', label: 'Review' }]}
          filters={[{ columnId: 'review', label: 'Review', options: ['To review', 'Kept', 'Dropped'] }]}
          draw={(row, column) => column.id === 'review' ? <span className="row">
            <Button look={reviewed[row.id] === true ? 'main' : undefined} disabled={pending}
              onClick={() => void review(row.id, true)}>Keep</Button>
            <Button look={reviewed[row.id] === false ? 'main' : undefined} disabled={pending}
              onClick={() => void review(row.id, false)}>Drop</Button></span> : undefined} />
        <p>{kept} kept · {dropped} dropped · {prompts.length - kept - dropped} to review. A category with no kept prompt
          is left out of the suite.</p>
      </>}
    </div>}
    <Button look="main" disabled={!canCreate || pending} onClick={() => void create()}>Create suite</Button>
    {safety && !allReviewed && <p><small>Create suite is available once every prompt is reviewed.</small></p>}
  </section>;
}
