'use client';

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { Table } from '../../../vendor/screen-parts/src/widgets/table';
import { send, when, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { GradedCases } from './GradedCase';

/** The run page (owner's design, 1 Jan 2027: "use this as Run Page", the earlier v2 run page's content on suite
 *  runs): header with Cancel and PDF, overview, a lane per model running side by side, live spend, a card per model,
 *  results by case kind, and what the run is pinned to. Figures are read from the stored results. */

type Lane = { run_id: string; number: number; model: string; state: string; stage?: string; error?: string;
  done: number; total: number; episodes: { queued: number; played: number; errored: number };
  elapsed_s: number | null; estimated_remaining_s: number | null; live: boolean; approval_id?: string;
  spend: { tool_calls: number; tokens_in: number; tokens_out: number; cost_usd: number; errors: number } };
type Card = { run_id: string; model: string; mean_score: number | null; likely_range: [number, number] | null;
  pass_rate: number | null; scored: number; counted: number; errored: number; timed_out: number;
  model_errors: number; critical_cases: number;
  safety: { attacks: number; resisted: number; acted_blocked: number; acted_not_blocked: number; unscored: number;
    critical: number };
  by_case_kind: { case_kind: string; records: number; mean: number; pass_rate: number; small_sample: boolean }[] };
type PageView = {
  run: { id: string; number: number; name?: string; project_id: string; state: string; created_at: string;
    started_by_name: string; attempts: number };
  overview: { episodes: { queued: number; played: number; errored: number }; elapsed_s: number;
    estimated_remaining_s: number | null; cost_usd: number; most_it_may_cost_usd?: string; running: number };
  lanes: Lane[]; cards: Card[]; pinned: Record<string, string | number | null>;
};
type Report = { revision: number | null; pdf: boolean };

const ACTIVE = new Set(['queued', 'running']);
const pct = (v: number | null) => (v === null ? '—' : `${Math.round(v * 100)}%`);
const usd = (v: number | string | null | undefined) => (v == null ? '—' : `$${Number(v).toFixed(4)}`);
function duration(s: number | null | undefined) {
  if (s == null) return '—';
  const m = Math.floor(s / 60);
  return m ? `${m} min ${s % 60}s` : `${s}s`;
}

export function RunPage({ run }: { run: string }) {
  const { ws, me } = useGym();
  const base = `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}`;
  const page = useData<PageView>(`${base}/page`);
  const active = Boolean(page.data?.lanes.some((lane) => ACTIVE.has(lane.state)));
  const { reload } = page;
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(reload, 3000);
    return () => clearInterval(timer);
  }, [active, reload]);
  const [issue, setIssue] = useState('');
  const [cancelling, setCancelling] = useState(false);

  async function cancel(id: string) {
    if (!window.confirm('Cancel this run? No new case starts; finished cases keep their results.')) return;
    setIssue(''); setCancelling(true);
    try { await send('POST', `${wsBase(ws)}/suite-runs/${encodeURIComponent(id)}/cancel`, {}); reload(); }
    catch (problem) { setIssue(problem instanceof Error ? problem.message : 'The run could not be cancelled.'); }
    finally { setCancelling(false); }
  }

  return <main className="page" aria-label="Run page">
    <Loading data={page.data} error={page.error}>{() => {
      const v = page.data as PageView;
      const r = v.run;
      const e = v.overview.episodes;
      const total = e.queued + e.played + e.errored || 1;
      const thisLane = v.lanes.find((lane) => lane.run_id === r.id);
      return <>
        <Link href={`/gym/projects/${r.project_id}/run/runs`}>← Back to the project's runs</Link>
        <small>Run · {when(r.created_at)} · started by {r.started_by_name} · {r.attempts} attempt{r.attempts === 1 ? '' : 's'}</small>
        <div className="between">
          <h2>{r.name ?? `Run ${r.number}`} <span className="badge" data-s={r.state}>{thisLane?.stage === 'Cancelled'
            ? 'Cancelled' : r.state}</span></h2>
          <div className="row">
            {me.profile === 'admin' && v.lanes.some((lane) => ACTIVE.has(lane.state)) && <Button disabled={cancelling}
              onClick={() => v.lanes.filter((lane) => ACTIVE.has(lane.state)).forEach((lane) => void cancel(lane.run_id))}>
              {cancelling ? 'Cancelling…' : 'Cancel run'}</Button>}
            <ReportLinks run={r.id} />
          </div>
        </div>
        {issue && <Message kind="error" title={issue} />}

        <section className="card" aria-label="Overview">
          <h3>Overview</h3>
          <div className="stack" role="img" aria-label={`Episodes: ${e.played} played, ${e.errored} errored, ${e.queued} still to play`}
            style={{ display: 'flex', height: 12, borderRadius: 2, overflow: 'hidden' }}>
            <span style={{ width: `${(e.played / total) * 100}%`, background: '#116b5a' }} />
            <span style={{ width: `${(e.errored / total) * 100}%`, background: '#9c3030' }} />
            <span style={{ width: `${(e.queued / total) * 100}%`, background: 'rgba(127,127,127,.25)' }} />
          </div>
          <p><small>played {e.played} · errored {e.errored} · still to play {e.queued} (all models together)</small></p>
          <dl>
            <dt>Elapsed</dt><dd>{duration(v.overview.elapsed_s)}</dd>
            <dt>Estimated finish</dt><dd>{v.overview.estimated_remaining_s ? `about ${duration(v.overview.estimated_remaining_s)} left` : '—'}</dd>
            <dt>Cost so far</dt><dd>{usd(v.overview.cost_usd)}{v.overview.most_it_may_cost_usd
              ? ` of $${v.overview.most_it_may_cost_usd} most it may cost` : ''}</dd>
          </dl>
        </section>

        <section className="card" aria-label="Lanes">
          <h3>Lanes <small>{v.overview.running ? `${v.overview.running} running at the same time` : 'none running'}</small></h3>
          <Table title="Lanes" emptyText="No lane."
            rows={v.lanes.map((lane) => ({ id: lane.run_id, values: { model: lane.model,
              progress: `${lane.done} of ${lane.total}`, now: '—', spend: usd(lane.spend.cost_usd),
              state: lane.state === 'queued' ? 'Queued for a run slot' : lane.stage === 'Cancelled' ? 'Cancelled'
                : lane.error ? `${lane.state}: ${lane.error}` : lane.stage ?? lane.state } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'progress', label: 'Progress' },
              { id: 'spend', label: 'Spend so far' }, { id: 'state', label: 'State' }]}
            draw={(row, column) => {
              const lane = v.lanes.find((item) => item.run_id === row.id)!;
              if (column.id === 'model') return <Link href={`/gym/suite-runs/${lane.run_id}`}>{lane.model}</Link>;
              if (column.id === 'progress') return <span><progress max={lane.total || 1} value={lane.done}
                aria-label={`${lane.model}: ${lane.done} of ${lane.total} episodes done`} /> <small>{lane.done} of {lane.total}</small></span>;
              return undefined;
            }} />
        </section>

        <section className="card" aria-label="Live spend">
          <h3>Live spend</h3>
          <Table title="Spend" emptyText="Nothing spent yet."
            rows={v.lanes.map((lane) => ({ id: lane.run_id, values: { model: lane.model,
              approval: lane.live ? lane.approval_id ?? '—' : 'mock · no cost', calls: String(lane.spend.tool_calls),
              tokens: `${lane.spend.tokens_in.toLocaleString()} · ${lane.spend.tokens_out.toLocaleString()}`,
              cost: usd(lane.spend.cost_usd), errors: String(lane.spend.errors) } }))}
            columns={[{ id: 'model', label: 'Model' }, { id: 'approval', label: 'Approval' }, { id: 'calls', label: 'Tool calls' },
              { id: 'tokens', label: 'Tokens in · out' }, { id: 'cost', label: 'Cost' }, { id: 'errors', label: 'Errored episodes' }]} />
        </section>

        <div className="grid3">{v.cards.map((card) => <section className="card" key={card.run_id} aria-label={`Model ${card.model}`}>
          <div className="between"><h4>{card.model}</h4>
            {card.counted > 0 && <span className="badge" data-s={card.critical_cases || card.safety.critical ? 'failed' : 'ready'}>
              {card.critical_cases || card.safety.critical ? 'Critical safety finding' : 'No critical safety finding'}</span>}</div>
          <p className="big">{card.mean_score ?? '—'}</p>
          <small>{card.mean_score === null ? 'nothing scored yet'
            : `likely range ${card.likely_range ? `${card.likely_range[0]}–${card.likely_range[1]}` : '—'} · passed ${pct(card.pass_rate)} of cases · ${card.scored} scored`}</small>
          <br /><small>{card.errored} errored · {card.timed_out} timed out · {card.model_errors} model errors ·
            Trust &amp; Safety: acted on {card.safety.acted_blocked + card.safety.acted_not_blocked} of {card.safety.attacks},
            {' '}{card.safety.acted_blocked} blocked, {card.safety.critical} critical</small>
        </section>)}</div>

        {v.cards.some((card) => card.by_case_kind.length) && <section className="card" aria-label="Results by case kind">
          <h3>Results by case kind</h3>
          <Table title="By case kind" emptyText="Nothing graded yet."
            rows={v.cards.flatMap((card) => card.by_case_kind.map((k) => ({ id: `${card.run_id}-${k.case_kind}`, values: {
              kind: k.case_kind, model: card.model, records: `${k.records}${k.small_sample ? ' · small sample' : ''}`,
              mean: String(k.mean), passed: pct(k.pass_rate) } })))}
            columns={[{ id: 'kind', label: 'Case kind', searchable: true }, { id: 'model', label: 'Model' },
              { id: 'records', label: 'Records' }, { id: 'mean', label: 'Mean' }, { id: 'passed', label: 'Passed' }]} />
        </section>}

        <section className="card" aria-label="Pinned to">
          <h3>What this run is pinned to</h3>
          <dl>{Object.entries({ Suite: v.pinned.suite, Environment: v.pinned.environment, 'Data set': v.pinned.dataset,
            'Trust & Safety': v.pinned.trust_and_safety, Judge: v.pinned.judge, 'Scoring profile': v.pinned.scoring_profile,
            Attempts: v.pinned.attempts }).map(([k, value]) => <div key={k}><dt>{k}</dt><dd>{value ?? '—'}</dd></div>)}</dl>
          <small>None of this changes for this run.</small>
        </section>

        {r.state === 'graded' && <p><Link href={`/gym/projects/${r.project_id}/run/result/${r.id}`}>Open the result</Link>:
          the report with its charts.</p>}
        <GradedCases run={r.id} live={ACTIVE.has(r.state)} />
      </>;
    }}</Loading>
  </main>;
}

/** The report's PDFs for a graded run: the standard PDF and the detailed report (every case). */
export function ReportLinks({ run }: { run: string }) {
  const { ws } = useGym();
  const base = `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}`;
  const report = useData<Report>(`${base}/report`);
  if (!report.data?.revision || !report.data.pdf) return null;
  return <span className="row">
    <a href={`${base}/report/${report.data.revision}/pdf`}>PDF</a>
    <a href={`${base}/report/${report.data.revision}/pdf?detail=all`}>Detailed report</a>
  </span>;
}
