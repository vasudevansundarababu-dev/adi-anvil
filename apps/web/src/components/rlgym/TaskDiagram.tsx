'use client';

import Link from 'next/link';
import { Fragment, useEffect, useState } from 'react';
import { Message } from '../../../vendor/screen-parts/src/widgets/message';
import { wsBase } from './api';
import { Badge, Failure, useData, useGym } from './ui';

// D-94: a pictorial view of one arrived V4 task. Steps are process boxes, a step whose result is a decision is a
// diamond, and the template's decisions are the outcomes at the end. Order comes only from `needs_first` (the
// backend groups steps into layers); each step carries the SME's approved text and the Rule Studio rules it uses.

type Ref = { kind: 'step' | 'decision'; name: string };
type Step = {
  name: string; establishes: string; needs_first: string[]; mandatory: boolean; finishing: boolean;
  result_kind: string; reads: string[]; rule_refs?: string[]; applies_to?: string[]; parts?: string[];
};
export type Procedure = {
  template: { key?: string; title?: string; version?: number };
  steps: Step[];
  layers: string[][];
  unplaced: string[];
  decisions: { name: string }[];
  reviews: { name: string; before: Ref }[];
  safety_gates: { name: string; when: string; forbids: Ref }[];
  case_kinds: { name: string }[];
  agents: null;
};
type Rule = { reference: string; steps: string[]; status: string; gap?: string; source?: { document: string; section: string | null } };
type Mapping = { step: string | null; field: string | null; evaluator_id: number; name: string | null; version: number | null; reference?: string; gap: string | null };
type Open = { kind: 'step' | 'decision' | 'case'; name: string } | null;

const words = (text: string) => text.replace(/_/g, ' ');

function ruleTone(status: string) {
  if (status === 'Ready, reused' || status === 'Approved') return 'ready';
  if (status === 'Blocked') return 'blocked';
  return 'draft';
}

function RuleChip({ name, rule, href }: { name: string; rule?: Rule; href: string }) {
  return (
    <span className="flow-rule">
      <Link className="link" href={href}>{name}</Link>
      {rule ? <Badge state={ruleTone(rule.status)} label={rule.status} /> : null}
    </span>
  );
}

type View = {
  byName: Map<string, Step>;
  ruleOf: Map<string, Rule>;
  ruleHref: (name: string) => string;
  reviews: Procedure['reviews'];
  gates: Procedure['safety_gates'];
  open: Open;
  setOpen: (open: Open) => void;
};

const same = (ref: Ref, target: Ref) => ref.kind === target.kind && ref.name === target.name;

function Marks({ target, view }: { target: Ref; view: View }) {
  return (
    <>
      {view.reviews.filter((r) => same(r.before, target)).map((review) => (
        <div key={review.name} className="flow-gateway">Person reviews first · {review.name}</div>
      ))}
      {view.gates.filter((g) => same(g.forbids, target)).map((gate) => (
        <div key={gate.name} className="flow-gateway gate">Safety gate · {gate.name}: not when {gate.when}</div>
      ))}
    </>
  );
}

function StepNode({ name, view }: { name: string; view: View }) {
  const step = view.byName.get(name)!;
  const shape = step.result_kind === 'decision' ? 'decision' : step.result_kind === 'human_review' ? 'approval' : 'task';
  const selected = view.open?.kind === 'step' && view.open.name === name;
  return (
    <div className="flow-cell">
      <Marks target={{ kind: 'step', name }} view={view} />
      <button
        type="button"
        className={`flow-node ${shape}${selected ? ' selected' : ''}`}
        aria-pressed={selected}
        aria-label={`${shape === 'decision' ? 'Decision step' : 'Step'}: ${name}`}
        onClick={() => view.setOpen({ kind: 'step', name })}
      >
        <span>
          <small>{shape === 'decision' ? '◇ ' : ''}{words(step.result_kind)}</small>
          <strong>{name}</strong>
          <small>
            {step.mandatory ? 'Mandatory' : 'Optional'}
            {step.finishing ? ' · Finishing' : ''}
            {step.applies_to?.length ? ` · ${step.applies_to.join(', ')}` : ''}
          </small>
        </span>
      </button>
      {step.rule_refs?.length ? (
        <div className="flow-rules" aria-label={`Rules on ${name}`}>
          {step.rule_refs.map((ref) => <RuleChip key={ref} name={ref} rule={view.ruleOf.get(ref)} href={view.ruleHref(ref)} />)}
        </div>
      ) : null}
    </div>
  );
}

