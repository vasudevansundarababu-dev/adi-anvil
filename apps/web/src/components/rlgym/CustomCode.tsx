'use client';

// Admin → Custom code (EVALS-DESIGN section 5): the custom needs from eval Make ready, each evaluator's page with
// six sections (Card, Code, Examples, Planted faults, Review, History) and its notebook. Every run happens in the
// no-network grading container. The SME confirms expected results in Authoring; the RL Admin approves and a second
// person reviews the code, each with their own press here.

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Hash, Loading, useData, useGym } from './ui';

type CardInput = { key: string; source: string; meaning: string };
type Card = {
  name: string;
  checks: string;
  passes_when: string;
  fails_when: string;
  inputs: CardInput[];
  output: string;
};
type Vector = {
  name: string;
  inputs: Record<string, unknown>;
  expected_pass: boolean;
  why: string;
};
type CheckEntry = {
  name: string;
  ok: boolean;
  expected_pass: boolean;
  error?: string;
  result?: { passed: boolean | null; reason: string; answer_credit?: number };
};
type Receipt = {
  passed: boolean;
  compile: string | null;
  lint: string[];
  contract: {
    passed: boolean;
    network: string | null;
    inputs_not_on_card: string[];
    shape_problems: string[];
  };
  runtime?: { python?: string; image?: string };
  load_error?: string;
  examples: CheckEntry[];
  faults: CheckEntry[];
  examples_pass: boolean;
  faults_caught: boolean;
};
type Event = {
  kind: string;
  item: number | null;
  actor_name: string;
  actor_role: string;
  details: { agrees?: boolean };
  created_at: string;
};
type Version = {
  version: number;
  based_on: number | null;
  origin: string;
  card: Card;
  code: string;
  explanation: { text: string; matches_card: boolean; difference: string | null }[];
  examples: Vector[];
  faults: Vector[];
  models: Record<string, string>;
  sha256: string;
  created_by_name: string;
  created_at: string;
  check: { receipt: Receipt; sha256: string; actor_name: string; created_at: string } | null;
  events: Event[];
  readiness: {
    status: string;
    missing: string[];
    confirmed: number;
    examples: number;
    approved_by: string | null;
    reviewed_by: string | null;
  };
};
type View = {
  evaluator: {
    id: string;
    step: string;
    field: string;
    result_kind: string;
    project_id: string;
    created_by_name: string;
  };
  versions: Version[];
  job: {
    state: string;
    progress: { stage?: string; completed?: number; total?: number };
    error: string | null;
    actor_name: string;
  } | null;
  summary: { status: string; version: number | null };
};

const base = (ws: string) => `${wsBase(ws)}/custom-evaluators`;
const tone = (status: string) =>
  status === 'Approved'
    ? 'approved'
    : status === 'Needs work' || status === 'Draft failed'
      ? 'failed'
      : 'queued';
const ORIGIN: Record<string, string> = {
  model_draft: 'Drafted by models from the card',
  code_redraft: 'Code drafted again from the same card',
  card_edit: 'Card edited; code and examples drafted again',
  notebook_edit: 'Code edited in the notebook',
};

function useAction(reload: () => void) {
  const { say } = useGym();
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [busy, setBusy] = useState(false);
  async function act(path: string, body: object, message: string) {
    setBusy(true);
    setFailure(null);
    try {
      const out = await send('POST', path, body);
      say(message);
      reload();
      return out;
    } catch (cause) {
      setFailure(cause as GymApiError);
      return null;
    } finally {
      setBusy(false);
    }
  }
  return { act, failure, busy };
}

