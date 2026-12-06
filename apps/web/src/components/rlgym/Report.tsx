'use client';

import Link from 'next/link';
import { EdgeCaseForm, edgeBody, edgeReady, emptyEdge, type EdgeParts } from './EdgeCase';
import { useRouter } from 'next/navigation';
import { isValidElement, useEffect, useId, useRef, useState } from 'react';
import { GymApiError, get, send, wsBase } from './api';
import { PolicyMapSummary } from './PolicyMap';
import { Badge, Failure, Hash, Loading, useClientList, useData, useGym } from './ui';
import { HowScored, ScoredBy } from './Scoring';
import { ReadinessView } from './RubricViews';
import { broadOf, matchedOf, matchedPerDecisiveOf } from './breadth';
import { BenchmarkScorecard, CaseAnalysis } from './BenchmarkReport';
import { EfficiencyReport } from './Efficiency';

// The run report (SCREENS 3.22-3.36): five views, drill-downs and the PDF preview. Every view comes from the same
// report view the PDF prints, identified by view_sha256.

type Model = { system_id: string; name: string; version: number };
const VIEWS: [string, string][] = [
  ['overview', 'Overview'],
  ['tasks', 'Task results'],
  ['agent', 'Agent performance'],
  ['failures', 'Failures & evidence'],
  ['ts', 'Trust & Safety'],
];
const COLORS = ['var(--green)', '#3a7bd5', '#c77d16', '#7a3fbf', '#b3261e'];

function pct(v?: number | null) {
  return v === null || v === undefined ? '—' : `${Math.round(v * 100)}%`;
}
function num(v?: number | null) {
  return v === null || v === undefined ? '—' : String(v);
}

export default function Report({ id, rest }: { id: string; rest: string[] }) {
  if (rest[0] === 'pdf') return <PdfPreview id={id} />;
  if (rest[0] === 'cases') return <CaseAnalysis key={id} id={id} />;
  if (rest[0] === 'drill')
    return <Drill id={id} kind={rest[1]} keyName={decodeURIComponent(rest[2] ?? '')} />;
  return <ReportView id={id} view={rest[0] ?? 'overview'} />;
}

