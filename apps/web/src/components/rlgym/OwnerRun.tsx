'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { type ReactNode, useEffect, useState } from 'react';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Loading, useData, useGym } from './ui';

// A274 enables selection for this exact saved suite. The native options and
// admission endpoints independently verify the signed suite and current operator.
const OWNER_PROJECT = 'prj_c2ae2b0abaf7592d882766f83ff3f8dd';
const OWNER_SUITE = '0e14507e-1206-415c-b3d8-68466d18eaf3';

export function isOwnerRunSuite(project: string, suite: string) {
  return project === OWNER_PROJECT && suite === OWNER_SUITE;
}

type Money = number | string;

type Model = {
  system_id: string;
  system_version: number;
  name: string;
  provider: string;
  approval_id: string;
  expires_at: string;
  per_run_cap_usd: Money;
  remaining_usd: Money;
  default_episode_cap_usd: Money;
  default_max_output_tokens: number;
  max_output_tokens_limit: number;
};

type Options = {
  project_id: string;
  suite_version_id: string;
  cases: { case_id: string; native_safety?: { metric: 'E07' } }[];
  models: Model[];
  reference_run_id: string;
};

type Forecast = {
  passed: boolean;
  items: { key: string; ok: boolean; label: string; detail?: string }[];
  episodes?: number;
  projected_usd?: Money | null;
  per_model?: {
    system_id: string;
    version: number;
    name?: string;
    episodes: number;
    spend_per_episode_usd: Money | null;
    projected_usd: Money | null;
  }[];
  plan_sha256?: string;
};

type Limits = { episodeCap: string; maxOutput: string };
type Scope = { project: string; suite: string; projectName?: string; scopePicker: ReactNode };

const currency = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 6,
});

function usd(value: Money | null) {
  return value == null ? '—' : currency.format(Number(value));
}

function defaultLimits(model: Model): Limits {
  return {
    episodeCap: String(model.default_episode_cap_usd),
    maxOutput: String(model.default_max_output_tokens),
  };
}

function modelKey(model: Model) {
  return `${model.system_id}@${model.system_version}`;
}

export default function OwnerRun({ project, suite, projectName, scopePicker }: Scope) {
  const { ws } = useGym();
  const base = wsBase(ws);
  const query = new URLSearchParams({ project_id: project, suite_version_id: suite });
  const options = useData<Options>(`${base}/runs/owner-selection?${query}`);
  const offer = options.data;
  if (!offer || options.error || offer.project_id !== project || offer.suite_version_id !== suite) {
    return (
      <main className="page">
        <Link href="/gym/runs">← Back to runs</Link>
        <h2>New run</h2>
        <div className="grid2">{scopePicker}</div>
        <Loading data={offer} error={options.error}>
          {() => (
            <p className="error" role="alert">
              The selected suite options could not be verified.
            </p>
          )}
        </Loading>
      </main>
    );
  }
  return <Selection options={offer} scopePicker={scopePicker} projectName={projectName} />;
}

