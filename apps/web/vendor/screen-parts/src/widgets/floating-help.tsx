'use client';

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Button, controlBox, cx } from '../ui';
import { HelpMascot } from './help-mascot';

/** What the help knows: the screen, the tab and the field the person is on. */
export interface HelpContext {
  screen: string;
  tab?: string;
  /** The id and label of the field the person is on, when there is one. */
  fieldId?: string;
  fieldLabel?: string;
}

/** Where the person is, as the help's heading: "Help · Procedure steps · Rule it relies on". */
export const helpHeading = (c: HelpContext) => ['Help', c.tab ?? c.screen, c.fieldLabel].filter(Boolean).join(' · ');

interface Props {
  context: HelpContext;
  /** What the help says for this place: what to enter, what not to enter, what is required. */
  children?: ReactNode;
  /**
   * Asks the in-app model a question. The product makes the call; this widget is given only the question and the
   * context, and gets back words. It has no way to fill, save, submit or judge.
   */
  onAsk?: (question: string, context: HelpContext) => Promise<string>;
}

/** Follows the field the person is on, from the `data-field` mark every control carries. */
export function useFieldInFocus(): { fieldId?: string; fieldLabel?: string } {
  const [at, setAt] = useState<{ fieldId?: string; fieldLabel?: string }>({});
  useEffect(() => {
    const onFocus = (e: FocusEvent) => {
      const field = (e.target as HTMLElement | null)?.closest?.('[data-field]');
      if (!field) return;
      const label = field.querySelector('label, legend')?.textContent?.replace(/\s*\*.*$/, '').trim();
      setAt({ fieldId: field.getAttribute('data-field') ?? undefined, fieldLabel: label || undefined });
    };
    document.addEventListener('focusin', onFocus);
    return () => document.removeEventListener('focusin', onFocus);
  }, []);
  return at;
}

export interface Box { top: number; bottom: number; left: number; right: number }
/** The gap the help keeps from whatever it must not cover. */
export const HELP_GAP = 8;

/**
 * How far from the bottom of the screen the help must sit so that it covers neither the Save bar (when the bar is
 * fixed to the bottom, as on a phone) nor the field the person is typing in. Worked out from what is measured on the
 * screen, not from a fixed offset. Returns null when there is no room to show it without covering the field; the help
 * then steps aside until the field loses focus.
 */
export function helpClearance(m: { viewportHeight: number; viewportWidth: number; bar: Box | null; barFixed: boolean; field: Box | null; icon: { width: number; height: number; right: number }; resting: number }): number | null {
  let lift = m.resting;
  if (m.bar && m.barFixed) lift = Math.max(lift, m.viewportHeight - m.bar.top + HELP_GAP);
  if (!m.field) return lift;
  const iconLeft = m.viewportWidth - m.icon.right - m.icon.width;
  const sideBySide = m.field.right <= iconLeft - HELP_GAP;
  const iconTop = m.viewportHeight - lift - m.icon.height;
  if (sideBySide || m.field.bottom + HELP_GAP <= iconTop || m.field.top - HELP_GAP >= m.viewportHeight - lift) return lift;
  const above = m.viewportHeight - m.field.top + HELP_GAP;
  return above + m.icon.height <= m.viewportHeight - HELP_GAP ? above : null;
}

/** Measures the screen and keeps the help clear of the Save bar and the focused field, as the screen scrolls, resizes and focus moves. */
export function useHelpClearance(place: () => HTMLElement | null, icon: { width: number; height: number; right: number }, resting: number) {
  const [bottom, setBottom] = useState<number | null>(resting);
  useEffect(() => {
    const measure = () => {
      const bar = document.querySelector<HTMLElement>('[data-inclusion="save-submit"][data-place="bottom"]');
      const own = place();
      const active = document.activeElement as HTMLElement | null;
      const typing = active && !own?.contains(active) && active.matches('input, textarea, select, [contenteditable="true"]') ? active : null;
      const box = (el: Element | null): Box | null => { if (!el) return null; const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; };
      setBottom(helpClearance({ viewportHeight: window.innerHeight, viewportWidth: window.innerWidth, bar: box(bar), barFixed: Boolean(bar && getComputedStyle(bar).position === 'fixed'), field: box(typing), icon, resting }));
    };
    measure();
    const events = ['resize', 'scroll', 'focusin', 'focusout'] as const;
    for (const e of events) window.addEventListener(e, measure, true);
    /** The Save bar can grow or shrink with no resize (a reason line appears, words wrap): watch the page and the bar themselves. */
    const changes = typeof MutationObserver === 'function' ? new MutationObserver((records) => { if (records.some((r) => !place()?.contains(r.target))) measure(); }) : null;
    changes?.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'style', 'hidden'] });
    const sizes = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null;
    const bar = document.querySelector('[data-inclusion="save-submit"][data-place="bottom"]');
    if (bar) sizes?.observe(bar);
    return () => { for (const e of events) window.removeEventListener(e, measure, true); changes?.disconnect(); sizes?.disconnect(); };
  }, [place, icon.width, icon.height, icon.right, resting]);
  return bottom;
}

