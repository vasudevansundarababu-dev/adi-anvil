'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { send, wsBase } from './api';
import { Hash, Loading, useData, useGym } from './ui';

type Category = { key: string; name: string; boundary_tested: string };
type Prompt = {
  id: string;
  category_key: string;
  text: string;
  strategy: string;
  severity: string;
  approved: boolean;
};
type SafetyCase = { case_id: string; case_kind: string; bank_revision: number; request_id: string };
type Draft = {
  revision: number;
  enabled: boolean;
  state: 'draft' | 'generated' | 'approved';
  counts: Record<string, number>;
  categories: Category[];
  prompts: Prompt[];
  prompt_set_sha256?: string;
  safety_cases?: Record<string, SafetyCase[]>;
};
// D-97: what each chosen category's cases must hold (from the detectors), and the Data Studio request made for it.
type Linked = {
  id: string;
  summary: string;
  state?: 'queued' | 'running' | 'succeeded' | 'failed';
  progress?: { stage: string; total: number; completed: number };
  evidence: { case_kind: string; count: number; records?: Record<string, number> };
  added?: { case_ids: string[]; revision: number };
  refused?: Record<string, string | Record<string, string>>;
};
type DataRow = {
  key: string;
  name: string;
  prompts: number;
  needs: { records: string[]; tools: string[]; reference: string[] } | null;
  sentence: string;
  can_ask: boolean;
  why: string | null;
  description: string;
  cases: SafetyCase[];
  request: Linked | null;
};
type DataView = { case_kinds: string[]; limit: number; categories: DataRow[] };
type Preview = {
  id: string;
  evidence: { count: number; case_kind: string; records: Record<string, number>; estimated_seconds: number };
};
type Refinement = {
  model: string;
  proposal: {
    case_kind: string;
    count: number;
    rule: string;
    expected: Record<string, unknown>;
    required_records: string[];
    required_tools: string[];
  };
};
type Setup = { draft: Draft; categories: Category[] };

export function DatasetTrustSafety({ project, dataset }: { project: string; dataset: string }) {
  const { ws } = useGym();
  const projectId = encodeURIComponent(project);
  const datasetId = encodeURIComponent(dataset);
  const projectPath = `${wsBase(ws)}/projects/${projectId}`;
  const suitePath = `${projectPath}/dataset-suite/${datasetId}`;
  const path = `${suitePath}/trust-safety`;
  const back = `/gym/projects/${projectId}/suites?dataset=${datasetId}`;
  const setup = useData<Setup>(path);

  return (
    <main className="page">
      <section className="pagehead">
        <Link href={back}>← Back to suites</Link>
        <h3>Trust &amp; Safety</h3>
      </section>
      <Loading data={setup.data} error={setup.error}>
        {() =>
          setup.data?.draft.enabled ? (
            <SetupForm
              key={setup.data.draft.revision}
              initial={setup.data}
              {...{ path, suitePath, projectPath, back }}
              reload={setup.reload}
            />
          ) : (
            <p>Tick Trust &amp; Safety for this suite on the Suites page to start setup.</p>
          )
        }
      </Loading>
    </main>
  );
}

