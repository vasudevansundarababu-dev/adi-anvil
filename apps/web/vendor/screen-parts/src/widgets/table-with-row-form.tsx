'use client';

import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { Button, cx, panel } from '../ui';
import { Table, type TableProps } from './table';
import type { Row } from './table-logic';

interface SidePanelProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
}

/** Whether the screen is phone width, where the panel covers the whole screen. */
export const isPhoneWidth = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function' && !window.matchMedia('(min-width: 640px)').matches;
const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex], [contenteditable="true"]';
/**
 * The panel's stops in the order the Tab key visits them: only what can take focus by Tab (not disabled, not taken
 * out with tabindex -1, not hidden from assistive technology or in a part shown only on a desktop), with any positive
 * tabindex first, as a browser does.
 */
export function tabStops(root: HTMLElement): HTMLElement[] {
  const stops = [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) =>
    el.tabIndex >= 0 && !(el as HTMLInputElement).disabled && (el as HTMLInputElement).type !== 'hidden' &&
    !el.closest('[aria-hidden="true"], [hidden], [inert], [data-desktop-form], fieldset:disabled'));
  return [...stops.filter((el) => el.tabIndex > 0).sort((a, b) => a.tabIndex - b.tabIndex), ...stops.filter((el) => el.tabIndex === 0)];
}

/**
 * The panel a row's form opens in. Beside the table on a desktop; a full screen with Back on a phone. On a phone,
 * focus moves into the panel when it opens, Tab and Shift+Tab stay inside it, and Escape closes it. On closing, at
 * any width, focus goes back to where it was.
 */
export function SidePanel({ title, onClose, children }: SidePanelProps) {
  const box = useRef<HTMLElement>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    if (isPhoneWidth() && box.current) tabStops(box.current)[0]?.focus();
    return () => { if (before && document.contains(before)) before.focus(); };
  }, []);
  const onKeyDown = (e: KeyboardEvent<HTMLElement>) => {
    if (!isPhoneWidth()) return;
    if (e.key === 'Escape') { e.preventDefault(); onClose(); return; }
    if (e.key !== 'Tab' || !box.current) return;
    const all = tabStops(box.current);
    if (!all.length) return;
    const [first, last] = [all[0]!, all[all.length - 1]!];
    const at = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey && (at <= 0)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (at === -1 || at === all.length - 1)) { e.preventDefault(); first.focus(); }
  };
  return (
    <aside ref={box} onKeyDown={onKeyDown} role="dialog" aria-modal={isPhoneWidth() || undefined} data-side-panel data-phone-form="full-screen-with-back" aria-label={title} className={cx('fixed inset-0 z-40 flex flex-col gap-4 overflow-y-auto bg-page p-4 sm:static sm:z-auto sm:w-96 sm:shrink-0 sm:overflow-visible sm:p-4', 'sm:rounded-xl sm:border sm:border-line sm:bg-panel sm:shadow-panel')}>
      <div className="flex items-center justify-between gap-3">
        <Button look="quiet" data-action="back" className="sm:hidden" onClick={onClose}><span aria-hidden="true">←</span> Back</Button>
        <h2 className="font-display text-lg font-semibold text-ink">{title}</h2>
        <span data-desktop-form="close" className="hidden sm:inline-flex"><Button data-action="close" onClick={onClose}>Close</Button></span>
        <span className="w-16 sm:hidden" />
      </div>
      {children}
    </aside>
  );
}

interface Props extends Omit<TableProps, 'mainAction' | 'rowActions'> {
  /** The word on the button that adds a row: "Add a step". */
  addLabel: string;
  /** The row being edited, 'new' when adding, or null when the form is closed. */
  editing: Row | 'new' | null;
  onAdd: () => void;
  onEdit: (row: Row) => void;
  onClose: () => void;
  onRemove?: (row: Row) => void;
  /** The form for one row, drawn from the standard controls. */
  rowForm: (row: Row | null) => ReactNode;
  /** A full page is used only when the row's form has tabs of its own. */
  rowFormHasTabs?: boolean;
  /** The row's name in the panel's title. */
  rowName?: (row: Row) => string;
  /** When the field cannot be used: no Add, Edit or Remove. */
  off?: boolean;
}

/** 5.3 Table with row form. The Table, plus Add and Edit opening the Form in a side panel. */
export function TableWithRowForm({ addLabel, editing, onAdd, onEdit, onClose, onRemove, rowForm, rowFormHasTabs, rowName, off, ...table }: Props) {
  const title = editing === 'new' ? addLabel : editing ? `Edit ${rowName ? rowName(editing) : String(editing.values[table.columns[0]?.id ?? ''] ?? '')}` : '';
  const actions = [{ label: 'Edit', onAction: onEdit }, ...(onRemove ? [{ label: 'Remove', onAction: onRemove }] : [])];
  if (editing && rowFormHasTabs) {
    return (
      <section data-widget="table-with-row-form" data-row-form="full-page" className={cx(panel, 'flex w-full min-w-0 flex-col gap-4 p-4')}>
        <div className="flex items-center justify-between gap-3">
          <Button look="quiet" data-action="back" onClick={onClose}><span aria-hidden="true">←</span> Back to {table.title.toLowerCase()}</Button>
          <h2 className="font-display text-lg font-semibold text-ink">{title}</h2>
        </div>
        {rowForm(editing === 'new' ? null : editing)}
      </section>
    );
  }
  return (
    <div data-widget="table-with-row-form" data-row-form={editing ? 'side-panel' : 'closed'} className="flex w-full min-w-0 flex-col items-start gap-4 sm:flex-row">
      <div className="w-full min-w-0 sm:flex-1">
        <Table {...table} mainAction={off ? undefined : { label: addLabel, onAction: onAdd }} rowActions={off ? undefined : actions} />
      </div>
      {editing ? <SidePanel title={title} onClose={onClose}>{rowForm(editing === 'new' ? null : editing)}</SidePanel> : null}
    </div>
  );
}