export function CustomCodeList() {
  const { ws } = useGym();
  const router = useRouter();
  const { data, error, reload } = useData<{
    items: {
      project_id: string;
      project: string;
      step: string;
      field: string;
      gap: string | null;
      evaluator_id: string | null;
      status: string;
    }[];
  }>(`${base(ws)}/needs`);
  const { act, failure, busy } = useAction(reload);
  return (
    <section className="card" aria-label="Custom code">
      <h3>Custom code</h3>
      <p>
        Evaluators written in Python for what the standard ones cannot check. Each need comes from a
        project&apos;s eval Make ready. Two people approve each version.
      </p>
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() =>
          data?.items.length ? (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Project</th>
                    <th>Step</th>
                    <th>Template field</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={`${row.project_id}:${row.step}:${row.field}`}>
                      <td>{row.project}</td>
                      <td>{row.step}</td>
                      <td>{row.field}</td>
                      <td>
                        <Badge state={tone(row.status)} label={row.status} />
                      </td>
                      <td>
                        {row.evaluator_id ? (
                          <Link href={`/gym/admin/custom-code/${row.evaluator_id}`}>Open</Link>
                        ) : (
                          <Button
                            className="primary"
                            disabled={busy}
                            onClick={async () => {
                              const out = await act(
                                base(ws),
                                { project_id: row.project_id, step: row.step, field: row.field },
                                'Drafting started: card, code, explanation and examples.',
                              );
                              if (out?.id) router.push(`/gym/admin/custom-code/${out.id}`);
                            }}
                          >
                            Draft from the card
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p>
              No project needs a custom evaluator. Needs appear here after an Admin presses Make
              evals ready on a project.
            </p>
          )
        }
      </Loading>
    </section>
  );
}

function useView(eid: string) {
  const { ws } = useGym();
  const result = useData<View>(`${base(ws)}/${eid}`);
  const running = result.data?.job?.state === 'queued' || result.data?.job?.state === 'running';
  const { reload } = result;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(reload, 1500);
    return () => clearInterval(timer);
  }, [running, reload]);
  return { ...result, running };
}

function JobProgress({ job }: { job: View['job'] }) {
  if (!job) return null;
  if (job.state === 'failed')
    return (
      <p className="error" role="alert">
        Draft failed: {job.error}
      </p>
    );
  if (job.state !== 'queued' && job.state !== 'running') return null;
  return (
    <section className="card environment-readiness-progress">
      <small>Started by {job.actor_name}</small>
      <p>{job.progress.stage ?? 'Waiting to start'}</p>
      <progress
        aria-label="Drafting"
        max={job.progress.total ?? 1}
        value={job.progress.completed ?? 0}
      />
    </section>
  );
}

const SECTIONS = [
  ['card', 'Card'],
  ['code', 'Code'],
  ['examples', 'Examples'],
  ['faults', 'Planted faults'],
  ['review', 'Review'],
  ['history', 'History'],
] as const;