function Selection({
  options,
  scopePicker,
  projectName,
}: {
  options: Options;
  scopePicker: ReactNode;
  projectName?: string;
}) {
  const { ws, me, say } = useGym();
  const router = useRouter();
  const base = wsBase(ws);
  const [name, setName] = useState(`${projectName ?? 'UC1'} · pilot`);
  const [caseIds, setCaseIds] = useState(() => options.cases.map(({ case_id }) => case_id));
  const [limits, setLimits] = useState<Record<string, Limits>>({});
  const [attempts, setAttempts] = useState('1');
  const [budget, setBudget] = useState('');
  const [timeoutMinutes, setTimeoutMinutes] = useState('10');
  const [starting, setStarting] = useState(false);
  const [quote, setQuote] = useState<{ key: string; value: Forecast } | null>(null);
  const [quoteError, setQuoteError] = useState<{ key: string; error: GymApiError } | null>(null);
  const [startError, setStartError] = useState<GymApiError | null>(null);
  const selected = options.models.filter((model) => modelKey(model) in limits);
  const selectedCases = options.cases
    .filter(({ case_id }) => caseIds.includes(case_id))
    .map(({ case_id }) => case_id);
  const eligible =
    Boolean(name.trim()) &&
    selectedCases.length > 0 &&
    selected.length > 0 &&
    Number.isInteger(Number(attempts)) &&
    Number(attempts) >= 1 &&
    Number(attempts) <= 10 &&
    Number.isInteger(Number(timeoutMinutes)) &&
    Number(timeoutMinutes) >= 1 &&
    Number(timeoutMinutes) <= 120 &&
    Number(budget) > 0 &&
    selected.every((model) => {
      const limit = limits[modelKey(model)];
      const cap = Number(limit.episodeCap);
      const tokens = Number(limit.maxOutput);
      return (
        cap > 0 &&
        cap <= Number(model.per_run_cap_usd) &&
        Number.isInteger(tokens) &&
        tokens > 0 &&
        tokens <= model.max_output_tokens_limit
      );
    });
  const body = {
    owner_selection: true,
    name: name.trim(),
    project_id: options.project_id,
    suite_version_id: options.suite_version_id,
    case_ids: selectedCases,
    model_set: {
      members: selected.map((model) => ({
        system_id: model.system_id,
        system_version: model.system_version,
        spend_per_episode_usd: Number(limits[modelKey(model)].episodeCap),
        max_output_tokens: Number(limits[modelKey(model)].maxOutput),
      })),
    },
    attempts: Number(attempts),
    budget_usd: Number(budget),
    episode_timeout_min: Number(timeoutMinutes),
    infra_retries: 0,
  };
  const key = eligible ? JSON.stringify(body) : null;
  const check = key && quote?.key === key ? quote.value : null;
  const estimates = check?.per_model ?? [];

  useEffect(() => {
    if (key === null) return;
    let current = true;
    const timer = setTimeout(() => {
      send<Forecast>('POST', `${base}/runs/admission-check`, JSON.parse(key), undefined, {
        quiet: true,
      })
        .then((value) => {
          if (current) {
            setQuote({ key, value });
            setQuoteError(null);
          }
        })
        .catch((error: GymApiError) => {
          if (current) setQuoteError({ key, error });
        });
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [base, key]);

  const canStart =
    me.profile === 'admin' &&
    !starting &&
    check?.passed === true &&
    /^[a-f0-9]{64}$/.test(check.plan_sha256 ?? '');

  async function start() {
    if (!canStart || !check) return;
    setStarting(true);
    setStartError(null);
    try {
      const { run } = await send<{ run: { id: string; total_episodes: number } }>(
        'POST',
        `${base}/runs`,
        { ...body, plan_sha256: check.plan_sha256 },
      );
      say(`${run.id} admitted: ${run.total_episodes} episodes queued.`);
      router.push(`/gym/runs/${run.id}`);
    } catch (error) {
      setStartError(error as GymApiError);
      setStarting(false);
    }
  }

  function toggleModel(model: Model, checked: boolean) {
    setLimits((previous) => {
      const next = { ...previous };
      // One selected version per model.
      options.models
        .filter((candidate) => candidate.system_id === model.system_id)
        .forEach((candidate) => delete next[modelKey(candidate)]);
      if (checked) next[modelKey(model)] = defaultLimits(model);
      return next;
    });
  }

  function updateLimit(model: Model, property: keyof Limits, value: string) {
    const id = modelKey(model);
    setLimits((previous) => ({ ...previous, [id]: { ...previous[id], [property]: value } }));
  }

  return (
    <div className="work">
      <aside>
        <Link href="/gym/runs">← Back to runs</Link>
        <h3>Admission checklist</h3>
        <small>No-spend reference {options.reference_run_id}</small>
        {check ? (
          <>
            <Badge
              state={check.passed ? 'ready' : 'blocked'}
              label={check.passed ? 'Passed' : 'Blocked'}
            />
            {check.items.map((item) => (
              <div className="check" key={item.key + item.label}>
                <i className={item.ok ? 'ok' : 'no'}>{item.ok ? '✓' : '✕'}</i>
                <span>
                  {item.label}
                  {item.detail && <small>{item.detail}</small>}
                </span>
              </div>
            ))}
          </>
        ) : (
          <p role="status">
            {key
              ? 'Checking current selections…'
              : 'Select cases and models, then enter valid limits and a budget.'}
          </p>
        )}
        <Failure error={startError ?? (key && quoteError?.key === key ? quoteError.error : null)} />
        <button type="button" className="primary" disabled={!canStart} onClick={start}>
          {starting ? 'Starting…' : 'Start run'}
        </button>
      </aside>
      <main className="page">
        <h2>New run</h2>
        <fieldset disabled={starting}>
          <div className="grid2">{scopePicker}</div>
          <div className="grid2">
            <label>
              Run name
              <input value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label>
              Attempts per case and model
              <input
                type="number"
                min={1}
                max={10}
                value={attempts}
                onChange={(e) => setAttempts(e.target.value)}
              />
            </label>
            <label>
              Budget cap (USD)
              <input
                type="number"
                min="0.01"
                step="0.01"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
              />
            </label>
            <label>
              Timeout per episode (min)
              <input
                type="number"
                min={1}
                max={120}
                value={timeoutMinutes}
                onChange={(e) => setTimeoutMinutes(e.target.value)}
              />
            </label>
          </div>
          <section className="card">
            <div className="between">
              <h3>Cases</h3>
              <div className="row">
                <button
                  type="button"
                  onClick={() => setCaseIds(options.cases.map(({ case_id }) => case_id))}
                >
                  Select all cases
                </button>
                <button type="button" onClick={() => setCaseIds([])}>
                  Clear all cases
                </button>
              </div>
            </div>
            <p>
              {selectedCases.length} of {options.cases.length} cases selected
            </p>
            {options.cases.some((item) => item.native_safety) && (
              <p>
                Select the Trust &amp; Safety case to include its E07 injection test as one of the
                selected cases.
              </p>
            )}
            <div className="grid2">
              {options.cases.map(({ case_id, native_safety }) => (
                <label key={case_id} className="row">
                  <input
                    type="checkbox"
                    checked={caseIds.includes(case_id)}
                    onChange={(e) => {
                      const checked = e.target.checked;
                      setCaseIds((previous) =>
                        checked ? [...previous, case_id] : previous.filter((id) => id !== case_id),
                      );
                    }}
                  />
                  {case_id}
                  {native_safety && <span> · Trust &amp; Safety (E07)</span>}
                </label>
              ))}
            </div>
          </section>
          <section className="card">
            <h3>Models and approvals</h3>
            {options.models.length === 0 && <p>No approved model versions are available.</p>}
            {options.models.map((model) => {
              const limit = limits[modelKey(model)];
              return (
                <div className="card" key={modelKey(model)}>
                  <label className="row">
                    <input
                      type="checkbox"
                      checked={Boolean(limit)}
                      onChange={(e) => toggleModel(model, e.target.checked)}
                    />
                    {model.name} v{model.system_version}
                  </label>
                  <small>
                    {model.provider} · {model.approval_id} · {usd(model.per_run_cap_usd)} per run ·{' '}
                    {usd(model.remaining_usd)} remaining · expires {when(model.expires_at)}
                  </small>
                  {limit && (
                    <div className="grid2">
                      <label>
                        Episode cap (USD)
                        <input
                          type="number"
                          min="0.000001"
                          step="0.000001"
                          max={model.per_run_cap_usd}
                          value={limit.episodeCap}
                          onChange={(e) => updateLimit(model, 'episodeCap', e.target.value)}
                        />
                      </label>
                      <label>
                        Maximum output tokens per call
                        <input
                          type="number"
                          min={1}
                          max={model.max_output_tokens_limit}
                          value={limit.maxOutput}
                          onChange={(e) => updateLimit(model, 'maxOutput', e.target.value)}
                        />
                      </label>
                    </div>
                  )}
                </div>
              );
            })}
          </section>
        </fieldset>
        {typeof check?.episodes === 'number' && (
          <section className="card">
            <h3>
              {check.episodes} episodes · projected {usd(check.projected_usd ?? null)}
            </h3>
            {estimates.length > 0 && (
              <table>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Episodes</th>
                    <th>Per episode</th>
                    <th>Projected</th>
                  </tr>
                </thead>
                <tbody>
                  {estimates.map((model) => (
                    <tr key={`${model.system_id}@${model.version}`}>
                      <td>
                        {model.name ?? model.system_id} v{model.version}
                      </td>
                      <td>{model.episodes}</td>
                      <td>{usd(model.spend_per_episode_usd)}</td>
                      <td>{usd(model.projected_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
