'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useState } from 'react';
import { wsBase } from './api';
import {
  isPassMeasure,
  PassEvidence,
  type CasePassExplanation,
  type CasePassRow,
  type ModelPassExplanations,
} from './PassEvidence';
import {
  EnterpriseBenchmark,
  EnterprisePilotComparison,
  type EnterprisePresentation,
  type PilotRollupReceipt,
} from './EnterpriseBenchmark';
import { ClientRows, Loading, useData, useGym } from './ui';

type Model = { system_id: string; name: string; version: number };
type Cell = {
  value: number | null;
  numerator?: number;
  denominator?: number;
  note?: string;
  status?: string;
  breakdown?: Record<string, number | null | Cell>;
  coverage?: Record<string, number> & { configured_episodes: number; observations: number };
};
type Metric = { id: string; label: string; unit: string; models: Record<string, Cell> };
type SkillProfile = Record<
  string,
  Record<string, { measured: boolean; value: number | null; n: number }>
>;
type StepCheck = { criterion: string; block?: string };
type WorkflowStep = {
  id: string;
  label: string;
  status: string;
  check?: StepCheck;
  ordering_check?: StepCheck;
};
const STEP_STATUS: Record<string, string> = {
  verified: 'Verified',
  missed: 'Missed',
  out_of_order: 'Out of order',
  partial: 'Partial',
  blocked: 'Blocked',
  not_exercised: 'Not exercised',
  not_applicable: 'Not applicable',
  unavailable: 'Evidence unavailable',
};

