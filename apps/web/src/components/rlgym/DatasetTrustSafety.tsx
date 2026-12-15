'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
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
type Draft = {
  revision: number;
  enabled: boolean;
  state: 'draft' | 'generated' | 'approved';
  counts: Record<string, number>;
  categories: Category[];
  prompts: Prompt[];
  prompt_set_sha256?: string;
};
type Setup = { draft: Draft; categories: Category[] };

export function DatasetTrustSafety({ project, dataset }: { project: string; dataset: string }) {
  const { ws } = useGym();
  const projectId = encodeURIComponent(project);
  const datasetId = encodeURIComponent(dataset);
  const suitePath = `${wsBase(ws)}/projects/${projectId}/dataset-suite/${datasetId}`;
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
              {...{ path, suitePath, back }}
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
  back,
  reload,
}: {
  initial: Setup;
  path: string;
  suitePath: string;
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
                Approved prompt set <Hash value={draft.prompt_set_sha256} />
              </small>
            )}
          </div>
        </section>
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
