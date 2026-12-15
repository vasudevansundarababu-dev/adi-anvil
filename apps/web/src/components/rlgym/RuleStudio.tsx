'use client';

import type { DecisionGraphType } from '@gorules/jdm-editor';
import dynamic from 'next/dynamic';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { Button } from '../../../vendor/screen-parts/src/ui';
import { GymApiError, send, when, wsBase } from './api';
import { Badge, Failure, Loading, useData, useGym } from './ui';

const DecisionEditor = dynamic(() => import('./RuleDecisionEditor').then((module) => module.RuleDecisionEditor), {
  ssr: false,
  loading: () => <p>Loading JDM editor…</p>,
});

type Status = 'Needs converting' | 'Converting' | 'Awaiting approval' | 'Ready, reused' | 'Blocked' | 'Judged by the LLM judge';
type Example = {
  name: string; input: unknown; expected: unknown; result?: unknown; error?: string; passed: boolean;
  trace?: { id: string; node: string; row: number | null }[];
};
type BoundaryExample = Pick<Example, 'name' | 'input' | 'expected'>;
type Rule = {
  reference: string; steps: string[]; status: Status; gap?: string;
  judge_points?: { step: string; text: string; quote: string; calibration: string }[];
  fixed_outcome?: boolean;
  judged_reasoning?: boolean;
  missing_facts?: { fact: string; rule: string | null }[];
  rule_inputs?: Record<string, string>;
  real_bank?: { run: number; outputs: { result: string; count: number }[] };
  source?: { text: string; document: string; section: string | null; text_sha256: string };
  job?: { progress: { completed?: number; total?: number; stage?: string } };
  revision?: {
    id: string; actor_name: string; approved_by?: string; approved_at?: string; reviewed_by?: string;
    decision_sha256?: string; receipt_sha256: string;
    suite?: { summary: string; receipt_sha256: string };
    draft: { jdm?: DecisionGraphType; assumptions?: string[]; highlights?: string[]; missing?: string; examples?: BoundaryExample[] };
    receipt: {
      suite: string; examples?: Example[]; compile_error?: string; passed: boolean;
      rule_inputs?: unknown;
      missing_facts?: { fact: string; rule: string | null }[];
    };
  };
};
type Studio = { export_sha256: string; rules: Rule[] };

function RuleStatus({ rule }: { rule: Rule }) {
  return (
    <>
      <Badge state={rule.status === 'Ready, reused' || (rule.judge_points?.length && rule.revision?.approved_at) ? 'ready' : rule.status === 'Blocked' ? 'blocked' : 'draft'} label={rule.status} />
      {rule.job ? <div>
        <small>{rule.job.progress.stage ?? 'Waiting to start'}</small>
        <progress aria-label={`Converting ${rule.reference}`} value={rule.job.progress.completed ?? 0} max={rule.job.progress.total ?? 3} />
      </div> : null}
      {rule.gap ? <small>{rule.gap}</small> : null}
    </>
  );
}

function Highlighted({ text, phrases }: { text: string; phrases: string[] }) {
  const ranges = phrases.flatMap((phrase) => {
    const start = phrase ? text.indexOf(phrase) : -1;
    return start < 0 ? [] : [{ start, end: start + phrase.length }];
  }).sort((a, b) => a.start - b.start || b.end - a.end);
  let cursor = 0;
  return <blockquote style={{ whiteSpace: 'pre-wrap' }}>
    {ranges.map(({ start, end }) => {
      if (start < cursor) return null;
      const leading = text.slice(cursor, start);
      cursor = end;
      return <span key={start}>{leading}<mark>{text.slice(start, end)}</mark></span>;
    })}
    {text.slice(cursor)}
  </blockquote>;
}