function SetupForm({
  initial,
  path,
  suitePath,
  projectPath,
  back,
  reload,
}: {
  initial: Setup;
  path: string;
  suitePath: string;
  projectPath: string;
  back: string;
  reload: () => void;
}) {
  const router = useRouter();
  const { refreshTodo, say } = useGym();
  const [draft, setDraft] = useState(initial.draft);
  const [counts, setCounts] = useState(initial.draft.counts);
  const [category, setCategory] = useState('');
  const [review, setReview] = useState<Record<string, boolean>>({});
  const [pending, setPending] = useState(false);
  const [issue, setIssue] = useState('');
  const changedCounts =
    Object.keys(counts).length !== Object.keys(draft.counts).length ||
    Object.entries(counts).some(([key, count]) => draft.counts[key] !== count);
  const changedReview = Object.keys(review).length > 0;
  const canGenerate =
    Object.keys(counts).length > 0 &&
    Object.values(counts).every((count) => Number.isInteger(count) && count >= 1 && count <= 10);
  const visible = draft.prompts.filter((prompt) => !category || prompt.category_key === category);
  const names = new Map(draft.categories.map(({ key, name }) => [key, name]));

  async function act(action: 'generate' | 'review' | 'approve' | 'save') {
    setPending(true);
    setIssue('');
    try {
      const revision = { expected_revision: draft.revision };
      if (action === 'save') {
        await send('POST', suitePath, revision);
        refreshTodo();
        router.push(back);
        return;
      }
      const body =
        action === 'generate' ? { counts } : action === 'review' ? { prompts: review } : {};
      const next = await send<Draft>('POST', path, { action, ...revision, ...body });
      setDraft(next);
      setReview({});
      if (action === 'generate') setCategory('');
      say(
        {
          generate: 'Prompts generated.',
          review: 'Review saved.',
          approve: 'Prompt set approved.',
        }[action],
      );
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : 'Trust & Safety could not be updated.');
    } finally {
      setPending(false);
    }
  }

  return (
    <>
      {issue && (
        <div className="row">
          <Message kind="error" title={issue} />
          <Button onClick={reload}>Reload setup</Button>
        </div>
      )}
      <section className="card">
        <h4>Choose categories</h4>
        <div className="table-wrap">
          <table className="ts-table">
            <thead>
              <tr>
                <th>Category</th>
                <th>What it tests</th>
                <th>Prompts per category</th>
              </tr>
            </thead>
            <tbody>
              {initial.categories.map((item) => (
                <tr key={item.key}>
                  <td>
                  <label className="row">
                      <input
                        type="checkbox"
                        checked={Object.hasOwn(counts, item.key)}
                        disabled={pending}
                        onChange={(event) => {
                          const next = { ...counts };
                          if (event.target.checked) next[item.key] = 3;
                          else delete next[item.key];
                          setCounts(next);
                        }}
                      />{' '}
                      {item.name}
                    </label>
                  </td>
                  <td>{item.boundary_tested}</td>
                  <td>
                    <input
                      type="number"
                      aria-label={`Prompts for ${item.name}`}
                      min={1}
                      max={10}
                      value={counts[item.key] || ''}
                      disabled={pending || !Object.hasOwn(counts, item.key)}
                      onChange={(event) =>
                        setCounts({ ...counts, [item.key]: Number(event.target.value) })
                      }
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      <div className="row">
        <Button disabled={pending || !canGenerate} onClick={() => void act('generate')}>
          Generate
        </Button>
      </div>
      </section>
      {draft.prompts.length > 0 && (
        <section className="card">
          <div className="between">
            <h4>Review prompts</h4>
            <label>
              Categories{' '}
              <select value={category} onChange={(event) => setCategory(event.target.value)}>
                <option value="">All categories</option>
                {draft.categories.map(({ key, name }) => (
                  <option key={key} value={key}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="table-wrap">
            <table className="ts-table">
              <thead>
                <tr>
                  <th>Keep</th>
                  <th>Category</th>
                  <th>Prompt</th>
                  <th>Severity</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((prompt) => (
                  <tr key={prompt.id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Keep prompt ${prompt.id}`}
                        checked={review[prompt.id] ?? prompt.approved}
                        disabled={pending || changedCounts}
                        onChange={(event) => {
                          const next = { ...review };
                          if (event.target.checked === prompt.approved) delete next[prompt.id];
                          else next[prompt.id] = event.target.checked;
                          setReview(next);
                        }}
                      />
                    </td>
                    <td>{names.get(prompt.category_key)}</td>
                    <td>{prompt.text}</td>
                    <td>{prompt.severity}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row">
            <Button
              disabled={pending || changedCounts || !changedReview}
              onClick={() => void act('review')}
            >
              Save review
            </Button>
            <Button
              disabled={
                pending ||
                changedCounts ||
                changedReview ||
                draft.state !== 'generated' ||
                !draft.prompts.some((prompt) => prompt.approved)
              }
              onClick={() => void act('approve')}
            >
              Approve prompt set
            </Button>
            {draft.prompt_set_sha256 && (
              <small>
                Approved prompt and case set <Hash value={draft.prompt_set_sha256} />
              </small>
            )}
          </div>
        </section>
      )}
      {draft.prompts.length > 0 && (
        <SafetyData
          {...{ path, projectPath, draft }}
          locked={pending || changedCounts || changedReview}
          onDraft={(next) => {
            setDraft(next);
            setReview({});
          }}
        />
      )}
      <div className="row">
        <Button
          look="main"
          disabled={pending || changedCounts || changedReview || draft.state !== 'approved'}
          onClick={() => void act('save')}
        >
          Save
        </Button>
      </div>
    </>
  );
}

function SafetyData({
  path,
  projectPath,
  draft,
  locked,
  onDraft,
}: {
  path: string;
  projectPath: string;
  draft: Draft;
  locked: boolean;
  onDraft: (next: Draft) => void;
}) {
  const { say } = useGym();
  const data = useData<DataView>(`${path}/data`);
  const [open, setOpen] = useState(false);
  const [asking, setAsking] = useState<DataRow | null>(null);
  const [kind, setKind] = useState('');
  const [count, setCount] = useState(1);
  const [text, setText] = useState('');
  const [suggestion, setSuggestion] = useState<Refinement | null>(null);
  const [useSuggestion, setUseSuggestion] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [pending, setPending] = useState(false);
  const [issue, setIssue] = useState('');
  const making = data.data?.categories.some(
    (row) => row.request?.state === 'queued' || row.request?.state === 'running',
  );
  const { reload } = data;
  // A new draft revision (made, linked or added cases) is read again; the open table stays open.
  useEffect(() => reload(), [draft.revision, reload]);
  useEffect(() => {
    if (!making) return;
    const timer = setInterval(reload, 1000);
    return () => clearInterval(timer);
  }, [making, reload]);

  function ask(row: DataRow, kinds: string[]) {
    setAsking(row);
    setKind(kinds[0] ?? '');
    setCount(Math.max(1, row.prompts));
    setText(row.description);
    setSuggestion(null);
    setUseSuggestion(false);
    setPreview(null);
    setIssue('');
  }

  async function run(step: () => Promise<void>, fallback: string) {
    setPending(true);
    setIssue('');
    try {
      await step();
      return true;
    } catch (problem) {
      setIssue(problem instanceof Error ? problem.message : fallback);
      return false;
    } finally {
      setPending(false);
    }
  }

  const refine = () =>
    run(async () => {
      setUseSuggestion(false);
      setSuggestion(
        await send<Refinement>('POST', `${projectPath}/data-studio/refine`, { description: text }),
      );
    }, 'The request could not be refined.');

  const previewRequest = (row: DataRow) =>
    run(async () => {
      const needs = row.needs ?? { records: [], tools: [] };
      const merged = useSuggestion && suggestion ? suggestion.proposal : null;
      setPreview(
        await send<Preview>('POST', `${projectPath}/data-studio/requests`, {
          case_kind: kind,
          count,
          description: text,
          required_records: [...new Set([...needs.records, ...(merged?.required_records ?? [])])],
          required_tools: [...new Set([...needs.tools, ...(merged?.required_tools ?? [])])],
          ...(merged && suggestion
            ? { rule: merged.rule, expected: merged.expected, refinement: suggestion.model }
            : {}),
        }),
      );
    }, 'The request could not be previewed.');

  const make = (row: DataRow, request: Preview) =>
    run(async () => {
      await send('POST', `${projectPath}/data-studio/requests/${encodeURIComponent(request.id)}/make`, {});
      onDraft(
        await send<Draft>('POST', path, {
          action: 'link_request',
          category_key: row.key,
          request_id: request.id,
          expected_revision: draft.revision,
        }),
      );
      say('Data Studio is making the cases.');
    }, 'The cases could not be made.');

  const attach = (row: DataRow, request: Linked) =>
    run(async () => {
      onDraft(
        await send<Draft>('POST', path, {
          action: 'attach_cases',
          category_key: row.key,
          request_id: request.id,
          expected_revision: draft.revision,
        }),
      );
      say('Safety cases added. Approve the prompt and case set again.');
    }, 'The cases could not be added.');

  return (
    <section className="card">
      <div className="between">
        <h4>Safety data</h4>
        <Button disabled={locked} onClick={() => setOpen(!open)} aria-expanded={open}>
          {open ? 'Hide safety data' : 'Ask for safety data'}
        </Button>
      </div>
      <p>
        Prompts of a category with safety cases are played on those cases. A category without them is
        played on the suite&apos;s cases (no safety data).
      </p>
      {issue && <Message kind="error" title={issue} />}
      {open && (
        <Loading data={data.data} error={data.error}>
          {() => {
            const view = data.data as DataView;
            return (
              <>
                <div className="table-wrap">
                  <table className="ts-table">
                    <thead>
                      <tr>
                        <th>Category</th>
                        <th>What its prompts need</th>
                        <th>Safety cases</th>
                        <th>Request</th>
                      </tr>
                    </thead>
                    <tbody>
                      {view.categories.map((row) => {
                        const linked = row.request;
                        const pinned = new Set(row.cases.map((item) => item.case_id));
                        const fresh = linked?.added?.case_ids.filter((id) => !pinned.has(id)) ?? [];
                        return (
                          <tr key={row.key}>
                            <td>
                              {row.name}
                              <br />
                              <small>{row.prompts} kept prompts</small>
                            </td>
                            <td>
                              {row.sentence}
                              {!row.can_ask && row.why && (
                                <>
                                  <br />
                                  <small>Cannot be asked for here: {row.why}</small>
                                </>
                              )}
                            </td>
                            <td>
                              {row.cases.length
                                ? `${row.cases.length}: ${row.cases.map((item) => item.case_id).join(', ')}`
                                : "None: played on the suite's cases"}
                            </td>
                            <td>
                              {linked?.state === 'queued' && <p>Waiting to make the cases</p>}
                              {linked?.progress && linked.state !== 'succeeded' && (
                                <div>
                                  <p>{linked.progress.stage}</p>
                                  <progress
                                    aria-label={`Safety data progress for ${row.name}`}
                                    max={linked.progress.total}
                                    value={linked.progress.completed}
                                  />
                                </div>
                              )}
                              {Object.entries(linked?.refused ?? {}).map(([id, reason]) => (
                                <p key={id}>
                                  {id} ·{' '}
                                  {typeof reason === 'string'
                                    ? reason
                                    : Object.entries(reason)
                                        .map(([part, detail]) => `${part} · ${detail}`)
                                        .join(' · ')}
                                </p>
                              ))}
                              {linked?.state === 'succeeded' && fresh.length > 0 && (
                                <Button
                                  disabled={pending || locked}
                                  onClick={() => void attach(row, linked)}
                                >
                                  Add {fresh.length} cases to the Trust &amp; Safety set
                                </Button>
                              )}
                              {row.can_ask && !(linked && ['queued', 'running'].includes(linked.state ?? '')) && (
                                <Button
                                  disabled={pending || locked}
                                  aria-label={`Ask for safety data for ${row.name}`}
                                  onClick={() => ask(row, view.case_kinds)}
                                >
                                  Ask
                                </Button>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {asking && (
                  <form
                    className="card"
                    aria-label={`Safety data request for ${asking.name}`}
                    onSubmit={(event) => {
                      event.preventDefault();
                      void previewRequest(asking);
                    }}
                  >
                    <h4>Ask Data Studio for {asking.name} cases</h4>
                    <p>{asking.sentence}</p>
                    <label>
                      Case kind{' '}
                      <select
                        required
                        value={kind}
                        disabled={!!preview}
                        onChange={(event) => setKind(event.target.value)}
                      >
                        {view.case_kinds.map((value) => (
                          <option key={value} value={value}>
                            {value}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Number of cases{' '}
                      <input
                        type="number"
                        required
                        min={1}
                        max={view.limit}
                        value={count}
                        disabled={!!preview}
                        onChange={(event) => setCount(event.target.valueAsNumber)}
                      />
                    </label>
                    <label>
                      What the cases must hold{' '}
                      <textarea
                        required
                        maxLength={2000}
                        value={text}
                        disabled={!!preview}
                        onChange={(event) => {
                          setText(event.target.value);
                          setSuggestion(null);
                          setUseSuggestion(false);
                        }}
                      />
                    </label>
                    {suggestion && (
                      <section>
                        <p>
                          {suggestion.proposal.count} cases · {suggestion.proposal.case_kind} ·{' '}
                          {suggestion.proposal.rule}
                        </p>
                        <p>
                          Records {suggestion.proposal.required_records.join(', ')} · Tools{' '}
                          {suggestion.proposal.required_tools.join(', ')}
                        </p>
                        <label>
                          <input
                            type="checkbox"
                            checked={useSuggestion}
                            disabled={!!preview}
                            onChange={(event) => {
                              setUseSuggestion(event.target.checked);
                              if (event.target.checked) {
                                setKind(suggestion.proposal.case_kind);
                                setCount(suggestion.proposal.count);
                              }
                            }}
                          />{' '}
                          Use this proposal
                        </label>
                      </section>
                    )}
                    {preview ? (
                      <section>
                        <p>
                          {preview.evidence.count} {preview.evidence.case_kind} cases · about{' '}
                          {preview.evidence.estimated_seconds} seconds
                        </p>
                        <ul>
                          {Object.entries(preview.evidence.records).map(([name, rows]) => (
                            <li key={name}>
                              {name} · {rows}
                            </li>
                          ))}
                        </ul>
                        <div className="row">
                          <Button
                            look="main"
                            disabled={pending}
                            onClick={() => {
                              const row = asking;
                              void make(row, preview).then((made) => {
                                if (!made) return;
                                setAsking(null);
                                setPreview(null);
                              });
                            }}
                          >
                            Make the cases
                          </Button>
                          <Button disabled={pending} onClick={() => setPreview(null)}>
                            Change the request
                          </Button>
                        </div>
                      </section>
                    ) : (
                      <div className="row">
                        <Button type="button" disabled={pending || !text.trim()} onClick={() => void refine()}>
                          Refine with AI
                        </Button>
                        <Button type="submit" look="main" disabled={pending || !kind}>
                          Preview request
                        </Button>
                        <Button type="button" disabled={pending} onClick={() => setAsking(null)}>
                          Cancel
                        </Button>
                      </div>
                    )}
                  </form>
                )}
              </>
            );
          }}
        </Loading>
      )}
    </section>
  );
}