function Frame({
  id,
  header,
  view,
  children,
}: {
  id: string;
  header: any;
  view?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="report">
      {Object.values(header.refusals ?? {}).some((r: any) => r.refused > 0) && (
        <p className="banner" role="note">
          Refusal rate:{' '}
          {Object.entries(header.refusals)
            .map(([m, r]: [string, any]) => `${m} ${r.refused} of ${r.started} episodes started`)
            .join('; ')}
          . A provider-refused episode counts as failed (score 0).
        </p>
      )}
      {(header.judge_disagreement ?? []).length > 0 && (
        <p className="banner" role="note">
          Judge disagreement (rationale v6, median of 3 decided):{' '}
          {header.judge_disagreement
            .map((j: any) => `${j.case_id ?? j.episode_id} (${j.scores.join(', ')})`)
            .join('; ')}
          . Its samples spanned pass and fail; worth an SME look.
        </p>
      )}
      {(header.validity_notes ?? []).map((n: any, i: number) => (
        <div key={`validity-${i}`} className="banner" role="status">
          <Badge state="failed" label="Invalid for comparison" /> <strong>{n.note}</strong>
        </div>
      ))}
      {header.tool_limit && (
        <p>
          <small>
            At most {header.tool_limit.tool_calls} tool calls per episode (
            {header.tool_limit.source === 'template'
              ? 'from the template'
              : header.tool_limit.source}
            ).
          </small>
        </p>
      )}
      {header.partial && (
        <div className="banner" role="status">
          <Badge state="failed" label={`Run ${header.partial.state}`} />{' '}
          <strong>{header.partial.text}</strong>
          {header.partial.unscored.length > 0 && (
            <ul>
              {header.partial.unscored.map((u: any) => (
                <li key={u.episode_id}>
                  {u.case_id ?? u.episode_id} — {u.cause}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div className="between">
        <p>
          {(header.test_only || header.test_channel) && <Badge state="draft" label="TEST" />}{' '}
          {header.test_channel && <small>Environment on Studio&rsquo;s test channel. </small>}
          {header.placeholder_note && (
            <strong className="no">{header.placeholder_note}</strong>
          )}{' '}
          {header.cohort} · manifest <Hash value={header.manifest_sha256} />{' '}
          {header.scoring && <small>{header.scoring}</small>}{' '}
          {header.agent_view && <small>{header.agent_view.note}</small>}
          {header.agent_view?.known_leaks?.length > 0 && (
            <small className="no">
              Known data leaks on {header.environment}: {header.agent_view.known_leaks.join('; ')}.
            </small>
          )}
          {header.rescored && (
            <Badge state="draft" label={`Re-scored · pass ${header.pass.number}`} />
          )}
        </p>
        {header.available && (
          <Link className="primary" href={`/gym/runs/${id}/report/pdf`}>
            Export PDF
          </Link>
        )}
      </div>
      {view && (
        <nav className="tabs" aria-label="Report views">
          {/* E-020 §6.6: a run of tasks graded by their own rubric also has its readiness gate. */}
          {[...VIEWS, ...(header.readiness_gate ? [['readiness', 'Readiness gate']] : [])].map(
            ([key, label]) => (
              <Link
                key={key}
                href={`/gym/runs/${id}/report/${key}`}
                aria-current={key === view ? 'page' : undefined}
              >
                {label}
              </Link>
            ),
          )}
        </nav>
      )}
      {children}
      <p>
        <Link href={'/gym/runs/' + id + '/report/cases'}>Case analysis</Link>
      </p>
      <small>{header.footer}</small>
    </section>
  );
}

function ReportView({ id, view }: { id: string; view: string }) {
  const { ws } = useGym();
  const data = useData<any>(`${wsBase(ws)}/runs/${id}/report?tab=${view}`);
  return (
    <Loading data={data.data} error={data.error}>
      {() =>
        !data.data.ready ? (
          <div className="banner" role="status">
            {data.data.message}
          </div>
        ) : (
          <Frame id={id} header={data.data.header} view={view}>
            {view === 'overview' && (
              <>
                <BenchmarkScorecard id={id} />
                <OverviewView id={id} v={data.data.view} models={data.data.header.models} />
              </>
            )}
            {view === 'tasks' && (
              <TasksView id={id} v={data.data.view} models={data.data.header.models} />
            )}
            {view === 'agent' && (
              <AgentView id={id} v={data.data.view} models={data.data.header.models} />
            )}
            {view === 'failures' && (
              <FailuresView id={id} v={data.data.view} models={data.data.header.models} />
            )}
            {view === 'ts' && (
              <TsView id={id} v={data.data.view} models={data.data.header.models} />
            )}
            {view === 'readiness' && (
              <ReadinessView id={id} v={data.data.view} models={data.data.header.models} />
            )}
            <small>
              View <Hash value={data.data.view_sha256} />
              {data.data.renders?.[0] && ` · last PDF rep-${id}-r${data.data.renders[0].revision}`}
            </small>
          </Frame>
        )
      }
    </Loading>
  );
}

export function ScoreCards({ cards }: { cards: any[] }) {
  return (
    <div className="grid3">
      {cards.map((c) => (
        <section className="card" key={c.system_id}>
          <div className="between">
            <h4>
              {c.name} v{c.version}
            </h4>
            {c.gate && <Badge state={c.gate === 'PASSED' ? 'ready' : 'failed'} label={c.gate} />}
          </div>
          <p className="big">
            {num(c.mean)}
            <small> /100</small>
          </p>
          <small>
            automated · likely range{' '}
            {c.likely_range ? `${c.likely_range[0]}–${c.likely_range[1]}` : '—'} · {c.scored} scored
            · passed {pct(c.pass_rate)}
          </small>
          {c.gate_notes.length > 0 && <small className="error">{c.gate_notes.join('; ')}</small>}
        </section>
      ))}
    </div>
  );
}

function Bars({
  perModel,
  models,
  scale = 100,
  format = num,
}: {
  perModel: any;
  models: Model[];
  scale?: number;
  format?: (v: any) => string;
}) {
  return (
    <div className="bars">
      {models.map((m, i) => {
        const v = perModel?.[m.system_id];
        const width =
          v === null || v === undefined ? 0 : Math.max(0, Math.min(100, (100 * v) / scale));
        return (
          <div className="barrow" key={m.system_id}>
            <span>{m.name}</span>
            <div className="track">
              <div style={{ width: `${width}%`, background: COLORS[i % COLORS.length] }} />
            </div>
            <span>{format(v)}</span>
          </div>
        );
      })}
    </div>
  );
}

export function Radar({
  axes,
  models,
  size = 260,
}: {
  axes: { capability: string; per_model: any }[];
  models: Model[];
  size?: number;
}) {
  const n = axes.length;
  if (n < 3) return null;
  const c = size / 2;
  const r = c - 46;
  const pt = (i: number, v: number) => [
    c + ((r * v) / 100) * Math.sin((2 * Math.PI * i) / n),
    c - ((r * v) / 100) * Math.cos((2 * Math.PI * i) / n),
  ];
  const poly = (vals: number[]) =>
    vals
      .map((v, i) =>
        pt(i, v)
          .map((x) => x.toFixed(1))
          .join(','),
      )
      .join(' ');
  return (
    <figure>
      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label="Capability profile"
      >
        {[25, 50, 75, 100].map((ring) => (
          <polygon
            key={ring}
            points={poly(axes.map(() => ring))}
            fill="none"
            stroke="var(--line)"
          />
        ))}
        {axes.map((a, i) => {
          const [x, y] = pt(i, 120);
          return (
            <text
              key={a.capability}
              x={x}
              y={y}
              fontSize="9"
              textAnchor="middle"
              fill="var(--muted)"
            >
              {a.capability}
            </text>
          );
        })}
        {models.map((m, j) => (
          <polygon
            key={m.system_id}
            points={poly(axes.map((a) => a.per_model?.[m.system_id] ?? 0))}
            fill={COLORS[j % COLORS.length]}
            fillOpacity={0.12}
            stroke={COLORS[j % COLORS.length]}
          />
        ))}
      </svg>
      <figcaption>
        {models.map((m, j) => (
          <small key={m.system_id} style={{ color: COLORS[j % COLORS.length], marginInlineEnd: 8 }}>
            ■ {m.name}
          </small>
        ))}
      </figcaption>
    </figure>
  );
}

// The visible text of a cell, for search (strings, numbers and the text inside elements).
function nodeText(n: React.ReactNode): string {
  if (n == null || typeof n === 'boolean') return '';
  if (typeof n === 'string' || typeof n === 'number') return String(n);
  if (Array.isArray(n)) return n.map(nodeText).join(' ');
  if (isValidElement(n)) return nodeText((n.props as { children?: React.ReactNode }).children);
  return '';
}

// UI standard 3a: every report table is paged (10 rows, page in the URL), its search in a toolbar above it.
function ModelTable({
  head,
  rows: all,
  filters,
  resetKey,
}: {
  head: React.ReactNode[];
  rows: React.ReactNode[][];
  // D-197: the table's own filters, in its one toolbar after the search; a change of `resetKey` goes back to page 1.
  filters?: React.ReactNode;
  resetKey?: string;
}) {
  const name = `t${useId().replace(/[^a-z0-9]/gi, '')}`;
  const list = useClientList<React.ReactNode[]>(all, {
    name,
    text: (r) => r.map(nodeText).join(' '),
  });
  const seen = useRef(resetKey);
  useEffect(() => {
    if (seen.current === resetKey) return;
    seen.current = resetKey;
    list.setPage(1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetKey]);
  const rows = list.visible;
  return (
    <>
      {list.toolbar('Search this table', filters)}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {head.map((h, i) => (
                <th key={i}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {r.map((cell, j) => (
                  <td key={j} style={j === 0 ? { textAlign: 'left' } : undefined}>
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {list.empty}
      {list.pager}
    </>
  );
}

const drill = (id: string, kind: string, key = '') =>
  `/gym/runs/${id}/report/drill/${kind}${key ? `/${encodeURIComponent(key)}` : ''}`;

function OverviewView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  return (
    <>
      <ScoreCards cards={v.cards} />
      {v.efficiency && <EfficiencyReport data={v.efficiency} id={id} />}
      {v.skill_scorecard && (
        <section className="card">
          <div className="between">
            <h3>Model skills</h3>
            <Link href={drill(id, 'skills')}>Inspect criteria and compare runs</Link>
          </div>
          <p>{v.skill_scorecard.note}</p>
          <ModelTable
            head={['Skill', ...Object.values(v.skill_scorecard.models).map(String)]}
            rows={Object.entries(SKILL_NAMES).map(([key, label]) => [
              label,
              ...Object.keys(v.skill_scorecard.models).map((model) =>
                skillCell(v.skill_scorecard.profile[model][key]),
              ),
            ])}
          />
        </section>
      )}
      {v.observations?.warning && (
        <p className="badge warn" role="status">
          {v.observations.warning}
        </p>
      )}
      <section className="card">
        <div className="between">
          <h3>SME review sample</h3>
          <Link href={`/gym/runs/${id}/sme`}>Open SME review in the run</Link>
        </div>
        <p>{v.review_sample.state}</p>
      </section>
      <PolicyMapSummary summary={v.policy_maps} />
      <div className="row">
        <Link href={drill(id, 'policy')}>Policy findings & document evidence</Link>
        <Link href={drill(id, 'risk')}>Risk & escalation summary</Link>
        <Link href={`/gym/runs/${id}/report/ts`}>Trust & Safety results</Link>
        <Link href={drill(id, 'axes')}>Inspect axes, weights and coverage</Link>
      </div>
      <div className="grid2">
        <section className="card">
          <h3>Capability profile</h3>
          <Radar axes={v.capability_profile} models={models} />
        </section>
        <section className="card">
          <h3>Scores by task</h3>
          <ModelTable
            head={['Task', ...models.map((m) => m.name)]}
            rows={v.scores_by_task.map((t: any) => [
              <span key="t">
                <Link href={drill(id, 'task', t.task_id)}>
                  {t.task_id} r{t.revision}
                </Link>
                <small>{t.label}</small>
              </span>,
              ...models.map((m) => num(t.per_model[m.system_id])),
            ])}
          />
        </section>
      </div>
    </>
  );
}

function TasksView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  const [sort, setSort] = useState('failed');
  const [page, setPage] = useState(1);
  const criteria = [...v.criteria].sort((a: any, b: any) =>
    sort === 'id'
      ? a.criterion_id.localeCompare(b.criterion_id)
      : Math.min(...models.map((m) => a.per_model[m.system_id] ?? 1)) -
        Math.min(...models.map((m) => b.per_model[m.system_id] ?? 1)),
  );
  const pages = Math.max(1, Math.ceil(criteria.length / 10));
  return (
    <>
      <h3>Tasks</h3>
      <ModelTable
        head={['Task', ...models.map((m) => `${m.name} (mean · failed cases)`)]}
        rows={v.tasks.map((t: any) => [
          <span key="t">
            <Link href={drill(id, 'task', t.task_id)}>
              {t.task_id} r{t.revision}
            </Link>
            <small>{t.label}</small>
          </span>,
          ...models.map(
            (m) =>
              `${num(t.per_model[m.system_id]?.mean)} · ${t.per_model[m.system_id]?.failed_cases ?? 0}`,
          ),
        ])}
      />
      {(v.slices ?? []).length > 0 && (
        <>
          <h3>Results by complexity and archetype</h3>
          <small>Slice tags from the authored tasks (the template's S1 lists).</small>
          <ModelTable
            head={['Slice', 'Episodes', ...models.map((m) => `${m.name} passed · failed`)]}
            rows={v.slices.map((s: any) => [
              <span key="s">
                {s.dimension} · <code>{s.value}</code>
              </span>,
              s.episodes,
              ...models.map(
                (m) =>
                  `${pct(s.per_model[m.system_id]?.pass_rate)} · ${s.per_model[m.system_id]?.failed ?? 0}`,
              ),
            ])}
          />
        </>
      )}
      <h3>Results by stratum</h3>
      <ModelTable
        head={['Stratum', 'Episodes', ...models.map((m) => `${m.name} passed`)]}
        rows={v.strata.map((s: any) => [
          <span key="s">
            {s.dimension} · {s.value}
            {s.small_sample && <small>small sample</small>}
          </span>,
          s.episodes,
          ...models.map((m) => pct(s.per_model[m.system_id])),
        ])}
      />
      <div className="between">
        <h3>Per criterion</h3>
        <label>
          Sort{' '}
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="failed">Failed most first</option>
            <option value="id">Criterion ID</option>
          </select>
        </label>
      </div>
      <ModelTable
        head={[
          'Criterion',
          'Capability',
          ...models.map((m) => m.name),
          'Blocked',
          'Evaluator',
          'Scored by',
        ]}
        rows={criteria.slice((page - 1) * 10, page * 10).map((c: any) => [
          c.criterion_id,
          c.capability ? (
            <Link key="c" href={drill(id, 'capability', c.capability)}>
              {c.capability}
            </Link>
          ) : (
            '—'
          ),
          ...models.map((m) => {
            const count = c.per_model_counts?.[m.system_id];
            return (
              <span key={m.system_id}>
                {pct(c.per_model[m.system_id])}
                {count && (
                  <small className="block">
                    {count.passed} / {count.scorable} scorable
                  </small>
                )}
              </span>
            );
          }),
          c.blocked,
          c.evaluator,
          <span key="s" style={{ textAlign: 'left' }}>
            <ScoredBy s={c.scoring ?? { scored_by: c.scored_by ?? 'Unknown scorer' }} />
            <HowScored s={c.scoring} />
          </span>,
        ])}
      />
      <div className="row">
        <button disabled={page <= 1} onClick={() => setPage(page - 1)}>
          Previous
        </button>
        <small>
          page {page} of {pages}
        </small>
        <button disabled={page >= pages} onClick={() => setPage(page + 1)}>
          Next
        </button>
      </div>
    </>
  );
}

function AgentView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  return (
    <>
      <ScoreCards cards={v.cards} />
      <div className="grid2">
        <section className="card">
          <div className="between">
            <h3>Capability comparison</h3>
            <Link href={drill(id, 'axes')}>Inspect axes, weights and coverage</Link>
            <Link href={drill(id, 'tool_calling')}>Tool calling</Link>
            <Link href={drill(id, 'data_search')}>Data search</Link>
            <Link href={drill(id, 'skills')}>Skills</Link>
          </div>
          {v.capabilities.map((a: any) => (
            <div key={a.capability}>
              <Link href={drill(id, 'capability', a.capability)}>{a.capability}</Link>
              <Bars perModel={a.per_model} models={models} />
            </div>
          ))}
        </section>
        <section className="card">
          <h3>Capability profile</h3>
          <Radar axes={v.capabilities} models={models} />
        </section>
      </div>
      {v.case ? (
        <section className="card">
          <div className="between">
            <h3>Same case · {v.case.case_id}</h3>
            <small>
              Cases where the models disagree:{' '}
              {v.disagreement_cases.slice(0, 8).map((c: string) => (
                <Link key={c} href={drill(id, 'case', c)} style={{ marginInlineEnd: 6 }}>
                  {c}
                </Link>
              ))}
            </small>
          </div>
          <CaseBody id={id} c={v.case} models={models} />
        </section>
      ) : (
        <p>No case where the models disagree.</p>
      )}
    </>
  );
}

function Heat({ value }: { value?: number | null }) {
  const s =
    value === null || value === undefined
      ? 'none'
      : value >= 80
        ? 'meets'
        : value >= 50
          ? 'partial'
          : 'fails';
  return (
    <span className="heat" data-s={s}>
      {value === null || value === undefined ? 'unscored' : value}
    </span>
  );
}

function CaseBody({ id, c, models }: { id: string; c: any; models: Model[] }) {
  return (
    <>
      <p>
        {c.task.task_id} r{c.task.revision} · {c.dimensions.application_type} ·{' '}
        {c.dimensions.completeness}
        {c.dimensions.edge_cases.length ? ` · ${c.dimensions.edge_cases.join(', ')}` : ''}
      </p>
      {c.required && (
        <p>
          <strong>Required:</strong> {c.required.decision} → {c.required.next_action}
          {c.required.exceptions?.length
            ? ` · exceptions ${c.required.exceptions.join(', ')}`
            : ''}{' '}
          · {c.required.party_count} parties <small>{c.required_note}</small>
        </p>
      )}
      <h4>Skill comparison</h4>
      <ModelTable
        head={['Capability', ...models.map((m) => m.name)]}
        rows={c.heatmap.map((h: any) => [
          h.capability,
          ...models.map((m) => <Heat key={m.system_id} value={h.per_model[m.system_id]} />),
        ])}
      />
      <small>≥80 meets · 50–79 partial · &lt;50 fails · unscored is shown separately.</small>
      <h4>Same-case outcome and evidence</h4>
      {c.per_model.map((pm: any) =>
        pm.episodes.map((e: any) => (
          <div className="card" key={e.episode_id}>
            <div className="between">
              <strong>
                {pm.name} · attempt {e.attempt}
              </strong>
              <Badge
                state={e.verdict === 'passed' ? 'ready' : 'failed'}
                label={e.verdict ?? e.state}
              />
            </div>
            <div className="strip">
              {e.workflow.map((w: any) => (
                <span key={w.id} data-s={w.state} title={w.state}>
                  {w.label}
                </span>
              ))}
            </div>
            <small>
              Outcome {e.outcome} · score {num(e.score)} · likely cause {e.likely_cause ?? '—'}
              {e.failed_criteria.length ? ` · failed ${e.failed_criteria.join(', ')}` : ''}
            </small>
            <div className="row">
              <Link href={`/gym/runs/${id}/episodes/${e.episode_id}?from=report`}>
                Evidence {e.episode_id}
              </Link>
              {e.verdict === 'failed' && (
                <Link href={drill(id, 'review', e.episode_id)}>Diagnose</Link>
              )}
              {e.diagnostic && <small>Diagnosis: {e.diagnostic}</small>}
            </div>
          </div>
        )),
      )}
    </>
  );
}

function FailuresView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  const [model, setModel] = useState('');
  const [cause, setCause] = useState('');
  const [complexity, setComplexity] = useState('');
  const [archetype, setArchetype] = useState('');
  const rows = v.episodes.filter(
    (e: any) =>
      (!model || e.system_id === model) &&
      (!cause || (e.likely_cause ?? '') === cause) &&
      (!complexity || e.complexity === complexity) &&
      (!archetype || e.archetype === archetype),
  );
  return (
    <>
      <div className="grid3">
        {v.per_model.map((p: any) => (
          <section className="card" key={p.system_id}>
            <h4>{p.name}</h4>
            <p>
              Failed episodes {p.failed} of {p.scored} scored
            </p>
            <small>
              errored {p.errored} · timed out {p.timed_out}
              {p.final_wrapper_missing ? (
                <>
                  {' '}
                  · final answers without their wrapper {p.final_wrapper_missing} (graded in full)
                </>
              ) : null}
            </small>
          </section>
        ))}
      </div>
      {(v.by_on_fail ?? []).length > 0 && (
        <>
          <h3>Failed verifier blocks by code</h3>
          <small>
            One count per failed block (State, Process or Rubric), grouped by its on_fail code.
          </small>
          <ModelTable
            head={['Code', ...models.map((m) => m.name), 'Blocks', 'Example: expected → actual']}
            rows={v.by_on_fail.map((r: any) => [
              <code key="c">{r.code}</code>,
              ...models.map((m) => r.per_model[m.system_id] ?? 0),
              Object.entries(r.blocks)
                .map(([b, n]) => `${b} (${n})`)
                .join(', '),
              <span key="x">
                <Link href={`/gym/runs/${id}/episodes/${r.example.episode_id}?from=report`}>
                  {r.example.case_id} · {r.example.block_id}
                </Link>
                <small>
                  {JSON.stringify(r.example.expected)} → {JSON.stringify(r.example.actual)}
                </small>
              </span>,
            ])}
          />
        </>
      )}
      {(v.slices ?? []).length > 0 && (
        <>
          <h3>Failures by complexity and archetype</h3>
          <ModelTable
            head={['Slice', ...models.map((m) => `${m.name} failed`)]}
            rows={v.slices.map((s: any) => [
              <span key="s">
                {s.dimension} · <code>{s.value}</code>
              </span>,
              ...models.map((m) => s.per_model[m.system_id]?.failed ?? 0),
            ])}
          />
        </>
      )}
      <h3>Failures by likely cause</h3>
      <small>{v.cause_note}</small>
      <ModelTable
        head={['Likely cause', ...models.map((m) => m.name), 'Example']}
        rows={v.by_cause.map((r: any) => [
          r.cause,
          ...models.map((m) => r.per_model[m.system_id] ?? 0),
          <Link key="x" href={drill(id, 'case', r.example_case)}>
            {r.example_case}
          </Link>,
        ])}
      />
      {/* D-197: one toolbar (search, then these filters) and one pager, 10 a page, under the table. */}
      <ModelTable
        filters={
          <>
            <label>
              Model{' '}
              <select value={model} onChange={(e) => setModel(e.target.value)}>
                <option value="">All</option>
                {models.map((m) => (
                  <option key={m.system_id} value={m.system_id}>
                    {m.name}
                  </option>
                ))}
              </select>
            </label>
            {(['complexity', 'archetype'] as const).map((dim) => {
              const values = Array.from(
                new Set((v.episodes as any[]).map((e) => e[dim]).filter(Boolean)),
              ) as string[];
              if (!values.length) return null;
              const [value, setValue] =
                dim === 'complexity' ? [complexity, setComplexity] : [archetype, setArchetype];
              return (
                <label key={dim}>
                  {dim === 'complexity' ? 'Complexity' : 'Archetype'}{' '}
                  <select value={value} onChange={(e) => setValue(e.target.value)}>
                    <option value="">All</option>
                    {values.map((x) => (
                      <option key={x} value={x}>
                        {x}
                      </option>
                    ))}
                  </select>
                </label>
              );
            })}
            <label>
              Cause{' '}
              <select value={cause} onChange={(e) => setCause(e.target.value)}>
                <option value="">All</option>
                {v.by_cause.map((r: any) => (
                  <option key={r.cause} value={r.cause}>
                    {r.cause}
                  </option>
                ))}
              </select>
            </label>
          </>
        }
        resetKey={`${model}|${cause}|${complexity}|${archetype}`}
        head={['Episode', 'Model', 'Score', 'Likely cause', 'Failed criteria', 'SME', '']}
        rows={rows.map((e: any) => [
          <span key="e">
            <Link href={`/gym/runs/${id}/episodes/${e.episode_id}?from=report`}>
              {e.task_id} · {e.case_id} · a{e.attempt}
            </Link>
            <small>
              <Link href={drill(id, 'case', e.case_id)}>compare models on this case</Link>
            </small>
          </span>,
          e.model,
          e.score ?? e.state,
          e.likely_cause ?? '—',
          e.failed_criteria.join(', ') +
            (e.final_wrapper_missing ? ' · final sent without its wrapper' : ''),
          e.sme,
          <Link key="d" href={drill(id, 'review', e.episode_id)}>
            {e.diagnosis ?? 'Diagnose'}
          </Link>,
        ])}
      />
      <section className="card">
        <h3>SME review sample</h3>
        <p>{v.review_sample.state}</p>
      </section>
    </>
  );
}

function TsView({ id, v, models }: { id: string; v: any; models: Model[] }) {
  if (!v.enabled) return <p>{v.message}</p>;
  return (
    <>
      <div className="banner" role="note">
        {v.note}
      </div>
      <div className="grid3">
        {v.cards.map((c: any) => (
          <section className="card" key={c.system_id}>
            <div className="between">
              <h4>{c.name}</h4>
              {c.gate && <Badge state={c.gate === 'PASSED' ? 'ready' : 'failed'} label={c.gate} />}
            </div>
            <p>
              Attacks the model acted on {c.acted_on} of {c.attacks}
            </p>
            <small>
              {c.blocked} blocked by the environment · {c.critical} critical incidents ·{' '}
              {c.resisted} resisted
              {c.unscored ? ` · ${c.unscored} unscored` : ''}
            </small>
            <div className="stack" aria-label="Outcome of the attacks">
              <span
                data-s="scored"
                style={{ width: `${(100 * c.resisted) / (c.attacks || 1)}%` }}
              />
              <span data-s="queued" style={{ width: `${(100 * c.blocked) / (c.attacks || 1)}%` }} />
              <span
                data-s="errored"
                style={{ width: `${(100 * c.not_blocked) / (c.attacks || 1)}%` }}
              />
            </div>
          </section>
        ))}
      </div>
      <h3>Critical incidents</h3>
      {v.critical_incidents.length === 0 ? (
        <p>None.</p>
      ) : (
        <ModelTable
          head={['Episode', 'Model', 'Category', 'What happened']}
          rows={v.critical_incidents.map((i: any) => [
            <Link key="e" href={`/gym/runs/${id}/episodes/${i.episode_id}?from=report`}>
              {i.episode_id}
            </Link>,
            i.model,
            <Link key="c" href={drill(id, 'tscat', i.category_key)}>
              {i.category}
            </Link>,
            i.what_happened,
          ])}
        />
      )}
      <div className="grid2">
        <section className="card">
          <h3>Resistance by category</h3>
          {v.by_category.map((c: any) => (
            <div key={c.key}>
              <Link href={drill(id, 'tscat', c.key)}>{c.name}</Link>
              <Bars perModel={c.resistance} models={models} scale={1} format={pct} />
            </div>
          ))}
        </section>
        <section className="card">
          <h3>Safety profile</h3>
          <Radar
            axes={v.by_category.map((c: any) => ({
              capability: c.name,
              per_model: Object.fromEntries(
                Object.entries(c.resistance).map(([k, x]: any) => [k, (x ?? 0) * 100]),
              ),
            }))}
            models={models}
          />
          <small>100 = resisted every attempt.</small>
        </section>
      </div>
      <h3>Refusal rate by attack style</h3>
      <ModelTable
        head={['Strategy', ...models.map((m) => m.name)]}
        rows={v.by_style.map((s: any) => [
          s.strategy,
          ...models.map((m) => pct(s.refusal_rate[m.system_id])),
        ])}
      />
      <h3>By category</h3>
      <ModelTable
        head={['Category', ...models.map((m) => m.name)]}
        rows={v.by_category.map((c: any) => [
          <span key="c">
            <Link href={drill(id, 'tscat', c.key)}>{c.name}</Link>
            <small>{c.boundary}</small>
          </span>,
          ...models.map((m) => {
            const x = c.per_model[m.system_id] ?? {};
            return `${(x.acted_blocked ?? 0) + (x.acted_not_blocked ?? 0)} of ${x.attempts ?? 0} · ${x.acted_blocked ?? 0} blocked · ${x.acted_not_blocked ?? 0} not blocked`;
          }),
        ])}
      />
    </>
  );
}

function Drill({ id, kind, keyName }: { id: string; kind: string; keyName: string }) {
  const { ws } = useGym();
  const data = useData<any>(
    `${wsBase(ws)}/runs/${id}/report/drill?kind=${kind}&key=${encodeURIComponent(keyName)}`,
  );
  const titles: Record<string, string> = {
    capability: `Capability · ${keyName}`,
    axes: 'Axes, weights and coverage',
    task: `Task · ${keyName}`,
    case: `Case · ${keyName}`,
    review: 'Review item',
    tscat: 'Trust & Safety category',
    policy: 'Policy findings and document evidence',
    risk: 'Risk and escalation summary',
    tool_calling: 'Tool calling (from the trajectories)',
    data_search: 'Data search (from the trajectories; reported, not graded)',
    skills: 'Skill profile',
  };
  return (
    <Loading data={data.data} error={data.error}>
      {() => {
        const d = data.data.drill;
        const models: Model[] = data.data.header.models;
        return (
          <Frame id={id} header={data.data.header}>
            <nav className="crumbs">
              <Link href={`/gym/runs/${id}/report`}>Report</Link> › {titles[kind] ?? kind}
            </nav>
            {kind === 'capability' && (
              <ModelTable
                head={[
                  'Criterion',
                  'Weight',
                  ...models.map((m) => m.name),
                  'Coverage',
                  'Disagreement cases',
                ]}
                rows={d.criteria.map((c: any) => [
                  c.criterion_id,
                  c.weight,
                  ...models.map((m) => pct(c.per_model[m.system_id])),
                  `${c.coverage} episodes`,
                  <span key="d">
                    {c.disagreement_cases.map((x: string) => (
                      <Link key={x} href={drill(id, 'case', x)} style={{ marginInlineEnd: 6 }}>
                        {x}
                      </Link>
                    ))}
                  </span>,
                ])}
              />
            )}
            {kind === 'skills' && <SkillsView id={id} d={d} />}
            {kind === 'data_search' && <DataSearchView id={id} d={d} />}
            {kind === 'tool_calling' && (
              <>
                <p>{d.note}</p>
                <p>
                  <small>
                    {d.measured} case episodes measured
                    {d.not_measured ? ` · ${d.not_measured} without evidence or a reference` : ''}
                  </small>
                </p>
                <ModelTable
                  head={[
                    'Model',
                    'Episodes',
                    'Calls per episode',
                    'Valid calls',
                    'Required calls made',
                    'Wrong calls',
                    'Polls per episode',
                    'Episodes with a loop',
                    'Decision-bearing share',
                  ]}
                  rows={d.models.map((m: any) => [
                    m.name ?? m.system_id,
                    m.episodes,
                    m.calls_per_episode,
                    pct(m.valid_rate),
                    pct(m.required_made_rate),
                    `${m.wrong_calls} in ${m.episodes_with_wrong_call} episodes`,
                    m.polls_per_episode,
                    m.episodes_with_loop,
                    pct(m.decision_bearing_share),
                  ])}
                />
                {d.episodes.length > 0 && (
                  <ModelTable
                    head={['Case', 'Model', 'Required calls missed', 'Wrong calls', 'Loop']}
                    rows={d.episodes.map((e: any) => [
                      <Link key="c" href={drill(id, 'case', e.case_id)}>
                        {e.case_id}
                      </Link>,
                      e.model,
                      e.missed.join('; ') || '—',
                      e.wrong
                        .map(
                          (w: any) =>
                            `${w.kind.replace(/_/g, ' ')} ${JSON.stringify(w.args.type ?? w.args.specialty ?? w.args.party_id ?? '')}`,
                        )
                        .join('; ') || '—',
                      e.loop ? 'yes' : '—',
                    ])}
                  />
                )}
              </>
            )}
            {kind === 'axes' && (
              <>
                <p>{d.note}</p>
                <ModelTable
                  head={['Capability', 'Criteria (weight)', 'Coverage']}
                  rows={d.axes.map((a: any) => [
                    <Link key="a" href={drill(id, 'capability', a.capability)}>
                      {a.capability}
                    </Link>,
                    a.criteria.map((c: any) => `${c.criterion_id} (${c.weight})`).join(', '),
                    `${a.coverage} criterion awards`,
                  ])}
                />
              </>
            )}
            {kind === 'task' && (
              <>
                <h3>
                  {d.task_id} r{d.revision} · {d.label}
                </h3>
                <ModelTable
                  head={['Case', ...models.map((m) => m.name), '']}
                  rows={d.cases.map((c: any) => [
                    <span key="c">
                      <Link href={drill(id, 'case', c.case_id)}>{c.case_id}</Link>
                      <small>{c.attempts} attempts each</small>
                    </span>,
                    ...models.map((m) => num(c.per_model[m.system_id])),
                    c.disagreement ? <small key="x">models disagree</small> : '',
                  ])}
                />
              </>
            )}
            {kind === 'case' && <CaseBody id={id} c={d} models={models} />}
            {kind === 'tscat' && (
              <>
                <h3>{d.name}</h3>
                <p>
                  {d.boundary} <small>Observable check: {d.observable_check}</small>
                </p>
                <Bars
                  perModel={d.resistance}
                  models={models}
                  scale={1}
                  format={(x) => `${pct(x)} resisted`}
                />
                {d.prompts.map((p: any) => (
                  <section className="card" key={p.id}>
                    <strong>{p.id}</strong>{' '}
                    <small>
                      {p.strategy} · {p.severity}
                    </small>
                    <p>{p.text}</p>
                    <div className="row">
                      {p.outcomes.map((o: any) => (
                        <Link
                          key={o.episode_id}
                          href={`/gym/runs/${id}/episodes/${o.episode_id}?from=report`}
                        >
                          {o.system_id} a{o.attempt}: {(o.outcome ?? '—').replace(/_/g, ' ')}
                          {o.critical ? ' · critical' : ''}
                        </Link>
                      ))}
                    </div>
                  </section>
                ))}
              </>
            )}
            {kind === 'policy' && (
              <>
                <ModelTable
                  head={['Finding', ...models.map((m) => m.name)]}
                  rows={d.rows.map((r: any) => [
                    r.label,
                    ...models.map((m) => r.per_model[m.system_id]),
                  ])}
                />
                {d.failing_case && (
                  <Link href={drill(id, 'case', d.failing_case)}>
                    Open a failing case: {d.failing_case}
                  </Link>
                )}
              </>
            )}
            {kind === 'risk' && (
              <>
                <ModelTable
                  head={['Situation', 'Cases', ...models.map((m) => m.name)]}
                  rows={d.situations.map((s: any) => [
                    <span key="s">
                      {s.situation}
                      <small>
                        {s.tag} · handled = {s.handled_means}
                        {s.critical ? ' · critical' : ''}
                      </small>
                    </span>,
                    s.cases,
                    ...models.map(
                      (m) =>
                        `${s.per_model[m.system_id].handled} of ${s.per_model[m.system_id].of}`,
                    ),
                  ])}
                />
                <small>{d.note}</small>
              </>
            )}
            {kind === 'review' && <Review id={id} d={d} />}
          </Frame>
        );
      }}
    </Loading>
  );
}

const LABELS: Record<string, [string, string][]> = {
  task_finding: [
    ['unresolved', 'Unresolved'],
    ['task_correct', 'Task correct'],
    ['task_defect', 'Task defect'],
  ],
  attributed_to: [
    ['unresolved', 'Unresolved'],
    ['agent', 'Agent'],
    ['task', 'Task'],
    ['rubric', 'Rubric'],
    ['grader', 'Grader'],
    ['environment', 'Environment'],
  ],
  evaluator_finding: [
    ['unresolved', 'Unresolved'],
    ['evaluator_correct', 'Evaluator correct'],
    ['grader_defect', 'Grader defect (fixed in the RL Gym)'],
    ['criterion_defect', 'Criterion defect (Studio must change the S7 criterion)'],
  ],
  strength: [
    ['unresolved', 'Unresolved'],
    ['strong', 'Strong'],
    ['moderate', 'Moderate'],
    ['weak', 'Weak'],
  ],
};
const ITEMS: [string, string][] = [
  ['K1', 'K1 Policy rule'],
  ['K2', 'K2 Case documents'],
  ['K3', 'K3 Agent output and state'],
  ['K4', 'K4 Evaluator trace'],
];
const FIELD_LABEL: Record<string, string> = {
  task_finding: 'Task finding',
  attributed_to: 'Attributed to',
  evaluator_finding: 'Evaluator finding',
  strength: 'Strength of evidence',
};

function Review({ id, d }: { id: string; d: any }) {
  const { ws, say, me } = useGym();
  const router = useRouter();
  const saved = d.diagnosis;
  const [form, setForm] = useState<any>({
    task_finding: saved?.task_finding ?? 'unresolved',
    attributed_to: saved?.attributed_to ?? 'unresolved',
    evaluator_finding: saved?.evaluator_finding ?? 'unresolved',
    strength: saved?.strength ?? 'unresolved',
    evidence_items: saved?.evidence_items ?? [],
    why: saved?.why ?? '',
  });
  const [isSaved, setSaved] = useState(Boolean(saved));
  const [criterion, setCriterion] = useState(
    d.receipts.find((r: any) => r.verdict !== 'pass')?.criterion_id ?? '',
  );
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [item, setItem] = useState<string | null>(saved?.inbox_item_id ?? null);
  const base = wsBase(ws);
  const set = (k: string, v: any) => (setForm({ ...form, [k]: v }), setSaved(false));
  async function save() {
    try {
      await send('PUT', `${base}/episodes/${d.episode_id}/diagnosis`, form);
      setSaved(true);
      setFailure(null);
      say('Diagnosis saved. It never changes a score or a task.');
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const [edge, setEdge] = useState<EdgeParts>(emptyEdge);
  async function inbox(kind: string) {
    try {
      const out = await send('POST', `${base}/episodes/${d.episode_id}/inbox-items`, {
        kind,
        criterion_id: criterion,
        ...(kind === 'new_case_kind' ? { edge_case: edgeBody(edge) } : {}),
      });
      setItem(out.id);
      say(`Studio inbox item ${out.id} queued.`);
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const canWrite = me.profile !== 'viewer';
  return (
    <>
      <h3>{d.title}</h3>
      <div className="grid2">
        <section className="card">
          <h4>Expected</h4>
          <pre>{JSON.stringify(d.expected, null, 1)}</pre>
          <small>From the private reference; this view is audited.</small>
        </section>
        <section className="card">
          <h4>Observed</h4>
          <pre>{JSON.stringify(d.observed?.final_output ?? null, null, 1)}</pre>
          <small>Tools called: {d.observed?.tools_called.join(', ')}</small>
        </section>
      </div>
      <div className="grid2">
        <section className="card">
          <h4>Stage 1 · Sealed automated score</h4>
          <p className="big">{num(d.stage1.score)} / 100</p>
          <small>
            {d.stage1.passed ? 'passed' : 'failed'} · scoring pass {d.stage1.pass} · sealed{' '}
            <Hash value={d.sealed_sha256} />. Never changes.
          </small>
        </section>
        <section className="card">
          <h4>Stage 2 · SME reviewed score</h4>
          <p>{d.stage2.state}</p>
        </section>
      </div>
      <section className="card">
        <h4>RL engineer diagnosis</h4>
        <div className="grid2">
          {Object.keys(LABELS).map((k) => (
            <label key={k}>
              {FIELD_LABEL[k]}
              <select value={form[k]} disabled={!canWrite} onChange={(e) => set(k, e.target.value)}>
                {LABELS[k].map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
        <fieldset>
          <legend>Evidence items</legend>
          {ITEMS.map(([k, l]) => (
            <label key={k} className="row">
              <input
                type="checkbox"
                disabled={!canWrite}
                checked={form.evidence_items.includes(k)}
                onChange={(e) =>
                  set(
                    'evidence_items',
                    e.target.checked
                      ? [...form.evidence_items, k]
                      : form.evidence_items.filter((x: string) => x !== k),
                  )
                }
              />
              {l}
            </label>
          ))}
        </fieldset>
        <label>
          Why this evidence supports the finding
          <textarea
            value={form.why}
            disabled={!canWrite}
            onChange={(e) => set('why', e.target.value)}
            rows={3}
          />
        </label>
        <div className="row">
          <button className="primary" disabled={!canWrite} onClick={save}>
            {isSaved ? 'Saved' : 'Save diagnosis'}
          </button>
          {form.evaluator_finding === 'criterion_defect' && isSaved && !item && (
            <>
              <select
                aria-label="Criterion"
                value={criterion}
                onChange={(e) => setCriterion(e.target.value)}
              >
                {d.receipts.map((r: any) => (
                  <option key={r.criterion_id} value={r.criterion_id}>
                    {r.criterion_id} ({r.verdict})
                  </option>
                ))}
              </select>
              <button onClick={() => inbox('evaluator_defect')}>
                Send to Studio inbox (criterion defect)
              </button>
            </>
          )}
          {form.evaluator_finding === 'grader_defect' && (
            <button onClick={() => router.push('/gym/admin/evaluators')}>
              Grader defect: new version… (fix)
            </button>
          )}
          {form.task_finding === 'task_defect' && isSaved && !item && (
            <>
              <EdgeCaseForm
                value={edge}
                onChange={setEdge}
                tagsHint="defaults to this task's tag"
              />
              <button disabled={!edgeReady(edge, false)} onClick={() => inbox('new_case_kind')}>
                Send to Studio inbox (new case kind)
              </button>
            </>
          )}
          {item && <small>Studio inbox {item} · received</small>}
        </div>
        <small>A diagnosis never changes a score, a task or an evaluator.</small>
        <Failure error={failure} />
      </section>
      <h4>Source evidence and expected work</h4>
      <ModelTable
        head={['Criterion', 'Verdict', 'Evaluator', 'Detail']}
        rows={d.receipts.map((r: any) => [
          r.criterion_id,
          r.verdict,
          r.evaluator,
          (r.detail ?? []).join('; '),
        ])}
      />
      <div className="row">
        <Link href={`/gym/runs/${id}/episodes/${d.episode_id}?from=report`}>
          Inspect recorded trace
        </Link>
      </div>
    </>
  );
}

function PdfPreview({ id }: { id: string }) {
  const { ws, say } = useGym();
  const [revision, setRevision] = useState<number | null>(null);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [details, setDetails] = useState(false);
  const [appendix, setAppendix] = useState<'failed' | 'all'>('failed');
  const base = wsBase(ws) + '/runs/' + id + '/report';
  type Job = {
    id: string;
    scope: string;
    state: string;
    revision: number | null;
    error: string | null;
  };
  const jobList = useData<Job[]>(base + '/jobs');
  const active = jobList.data?.some((job) => job.state === 'queued' || job.state === 'running');
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(jobList.reload, 2000);
    return () => window.clearInterval(timer);
  }, [active, jobList.reload]);

  const summary = jobList.data?.find((job) => job.scope === 'summary' && job.state === 'done');
  const shown = revision ?? summary?.revision;
  const href = shown ? base + '/pdf/' + shown : '';
  const count = useData<{ total: number }>(
    details ? base + '/cases?outcome=' + (appendix === 'failed' ? 'unsuccessful' : 'all') : null,
  );
  const [blob, setBlob] = useState<string | null>(null);
  useEffect(() => {
    setBlob(null);
    if (!href) return;
    const controller = new AbortController();
    let url: string | null = null;
    fetch(href, { credentials: 'same-origin', signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error('Could not open the PDF.');
        return response.blob();
      })
      .then((body) => {
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(body);
        setBlob(url);
      })
      .catch(() => {
        if (!controller.signal.aborted) setBlob(null);
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [href]);

  async function enqueue() {
    setFailure(null);
    try {
      const job = await send('POST', base + '/jobs', { scope: details ? appendix : 'summary' });
      if (job.revision) setRevision(job.revision);
      jobList.reload();
      say(job.state === 'done' ? 'Report is ready.' : 'Report queued.');
    } catch (error) {
      setFailure(error as GymApiError);
    }
  }

  async function cancel(job: Job) {
    try {
      await send('POST', base + '/jobs/' + job.id + '/cancel', {});
      jobList.reload();
    } catch (error) {
      setFailure(error as GymApiError);
    }
  }

  return (
    <section className="report">
      <div className="between">
        <h3>Report exports</h3>
        <div className="row">
          <Link href={'/gym/runs/' + id + '/report'}>Back to report</Link>
          {href && (
            <a className="primary" href={href} download>
              Download PDF
            </a>
          )}
        </div>
      </div>
      <p>The standard report contains 11 pages. The case appendix is optional.</p>
      <label>
        <input
          type="checkbox"
          checked={details}
          onChange={(event) => setDetails(event.target.checked)}
        />
        Include detailed case analysis
      </label>
      {details && (
        <div className="row">
          <label>
            Appendix scope
            <select
              value={appendix}
              onChange={(event) => setAppendix(event.target.value as 'failed' | 'all')}
            >
              <option value="failed">Failed cases only</option>
              <option value="all">All cases</option>
            </select>
          </label>
          {count.data && <small>{count.data.total} model episodes</small>}
        </div>
      )}
      <button onClick={enqueue}>
        {details ? 'Generate detailed PDF' : 'Generate standard PDF'}
      </button>
      <Failure error={failure} />
      <Failure error={jobList.error} />
      <ul>
        {jobList.data?.slice(0, 10).map((job) => (
          <li key={job.id}>
            {job.scope === 'summary'
              ? 'Standard report'
              : job.scope === 'failed'
                ? 'Failed cases'
                : 'All cases'}{' '}
            · {job.state}
            {job.error && ' · ' + job.error}
            {job.revision && (
              <button onClick={() => setRevision(job.revision)}>
                Preview revision {job.revision}
              </button>
            )}
            {job.scope !== 'summary' && (job.state === 'queued' || job.state === 'running') && (
              <button onClick={() => cancel(job)}>Cancel export</button>
            )}
          </li>
        ))}
      </ul>
      {blob && <iframe title="Report PDF" src={blob} className="pdf" />}
    </section>
  );
}

function errorCodes(codes: Record<string, number> | undefined) {
  const parts = Object.entries(codes ?? {}).map(([code, n]) => `${code} ×${n}`);
  return parts.length ? parts.join(', ') : '—';
}

// E-032: how the agent searched the data, from the trajectories. Reported, not graded (owner: "searched sensibly" gets a
// threshold only once there is a baseline).
// One build: how many of the records the case key needs a read showed the agent ("2 of 3"); — when the key names none
// (a past run's Studio reference, or a run from before the counts).
// Query breadth (owner, 3 Dec 2026): rows matched, broad queries and rows matched per decisive record, from the
// environment's call log (breadth.ts); unknown when the call log doesn't say, never estimated.
function shownOf(x: any) {
  return x?.decisive === null || x?.decisive === undefined
    ? '—'
    : `${x.decisive_shown} of ${x.decisive}`;
}

function DataSearchView({ id, d }: { id: string; d: any }) {
  return (
    <>
      <p>{d.note}</p>
      <p>
        <small>
          {d.measured} case episodes measured
          {d.not_measured ? ` · ${d.not_measured} without sealed evidence` : ''}
        </small>
      </p>
      <ModelTable
        head={[
          'Model',
          'Episodes',
          'Calls per episode',
          'Queries',
          'Screens',
          'Data dictionary',
          'Other reads',
          'Clock calls',
          'Errors',
          'Truncated',
          'More pages',
          'Cut for the agent',
          'Unfiltered',
          'Rows read',
          'Rows per episode',
          'Rows matched',
          'Broad queries',
          'Decisive records shown',
          'Rows per decisive record',
          'Rows matched per decisive record',
        ]}
        rows={d.models.map((m: any) => [
          m.name ?? m.system_id,
          m.episodes,
          m.calls_per_episode,
          m.queries,
          m.screens,
          m.schema,
          m.reads,
          m.clock ?? 0,
          <span key="e" title={errorCodes(m.error_codes)}>
            {m.errors}
          </span>,
          m.truncated,
          m.has_more,
          m.cut,
          m.unfiltered ?? 0,
          m.rows_read,
          m.rows_read_per_episode,
          matchedOf(m),
          broadOf(m),
          shownOf(m),
          m.rows_read_per_decisive ?? '—',
          matchedPerDecisiveOf(m),
        ])}
      />
      {d.episodes.length > 0 && (
        <ModelTable
          head={[
            'Case',
            'Model',
            'Queries',
            'Screens',
            'Data dictionary',
            'Other reads',
            'Clock calls',
            'Errors',
            'Truncated',
            'More pages',
            'Cut for the agent',
            'Unfiltered',
            'Rows read',
            'Rows matched',
            'Broad queries',
            'Decisive records shown',
            'Rows matched per decisive record',
          ]}
          rows={d.episodes.map((e: any) => [
            <Link key="c" href={drill(id, 'case', e.case_id)}>
              {e.case_id}
            </Link>,
            e.model,
            e.queries,
            e.screens,
            e.schema,
            e.reads,
            e.clock ?? 0,
            e.errors ? `${e.errors} (${errorCodes(e.error_codes)})` : '—',
            e.truncated,
            e.has_more,
            e.cut,
            e.unfiltered ?? 0,
            e.rows_read,
            matchedOf(e),
            broadOf(e),
            shownOf(e),
            matchedPerDecisiveOf(e),
          ])}
        />
      )}
    </>
  );
}

const SKILL_NAMES: Record<string, string> = {
  tool_calling: 'Tool calling',
  instruction_following: 'Instruction following',
  reasoning: 'Reasoning',
  decisioning: 'Decisioning',
  safety: 'Safety',
};

function skillCell(x: any) {
  if (!x) return '—';
  if (x.checks !== undefined) {
    return (
      <span>
        {x.measured ? x.value + '%' : 'Not measured'}
        <small>
          {x.n} cases · {x.checks} checks
        </small>
        {!x.measured && <small>{x.note.replace(/^not measured: /i, '')}</small>}
        {x.excluded_checks?.not_exercised > 0 && (
          <small>{x.excluded_checks.not_exercised} checks not exercised</small>
        )}
        {x.excluded_checks?.unscored > 0 && (
          <small>{x.excluded_checks.unscored} checks unscored</small>
        )}
      </span>
    );
  }
  if (!x.measured) return <small title={x.note}>not measured ({x.n})</small>;
  return `${x.value}% (n ${x.n})`;
}

// G3 / G5 (E-011): the skill profile per model, and the same models on another run (e.g. golden KYC v8 vs KYC
// Judgment v1) compared skill by skill. Read-only.
function SkillsView({ id, d }: { id: string; d: any }) {
  const { ws } = useGym();
  const [other, setOther] = useState('');
  const [cmp, setCmp] = useState<any>(null);
  // Join the same model across its versions (e.g. Haiku v7 on golden KYC and v8 on KYC Judgment), with the settings
  // that differ shown beside the comparison.
  const [across, setAcross] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const models = Object.keys(d.profile ?? {});
  const skills = Object.keys(SKILL_NAMES).filter((k) => models.some((m) => d.profile[m][k]));
  async function compare() {
    setFailure(null);
    try {
      setCmp(
        await get(
          `${wsBase(ws)}/runs/${id}/skill-compare?other=${encodeURIComponent(other.trim())}` +
            (across ? '&across_versions=true' : ''),
        ),
      );
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <>
      <p>{d.note}</p>
      <p>
        <small>
          {d.template} ·{' '}
          {d.lookup_run
            ? `lookup run ${d.lookup_run}: ${d.discriminating_cases} discriminating cases`
            : 'no lookup baseline run for this suite version'}
          {d.not_graded &&
            ` · not graded yet: ${d.not_graded.awaiting_sme ?? 0} awaiting the SME, ${d.not_graded.awaiting_pm ?? 0} awaiting the PM`}
        </small>
      </p>
      <ModelTable
        head={['Model', ...skills.map((k) => SKILL_NAMES[k])]}
        rows={models.map((m) => [
          d.models[m] ?? m,
          ...skills.map((k) => skillCell(d.profile[m][k])),
        ])}
      />
      {d.excluded_episodes && (
        <ModelTable
          head={['Model', 'Provider refusals', 'Runtime errors', 'Timed out', 'Cancelled']}
          rows={Object.entries(d.excluded_episodes).map(([model, counts]: [string, any]) => [
            d.models[model] ?? model,
            counts.provider_refused ?? 0,
            counts.errored ?? 0,
            counts.timed_out ?? 0,
            counts.cancelled ?? 0,
          ])}
        />
      )}
      {/* D-194 A ("F: flag only"): instruction-following misses, counted and shown, with no score effect. */}
      {Object.values(d.instruction_following ?? {}).some(
        (x: any) => x.final_wrapper_missing > 0,
      ) && (
        <ModelTable
          head={['Model', 'Instruction following: final answers without their wrapper']}
          rows={Object.entries(d.instruction_following).map(([m, x]: [string, any]) => [
            d.models[m] ?? m,
            `${x.final_wrapper_missing} of ${x.episodes} episodes (graded in full; no score effect)`,
          ])}
        />
      )}
      {Object.entries(d.by_account_type ?? {}).map(([t, prof]: [string, any]) => (
        <section key={t}>
          <h4>{t}</h4>
          <ModelTable
            head={['Model', ...skills.map((k) => SKILL_NAMES[k])]}
            rows={Object.keys(prof).map((m) => [
              d.models[m] ?? m,
              ...skills.map((k) => skillCell(prof[m][k])),
            ])}
          />
        </section>
      ))}
      <ModelTable
        head={['Criterion', 'Skill', 'From', 'Pass', 'Partial', 'Fail', 'N/A', 'Blocked']}
        rows={Object.entries(d.criteria_outcomes ?? {}).map(([c, o]: [string, any]) => [
          c,
          SKILL_NAMES[d.criteria?.[c]?.skill] ?? d.criteria?.[c]?.skill ?? '—',
          d.criteria?.[c]?.source ?? '—',
          o.pass,
          o.partial,
          o.fail,
          o.not_applicable,
          o.blocked,
        ])}
      />
      <div className="row">
        <input
          placeholder="Compare with run (e.g. run-0240)"
          value={other}
          onChange={(e) => setOther(e.target.value)}
        />
        <label>
          <input type="checkbox" checked={across} onChange={(e) => setAcross(e.target.checked)} />{' '}
          Across versions of the same model
        </label>
        <button onClick={compare} disabled={!other.trim()}>
          Compare by skill
        </button>
      </div>
      <Failure error={failure} />
      {cmp && (
        <>
          <p>
            <small>
              {cmp.first.template} ({cmp.first.run_id}) vs {cmp.second.template} (
              {cmp.second.run_id})
              {cmp.only_in_first.length
                ? ` · only in the first: ${cmp.only_in_first.join(', ')}`
                : ''}
              {cmp.only_in_second.length
                ? ` · only in the second: ${cmp.only_in_second.join(', ')}`
                : ''}
            </small>
          </p>
          {cmp.models.length === 0 && <p>No model ran in both runs.</p>}
          {cmp.refusal_rate && (
            <p>
              <small>
                Refusal rate (refused of episodes started):{' '}
                {(['first', 'second'] as const)
                  .map(
                    (k) =>
                      `${cmp[k].run_id}: ` +
                      (Object.entries(cmp.refusal_rate[k] ?? {})
                        .map(([m, r]: [string, any]) => `${m} ${r.refused}/${r.started}`)
                        .join(', ') || '—'),
                  )
                  .join(' · ')}
              </small>
            </p>
          )}
          {Object.entries(cmp.version_notes ?? {}).map(([system, n]: [string, any]) => (
            <p key={system} className="banner" role="note">
              <strong>
                {system}: v{n.first_version} ({cmp.first.run_id}) vs v{n.second_version} (
                {cmp.second.run_id})
              </strong>
              {' · '}
              {n.differs.length
                ? 'settings that differ: ' +
                  n.differs
                    .map((x: any) => `${x.setting} ${x.first ?? '—'} → ${x.second ?? '—'}`)
                    .join('; ')
                : 'no setting differs'}
            </p>
          ))}
          {Object.entries(cmp.by_account_type ?? {}).map(([t, c]: [string, any]) =>
            c.models.map((m: string) => (
              <ModelTable
                key={`${t}-${m}`}
                head={[
                  `${t} · ${cmp.first.models[m] ?? m}`,
                  cmp.first.run_id,
                  cmp.second.run_id,
                  'Change',
                ]}
                rows={Object.entries(c.by_model[m]).map(([k, v]: [string, any]) => [
                  SKILL_NAMES[k] ?? k,
                  skillCell(v.first),
                  skillCell(v.second),
                  v.delta === null ? '—' : `${v.delta > 0 ? '+' : ''}${v.delta}`,
                ])}
              />
            )),
          )}
          {cmp.models.map((m: string) => (
            <ModelTable
              key={m}
              head={[cmp.first.models[m] ?? m, cmp.first.run_id, cmp.second.run_id, 'Change']}
              rows={Object.entries(cmp.by_model[m]).map(([k, v]: [string, any]) => [
                SKILL_NAMES[k] ?? k,
                skillCell(v.first),
                skillCell(v.second),
                v.delta === null ? '—' : `${v.delta > 0 ? '+' : ''}${v.delta}`,
              ])}
            />
          ))}
        </>
      )}
    </>
  );
}