export function CustomEvaluatorPage({ eid }: { eid: string }) {
  const { ws } = useGym();
  const params = useSearchParams();
  const section = params.get('s') ?? 'card';
  const { data, error, reload, running } = useView(eid);
  const { act, failure, busy } = useAction(reload);
  return (
    <Loading data={data} error={error}>
      {() => {
        if (!data) return null;
        const wanted = Number(params.get('v'));
        const version =
          data.versions.find((row) => row.version === wanted) ??
          data.versions[data.versions.length - 1];
        const href = (s: string, v = version?.version) =>
          `/gym/admin/custom-code/${eid}?s=${s}${v ? `&v=${v}` : ''}`;
        return (
          <>
            <p>
              <Link href="/gym/admin/custom-code">Custom code</Link> ›{' '}
              {version?.card.name ?? data.evaluator.step}
            </p>
            <div
              className="row"
              style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}
            >
              <h3 style={{ margin: 0 }}>{version?.card.name ?? 'Drafting the first version'}</h3>
              {version ? (
                <Badge
                  state={tone(version.readiness.status)}
                  label={`v${version.version} · ${version.readiness.status}`}
                />
              ) : null}
              <span style={{ flex: 1 }} />
              {version ? (
                <>
                  <Link
                    className="button"
                    href={`/gym/admin/custom-code/${eid}/notebook?v=${version.version}`}
                  >
                    Open in notebook
                  </Link>
                  <a
                    className="button"
                    href={`${base(ws)}/${eid}/versions/${version.version}/notebook.ipynb`}
                    download
                  >
                    Download .ipynb
                  </a>
                </>
              ) : null}
            </div>
            <small>
              For step “{data.evaluator.step}” · template field {data.evaluator.field} · result kind{' '}
              {data.evaluator.result_kind}
            </small>
            {data.versions.length > 1 ? (
              <p>
                Version{' '}
                {data.versions.map((row) => (
                  <Link
                    key={row.version}
                    href={href(section, row.version)}
                    aria-current={row.version === version?.version ? 'page' : undefined}
                    style={{ marginInlineEnd: 8 }}
                  >
                    v{row.version}
                  </Link>
                ))}
              </p>
            ) : null}
            <JobProgress job={data.job} />
            {!version && data.job?.state === 'failed' ? (
              <Button
                className="primary"
                disabled={busy}
                onClick={() =>
                  act(`${base(ws)}/${eid}/redraft`, {}, 'Drafting started again from the need.')
                }
              >
                Try drafting again
              </Button>
            ) : null}
            <Failure error={failure} />
            {version ? (
              <>
                <nav className="tabs" aria-label="Evaluator sections">
                  {SECTIONS.map(([key, label]) => (
                    <Link
                      key={key}
                      href={href(key)}
                      aria-current={key === section ? 'page' : undefined}
                    >
                      {label}
                    </Link>
                  ))}
                </nav>
                {section === 'card' && (
                  <CardSection
                    version={version}
                    disabled={busy || running}
                    onSave={(card) =>
                      act(
                        `${base(ws)}/${eid}/drafts`,
                        { from_version: version.version, card },
                        'Saved as a new draft. The code and examples are drafted again from it.',
                      )
                    }
                  />
                )}
                {section === 'code' && (
                  <CodeSection
                    version={version}
                    disabled={busy || running}
                    onRedraft={() =>
                      act(
                        `${base(ws)}/${eid}/redraft`,
                        { from_version: version.version },
                        'Drafting new code from the same card.',
                      )
                    }
                  />
                )}
                {section === 'examples' && (
                  <VectorsSection
                    version={version}
                    kind="examples"
                    disabled={busy || running}
                    onRun={() =>
                      act(
                        `${base(ws)}/${eid}/versions/${version.version}/checks`,
                        {},
                        'Checks ran in the grading container.',
                      )
                    }
                  />
                )}
                {section === 'faults' && (
                  <VectorsSection
                    version={version}
                    kind="faults"
                    disabled={busy || running}
                    onRun={() =>
                      act(
                        `${base(ws)}/${eid}/versions/${version.version}/checks`,
                        {},
                        'Checks ran in the grading container.',
                      )
                    }
                  />
                )}
                {section === 'review' && (
                  <ReviewSection
                    version={version}
                    disabled={busy || running}
                    onApprove={() =>
                      act(
                        `${base(ws)}/${eid}/versions/${version.version}/approval`,
                        {},
                        `v${version.version} approved.`,
                      )
                    }
                    onReview={() =>
                      act(
                        `${base(ws)}/${eid}/versions/${version.version}/code-review`,
                        {},
                        `v${version.version} code reviewed.`,
                      )
                    }
                  />
                )}
                {section === 'history' && <HistorySection data={data} />}
              </>
            ) : null}
          </>
        );
      }}
    </Loading>
  );
}

function CardSection({
  version,
  disabled,
  onSave,
}: {
  version: Version;
  disabled: boolean;
  onSave: (card: Card) => void;
}) {
  const [editing, setEditing] = useState<Card | null>(null);
  const card = editing ?? version.card;
  const line = (label: string, key: 'checks' | 'passes_when' | 'fails_when' | 'output') => (
    <div style={{ marginBlock: 8 }}>
      <small>{label}</small>
      {editing ? (
        <textarea
          aria-label={label}
          rows={2}
          style={{ width: '100%' }}
          value={card[key]}
          onChange={(e) => setEditing({ ...card, [key]: e.target.value })}
        />
      ) : (
        <div>{card[key]}</div>
      )}
    </div>
  );
  return (
    <section className="card">
      {line('What it checks', 'checks')}
      {line('Passes when', 'passes_when')}
      {line('Fails when', 'fails_when')}
      <small>Uses</small>
      <ul>
        {card.inputs.map((input) => (
          <li key={input.key}>
            <code>{input.key}</code> · {input.source.replace(/_/g, ' ')} · {input.meaning}
          </li>
        ))}
      </ul>
      {line('Output', 'output')}
      <small>
        Card drafted by {version.models.card}. The card is what the RL Admin approves with the code.
      </small>
      <div style={{ marginTop: 10, display: 'flex', gap: 8 }}>
        {editing ? (
          <>
            <Button
              className="primary"
              disabled={disabled}
              onClick={() => {
                onSave(editing);
                setEditing(null);
              }}
            >
              Save as new draft
            </Button>
            <Button onClick={() => setEditing(null)}>Cancel</Button>
          </>
        ) : (
          <Button disabled={disabled} onClick={() => setEditing(version.card)}>
            Edit card
          </Button>
        )}
      </div>
    </section>
  );
}

