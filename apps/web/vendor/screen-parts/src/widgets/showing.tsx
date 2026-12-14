import type { ReactNode } from 'react';
import { cx, linkLook, panel, smallLabel } from '../ui';
import { StatusPill, type StatusLook } from './status-pill';

/** 5.8 Record view. One item, read-only. Labelled values in two columns, sections with headings. */
export interface RecordSection {
  heading: string;
  items: Array<{ label: string; value: ReactNode }>;
}

export function RecordView({ title, sections }: { title: string; sections: RecordSection[] }) {
  return (
    <section data-widget="record-view" className={cx(panel, 'flex w-full min-w-0 flex-col gap-4 p-4 sm:p-6')}>
      <h2 className="font-display text-lg font-semibold text-ink">{title}</h2>
      {sections.map((s) => (
        <div key={s.heading} className="flex flex-col gap-2">
          <h3 className="font-display text-base font-semibold text-ink">{s.heading}</h3>
          <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
            {s.items.map((i) => (
              <div key={i.label} className="flex min-w-0 flex-col gap-0.5">
                <dt className={smallLabel}>{i.label}</dt>
                <dd className="m-0 break-words font-sans text-base text-ink sm:text-sm">{i.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </section>
  );
}

/** 5.9 Readiness card. What is done and what is missing: "X of N complete", each line with an Open link. */
export interface ReadinessLine {
  id: string;
  label: string;
  done: boolean;
  /** The state in a word or two when it is not simply done or missing. */
  stateWords?: string;
  look?: StatusLook;
  href?: string;
  onOpen?: () => void;
}

export function ReadinessCard({ title, lines }: { title: string; lines: ReadinessLine[] }) {
  const done = lines.filter((l) => l.done).length;
  return (
    <section data-widget="readiness-card" className={cx(panel, 'flex w-full min-w-0 flex-col gap-3 p-4')}>
      <h2 className="font-display text-lg font-semibold text-ink">{title} · <span data-readiness-count>{done} of {lines.length} complete</span></h2>
      <ul className="m-0 flex list-none flex-col p-0">
        {lines.map((l) => (
          <li key={l.id} data-readiness-line={l.id} className="flex min-h-11 flex-wrap items-center justify-between gap-3 border-b border-line py-2 font-sans text-base text-ink last:border-b-0 sm:text-sm">
            <span className="min-w-0 flex-1">{l.label}</span>
            <StatusPill look={l.look ?? (l.done ? 'good' : 'attention')}>{l.stateWords ?? (l.done ? 'Complete' : 'Missing')}</StatusPill>
            {l.href
              ? <a href={l.href} className={linkLook} onClick={l.onOpen}>Open<span className="sr-only"> {l.label}</span></a>
              : l.onOpen
                ? <button type="button" className={linkLook} onClick={l.onOpen}>Open<span className="sr-only"> {l.label}</span></button>
                : <span data-nothing-to-open className="font-sans text-sm text-muted">Nothing to open</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 5.11 Headline figure tile. One number that matters, with its label, what it is out of, and up to two status pills. */
export interface Tile {
  label: string;
  figure: string;
  outOf?: string;
  pills?: Array<{ look: StatusLook; words: string }>;
}

export function HeadlineTile({ label, figure, outOf, pills = [] }: Tile) {
  if (pills.length > 2) throw new Error('A headline figure tile carries at most two status pills.');
  return (
    <div data-widget="headline-tile" className={cx(panel, 'flex min-w-0 flex-col gap-2 p-4')}>
      <span className="font-sans text-sm font-semibold text-ink">{label}</span>
      <span data-figure className="font-mono text-4xl font-semibold tabular-nums text-ink">{figure}</span>
      {outOf ? <span className="font-sans text-sm text-muted">{outOf}</span> : null}
      {pills.length ? <span className="flex flex-wrap gap-2">{pills.map((p) => <StatusPill key={p.words} look={p.look}>{p.words}</StatusPill>)}</span> : null}
    </div>
  );
}

/** Tiles are used in a row of at most four. */
export function TileRow({ tiles }: { tiles: Tile[] }) {
  if (tiles.length > 4) throw new Error('Headline figure tiles are used in a row of at most four.');
  return (
    <div data-tile-row className="grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {tiles.map((t) => <HeadlineTile key={t.label} {...t} />)}
    </div>
  );
}

/** 5.12 Key findings card. Up to six plain sentences to read before the detail. Each finding opens the evidence behind it. */
export interface Finding {
  id: string;
  sentence: string;
  /** Where the evidence is. A finding without evidence is not shown. */
  evidenceHref?: string;
  onOpenEvidence?: () => void;
}

interface FindingsProps {
  title?: string;
  findings: Finding[];
  /** Set when the in-app model wrote them: the card is labelled, with when the text was stored. */
  writtenByModel?: { storedAt: string };
}

export function KeyFindings({ title = 'Key findings', findings, writtenByModel }: FindingsProps) {
  if (findings.length > 6) throw new Error('A key findings card holds up to six sentences.');
  const missing = findings.find((f) => !f.evidenceHref && !f.onOpenEvidence);
  if (missing) throw new Error(`Each finding opens the evidence behind it. "${missing.sentence}" has none.`);
  return (
    <section data-widget="key-findings" className={cx(panel, 'flex w-full min-w-0 flex-col gap-3 p-4')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-display text-lg font-semibold text-ink">{title}</h2>
        {writtenByModel ? <span data-written-by-model className="font-sans text-sm text-muted">Written by the in-app model from this screen's figures. Stored {writtenByModel.storedAt}.</span> : null}
      </div>
      <ol className="m-0 flex list-decimal flex-col gap-2 pl-5 font-sans text-base text-ink">
        {findings.map((f) => (
          <li key={f.id} data-finding={f.id}>
            {f.sentence}{' '}
            {f.evidenceHref
              ? <a href={f.evidenceHref} className={linkLook} onClick={f.onOpenEvidence}>See the evidence</a>
              : <button type="button" className={linkLook} onClick={f.onOpenEvidence}>See the evidence</button>}
          </li>
        ))}
      </ol>
    </section>
  );
}