const ICON = { width: 72, height: 72, right: 12 };

/**
 * 5.17 Floating help. The same approved floating icon, in the same corner, on every SME screen. Its height above the
 * bottom is measured, so it never covers the Save bar or the field being typed in; where there is no room it steps
 * aside until the field loses focus. On a desktop it opens as a card above the icon; on a phone, as a sheet from the
 * bottom, above the Save bar. It explains. It never fills, saves, submits or judges.
 */
export function FloatingHelp({ context, children, onAsk }: Props) {
  const [open, setOpen] = useState(false);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<{ state: 'none' | 'asking' | 'answered' | 'failed'; words?: string }>({ state: 'none' });
  const ask = async () => {
    const q = question.trim();
    if (!q || !onAsk) return;
    setAnswer({ state: 'asking' });
    try { setAnswer({ state: 'answered', words: await onAsk(q, context) }); }
    catch { setAnswer({ state: 'failed', words: 'The help could not answer just now. Your work is not affected. Try again in a moment.' }); }
  };
  const own = useRef<HTMLDivElement>(null);
  const place = useCallback(() => own.current, []);
  const bottom = useHelpClearance(place, ICON, 80);
  /** The measured height is set on the element itself: it is a position worked out from the screen, not a spacing of the theme. */
  useLayoutEffect(() => {
    const root = own.current;
    if (!root) return;
    for (const el of root.querySelectorAll<HTMLElement>('[data-help-fab], [data-help-panel]')) {
      const extra = el.hasAttribute('data-help-panel') ? ICON.height + HELP_GAP : 0;
      el.style.bottom = bottom === null ? '' : `${bottom + extra}px`;
    }
  });
  return (
    <div ref={own} data-widget="floating-help" data-help-clear={bottom === null ? 'stepped-aside' : String(bottom)}>
      {open ? (
        <section data-help-panel data-phone-form="sheet-from-bottom" aria-label={helpHeading(context)} className={cx('fixed inset-x-0 bottom-32 z-40 flex max-h-96 flex-col gap-3 overflow-y-auto rounded-t-2xl border border-line bg-panel p-4 font-sans text-base text-ink shadow-panel', 'sm:inset-x-auto sm:bottom-44 sm:right-6 sm:w-96 sm:rounded-xl sm:text-sm')}>
          <div className="flex items-center justify-between gap-3">
            <h2 className="font-display text-base font-semibold">{helpHeading(context)}</h2>
            <Button data-action="close-help" onClick={() => setOpen(false)}>Close</Button>
          </div>
          {children}
          {onAsk ? (
            <form className="flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); void ask(); }}>
              <label htmlFor="help-question" className="font-semibold">Ask about this {context.fieldLabel ? 'field' : 'screen'}</label>
              <input id="help-question" type="text" className={cx(controlBox, 'w-full')} value={question} onChange={(e) => setQuestion(e.target.value)} />
              <div><Button type="submit" disabled={answer.state === 'asking'}>Ask</Button></div>
            </form>
          ) : null}
          {answer.state === 'asking' ? <p role="status" data-help-progress>Finding an answer for this {context.fieldLabel ? 'field' : 'screen'}…</p> : null}
          {answer.state === 'answered' ? <p role="status" data-help-answer>{answer.words}</p> : null}
          {answer.state === 'failed' ? <p role="alert" className="font-semibold text-problem">{answer.words}</p> : null}
          <p className="text-muted">I explain. I do not fill, save or submit.</p>
        </section>
      ) : null}
      {/* On a phone the open sheet takes the icon's place; Close brings the icon back. */}
      <div data-help-icon className={open ? 'hidden sm:block' : bottom === null ? 'hidden' : undefined}><HelpMascot expanded={open} onOpen={() => setOpen((o) => !o)} /></div>
    </div>
  );
}