function CodeSection({
  version,
  disabled,
  onRedraft,
}: {
  version: Version;
  disabled: boolean;
  onRedraft: () => void;
}) {
  const differs = version.explanation.filter((step) => !step.matches_card).length;
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(0,3fr) minmax(0,2fr)',
        gap: 12,
        alignItems: 'start',
      }}
    >
      <section className="card">
        <small>
          Python v{version.version} · {version.models.code}
        </small>
        <pre style={{ overflowX: 'auto' }}>
          <code>{version.code}</code>
        </pre>
        <Button disabled={disabled} onClick={onRedraft}>
          Redraft code from the card
        </Button>
      </section>
      <section className="card" style={{ display: 'block' }}>
        <small>What the code does · second model, {version.models.explain}</small>
        <ol style={{ paddingInlineStart: 18 }}>
          {version.explanation.map((step, index) => (
            <li key={index}>
              {step.text}{' '}
              {step.matches_card ? null : (
                <>
                  <Badge state="failed" label="Differs from the card" />{' '}
                  <small>{step.difference}</small>
                </>
              )}
            </li>
          ))}
        </ol>
        {differs ? (
          <Badge
            state="failed"
            label={`${differs} step${differs > 1 ? 's differ' : ' differs'} from the card`}
          />
        ) : (
          <Badge state="approved" label="Matches the card" />
        )}
      </section>
    </div>
  );
}