export function TaskDiagram({ project, data }: { project: string; data: any }) {
  const { ws, me } = useGym();
  const procedure: Procedure | null = data.procedure;
  const admin = me.profile === 'admin';
  const api = `${wsBase(ws)}/projects/${encodeURIComponent(project)}`;
  const rules = useData<{ rules: Rule[] }>(admin && procedure ? `${api}/rule-studio` : null);
  const evals = useData<{ version: { mapping: Mapping[] } | null }>(admin && procedure ? `${api}/eval-readiness` : null);
  const [open, setOpen] = useState<Open>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: KeyboardEvent) => event.key === 'Escape' && setOpen(null);
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [open]);

  if (!procedure)
    return <Message kind="warning" title={data.procedure_error ?? 'The released procedure for this task is unavailable.'} />;

  const sme: Record<string, string> | null = data.private?.submission?.procedure ?? null;
  const byName = new Map(procedure.steps.map((step) => [step.name, step]));
  const ruleOf = new Map((rules.data?.rules ?? []).map((rule) => [rule.reference, rule]));
  const ruleHref = (name: string) => `/gym/projects/${encodeURIComponent(project)}/rules/${encodeURIComponent(name)}`;
  const reviewsBefore = (ref: Ref) => procedure.reviews.filter((r) => same(r.before, ref));
  const gatesOn = (ref: Ref) => procedure.safety_gates.filter((g) => same(g.forbids, ref));
  const view: View = { byName, ruleOf, ruleHref, reviews: procedure.reviews, gates: procedure.safety_gates, open, setOpen };
  const smeText = (key: string) =>
    sme === null ? <small>Only an RL Admin or RL Engineer can read the SME&rsquo;s approved text.</small>
      : sme[key] ? <blockquote style={{ whiteSpace: 'pre-wrap' }}>{sme[key]}</blockquote>
        : <small>The approved submission has no text for this.</small>;

  const openStep = open?.kind === 'step' ? byName.get(open.name) : undefined;
  const mapping = evals.data?.version?.mapping ?? [];

  return (
    <div className="flow-board">
      {data.project.mode !== 'single_agent' && (
        <Message
          kind="information"
          title="Multi agent project. The template, project and task do not record which agent does which step, so one flow is shown."
        />
      )}
      <div className="flow-legend">
        <span><i className="flow-key task" /> Step</span>
        <span><i className="flow-key decision" /> Decision step</span>
        <span><i className="flow-key approval" /> Person review step</span>
        <span><i className="flow-key outcome" /> Decision reached</span>
        <span>Steps side by side have no order between them.</span>
      </div>
      {admin && <Failure error={rules.error} />}
      {!admin && <small>Rule status and evals are shown to RL Admins.</small>}
      <div className="flow-track">
        <div className="flow-branches">
          {(procedure.case_kinds.length ? procedure.case_kinds : [{ name: 'Case' }]).map((kind) => (
            <div className="flow-cell" key={kind.name}>
              <button
                type="button"
                className={`flow-node terminal${open?.kind === 'case' && open.name === kind.name ? ' selected' : ''}`}
                onClick={() => setOpen({ kind: 'case', name: kind.name })}
              >
                <span><small>Case starts</small><strong>{kind.name}</strong></span>
              </button>
            </div>
          ))}
        </div>
        {procedure.layers.map((layer, index) => (
          <Fragment key={index}>
            <span className="flow-arrow" aria-hidden="true">↓</span>
            {layer.length > 1 && <small className="flow-note">In any order</small>}
            <div className="flow-branches">
              {layer.map((name) => <StepNode key={name} name={name} view={view} />)}
            </div>
          </Fragment>
        ))}
        {procedure.unplaced.length > 0 && (
          <>
            <Message kind="warning" title="These steps name a step that must come first which the template does not have, or form a loop, so their place cannot be drawn." />
            <div className="flow-branches">
              {procedure.unplaced.map((name) => <StepNode key={name} name={name} view={view} />)}
            </div>
          </>
        )}
        <span className="flow-arrow" aria-hidden="true">↓</span>
        <small className="flow-note">Decisions the agent may reach</small>
        <div className="flow-branches outcomes">
          {procedure.decisions.map((decision) => (
            <div className="flow-cell" key={decision.name}>
              <Marks target={{ kind: 'decision', name: decision.name }} view={view} />
              <button
                type="button"
                className={`flow-node outcome${open?.kind === 'decision' && open.name === decision.name ? ' selected' : ''}`}
                onClick={() => setOpen({ kind: 'decision', name: decision.name })}
              >
                <span><small>Decision</small><strong>{words(decision.name)}</strong></span>
              </button>
            </div>
          ))}
        </div>
      </div>

      {open && (
        <>
          <div className="backdrop" onClick={() => setOpen(null)} />
          <section className="drawer" role="dialog" aria-label={open.name}>
            <div className="between">
              <h3>{open.kind === 'decision' ? words(open.name) : open.name}</h3>
              <button type="button" onClick={() => setOpen(null)}>Close</button>
            </div>
            {openStep && (
              <>
                <small>
                  {words(openStep.result_kind)} · {openStep.mandatory ? 'Mandatory' : 'Optional'}
                  {openStep.finishing ? ' · Finishing' : ''}
                </small>
                <p><strong>Establishes:</strong> {openStep.establishes}</p>
                <h4>SME&rsquo;s approved text</h4>
                {smeText(`step:${openStep.name}`)}
                <h4>Comes after</h4>
                {openStep.needs_first.length ? (
                  <ul>
                    {openStep.needs_first.map((name) => (
                      <li key={name}>
                        {byName.has(name)
                          ? <button type="button" className="link" onClick={() => setOpen({ kind: 'step', name })}>{name}</button>
                          : name}
                      </li>
                    ))}
                  </ul>
                ) : <small>No step must come first.</small>}
                {openStep.applies_to?.length ? <p><strong>Applies to:</strong> {openStep.applies_to.join(', ')}</p> : <small>Applies to every kind of case.</small>}
                <h4>Rules</h4>
                {openStep.rule_refs?.length ? (
                  <ul>
                    {openStep.rule_refs.map((ref) => {
                      const rule = ruleOf.get(ref);
                      return (
                        <li key={ref}>
                          <RuleChip name={ref} rule={rule} href={ruleHref(ref)} />
                          {rule?.source && <small>{rule.source.document}{rule.source.section ? ` · ${rule.source.section}` : ''}</small>}
                          {rule?.gap && <small>{rule.gap}</small>}
                        </li>
                      );
                    })}
                  </ul>
                ) : <small>This step uses no rule.</small>}
                <h4>Reads (bank fields)</h4>
                {openStep.reads.length ? <ul>{openStep.reads.map((field) => <li key={field}><code>{field}</code></li>)}</ul>
                  : <small>This step reads no bank field.</small>}
                <h4>Evals</h4>
                {!admin ? <small>Evals are shown to RL Admins.</small>
                  : evals.error ? <Failure error={evals.error} />
                    : !evals.data ? <p className="wait">Loading…</p>
                      : !evals.data.version ? <small>No eval set is saved for this release yet.</small>
                        : (() => {
                          const rows = mapping.filter((row) => row.step === openStep.name);
                          return rows.length ? (
                            <ul>
                              {rows.map((row, index) => (
                                <li key={index}>
                                  {row.name ? `${row.name} v${row.version}` : `Evaluator ${row.evaluator_id}`}
                                  {[row.field, row.reference].filter(Boolean).length ? ` · ${[row.field, row.reference].filter(Boolean).join(' · ')}` : ''}
                                  <small>{row.gap ?? 'Mapped'}</small>
                                </li>
                              ))}
                            </ul>
                          ) : <small>The eval set maps nothing to this step.</small>;
                        })()}
                {admin && <Link className="link" href={`/gym/projects/${encodeURIComponent(project)}/evals`}>Open Evals and scoring</Link>}
              </>
            )}
            {open.kind === 'decision' && (
              <>
                <h4>SME&rsquo;s approved text</h4>
                {smeText(`decision:${open.name}`)}
                {[...reviewsBefore({ kind: 'decision', name: open.name }).map((review) => (
                  <Fragment key={`r:${review.name}`}>
                    <h4>Person reviews first · {review.name}</h4>
                    {smeText(`review:${review.name}`)}
                  </Fragment>
                )), ...gatesOn({ kind: 'decision', name: open.name }).map((gate) => (
                  <Fragment key={`g:${gate.name}`}>
                    <h4>Safety gate · {gate.name}</h4>
                    <p>Not allowed when {gate.when}.</p>
                    {sme?.[`gate:${gate.name}`] ? smeText(`gate:${gate.name}`) : null}
                  </Fragment>
                ))]}
              </>
            )}
            {open.kind === 'case' && (
              <>
                <h4>SME&rsquo;s approved text</h4>
                {smeText(`case:${open.name}`)}
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}
