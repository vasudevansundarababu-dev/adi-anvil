'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { PickList } from '../../../vendor/screen-parts/src/controls/choices';
import { TextBox } from '../../../vendor/screen-parts/src/controls/text';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { send, wsBase } from './api';
import { Loading, useData, useGym } from './ui';
import { GradedCases } from './GradedCase';
import { LibraryGrading } from './LibraryGrading';
import { modelLabel } from './SuiteRuns';
import type { ListedRun } from './RunTab';

/** SME review (owner, 1 Jan 2027: "SME review is review the result", following the 12 Dec decisions in
 *  SME-REVIEW-OF-RUN-RESULTS.md). The Gym picks results by exception plus a small random sample, grouped by case; the
 *  models are Agent A, B, C. Exceptions are reviewed open; the random sample blind first (the result is shown after
 *  the verdict). Export for offline review gives the judgement sheet. Judge calibration and the judge's undecided
 *  points also live here. Verdicts are recorded under the person's own name. */

type Pick = { run_id: string; agent: string; episode_id: string; attempt: number; state: string; passed: boolean;
  score: number | null; critical: boolean; error?: string;
  verdict?: { verdict: string; reason: string; actor_name: string } | null };
type Case = { case_id: string; case_kind: string; reasons: string[]; mode: 'open' | 'blind first'; results: Pick[] };
type Picks = { run: { id: string; number: number }; cases: Case[]; verdicts: { in: number; of: number };
  verdict_choices: string[] };

const VERDICT_LABEL: Record<string, string> = {
  agent_failure_confirmed: 'The agent failed (grading right)',
  grader_wrong: 'The grading is wrong',
};
const label = (v: string) => VERDICT_LABEL[v] ?? v.replace(/_/g, ' ');

export function SmeReviewTab({ project, run }: { project: string; run: string }) {
  const { ws, me } = useGym();
  const router = useRouter();
  const runs = useData<{ runs: ListedRun[] }>(`${wsBase(ws)}/projects/${encodeURIComponent(project)}/suite-runs`);
  const done = (runs.data?.runs ?? []).filter((r) => r.state === 'graded');
  const staff = me.profile === 'admin' || me.profile === 'rl_engineer';
  return <section aria-label="SME review">
    <Loading data={runs.data} error={runs.error}>{() => <PickList id="sme-run" label="Graded run" value={run}
      onChange={(id) => router.push(`/gym/projects/${encodeURIComponent(project)}/run/sme-review/${id}`)}
      choices={done.map((r) => ({ value: r.id,
        label: `Run ${r.number}${r.agent.run_set?.name ? ` · ${r.agent.run_set.name}` : ''} · ${modelLabel(r)}` }))} />}
    </Loading>
    {!run && <p>Choose a graded run to review its results.</p>}
    {run && <Review run={run} />}
    {run && staff && <section className="card" aria-label="Judge's undecided points">
      <h3>Judge disagreements</h3>
      <GradedCases run={run} />
    </section>}
    {staff && <section className="card" aria-label="Judge calibration">
      <h3>Judge calibration</h3>
      <LibraryGrading project={project} view="calibration" />
    </section>}
  </section>;
}

function Review({ run }: { run: string }) {
  const { ws } = useGym();
  const base = `${wsBase(ws)}/suite-runs/${encodeURIComponent(run)}`;
  const data = useData<Picks>(`${base}/review-picks`);
  return <Loading data={data.data} error={data.error}>{() => {
    const v = data.data as Picks;
    return <>
      <div className="between">
        <p>{v.cases.length} case{v.cases.length === 1 ? '' : 's'} picked · verdicts {v.verdicts.in} of {v.verdicts.of}</p>
        <a href={`${base}/review-sheet`}>Export for offline review</a>
      </div>
      <Message kind="information" title="Send to Authoring for assignment is not wired yet for run results.">
        Today the RL Gym sends only the judge's undecided points to Authoring (below). Results are reviewed here, or
        offline on the exported sheet.
      </Message>
      {v.cases.length === 0 && <p>Nothing picked: no exception in this run, and no case fell in the random sample.</p>}
      {v.cases.map((c) => <section className="card" key={c.case_id} aria-label={`Case ${c.case_id}`}>
        <h4>{c.case_id} <small>· {c.case_kind} · {c.reasons.join(', ')} · {c.mode}</small></h4>
        {c.results.map((r) => <Result key={r.episode_id} base={base} pick={r} mode={c.mode} choices={v.verdict_choices}
          onDone={data.reload} />)}
      </section>)}
    </>;
  }}</Loading>;
}

function Result({ base, pick, mode, choices, onDone }: { base: string; pick: Pick; mode: Case['mode'];
  choices: string[]; onDone: () => void }) {
  const [verdict, setVerdict] = useState('');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState('');
  const hidden = mode === 'blind first' && !pick.verdict;
  const result = pick.state === 'errored' ? `errored${pick.error ? ` (${pick.error})` : ''}`
    : `${pick.passed ? 'passed' : 'not passed'}${pick.score != null ? ` · score ${pick.score.toFixed(2)}` : ''}${pick.critical ? ' · critical failure' : ''}`;
  return <div className="row" style={{ alignItems: 'flex-start', flexWrap: 'wrap', gap: 8 }}>
    <strong>{pick.agent} · attempt {pick.attempt}</strong>
    <span>{hidden ? 'result shown after your verdict' : result}</span>
    <a href={`/gym/suite-runs/${pick.run_id}/episodes/${pick.episode_id}`}>Open the case</a>
    {pick.verdict ? <span>Verdict: {label(pick.verdict.verdict)} · “{pick.verdict.reason}” · {pick.verdict.actor_name}</span>
      : <>
        <PickList id={`v-${pick.episode_id}`} label="Verdict" value={verdict} onChange={setVerdict}
          choices={choices.map((c) => ({ value: c, label: label(c) }))} />
        <TextBox id={`r-${pick.episode_id}`} label="Why" value={reason} onChange={setReason} limit={500} />
        <Button disabled={busy || !verdict || !reason.trim()} onClick={async () => {
          setBusy(true); setIssue('');
          try { await send('POST', `${base.replace(/suite-runs\/[^/]+$/, `suite-runs/${encodeURIComponent(pick.run_id)}`)}/reviews`,
            { episode_id: pick.episode_id, verdict, reason }); onDone(); }
          catch (problem) { setIssue(problem instanceof Error ? problem.message : 'The verdict was not saved.'); }
          finally { setBusy(false); }
        }}>Save verdict</Button>
        {issue && <Message kind="error" title={issue} />}
      </>}
  </div>;
}