function VectorsSection({
  version,
  kind,
  disabled,
  onRun,
}: {
  version: Version;
  kind: 'examples' | 'faults';
  disabled: boolean;
  onRun: () => void;
}) {
  const vectors = kind === 'examples' ? version.examples : version.faults;
  const results = version.check?.receipt[kind] ?? [];
  const confirmations = new Map(
    version.events.filter((e) => e.kind === 'example_confirmed').map((e) => [e.item, e]),
  );
  return (
    <section className="card">
      <p>
        {kind === 'examples'
          ? `Written by a separate model (${version.models.examples}) from the card only, without seeing the code. The SME confirms each expected result in Authoring.`
          : 'Wrong agent answers a careless evaluator could let through. Each must fail.'}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{kind === 'examples' ? 'Example' : 'Planted fault'}</th>
              <th>Inputs</th>
              <th>Expected</th>
              {kind === 'examples' ? <th>SME</th> : null}
              <th>Result</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {vectors.map((vector, index) => {
              const result = results[index];
              const confirmed = confirmations.get(index + 1);
              return (
                <tr key={index}>
                  <td>{vector.name}</td>
                  <td>
                    <code style={{ whiteSpace: 'pre-wrap', fontSize: 12 }}>
                      {JSON.stringify(vector.inputs)}
                    </code>
                  </td>
                  <td>{vector.expected_pass ? 'Pass' : 'Fail'}</td>
                  {kind === 'examples' ? (
                    <td>
                      {confirmed ? (
                        confirmed.details.agrees ? (
                          <Badge state="approved" label={`Confirmed by ${confirmed.actor_name}`} />
                        ) : (
                          <Badge state="failed" label={`Changed by ${confirmed.actor_name}`} />
                        )
                      ) : (
                        <Badge state="queued" label="Waiting for the SME" />
                      )}
                    </td>
                  ) : null}
                  <td>
                    {result ? (
                      result.ok ? (
                        <Badge state="pass" label={kind === 'examples' ? 'Pass' : 'Caught'} />
                      ) : (
                        <Badge state="fail" label={kind === 'examples' ? 'Fail' : 'Missed'} />
                      )
                    ) : (
                      '—'
                    )}
                  </td>
                  <td>
                    <small>{result?.result?.reason ?? result?.error ?? vector.why}</small>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Button disabled={disabled} onClick={onRun}>
        {kind === 'examples' ? 'Run examples' : 'Run planted faults'}
      </Button>
      {version.check ? (
        <small>
          {' '}
          Last run by {version.check.actor_name} · {when(version.check.created_at)}
        </small>
      ) : null}
    </section>
  );
}

function ReviewSection({
  version,
  disabled,
  onApprove,
  onReview,
}: {
  version: Version;
  disabled: boolean;
  onApprove: () => void;
  onReview: () => void;
}) {
  const receipt = version.check?.receipt;
  const r = version.readiness;
  const yes = (ok: boolean | undefined) => (
    <Badge state={ok ? 'pass' : 'fail'} label={ok ? 'Yes' : 'No'} />
  );
  return (
    <section className="card">
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Check</th>
              <th>State</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Compiles and passes lint</td>
              <td>{yes(!!receipt && receipt.compile === null && !receipt.lint.length)}</td>
              <td>
                <small>{receipt?.compile ?? receipt?.lint.join('; ')}</small>
              </td>
            </tr>
            <tr>
              <td>Contract: inputs on the card, result shape, no network</td>
              <td>{yes(receipt?.contract.passed)}</td>
              <td>
                <small>
                  Network {receipt?.contract.network ?? 'not checked'} · Python{' '}
                  {receipt?.runtime?.python ?? '—'} · image{' '}
                  <Hash value={receipt?.runtime?.image ?? null} />
                </small>
              </td>
            </tr>
            <tr>
              <td>Examples pass</td>
              <td>{yes(receipt?.examples_pass)}</td>
              <td />
            </tr>
            <tr>
              <td>Planted faults caught</td>
              <td>{yes(receipt?.faults_caught)}</td>
              <td />
            </tr>
            <tr>
              <td>Expected results confirmed by the SME</td>
              <td>{yes(r.confirmed === r.examples)}</td>
              <td>
                <small>
                  {r.confirmed} of {r.examples}
                </small>
              </td>
            </tr>
            <tr>
              <td>Approved by the RL Admin</td>
              <td>
                {r.approved_by ? <Badge state="approved" label={r.approved_by} /> : 'Waiting'}
              </td>
              <td>
                {r.approved_by ? null : (
                  <Button className="primary" disabled={disabled} onClick={onApprove}>
                    Approve
                  </Button>
                )}
              </td>
            </tr>
            <tr>
              <td>Code reviewed by a second person</td>
              <td>
                {r.reviewed_by ? <Badge state="approved" label={r.reviewed_by} /> : 'Waiting'}
              </td>
              <td>
                {r.reviewed_by ? null : (
                  <Button disabled={disabled || !r.approved_by} onClick={onReview}>
                    Approve the code
                  </Button>
                )}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      {r.missing.length ? (
        <>
          <p>Approve is refused until:</p>
          <ul>
            {r.missing.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}

function HistorySection({ data }: { data: View }) {
  return (
    <section className="card">
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>Change</th>
              <th>By</th>
              <th>Models</th>
              <th>Approvals</th>
              <th>When</th>
            </tr>
          </thead>
          <tbody>
            {data.versions.map((row) => (
              <tr key={row.version}>
                <td>
                  v{row.version}
                  {row.based_on ? ` (from v${row.based_on})` : ''}
                </td>
                <td>{ORIGIN[row.origin] ?? row.origin}</td>
                <td>{row.created_by_name}</td>
                <td>
                  <small>
                    {Object.entries(row.models)
                      .map(([role, model]) => `${role}: ${model}`)
                      .join(' · ')}
                  </small>
                </td>
                <td>
                  <small>
                    {row.events
                      .filter((e) => e.kind !== 'example_confirmed')
                      .map(
                        (e) =>
                          `${e.kind === 'approved' ? 'Approved' : 'Code reviewed'} by ${e.actor_name}`,
                      )
                      .join(' · ') || '—'}
                  </small>
                </td>
                <td>{when(row.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        Versions never change. Each edit is a new draft that goes through the same checks and
        approvals.
      </small>
    </section>
  );
}

type Cell = 'check' | 'examples' | 'faults' | 'try';

export function CustomNotebook({ eid }: { eid: string }) {
  const { ws, me, say } = useGym();
  const router = useRouter();
  const params = useSearchParams();
  const { data, error } = useView(eid);
  const [code, setCode] = useState<string | null>(null);
  const [tryInput, setTryInput] = useState<string | null>(null);
  const [outputs, setOutputs] = useState<Partial<Record<Cell, string>>>({});
  const [failure, setFailure] = useState<GymApiError | null>(null);
  return (
    <Loading data={data} error={error}>
      {() => {
        if (!data?.versions.length) return <p>No version yet.</p>;
        const version =
          data.versions.find((row) => row.version === Number(params.get('v'))) ??
          data.versions[data.versions.length - 1];
        const source = code ?? version.code;
        const input = tryInput ?? JSON.stringify(version.examples[0]?.inputs ?? {}, null, 1);
        const path = `${base(ws)}/${eid}/versions/${version.version}`;
        async function run(cell: Cell) {
          setFailure(null);
          let body: object = { cell, code: source };
          if (cell === 'try') {
            try {
              body = { ...body, inputs: JSON.parse(input) };
            } catch {
              setOutputs((o) => ({ ...o, try: 'The input is not valid JSON.' }));
              return;
            }
          }
          setOutputs((o) => ({ ...o, [cell]: 'Running in the grading container…' }));
          try {
            const out = await send('POST', `${path}/notebook/run`, body, undefined, {
              quiet: true,
            });
            const lines = [
              ...(out.lines ?? []),
              ...(out.result ? [JSON.stringify(out.result, null, 1)] : []),
            ];
            setOutputs((o) => ({
              ...o,
              [cell]: `${lines.join('\n')}\n(network: ${out.network ?? 'not checked'})`,
            }));
          } catch (cause) {
            setFailure(cause as GymApiError);
          }
        }
        const cellBox = (index: number, title: string, body: React.ReactNode, cell?: Cell) => (
          <section className="card" key={title}>
            <div style={{ display: 'flex', alignItems: 'center' }}>
              <small>
                [{index}] {title}
              </small>
              <span style={{ flex: 1 }} />
              {cell ? <Button onClick={() => void run(cell)}>Run</Button> : null}
            </div>
            {body}
            {cell && outputs[cell] ? (
              <pre style={{ background: '#e9f2e1', marginTop: 6, whiteSpace: 'pre-wrap' }}>
                {outputs[cell]}
              </pre>
            ) : null}
          </section>
        );
        return (
          <>
            <p>
              <Link href={`/gym/admin/custom-code/${eid}?v=${version.version}`}>
                {version.card.name}
              </Link>{' '}
              › Notebook
            </p>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <h3 style={{ margin: 0 }}>Version {version.version} notebook</h3>
              <span style={{ flex: 1 }} />
              <Button
                onClick={() => {
                  for (const cell of ['check', 'examples', 'faults', 'try'] as Cell[])
                    void run(cell);
                }}
              >
                Run all
              </Button>
              <Button
                className="primary"
                disabled={code === null || code === version.code}
                onClick={async () => {
                  try {
                    await send('POST', `${base(ws)}/${eid}/drafts`, {
                      from_version: version.version,
                      code: source,
                    });
                    say('Saved as a new draft. Same checks and two approvals before use.');
                    router.push(`/gym/admin/custom-code/${eid}?s=history`);
                  } catch (cause) {
                    setFailure(cause as GymApiError);
                  }
                }}
              >
                Save edits as new draft
              </Button>
              <a className="button" href={`${path}/notebook.ipynb`} download>
                Download .ipynb
              </a>
            </div>
            <small>
              Runs in the grading container image with no network, for {me.name} (Admin). Each run
              is a fresh container that closes when it finishes. Edits never change v
              {version.version}.
            </small>
            <Failure error={failure} />
            {cellBox(
              1,
              'Card',
              <div>
                <b>{version.card.name}.</b> {version.card.checks} Passes when{' '}
                {version.card.passes_when}
              </div>,
            )}
            {cellBox(
              2,
              'Code',
              <textarea
                aria-label="Evaluator code"
                spellCheck={false}
                rows={Math.min(30, source.split('\n').length + 1)}
                style={{ width: '100%', fontFamily: 'monospace', fontSize: 12 }}
                value={source}
                onChange={(e) => setCode(e.target.value)}
              />,
            )}
            {cellBox(
              3,
              'Compile and check',
              <pre>py_compile · lint · contract (inputs, result shape, no network)</pre>,
              'check',
            )}
            {cellBox(
              4,
              'Run the examples',
              <pre>{version.examples.length} examples, written from the card only</pre>,
              'examples',
            )}
            {cellBox(
              5,
              'Run the planted faults',
              <pre>{version.faults.length} planted faults</pre>,
              'faults',
            )}
            {cellBox(
              6,
              'Try your own input',
              <textarea
                aria-label="Your input"
                spellCheck={false}
                rows={8}
                style={{ width: '100%', fontFamily: 'monospace', fontSize: 12 }}
                value={input}
                onChange={(e) => setTryInput(e.target.value)}
              />,
              'try',
            )}
          </>
        );
      }}
    </Loading>
  );
}