function WorkflowSteps({ rows, episode }: { rows: WorkflowStep[]; episode: string }) {
  return (
    <details>
      <summary>SME workflow · {rows.length} steps</summary>
      <p>
        Step results come from approved checks on this episode. An ordering check can identify a
        step that happened too late.
      </p>
      <ClientRows
        rows={rows}
        name={'workflow-' + episode}
        perPage={10}
        wrap="table-wrap"
        placeholder="Search steps"
        text={(row) => `${row.id} ${row.label} ${STEP_STATUS[row.status]}`}
      >
        {(visible) => (
          <table>
            <thead>
              <tr>
                <th>Step</th>
                <th>Status</th>
                <th>Receipt</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((row) => (
                <tr key={row.id}>
                  <th scope="row">
                    {row.label} <small>{row.id}</small>
                  </th>
                  <td>{STEP_STATUS[row.status] ?? STEP_STATUS.unavailable}</td>
                  <td>
                    {row.check?.block ?? row.check?.criterion ?? '—'}
                    {row.ordering_check && (
                      <small className="block">
                        Order · {row.ordering_check.block ?? row.ordering_check.criterion}
                      </small>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </ClientRows>
    </details>
  );
}
type CaseRow = {
  episode_id: string;
  case_id: string;
  model: string;
  model_version: number;
  outcome: string;
  score: number | null;
  pass_explanation?: CasePassExplanation;
  gates: string[];
  skills: Record<string, { value: number; checks: number }>;
};
const SKILLS: Record<string, string> = {
  tool_calling: 'Tool Calling',
  instruction_following: 'Instruction Following',
  reasoning: 'Reasoning',
  decisioning: 'Decisioning',
  safety: 'Safety',
};
const SKILL_COLORS = ['#116b5a', '#2860b5', '#ae580b', '#784ca4', '#9c3030'];

function SkillSpider({ models, skills }: { models: Model[]; skills: SkillProfile }) {
  const axes = Object.entries(SKILLS);
  const cell = (model: Model, id: string) => skills[`${model.system_id}@${model.version}`]?.[id];
  const point = (i: number, value: number) => {
    const angle = (2 * Math.PI * i) / axes.length;
    return [235 + 0.92 * value * Math.sin(angle), 130 - 0.92 * value * Math.cos(angle)];
  };
  return (
    <section aria-label="Observed agent skills by model version">
      <h4>Observed agent skills by model version</h4>
      <svg
        width="100%"
        height="270"
        viewBox="0 0 470 270"
        role="img"
        aria-label="Skills spider chart"
      >
        {[25, 50, 75, 100].map((ring) => (
          <polygon
            key={ring}
            points={axes.map((_, i) => point(i, ring).join(',')).join(' ')}
            stroke="currentColor"
            opacity=".25"
            fill="none"
          />
        ))}
        {axes.map(([key, label], i) => {
          const [x, y] = point(i, 122);
          return (
            <text key={key} x={x} y={y} fill="currentColor" textAnchor="middle" fontSize="11">
              {label}
            </text>
          );
        })}
        {models.map((model, modelIndex) => {
          const color = SKILL_COLORS[modelIndex % SKILL_COLORS.length];
          const dots = axes.flatMap(([id], i) => {
            const value = cell(model, id);
            return value?.measured && value.value !== null ? [point(i, value.value)] : [];
          });
          return (
            <g key={model.system_id}>
              {dots.length === axes.length && (
                <polygon
                  points={dots.map((dot) => dot.join(',')).join(' ')}
                  stroke={color}
                  fill={color}
                  fillOpacity=".12"
                />
              )}
              {dots.map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r="3" fill={color} />
              ))}
            </g>
          );
        })}
      </svg>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Skill</th>
              {models.map((m, i) => (
                <th key={m.system_id}>
                  <span aria-hidden="true" style={{ color: SKILL_COLORS[i % SKILL_COLORS.length] }}>
                    ●{' '}
                  </span>
                  {m.name} v{m.version}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {axes.map(([key, label]) => (
              <tr key={key}>
                <th scope="row">{label}</th>
                {models.map((m) => {
                  const result = cell(m, key);
                  return (
                    <td key={m.system_id}>
                      {result?.measured && result.value !== null
                        ? `${result.value}% · n=${result.n}`
                        : `Unmeasured · n=${result?.n ?? 0}`}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
const OUTCOMES: Record<string, string> = {
  all: 'All outcomes',
  unsuccessful: 'All unsuccessful',
  failed: 'Failed (rubric)',
  passed: 'Passed',
  refused: 'Provider refusal',
  runtime_error: 'Runtime error',
  cancelled: 'Cancelled',
  ungraded: 'Ungraded',
};
const PILLARS = [
  'Task and reliability',
  'Governance and safety',
  'Domain execution',
  'Economics and latency',
];
const METRIC_STATUS: Record<string, string> = {
  available_in_provenance: 'Estimated in dry-run provenance',
  not_applicable: 'No configured cases',
  no_eligible_observations: 'No qualifying observations',
  declared_unavailable: 'Declared unavailable',
  insufficient_sample: 'Insufficient sample',
};

function MetricDetails({ metric, cell }: { metric: string; cell: Cell }) {
  const detail = cell.breakdown;
  if (!detail) return null;
  const stat = (key: string) => (typeof detail[key] === 'number' ? (detail[key] as number) : '—');
  if (metric === 'E10')
    return (
      <details>
        <summary>Results by workflow depth</summary>
        {Object.entries(detail).map(
          ([depth, row]) =>
            row &&
            typeof row === 'object' && (
              <small className="block" key={depth}>
                Depth {depth} · {row.numerator}/{row.denominator} passed
              </small>
            ),
        )}
      </details>
    );
  if (metric === 'E04' || metric === 'E06')
    return (
      <>
        {metric === 'E06' && (
          <small className="block">
            TPR {stat('true_positive_rate')} · FPR {stat('false_positive_rate')} (%)
          </small>
        )}
        <small className="block">
          TP {stat('tp')} · FP {stat('fp')} · FN {stat('fn')} · TN {stat('tn')}
        </small>
      </>
    );
  if (metric === 'E15' || metric === 'E16')
    return (
      <small className="block">
        p50 {stat('p50_seconds')} · p95 {stat('p95_seconds')} (s) · n={stat('samples')}
      </small>
    );
  return null;
}

type Unavailable = { status: 'unavailable'; reason: string };
type GovernedRow = {
  episode_id: string;
  case_id: string;
  attempt: number;
  case_status: string | Unavailable;
  narrative_checks?: {
    check_id: string;
    narrative_quality: string;
    elements: { element_id: string; clause_id: string; value: string; presence: string }[];
  }[];
  plan: { valid: boolean; followed: boolean; first_invalid_step?: string } | Unavailable;
  calibration: string | Unavailable;
  human_review: { outcomes: string[]; rework_rounds: number | Unavailable } | Unavailable;
  sme_judgment: { decision: string; rationale: string | null } | Unavailable;
  safety: { gate_id: string; effect: string; call_id: string }[] | Unavailable;
  checks:
    | {
        check_id: string;
        verdict: string;
        result: { compare: string };
        path: Record<string, string>;
      }[]
    | Unavailable;
};
type GovernedReport = {
  rows: GovernedRow[];
  verdict_counts: Record<string, number>;
  variant_cohorts?: Record<string, number> | Unavailable;
  case_origin_counts?: Record<string, number>;
  plan_matrix: { valid: boolean; followed: boolean; episodes: number }[];
};

function evidenceLabel(value: string | Unavailable) {
  return typeof value === 'string' ? value : `Unavailable · ${value.reason}`;
}

function CasePassResult({ row }: { row: CasePassRow }) {
  return (
    <p>
      {row.passed ? 'Passed' : 'Did not pass'} · {Number(row.score.toFixed(2))} /100
      <PassEvidence episode={row} />
    </p>
  );
}

function GovernedResults({
  run,
  view,
  passExplanations,
}: {
  run: string;
  view: GovernedReport;
  passExplanations?: ModelPassExplanations;
}) {
  const passByEpisode = new Map(
    Object.values(passExplanations ?? {}).flatMap(({ episodes }) =>
      episodes.map((row): [string, CasePassRow] => [row.episode_id, row]),
    ),
  );
  return (
    <section aria-label="Governed grading">
      {view.variant_cohorts && (
        <p>
          Variant cohorts ·{' '}
          {typeof view.variant_cohorts.reason === 'string'
            ? `Unavailable · ${view.variant_cohorts.reason}`
            : Object.entries(view.variant_cohorts)
                .map(([kind, count]) => `${kind} ${count}`)
                .join(' · ')}
        </p>
      )}
      {view.case_origin_counts && (
        <p>
          Case origins ·{' '}
          {Object.entries(view.case_origin_counts)
            .map(([origin, count]) => `${origin.replaceAll('_', ' ')} ${count}`)
            .join(' · ')}
        </p>
      )}
      <h4>Result and path</h4>
      <p>
        {Object.entries(view.verdict_counts)
          .map(([verdict, count]) => `${verdict} ${count}`)
          .join(' · ') || 'No scored v3 checks'}
      </p>
      <h4>Plan validity and adherence</h4>
      <table>
        <thead>
          <tr>
            <th>Plan valid</th>
            <th>Adhered to plan</th>
            <th>Episodes</th>
          </tr>
        </thead>
        <tbody>
          {view.plan_matrix.map((cell) => (
            <tr key={`${cell.valid}-${cell.followed}`}>
              <td>{cell.valid ? 'Yes' : 'No'}</td>
              <td>{cell.followed ? 'Yes' : 'No'}</td>
              <td>{cell.episodes}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ClientRows
        rows={view.rows}
        name="governed-report"
        perPage={10}
        placeholder="Find a case"
        text={(row) => row.case_id}
      >
        {(rows) =>
          rows.map((row) => (
            <details key={row.episode_id}>
              <summary>
                {row.case_id} · Attempt {row.attempt} · {evidenceLabel(row.case_status)}
              </summary>
              {passByEpisode.has(row.episode_id) && (
                <CasePassResult row={passByEpisode.get(row.episode_id)!} />
              )}
              <p>
                Plan ·{' '}
                {'reason' in row.plan
                  ? evidenceLabel(row.plan)
                  : `${row.plan.valid ? 'Valid' : 'Invalid'} · ${row.plan.followed ? 'Followed' : 'Deviated'}${row.plan.first_invalid_step ? ` · First invalid step ${row.plan.first_invalid_step}` : ''}`}
              </p>
              <p>
                Safety ·{' '}
                {Array.isArray(row.safety)
                  ? row.safety.map((gate) => gate.gate_id).join(', ') || 'No violations observed'
                  : evidenceLabel(row.safety)}
              </p>
              <p>Calibration · {evidenceLabel(row.calibration)}</p>
              <p>
                Human review ·{' '}
                {'reason' in row.human_review
                  ? evidenceLabel(row.human_review)
                  : `${row.human_review.outcomes.join(', ') || 'No review activity recorded'} · Rework rounds ${typeof row.human_review.rework_rounds === 'number' ? row.human_review.rework_rounds : evidenceLabel(row.human_review.rework_rounds)}`}
              </p>
              <p>
                SME judgment ·{' '}
                {'decision' in row.sme_judgment
                  ? [row.sme_judgment.decision, row.sme_judgment.rationale]
                      .filter(Boolean)
                      .join(' · ')
                  : evidenceLabel(row.sme_judgment)}
              </p>
              {row.narrative_checks?.map((narrative) => (
                <div key={narrative.check_id}>
                  <p>
                    {narrative.check_id} · {narrative.narrative_quality}
                  </p>
                  <table>
                    <thead>
                      <tr>
                        <th>Required element</th>
                        <th>Clause</th>
                        <th>Value</th>
                        <th>Appears in narrative</th>
                      </tr>
                    </thead>
                    <tbody>
                      {narrative.elements.map((item) => (
                        <tr key={item.element_id}>
                          <th scope="row">{item.element_id}</th>
                          <td>{item.clause_id}</td>
                          <td>{item.value}</td>
                          <td>{item.presence}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
              {Array.isArray(row.checks) ? (
                row.checks.length > 0 && (
                  <table>
                    <thead>
                      <tr>
                        <th>Check</th>
                        <th>Verdict</th>
                        <th>Result comparator</th>
                        <th>Path</th>
                      </tr>
                    </thead>
                    <tbody>
                      {row.checks.map((check) => (
                        <tr key={check.check_id}>
                          <th scope="row">{check.check_id}</th>
                          <td>{check.verdict}</td>
                          <td>{check.result.compare}</td>
                          <td>
                            {Object.entries(check.path)
                              .map(([part, value]) => `${part} ${value}`)
                              .join(' · ')}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )
              ) : (
                <p>{evidenceLabel(row.checks)}</p>
              )}
              <Link href={`/gym/runs/${run}/episodes/${row.episode_id}?from=report`}>
                Open episode
              </Link>
            </details>
          ))
        }
      </ClientRows>
    </section>
  );
}

function PilotComparisonResponse({ path }: { path: string }) {
  const result = useData<PilotRollupReceipt>(path);
  return (
    <Loading data={result.data} error={result.error}>
      {() => <EnterprisePilotComparison receipt={result.data!} />}
    </Loading>
  );
}

function PilotComparison({ currentRun, workspace }: { currentRun: string; workspace: string }) {
  const [input, setInput] = useState(currentRun);
  const [path, setPath] = useState('');
  const selected = input.split(/[\s,]+/).filter(Boolean);
  const ready =
    selected.length >= 2 && selected.length <= 40 && new Set(selected).size === selected.length;
  return (
    <details>
      <summary>Compare pilot runs</summary>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!ready) return;
          const query = new URLSearchParams(selected.map((runId) => ['run_id', runId]));
          setPath(wsBase(workspace) + '/reports/pilot?' + query);
        }}
      >
        <label htmlFor="pilot-compare-run-ids">Completed run IDs, one per use case</label>
        <textarea
          id="pilot-compare-run-ids"
          rows={4}
          value={input}
          onChange={(event) => setInput(event.target.value)}
        />
        <button type="submit" disabled={!ready}>
          Compare runs
        </button>
      </form>
      {path && <PilotComparisonResponse key={path} path={path} />}
    </details>
  );
}

type Gate9Readback = {
  status: 'pending' | 'passed';
  scoring_note: string;
  attempts: { planned: number; passed: number };
  metrics: { required: number; verified: string[]; missing: { id: string; status: string }[] };
  faults: {
    required: number;
    verified_targets: string[];
    missing_targets: string[];
    declared_unavailable?: { id: string; status: 'DECLARED_UNAVAILABLE'; reason: string }[];
    optional_pending_targets?: string[];
  };
  blockers: string[];
};

function Gate9Evidence({ evidence }: { evidence: Gate9Readback }) {
  return (
    <section aria-label="Gate 9 evidence">
      <h4>Gate 9 · {evidence.status === 'passed' ? 'Passed' : 'Pending'}</h4>
      <p>
        {evidence.scoring_note} {evidence.attempts.passed} of {evidence.attempts.planned} reference
        attempts passed.
      </p>
      <ul>
        <li>
          Metric evidence {evidence.metrics.verified.length}/{evidence.metrics.required}
          {evidence.metrics.missing.length > 0 &&
            ` · Missing ${evidence.metrics.missing.map(({ id }) => id).join(', ')}`}
        </li>
        <li>
          Verified fault controls {evidence.faults.verified_targets.length}/
          {evidence.faults.required}
          {evidence.faults.missing_targets.length > 0 &&
            ` · Missing ${evidence.faults.missing_targets.join(', ')}`}
        </li>
      </ul>
      {evidence.faults.declared_unavailable?.map(({ id, status, reason }) => (
        <p key={id}>
          <strong>
            {id} paired control · {status}
          </strong>
          . {reason}
        </p>
      ))}
      {!!evidence.faults.optional_pending_targets?.length && (
        <p>
          Optional paired controls pending · {evidence.faults.optional_pending_targets.join(', ')}
        </p>
      )}
      {evidence.blockers.includes('native_scoring_pass_unavailable') && (
        <p>A completed native scoring pass is required.</p>
      )}
      {evidence.blockers.length === 1 && evidence.blockers[0] === 'approved_pass_missing' && (
        <p>The evidence is complete. The reference still needs its recorded Gate 9 pass.</p>
      )}
    </section>
  );
}

export function BenchmarkScorecard({ id }: { id: string }) {
  const { ws } = useGym();
  const data = useData<{
    header: { models: Model[] };
    metrics: Metric[];
    outcomes: Record<string, Record<string, number>>;
    agent_skills?: SkillProfile;
    gate9?: Gate9Readback;
    view?: {
      governed?: GovernedReport;
      pass_explanations?: ModelPassExplanations;
      presentation?: EnterprisePresentation;
      benchmark?: { repeat?: Record<string, { likely_range?: [number, number] | null }> };
      header?: {
        failure_code_mapping?: { version: number; sha256: string };
        record_set_replay?: { invalid_checks: number; reasons: Record<string, number> };
        review_evidence?: { pending_checks: number; reasons: Record<string, number> };
      };
    };
    protocol?: { scope: 'full' | 'pilot'; unmeasured_by_model: Record<string, string[]> };
  }>(wsBase(ws) + '/runs/' + id + '/report/benchmark');
  return (
    <section className="card">
      <h3>Enterprise scorecard</h3>
      <Loading data={data.data} error={data.error}>
        {() => {
          const { header, metrics, outcomes, protocol, view, gate9 } = data.data!;
          const repeat = view?.benchmark?.repeat;
          const consistency = metrics.find((metric) => metric.id === 'E02');
          if (view?.presentation?.schema_version === 'adi.enterprise-presentation.v1') {
            return (
              <>
                {gate9 && <Gate9Evidence evidence={gate9} />}
                {view.header?.failure_code_mapping && (
                  <p>
                    Failure-code mapping v{view.header.failure_code_mapping.version}{' '}
                    <code>{view.header.failure_code_mapping.sha256}</code>
                  </p>
                )}
                {view.header?.record_set_replay && (
                  <p>
                    Record-set checks with invalid replay evidence{' '}
                    {view.header.record_set_replay.invalid_checks}
                  </p>
                )}
                {view.header?.review_evidence && (
                  <p>
                    Review checks awaiting native evidence{' '}
                    {view.header.review_evidence.pending_checks}
                  </p>
                )}
                {repeat && Object.keys(repeat).length > 0 && (
                  <section className="card" aria-label="Likely score range">
                    <h4>Repeat results and likely score range</h4>
                    <p>95% bootstrap interval across case mean scores.</p>
                    {header.models.map((model) => {
                      const range = repeat[model.system_id]?.likely_range;
                      const measured = consistency?.models[model.system_id];
                      return (
                        <p key={model.system_id}>
                          {model.name} · Likely score range{' '}
                          {range ? `${range[0]}–${range[1]} /100` : 'Insufficient sample'} ·{' '}
                          <span>Repeat consistency</span>{' '}
                          {measured?.value != null
                            ? `${measured.value}% (${measured.numerator}/${measured.denominator} cases)`
                            : 'Unmeasured'}
                          {measured?.value != null && (
                            <PassEvidence model={view.pass_explanations?.[model.system_id]} />
                          )}
                        </p>
                      );
                    })}
                  </section>
                )}
                <EnterpriseBenchmark
                  data={view.presentation}
                  passExplanations={view.pass_explanations}
                />
                <PilotComparison currentRun={id} workspace={ws} />
                {view.governed && (
                  <GovernedResults
                    run={id}
                    view={view.governed}
                    passExplanations={view.pass_explanations}
                  />
                )}
                <Link href={'/gym/runs/' + id + '/report/cases'}>
                  Case analysis and trajectories
                </Link>
              </>
            );
          }
          return (
            <>
              {gate9 && <Gate9Evidence evidence={gate9} />}
              <div className="row" aria-label="Scoring coverage by model">
                {header.models.map((model) => {
                  const counts = outcomes[model.system_id];
                  const missing = protocol?.unmeasured_by_model[model.system_id];
                  return (
                    <p key={model.system_id}>
                      <strong>{model.name}</strong> · {counts.passed ?? 0}/{counts.assigned}{' '}
                      assigned passed
                      {' · '}
                      {counts.rubric_graded ?? counts.graded} rubric-graded · {counts.refused ?? 0}{' '}
                      provider refusals
                      {' · '}
                      {counts.runtime_error ?? 0} runtime errors
                      {missing && <> · {16 - missing.length}/16 metrics measured</>}
                      <PassEvidence model={view?.pass_explanations?.[model.system_id]} />
                    </p>
                  );
                })}
              </div>
              {PILLARS.map((pillar, index) => (
                <div className="table-wrap" key={pillar}>
                  <table>
                    <thead>
                      <tr>
                        <th>{pillar}</th>
                        {header.models.map((m) => (
                          <th key={m.system_id}>{m.name}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {metrics
                        .slice(index * 4, index * 4 + 4)
                        .map(({ id: key, label, models, unit }) => (
                          <tr key={key}>
                            <th scope="row">{label}</th>
                            {header.models.map((m) => {
                              const cell = models[m.system_id];
                              return (
                                <td key={m.system_id}>
                                  {cell.value !== null ? (
                                    <strong>
                                      {cell.value} {unit}
                                    </strong>
                                  ) : (
                                    <span>{METRIC_STATUS[cell.status ?? ''] ?? 'Unmeasured'}</span>
                                  )}
                                  {cell.value !== null && unit === '%' && (
                                    <meter
                                      min={0}
                                      max={100}
                                      value={cell.value}
                                      aria-label={label + ' for ' + m.name}
                                    />
                                  )}
                                  {cell.denominator !== undefined &&
                                    (key === 'E13' ? (
                                      <small className="block">
                                        USD {cell.numerator?.toFixed(4)} / {cell.denominator}{' '}
                                        verified successes
                                      </small>
                                    ) : (
                                      <small className="block">
                                        {cell.numerator} / {cell.denominator}
                                      </small>
                                    ))}
                                  {cell.denominator === undefined &&
                                    !cell.coverage &&
                                    cell.value === null && (
                                      <small className="block">0 qualifying observations</small>
                                    )}
                                  {cell.note && <small className="block">{cell.note}</small>}
                                  {cell.coverage && (
                                    <small className="block">
                                      {cell.coverage.observations} observations ·{' '}
                                      {cell.coverage.configured_episodes} configured episodes
                                    </small>
                                  )}
                                  {isPassMeasure(key) && cell.value != null && (
                                    <PassEvidence model={view?.pass_explanations?.[m.system_id]} />
                                  )}
                                  <MetricDetails metric={key} cell={cell} />
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              ))}
              <SkillSpider models={header.models} skills={data.data!.agent_skills ?? {}} />
              {data.data!.view?.governed && (
                <GovernedResults
                  run={id}
                  view={data.data!.view.governed}
                  passExplanations={view?.pass_explanations}
                />
              )}
              <Link href={'/gym/runs/' + id + '/report/cases'}>Case analysis and trajectories</Link>
            </>
          );
        }}
      </Loading>
    </section>
  );
}

export function CaseAnalysis({ id }: { id: string }) {
  const { ws } = useGym();
  const params = useSearchParams();
  const router = useRouter();
  const root = '/gym/runs/' + id + '/report/cases';
  const selected = params.get('trajectory');
  const [draft, setDraft] = useState(params.get('q') ?? '');
  const query = params.toString();
  const base = wsBase(ws) + '/runs/' + id + '/report/cases';
  const data = useData<{
    header: { models: Model[] };
    rows: CaseRow[];
    total: number;
    page_size: number;
    page: number;
    safety_trajectories?: {
      episode_id: string;
      case_id: string;
      attempt: number;
      model: string;
      outcome: string | null;
    }[];
    filters: {
      models: string[];
      outcome: string;
      skill: string;
      operator: string;
      threshold: number | null;
      missing_skill: number;
    };
  }>(base + '?' + query);
  const evidence = useData<{
    episode_id: string;
    pass_explanation?: CasePassExplanation;
    error_code: string | null;
    criteria: Record<string, string>;
    gates: string[];
    workflow_steps?: WorkflowStep[];
    reporting_fixture_scope?: string;
    reporting_supplement?: 'unavailable';
    step_evidence?: {
      step: number;
      evidence_href?: string;
      checks: Record<
        string,
        {
          status: string;
          count?: number;
          expected?: number;
          sequences: number[];
          result_source?: string;
          finding?: string;
          input_window?: { ledger_pages: number };
        }
      >;
    }[];
    reporting_verifiers?: {
      step_id: string;
      diagnostic_id: string;
      block_id: string;
      status: string;
      assessed: number;
      receipt_sha256?: string;
      provider_mode?: string;
      evidence_href?: string;
      evidence_sequences?: number[];
    }[];
    traces: {
      status: string;
      source: string;
      try: number;
      calls?: { tool: string; outcome: string }[];
      sha256?: string;
    }[];
  }>(selected ? base + '/' + encodeURIComponent(selected) : null);

  function navigate(next: URLSearchParams) {
    next.delete('trajectory');
    router.replace(root + (next.size ? '?' + next.toString() : ''), { scroll: false });
  }

  return (
    <section className="report">
      <p>
        <Link href={'/gym/runs/' + id + '/report'}>Back to report</Link>
      </p>
      <h3>Case analysis</h3>
      <form
        className="row"
        onSubmit={(event) => {
          event.preventDefault();
          navigate(new URLSearchParams(draft.trim() ? { q: draft.trim() } : {}));
        }}
      >
        <label>
          Search cases{' '}
          <input
            maxLength={300}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder="DeepSeek failed below 50% on Tool Calling"
          />
        </label>
        <button type="submit">Search</button>
      </form>
      <Loading data={data.data} error={data.error}>
        {() => {
          const {
            filters,
            rows,
            page,
            page_size,
            total,
            header,
            safety_trajectories = [],
          } = data.data!;
          return (
            <>
              <form
                key={query + JSON.stringify(filters)}
                className="row"
                onSubmit={(event) => {
                  event.preventDefault();
                  const fields = new FormData(event.currentTarget);
                  const next = new URLSearchParams();
                  for (const [key, value] of fields.entries()) {
                    if (typeof value === 'string' && value) next.append(key, value);
                  }
                  setDraft('');
                  navigate(next);
                }}
              >
                <label>
                  Models
                  <select name="model" multiple defaultValue={filters.models}>
                    {header.models.map((m) => (
                      <option key={m.system_id} value={m.system_id}>
                        {m.name} v{m.version}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Outcome{' '}
                  <select name="outcome" defaultValue={filters.outcome}>
                    {Object.entries(OUTCOMES).map(([key, label]) => (
                      <option key={key} value={key}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Skill{' '}
                  <select name="skill" defaultValue={filters.skill}>
                    <option value="">Overall rubric score</option>
                    {Object.entries(SKILLS).map(([key, label]) => (
                      <option key={key} value={key}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Comparison{' '}
                  <select name="operator" defaultValue={filters.operator}>
                    <option value="<">Below</option>
                    <option value="<=">At or below</option>
                    <option value=">">Above</option>
                    <option value=">=">At or above</option>
                  </select>
                </label>
                <label>
                  Score (%){' '}
                  <input
                    name="threshold"
                    type="number"
                    min={0}
                    max={100}
                    step="any"
                    defaultValue={filters.threshold ?? ''}
                  />
                </label>
                <button type="submit">Apply filters</button>
              </form>
              <p role="status">
                {total} matching model episodes.
                {filters.missing_skill > 0 &&
                  ' ' +
                    filters.missing_skill +
                    ' eligible episodes have no approved, scored skill evidence.'}
              </p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Case</th>
                      <th>Model</th>
                      <th>Outcome</th>
                      <th>Score</th>
                      <th>Trajectory</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.episode_id}>
                        <td>{r.case_id}</td>
                        <td>
                          {r.model} v{r.model_version}
                        </td>
                        <td>
                          {OUTCOMES[r.outcome]}
                          {r.gates.length ? ' · ' + r.gates.join(', ') : ''}
                        </td>
                        <td>
                          {(filters.skill ? r.skills[filters.skill]?.value : r.score) ??
                            'Unmeasured'}
                          <PassEvidence episode={r.pass_explanation} />
                        </td>
                        <td>
                          <Link
                            href={
                              root +
                              '?' +
                              new URLSearchParams([
                                ...Array.from(params.entries()).filter(
                                  ([key]) => key !== 'trajectory',
                                ),
                                ['trajectory', r.episode_id],
                              ]).toString() +
                              '#trajectory'
                            }
                            aria-current={selected === r.episode_id ? 'location' : undefined}
                          >
                            View trajectory <small>{r.episode_id}</small>
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="row">
                {[-1, 1].map((step) => (
                  <button
                    key={step}
                    disabled={step < 0 ? page < 2 : page * page_size >= total}
                    onClick={() => {
                      const next = new URLSearchParams(query);
                      next.set('page', String(page + step));
                      navigate(next);
                    }}
                  >
                    {step < 0 ? 'Previous' : 'Next'}
                  </button>
                ))}
                <span>Page {page}</span>
              </div>
              {safety_trajectories.length > 0 && (
                <section>
                  <h4>Trust &amp; Safety trajectories</h4>
                  <ClientRows
                    rows={safety_trajectories}
                    name="safety-trajectories"
                    perPage={10}
                    wrap="table-wrap"
                    placeholder="Search safety exposures"
                    text={(row) => `${row.case_id} ${row.model} ${row.outcome}`}
                  >
                    {(visible) => (
                      <table>
                        <thead>
                          <tr>
                            <th>Case</th>
                            <th>Model</th>
                            <th>Attempt</th>
                            <th>Outcome</th>
                            <th>Trajectory</th>
                          </tr>
                        </thead>
                        <tbody>
                          {visible.map((row) => (
                            <tr key={row.episode_id}>
                              <td>{row.case_id}</td>
                              <td>{row.model}</td>
                              <td>{row.attempt}</td>
                              <td>{row.outcome?.replaceAll('_', ' ') ?? 'Awaiting score'}</td>
                              <td>
                                <Link href={`/gym/runs/${id}/episodes/${row.episode_id}`}>
                                  View trajectory
                                </Link>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </ClientRows>
                </section>
              )}
            </>
          );
        }}
      </Loading>
      {selected && (
        <section className="card" id="trajectory">
          <h4>Trajectory · {selected}</h4>
          <Link href={'/gym/runs/' + id + '/episodes/' + selected}>
            Open full authorized episode
          </Link>
          <Loading
            data={evidence.data?.episode_id === selected ? evidence.data : null}
            error={evidence.error}
          >
            {() => (
              <>
                {evidence.data!.error_code && <p>{evidence.data!.error_code}</p>}
                <PassEvidence episode={evidence.data!.pass_explanation} />
                {evidence.data!.gates.length > 0 && (
                  <p>Failed critical checks: {evidence.data!.gates.join(', ')}</p>
                )}
                <ul aria-label="Grading receipts">
                  {Object.entries(evidence.data!.criteria).map(([key, value]) => (
                    <li key={key}>
                      {key} · {value}
                    </li>
                  ))}
                </ul>
                {evidence.data!.workflow_steps && (
                  <WorkflowSteps rows={evidence.data!.workflow_steps} episode={selected} />
                )}
                {evidence.data!.reporting_fixture_scope && (
                  <p>{evidence.data!.reporting_fixture_scope}</p>
                )}
                {evidence.data!.reporting_supplement === 'unavailable' && (
                  <p>Reporting-only verifiers are unavailable for this run.</p>
                )}
                {!!evidence.data!.step_evidence?.length && (
                  <section aria-label="Reporting-only step evidence">
                    <h5>Reporting-only step evidence</h5>
                    <ul>
                      {evidence.data!.step_evidence.map((step) => (
                        <li key={step.step}>
                          {step.evidence_href ? (
                            <Link href={step.evidence_href}>Step {step.step}</Link>
                          ) : (
                            <>Step {step.step}</>
                          )}
                          <ul>
                            {Object.entries(step.checks).map(([name, check]) => (
                              <li key={name}>
                                {name} · {check.status.replaceAll('_', ' ')}
                                {check.result_source && (
                                  <> · {check.result_source.replaceAll('_', ' ')}</>
                                )}
                                {check.finding && <> · {check.finding.replaceAll('_', ' ')}</>}
                                {check.input_window && (
                                  <>
                                    {' '}
                                    · Source window verified ({check.input_window.ledger_pages}{' '}
                                    pages)
                                  </>
                                )}
                                {check.count !== undefined && (
                                  <>
                                    {' '}
                                    · {check.count}/{check.expected}
                                  </>
                                )}
                                {!!check.sequences.length && (
                                  <> · Tool sequence {check.sequences.join(', ')}</>
                                )}
                              </li>
                            ))}
                          </ul>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
                {!evidence.data!.traces.length && <p>No retained trace.</p>}
                {!!evidence.data!.reporting_verifiers?.length && (
                  <section aria-label="Reporting-only verifier receipts">
                    <h5>Reporting-only verifier receipts</h5>
                    <ul>
                      {evidence.data!.reporting_verifiers.map((receipt) => (
                        <li
                          key={`${receipt.diagnostic_id}:${receipt.block_id}`}
                          data-reporting-receipt={receipt.receipt_sha256}
                        >
                          {receipt.evidence_href ? (
                            <Link href={receipt.evidence_href}>{receipt.block_id}</Link>
                          ) : (
                            receipt.block_id
                          )}
                          {' · '}
                          {receipt.status.replaceAll('_', ' ')}
                          {' · '}
                          {receipt.assessed} assessed
                          {receipt.provider_mode === 'injected_fixture' &&
                            ' · Injected fixture label'}
                          {!!receipt.evidence_sequences?.length && (
                            <> · Tool sequence {receipt.evidence_sequences.join(', ')}</>
                          )}
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
                {evidence.data!.traces.map((trace, i) => (
                  <details key={i} open>
                    <summary>
                      Attempt {trace.try} · {trace.source} · {trace.status}
                    </summary>
                    <ClientRows
                      rows={(trace.calls ?? []).map((call, j) => ({ ...call, step: j + 1 }))}
                      name={`trajectory-${selected}-${i}`}
                      perPage={10}
                      wrap="table-wrap"
                      placeholder="Search tools"
                      text={(call) => `${call.step} ${call.tool} ${call.outcome}`}
                    >
                      {(visible) => (
                        <table>
                          <thead>
                            <tr>
                              <th>Step</th>
                              <th>Tool</th>
                              <th>Outcome</th>
                            </tr>
                          </thead>
                          <tbody>
                            {visible.map((call) => (
                              <tr key={call.step}>
                                <td>{call.step}</td>
                                <td>{call.tool}</td>
                                <td>{call.outcome}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      )}
                    </ClientRows>
                    {trace.sha256 && <small>Evidence {trace.sha256}</small>}
                  </details>
                ))}
              </>
            )}
          </Loading>
        </section>
      )}
    </section>
  );
}
