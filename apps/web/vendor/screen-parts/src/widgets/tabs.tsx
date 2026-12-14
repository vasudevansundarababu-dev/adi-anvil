'use client';

import type { KeyboardEvent, ReactNode } from 'react';
import { cx, focusRing, linkLook, smallLabel } from '../ui';
import { StatusPill } from './status-pill';

/** 5.14 Tabs. For any screen that would otherwise scroll long. Each tab carries a mark. */
export const TAB_MARKS = ['complete', 'errors', 'untouched', 'read_only'] as const;
export type TabMark = (typeof TAB_MARKS)[number];

export interface TabItem {
  id: string;
  label: string;
  mark: TabMark;
  /** How many errors, when the mark is "errors". */
  errorCount?: number;
  /** A heading the tab sits under, when tabs are grouped. */
  group?: string;
}

/** The mark in words. */
export function markText(tab: TabItem): string {
  if (tab.mark === 'complete') return 'Complete';
  if (tab.mark === 'read_only') return 'Read only';
  if (tab.mark === 'errors') return tab.errorCount === 1 ? '1 error' : tab.errorCount ? `${tab.errorCount} errors` : 'Has errors';
  return 'Untouched';
}

/** What is left: how many tabs are complete, and the first tab with something missing. Read-only tabs have nothing to complete. */
export function whatIsLeft(tabs: TabItem[]): { done: number; of: number; next: TabItem | null } {
  const toDo = tabs.filter((t) => t.mark !== 'read_only');
  return { done: toDo.filter((t) => t.mark === 'complete').length, of: toDo.length, next: toDo.find((t) => t.mark === 'errors') ?? toDo.find((t) => t.mark !== 'complete') ?? null };
}

interface TabsProps {
  /** A name for the set of tabs, read out by a screen reader. */
  label: string;
  tabs: TabItem[];
  current: string;
  onSelect: (id: string) => void;
  /** One line under the tabs saying what to do on this tab. */
  line: string;
  children: ReactNode;
}

const LOOK = { complete: 'good', errors: 'problem', untouched: 'neutral', read_only: 'neutral' } as const;

export function Tabs({ label, tabs, current, onSelect, line, children }: TabsProps) {
  const left = whatIsLeft(tabs);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const i = tabs.findIndex((t) => t.id === current);
    const to = e.key === 'ArrowRight' ? tabs[(i + 1) % tabs.length] : e.key === 'ArrowLeft' ? tabs[(i - 1 + tabs.length) % tabs.length] : e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs[tabs.length - 1] : undefined;
    if (!to) return;
    e.preventDefault();
    onSelect(to.id);
    (e.currentTarget.querySelector(`[data-tab="${to.id}"]`) as HTMLElement | null)?.focus();
  };
  const groups: Array<{ name: string | undefined; tabs: TabItem[] }> = [];
  for (const t of tabs) {
    const last = groups[groups.length - 1];
    if (last && last.name === t.group) last.tabs.push(t);
    else groups.push({ name: t.group, tabs: [t] });
  }
  return (
    <div data-widget="tabs" className="flex w-full min-w-0 flex-col gap-3">
      {left.of > 0 ? (
        <div data-what-is-left className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-panel px-4 py-2 font-sans text-base text-ink sm:static sm:text-sm">
          <span><span className="font-semibold">What is left: </span>{left.done} of {left.of} tabs complete</span>
          {left.next ? (
            <button type="button" className={cx(linkLook, 'min-h-11 sm:min-h-0')} onClick={() => onSelect(left.next!.id)}>Go to {left.next.label}{left.next.mark === 'errors' ? ` (${markText(left.next).toLowerCase()})` : ''}</button>
          ) : <span className="text-muted">Nothing is missing.</span>}
        </div>
      ) : null}
      <div role="tablist" aria-label={label} data-phone-form="one-row-scrolls" onKeyDown={onKey} className="flex w-full items-end gap-4 overflow-x-auto rounded-lg border border-line bg-panel p-1.5 lg:flex-wrap lg:overflow-visible">
        {groups.map((g, gi) => (
          <div key={`${g.name ?? ''}-${gi}`} className="flex shrink-0 flex-col gap-1 lg:max-w-full">
            {g.name ? <span className={cx(smallLabel, 'px-2')}>{g.name}</span> : null}
            <div className="flex gap-1 lg:flex-wrap">
              {g.tabs.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  role="tab"
                  id={`tab-${t.id}`}
                  data-tab={t.id}
                  data-mark={t.mark}
                  aria-selected={t.id === current}
                  aria-controls={`tabpanel-${t.id}`}
                  tabIndex={t.id === current ? 0 : -1}
                  className={cx('inline-flex min-h-11 shrink-0 items-center gap-2 whitespace-nowrap rounded-md border-b-2 px-3 font-sans text-base text-ink sm:min-h-9 sm:text-sm', t.id === current ? 'border-action bg-action-tint font-semibold' : 'border-transparent', focusRing)}
                  onClick={() => onSelect(t.id)}
                >
                  {t.label}
                  <StatusPill look={LOOK[t.mark]}>{markText(t)}</StatusPill>
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
      <p data-tab-line className="font-sans text-base text-ink">{line}</p>
      <div role="tabpanel" id={`tabpanel-${current}`} aria-labelledby={`tab-${current}`} className="flex min-w-0 flex-col gap-4">{children}</div>
    </div>
  );
}