function Examples({ examples }: { examples: Example[] }) {
  return <div className="table-wrap">
    <table>
      <thead><tr><th>Input</th><th>Expected</th><th>ZEN result</th><th>Trace</th></tr></thead>
      <tbody>{examples.map((line, index) => <tr key={index}>
        <td><strong>{line.name}</strong><pre>{JSON.stringify(line.input, null, 2)}</pre></td>
        <td><pre>{JSON.stringify(line.expected, null, 2)}</pre></td>
        <td><Badge state={line.passed ? 'ready' : 'blocked'} label={line.passed ? 'Matches' : 'Check failed'} />
          {line.error ? <p>{line.error}</p> : <pre>{JSON.stringify(line.result, null, 2)}</pre>}</td>
        <td>{line.trace?.map((node) => <div key={node.id}>{node.node}{node.row === null ? '' : ` · Row ${node.row} fired`}</div>)}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

function RulePage({ rule, root, dataPath, path, exportSha, reload, admin }: {
  rule: Rule; root: string; dataPath: string; path: string; exportSha: string; reload: () => void; admin: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [graph, setGraph] = useState(rule.revision?.draft.jdm);
  const [examples, setExamples] = useState('');
  const [exampleError, setExampleError] = useState('');
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [sendingBack, setSendingBack] = useState(false);
  const [reason, setReason] = useState('');
  const [sent, setSent] = useState(false);
  const [confirmation, setConfirmation] = useState<'approve' | 'code-review' | 'convert-fixed' | null>(null);
  const revision = rule.revision;
  const code = revision?.draft.jdm?.nodes.some((node) => node.type === 'functionNode');
  const busy = pending || rule.status === 'Converting';
  const judgment = rule.status === 'Judged by the LLM judge';
  const missing = rule.missing_facts ?? revision?.receipt.missing_facts;

  async function act(action: string, more: Record<string, unknown> = {}) {
    setPending(true);
    setFailure(null);
    try {
      await send('POST', `${path}/${action}`, {
        kind: rule.reference, revision: revision?.id ?? null, export_sha256: exportSha, ...more,
      });
      if (action === 'send-back') {
        setSent(true);
        setSendingBack(false);
      }
      setEditing(false);
      setConfirmation(null);
      reload();
    } catch (error) {
      setFailure(error as GymApiError);
    } finally {
      setPending(false);
    }
  }

  function saveDraft() {
    let parsed: unknown;
    try {
      parsed = JSON.parse(examples);
    } catch {
      setExampleError('Enter valid JSON for the boundary examples.');
      return;
    }
    if (!Array.isArray(parsed)) {
      setExampleError('Enter a JSON array of boundary examples.');
      return;
    }
    void act('save', { jdm: graph, examples: parsed });
  }

  return <>
    <Link href={root}>← Rule Studio</Link>
    <section className="card">
      <div className="between"><h3>{rule.reference}</h3><RuleStatus rule={rule} /></div>
      <p>Used by {rule.steps.join(', ')}</p>
      {rule.fixed_outcome && <p>Outcome: fixed rule</p>}
      {rule.judged_reasoning && <p>Reasoning: judged by the LLM judge</p>}
      {revision?.approved_at && <p>{rule.status === 'Blocked' ? 'Previously approved' : 'Approved'} by {revision.approved_by} · {when(revision.approved_at)}</p>}
      <Failure error={failure} />
      <div style={{ display: 'grid', alignItems: 'start', gridTemplateColumns: editing ? 'minmax(14rem, 1fr) minmax(0, 2fr)' : '1fr', gap: '1rem' }}>
        {rule.source && <section className="card" aria-label="Policy text from Setup">
          <h4>Policy text from Setup</h4>
          <small>{rule.source.document}{rule.source.section ? ` · ${rule.source.section}` : ''}</small>
          <Highlighted text={rule.source.text} phrases={revision?.draft.highlights ?? []} />
          {Boolean(revision?.draft.assumptions?.length) && <>
            <h4>What the model assumed</h4>
            <ul>{revision?.draft.assumptions?.map((item, index) => <li key={index}>{item}</li>)}</ul>
          </>}
        </section>}
        {editing && graph && <section className="card" aria-label="JDM editor">
          <h4>Decision model</h4>
          <DecisionEditor value={graph} onChange={setGraph} />
          <label>Boundary examples (JSON)<textarea value={examples} rows={8} onChange={(event) => {
            setExamples(event.target.value);
            setExampleError('');
          }} /></label>
          {exampleError && <p role="alert">{exampleError}</p>}
          <div className="row">
            <Button className="primary" disabled={busy} onClick={saveDraft}>Save as new draft</Button>
            <Button onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </section>}
      </div>
      {!!rule.judge_points?.length && <section aria-label="Judge points">
        <h4>Judge points</h4>
        <div className="table-wrap"><table>
          <thead><tr><th>Step</th><th>What the judge checks</th><th>Policy excerpt</th><th>Calibration</th></tr></thead>
          <tbody>{rule.judge_points?.map((point) => <tr key={JSON.stringify([point.step, point.text])}>
            <td>{point.step}</td><td>{point.text}</td><td>{point.quote}</td><td>{point.calibration}</td>
          </tr>)}</tbody>
        </table></div>
      </section>}
      {!!missing?.length && <section aria-label="Missing facts">
        <h4>Missing facts</h4>
        <ul>{missing.map(({ fact, rule: dependency }, index) => <li key={index}>
          {fact} · {dependency ? <>needs <Link href={`${root}/${encodeURIComponent(dependency)}`}>rule {dependency}</Link> to be fixed first</> : 'not in the bank'}
        </li>)}</ul>
      </section>}
      {!!Object.keys(rule.rule_inputs ?? {}).length && <section aria-label="Rule inputs">
        <h4>Rule inputs</h4>
        <ul>{Object.entries(rule.rule_inputs ?? {}).map(([field, dependency]) => <li key={field}>
          <code>{field}</code> from <Link href={`${root}/${encodeURIComponent(dependency)}`}>rule {dependency}</Link>
        </li>)}</ul>
      </section>}
      {code && <p><Badge state="draft" label="Contains code" /> {revision?.reviewed_by ? `Reviewed by ${revision.reviewed_by}` : 'A second person must review the code.'}</p>}
      {revision && !judgment && <>
        <h4>Examples run on ZEN</h4>
        {revision.receipt.compile_error && <p>{revision.receipt.compile_error}</p>}
        {revision.receipt.examples?.length ? <Examples examples={revision.receipt.examples} /> : null}
        {rule.real_bank && <p>Real bank cases: {rule.real_bank.run} run
          {rule.real_bank.outputs.length > 0 && <> · outputs {rule.real_bank.outputs.map(
            ({ result, count }) => `${result} (${count})`,
          ).join(', ')}</>}
        </p>}
        <p>Suite cases · {revision.suite?.summary ?? revision.receipt.suite}</p>
        <details><summary>Check receipt</summary><code>{revision.receipt_sha256}</code>
          {revision.decision_sha256 && <p>Decision <code>{revision.decision_sha256}</code></p>}
        </details>
      </>}
      <div className="row">
        {rule.source && <Button disabled={busy} onClick={() => setConfirmation('convert-fixed')}>Convert as fixed rule</Button>}
        {admin && rule.source && !revision?.receipt.rule_inputs && (!revision || rule.status === 'Blocked' || (judgment && !revision.approved_at) ||
          (!judgment && !revision.draft.jdm && !revision.draft.missing)) && <Button className="primary" disabled={busy} onClick={() => void act('convert')}>
          {revision ? 'Retry conversion' : 'Convert rule'}
        </Button>}
        {admin && revision?.draft.jdm && !editing && <Button disabled={busy} onClick={() => {
          setGraph(revision.draft.jdm);
          setExamples(JSON.stringify(revision.draft.examples ?? [], null, 2));
          setExampleError('');
          setEditing(true);
        }}>Edit in JDM editor</Button>}
        {admin && (rule.status === 'Awaiting approval' || (judgment && !revision?.approved_at && !!rule.judge_points?.length)) && !rule.gap && !editing && <>
          {code && !revision?.reviewed_by && <Button disabled={busy} onClick={() => setConfirmation('code-review')}>Review code</Button>}
          <Button className="primary" disabled={busy || Boolean(code && !revision?.reviewed_by)}
            onClick={() => setConfirmation('approve')}>Approve rule</Button>
        </>}
        {admin && <Button disabled={busy} onClick={() => { setSent(false); setSendingBack(true); }}>Send back to Setup</Button>}
        {rule.status === 'Blocked' && <Link href={dataPath}>Ask for data in Data Studio</Link>}
      </div>
      {confirmation && <div className="card" role="group" aria-label={confirmation === 'convert-fixed' ? 'Confirm fixed rule conversion' : 'Confirm rule review'}>
        <p>{confirmation === 'convert-fixed' ? 'Draft a fixed rule under your name?'
          : confirmation === 'approve' ? 'Register this revision under your name?' : 'Record your review of this version’s code?'}</p>
        {confirmation === 'approve' && revision?.draft.jdm && rule.judged_reasoning &&
          <p>The LLM judge will keep grading the reasoning using the approved points.</p>}
        {confirmation === 'code-review' && revision?.draft.jdm?.nodes.filter((node) => node.type === 'functionNode')
          .map((node) => <div key={node.id}><strong>{node.name}</strong><pre>{typeof node.content === 'string'
            ? node.content : JSON.stringify(node.content, null, 2)}</pre></div>)}
        <Button disabled={busy} onClick={() => void act(confirmation)}>Confirm</Button>{' '}
        <Button onClick={() => setConfirmation(null)}>Cancel</Button>
      </div>}
      {sendingBack && <form onSubmit={(event) => { event.preventDefault(); void act('send-back', { reason }); }}>
        <label>What needs fixing in Setup?<textarea value={reason} onChange={(event) => setReason(event.target.value)} maxLength={2000} required /></label>
        <Button type="submit" disabled={pending || !reason.trim()}>Send request to Authoring</Button>{' '}
        <Button onClick={() => setSendingBack(false)}>Cancel</Button>
      </form>}
      {sent && <p role="status">Setup fix request sent to Authoring.</p>}
    </section>
  </>;
}

export function RuleStudio({ project, kind }: { project: string; kind?: string }) {
  const { ws, me } = useGym();
  const base = `/gym/projects/${encodeURIComponent(project)}`;
  const root = `${base}/rules`;
  const path = `${wsBase(ws)}/projects/${encodeURIComponent(project)}/rule-studio`;
  const admin = me.profile === 'admin';
  const canAccess = admin || me.profile === 'rl_engineer';
  const { data, error, reload } = useData<Studio>(canAccess ? path : null);
  const [converting, setConverting] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const active = data?.rules.some((rule) => rule.job);
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(reload, 1000);
    return () => clearInterval(timer);
  }, [active, reload]);
  if (!canAccess) return null;

  async function convertProject(exportSha: string) {
    setFailure(null);
    setConverting(true);
    try {
      await send('POST', `${path}/convert-project`, { export_sha256: exportSha });
      reload();
    } catch (cause) {
      setFailure(cause as GymApiError);
    } finally {
      setConverting(false);
    }
  }

  return <Loading data={data} error={error}>{() => {
    if (!data) return null;
    if (kind) {
      const rule = data.rules.find((row) => row.reference === kind);
      return rule ? <RulePage key={`${kind}:${rule.revision?.id}`} rule={rule} root={root} dataPath={`${base}/data-studio`} path={path}
        exportSha={data.export_sha256} reload={reload} admin={admin} /> : <p>Rule kind not found in this arrived project.</p>;
    }
    return <section className="card">
      <div className="between">
        <h3>Rule Studio</h3>
        {admin && data.rules.some((rule) => rule.status === 'Needs converting') && <Button className="primary"
          disabled={converting} onClick={() => void convertProject(data.export_sha256)}>Convert project rules</Button>}
      </div>
      <Failure error={failure} />
      {data.rules.length === 0 ? <p>This procedure cites no Setup rules.</p> : <div className="table-wrap">
        <table>
          <thead><tr><th>Rule from Project Setup</th><th>Rule kind</th><th>Used by</th><th>Status</th></tr></thead>
          <tbody>{data.rules.map((rule) => <tr key={rule.reference}>
            <td><Link href={`${root}/${encodeURIComponent(rule.reference)}`}>{rule.source?.document ?? rule.reference}</Link>
              {rule.source?.section && <small>{rule.source.section}</small>}</td>
            <td>{rule.reference}</td>
            <td>{rule.steps.join(', ')}</td>
            <td><RuleStatus rule={rule} /></td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>;
  }}</Loading>;
}
