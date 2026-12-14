'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ChoiceRadio, MultiChoice, PickList, YesNo } from '../controls/choices';
import { controlFor } from '../controls/control-for';
import { DatePicker, TimeField } from '../controls/date-time';
import { FieldShell } from '../controls/field-shell';
import { SearchablePickList } from '../controls/searchable';
import { LongTextBox, NumberBox, TextBox } from '../controls/text';
import { formatDate, formatTime } from '../format';
import { DocumentLibrary, type LibraryDocument } from '../widgets/document-library';
import { Form, SaveSubmit, useAskBeforeLeaving, type FormState } from '../widgets/form';
import { ErrorSummary, Message, type FieldError } from '../widgets/message';
import { PickFromList, type Existing } from '../widgets/pick-from-list';
import { TableWithRowForm } from '../widgets/table-with-row-form';
import type { Row } from '../widgets/table-logic';
import { Tabs, type TabItem } from '../widgets/tabs';
import { Button } from '../ui';
import { checkScreen } from './check';
import type { DateTimeValue, Entered, PlacedField, ProjectWording, ScreenDefinition, TemplateField, TimeValue } from './definition';

export interface ScreenRendererProps {
  definition: ScreenDefinition;
  /** The template's fields with their kinds. */
  fields: TemplateField[];
  /** The project's own wording, where it adjusted any. */
  wording?: ProjectWording;
  /** What has been entered, by field id. */
  entered: Entered;
  onEnter: (fieldId: string, value: unknown) => void;
  /** Errors by field id, in plain words. A part of a record is named `record.part`. */
  errors?: Record<string, string>;
  /** Field ids whose value the AI filled in and the person has not yet accepted. */
  proposed?: string[];
  onAccept?: (fieldId: string) => void;
  /** Field ids that cannot be used just now, each with the reason. */
  offReasons?: Record<string, string>;
  /** The project's time zone. Every time is shown and stored with it. */
  zone: string;
  /** For "a reference to something that exists": what may be picked, by field id. */
  existing?: Record<string, Existing[]>;
  /** For "a document": the documents held, by field id, and how to open the upload. */
  documents?: Record<string, LibraryDocument[]>;
  onUpload?: (fieldId: string) => void;
  state: FormState;
  savedAt?: string;
  savedBy?: string;
  notReached?: boolean;
  onSave: () => void;
  onSubmit: () => void;
  submitWord?: string;
  submitWillDo?: string;
  /** A reason Submit is off, beyond errors and missing required fields, which the renderer works out itself. */
  submitOffReason?: string;
  /** The tab shown. The renderer keeps its own when this is left out. */
  tab?: string;
  onTab?: (tab: string) => void;
  /** Read-only material shown at the top of a tab, by tab id, before its fields (reference before the fields it explains). */
  reference?: Record<string, ReactNode>;
}

const SCREEN_WORDS = { sme_task: 'Task', project_setup: 'Project setup' } as const;
/**
 * A value held under a field's id, looked up as the record's own property only. A field may be called anything the
 * contract allows, including a name every ordinary object already has (constructor, valueof): such a name must find
 * nothing unless the record really holds it.
 */
export function own<T>(record: Record<string, T> | undefined | null, key: string): T | undefined {
  return record && Object.prototype.hasOwnProperty.call(record, key) ? record[key] : undefined;
}
/** A part with no wording of its own is labelled by its id made readable: "hours_each_week" reads "Hours each week". */
const readable = (id: string) => id.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

/** The value a field holds once the template's default for "one of a list" is counted. */
export const valueOf = (field: TemplateField, value: unknown) => (field.kind === 'one_of' && (value === undefined || value === null || value === '') && field.defaultValue ? field.defaultValue : value);

/**
 * Whether a field has been answered. A yes-or-no answered No has been answered. A radio group's default counts.
 * A time needs its time; a date with time needs both. A record needs every required part, or, with none required,
 * any part. A list needs a row.
 */
export function isAnswered(field: TemplateField, raw: unknown): boolean {
  const value = valueOf(field, raw);
  switch (field.kind) {
    case 'yes_no': return typeof value === 'boolean';
    case 'time': return typeof value === 'object' && value !== null && Boolean((value as TimeValue).time) && hasZone(value);
    case 'date_time': return typeof value === 'object' && value !== null && Boolean((value as DateTimeValue).date) && Boolean((value as DateTimeValue).time) && hasZone(value);
    case 'record': {
      if (typeof value !== 'object' || value === null) return false;
      const parts = field.parts ?? [];
      const required = parts.filter((p) => p.required);
      return required.length ? required.every((p) => isAnswered(p, own(value as Record<string, unknown>, p.id))) : parts.some((p) => isAnswered(p, own(value as Record<string, unknown>, p.id)));
    }
    case 'list': case 'several_of': return Array.isArray(value) && value.length > 0;
    case 'document': return Array.isArray(value) ? value.length > 0 : Boolean(value);
    default: return value !== undefined && value !== null && String(value).trim() !== '';
  }
}

/** A stored time is only an answer with its zone. */
const hasZone = (value: object) => typeof (value as TimeValue).zone === 'string' && (value as TimeValue).zone.trim() !== '';

/** A value as words, for a table cell or a read-only line. Never raw JSON. */
export function asWords(field: TemplateField, raw: unknown): string {
  const value = valueOf(field, raw);
  if (!isAnswered(field, value)) return '';
  const label = (v: unknown) => field.choices?.find((c) => c.value === v)?.label ?? String(v);
  switch (field.kind) {
    case 'yes_no': return value ? 'Yes' : 'No';
    case 'date': return formatDate(String(value));
    case 'time': return formatTime((value as TimeValue).time, (value as TimeValue).zone);
    case 'date_time': { const v = value as DateTimeValue; return `${formatDate(v.date)}, ${formatTime(v.time, v.zone)}`; }
    case 'one_of': return label(value);
    case 'several_of': return (value as unknown[]).map(label).join(', ');
    case 'number': return `${String(value)}${field.unit ? ` ${field.unit}` : ''}`;
    case 'list': return `${(value as unknown[]).length} ${(value as unknown[]).length === 1 ? 'entry' : 'entries'}`;
    case 'record': return (field.parts ?? []).map((p) => asWords(p, own(value as Record<string, unknown>, p.id))).filter(Boolean).join(', ');
    default: return String(value);
  }
}

/** The fields of a tab, in the order the definition gives. */
const placedOn = (definition: ScreenDefinition, tab: string | undefined) => definition.fields.filter((f) => f.tab === tab).sort((a, b) => a.order - b.order);
/** Errors that belong to a placed field: its own, and those of its parts. */
const errorsOf = (fieldId: string, errors: Record<string, string>) => Object.keys(errors).filter((k) => k === fieldId || k.startsWith(`${fieldId}.`));

/** Each tab's mark, worked out from what is entered and what is wrong. */
export function tabMarks(definition: ScreenDefinition, fields: TemplateField[], entered: Entered, errors: Record<string, string> = {}): TabItem[] {
  const byId = new Map(fields.map((f) => [f.id, f]));
  return definition.tabs.map((t) => {
    const on = placedOn(definition, t.id);
    const errorCount = on.reduce((n, p) => n + errorsOf(p.fieldId, errors).length, 0);
    if (on.length === 0) return { id: t.id, label: t.label, group: t.group, mark: 'read_only' as const };
    if (errorCount) return { id: t.id, label: t.label, group: t.group, mark: 'errors' as const, errorCount };
    const answered = (p: PlacedField) => isAnswered(byId.get(p.fieldId)!, own(entered, p.fieldId));
    const required = on.filter((p) => byId.get(p.fieldId)?.required);
    const complete = required.length ? required.every(answered) : on.some(answered);
    return { id: t.id, label: t.label, group: t.group, mark: complete ? ('complete' as const) : ('untouched' as const) };
  });
}

interface DrawOne {
  field: TemplateField;
  id: string;
  label: string;
  help?: string;
  helpSteps?: string[];
  example?: string;
  placeholder?: string;
  value: unknown;
  onChange: (value: unknown) => void;
  error?: string;
  proposed?: boolean;
  onAccept?: () => void;
  offReason?: string;
  documents?: LibraryDocument[];
  existing?: Existing[];
  onUpload?: () => void;
  onProblem?: (problem: string | null) => void;
  zone: string;
}

/** One single-valued field, drawn by the control its kind decides. */
function drawControl(d: DrawOne): ReactNode {
  const { field } = d;
  const common = { id: d.id, label: d.label, help: d.help, helpSteps: d.helpSteps, example: d.example, placeholder: d.placeholder, required: field.required, error: d.error, proposed: d.proposed, onAccept: d.onAccept, offReason: d.offReason };
  const value = valueOf(field, d.value);
  const text = typeof value === 'string' ? value : value === undefined || value === null ? '' : String(value);
  const many = Array.isArray(value) ? (value as string[]) : [];
  const choices = field.choices ?? [];
  switch (controlFor(field.kind, choices.length)) {
    case 'document_library':
      return (
        <FieldShell key={d.id} {...common} group>
          <DocumentLibrary title={d.label} titleHidden off={Boolean(d.offReason)} documents={d.documents ?? []} emptyText={`No ${d.label.toLowerCase()} yet. Upload the first one.`} onUploadOpen={() => d.onUpload?.()} />
        </FieldShell>
      );
    case 'pick_from_list':
      return <PickFromList key={d.id} {...common} items={d.existing ?? []} value={typeof value === 'string' ? value : ''} onChange={d.onChange} />;
    case 'text_box': return <TextBox key={d.id} {...common} value={text} limit={field.limit} onChange={d.onChange} />;
    case 'long_text_box': return <LongTextBox key={d.id} {...common} value={text} limit={field.limit} onChange={d.onChange} />;
    case 'number_box': return <NumberBox key={d.id} {...common} value={text} unit={field.unit} min={field.min} max={field.max} decimals={field.decimals} onProblem={d.onProblem} onChange={d.onChange} />;
    case 'date_picker': return <DatePicker key={d.id} {...common} value={text} earliest={field.earliest} latest={field.latest} onProblem={d.onProblem} onChange={d.onChange} />;
    case 'time': {
      const v = (typeof value === 'object' && value ? value : {}) as Partial<TimeValue>;
      return <TimeField key={d.id} {...common} value={v.time ?? ''} zone={d.zone} onChange={(time) => d.onChange(time ? { time, zone: d.zone } : undefined)} />;
    }
    case 'date_picker_and_time': {
      const v = (typeof value === 'object' && value ? value : {}) as Partial<DateTimeValue>;
      const set = (next: Partial<DateTimeValue>) => { const all = { date: v.date ?? '', time: v.time ?? '', ...next }; d.onChange(all.date || all.time ? { ...all, zone: d.zone } : undefined); };
      const half = v.date && !v.time ? 'Give the time as well as the date.' : !v.date && v.time ? 'Give the date as well as the time.' : undefined;
      return (
        <FieldShell key={d.id} {...common} id={d.id} group error={d.error ?? half} readOnlyText={asWords(field, value)}>
          <div className="flex flex-col gap-4 sm:flex-row sm:flex-wrap">
            <DatePicker id={`${d.id}.date`} label="Date" required={field.required} value={v.date ?? ''} earliest={field.earliest} latest={field.latest} offReason={d.offReason ? ' ' : undefined} onProblem={d.onProblem} onChange={(date) => set({ date })} />
            <TimeField id={`${d.id}.time`} label="Time" required={field.required} value={v.time ?? ''} zone={d.zone} offReason={d.offReason ? ' ' : undefined} onChange={(time) => set({ time })} />
          </div>
        </FieldShell>
      );
    }
    case 'choice_radio': return <ChoiceRadio key={d.id} {...common} choices={choices} value={text} onChange={d.onChange} />;
    case 'pick_list': return <PickList key={d.id} {...common} choices={choices} value={text} onChange={d.onChange} />;
    case 'searchable_pick_list': return <SearchablePickList key={d.id} {...common} choices={choices} value={text ? [text] : []} onChange={(v) => d.onChange(v[0] ?? '')} />;
    case 'multi_choice': return <MultiChoice key={d.id} {...common} choices={choices} value={many} onChange={d.onChange} />;
    case 'searchable_multi_pick': return <SearchablePickList key={d.id} {...common} several choices={choices} value={many} onChange={d.onChange} />;
    case 'yes_no': return <YesNo key={d.id} {...common} value={value === true} onChange={d.onChange} />;
    default: return null;
  }
}

interface Shared {
  placed: PlacedField;
  field: TemplateField;
  label: string;
  help?: string;
  helpSteps?: string[];
  value: unknown;
  onChange: (v: unknown) => void;
  zone: string;
  error?: string;
  partErrors: Record<string, string>;
  proposed?: boolean;
  onAccept?: () => void;
  offReason?: string;
  onProblem: (id: string) => (problem: string | null) => void;
  /** What the parts' own controls found wrong with what is typed in the open row. */
  problems: Record<string, string>;
  /** A request, from a link in the error list, to open a row; `token` changes on each request. */
  openRow?: { row: number; token: number };
  /** Told when the requested row is open, so the link can then put focus in its part. */
  onRowOpened?: () => void;
}
const partLabel = (placed: PlacedField, id: string) => own(placed.parts, id)?.label ?? readable(id);

/** A list of values: the Table with row form, inside the same shell as every other field. Each row is edited with the standard controls. */
function ListField(p: Shared) {
  const parts = p.field.parts ?? [];
  const list = Array.isArray(p.value) ? (p.value as Array<Record<string, unknown>>) : [];
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const rows: Row[] = list.map((item, i) => ({ id: String(i), values: Object.fromEntries(parts.map((part) => [part.id, asWords(part, item[part.id])])) }));
  const partKey = (id: string) => `${p.placed.fieldId}.${id}`;
  const open = (i: number | 'new') => { setEditing(i); setDraft(i === 'new' ? {} : { ...(list[i] ?? {}) }); };
  /** Whatever the open row's controls found wrong belongs to that row only: closing it, by Keep, Cancel, Close or Back, takes it away. */
  const close = () => { for (const part of parts) p.onProblem(partKey(part.id))(null); setEditing(null); };
  const keep = () => { p.onChange(editing === 'new' ? [...list, draft] : list.map((item, i) => (i === editing ? draft : item))); close(); };
  const missing = parts.filter((part) => part.required && !isAnswered(part, own(draft, part.id)));
  const wrong = editing === null ? [] : parts.filter((part) => own(p.problems, partKey(part.id)));
  const { openRow, onRowOpened } = p;
  useEffect(() => {
    if (!openRow) return;
    open(list.length ? Math.min(openRow.row, list.length - 1) : 'new');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openRow?.token]);
  useEffect(() => { if (openRow && editing !== null) onRowOpened?.(); }, [openRow?.token, editing, onRowOpened, openRow]);
  return (
    <FieldShell id={p.placed.fieldId} label={p.label} help={p.help} helpSteps={p.helpSteps} required={p.field.required} group error={p.error} proposed={p.proposed} onAccept={p.onAccept} offReason={p.offReason} readOnlyText="">
      <TableWithRowForm
        title={p.label}
        titleHidden
        columns={parts.map((part, i) => ({ id: part.id, label: partLabel(p.placed, part.id), searchable: true, sortable: i === 0 }))}
        rows={rows}
        emptyText={`No ${p.label.toLowerCase()} yet. Add the first one.`}
        addLabel="Add"
        off={Boolean(p.offReason)}
        editing={editing === null ? null : editing === 'new' ? 'new' : rows[editing] ?? null}
        onAdd={() => open('new')}
        onEdit={(row) => open(Number(row.id))}
        onClose={close}
        onRemove={(row) => p.onChange(list.filter((_, i) => String(i) !== row.id))}
        rowForm={() => (
          <div className="flex flex-col gap-4">
            {parts.map((part) => drawControl({
              field: part,
              id: `${p.placed.fieldId}.${part.id}`,
              label: partLabel(p.placed, part.id),
              help: own(p.placed.parts, part.id)?.help,
              example: own(p.placed.parts, part.id)?.examples?.[0],
              value: own(draft, part.id),
              onChange: (v) => setDraft((dr) => ({ ...dr, [part.id]: v })),
              error: own(p.partErrors, partKey(part.id)),
              onProblem: p.onProblem(partKey(part.id)),
              zone: p.zone,
            }))}
            <div className="flex flex-wrap items-center justify-end gap-3">
              {wrong.length ? <span className="font-sans text-sm text-muted">Keep is off: {wrong.map((m) => partLabel(p.placed, m.id)).join(', ')} {wrong.length === 1 ? 'needs' : 'need'} fixing.</span>
                : missing.length ? <span className="font-sans text-sm text-muted">Keep is off: {missing.map((m) => partLabel(p.placed, m.id)).join(', ')} {missing.length === 1 ? 'is' : 'are'} required.</span> : null}
              <Button onClick={close}>Cancel</Button>
              <Button data-action="keep-row" disabled={missing.length > 0 || wrong.length > 0} onClick={keep}>Keep</Button>
            </div>
          </div>
        )}
      />
    </FieldShell>
  );
}

/**
 * The one renderer. It draws a screen from a screen definition and the template's fields with their kinds, using
 * only the standard widgets and controls, in the order the definition gives. It refuses, with the reasons,
 * anything the fit check finds. The same definition, fields and entries always give the same screen.
 */
export function ScreenRenderer(p: ScreenRendererProps) {
  const [ownTab, setOwnTab] = useState(p.definition.tabs[0]?.id ?? '');
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [goTo, setGoTo] = useState<string | null>(null);
  /** A link to a part of a list asks that list to open the row; the list says when it is open, and focus then follows. */
  const [rowRequest, setRowRequest] = useState<{ fieldId: string; row: number; token: number } | null>(null);
  const [rowsOpened, setRowsOpened] = useState(0);
  const onRowOpened = useCallback(() => setRowsOpened((n) => n + 1), []);
  const root = useRef<HTMLDivElement>(null);
  useAskBeforeLeaving(p.state === 'unsaved');

  /** One stable callback for each field, through which a control reports what it found wrong with what was typed. */
  const cache = useRef(new Map<string, (problem: string | null) => void>());
  const onProblem = useCallback((id: string) => {
    let fn = cache.current.get(id);
    if (!fn) {
      fn = (problem) => setProblems((was) => {
        if ((was[id] ?? null) === problem) return was;
        const next = { ...was };
        if (problem) next[id] = problem; else delete next[id];
        return next;
      });
      cache.current.set(id, fn);
    }
    return fn;
  }, []);

  const tab = p.tab ?? ownTab;
  const setTab = useCallback((id: string) => { setOwnTab(id); p.onTab?.(id); }, [p]);

  /** After a link in the error list is followed, the field it names is brought into view and given focus, on whatever tab it is. */
  useEffect(() => {
    if (!goTo || !root.current) return;
    const [fieldId, second, third] = goTo.split('.');
    const row = second !== undefined && /^\d+$/.test(second) ? Number(second) : null;
    const target = row !== null && third !== undefined ? `${fieldId}.${third}` : goTo;
    const field = p.fields.find((f) => f.id === fieldId);
    const at = root.current.querySelector<HTMLElement>(`[id="${CSS.escape(target)}"]`);
    if (!at && field?.kind === 'list' && target !== fieldId) {
      /** The part is in a row whose editor is closed: ask the list to open it, then wait until it says it is open. */
      if (!rowRequest || rowRequest.fieldId !== fieldId) setRowRequest({ fieldId: fieldId!, row: row ?? 0, token: Date.now() });
      return;
    }
    const found = at ?? root.current.querySelector<HTMLElement>(`[data-field="${CSS.escape(fieldId!)}"]`);
    if (!found) return;
    const focusable = found.matches('input, select, textarea, button') ? found : found.querySelector<HTMLElement>('input:not([type="hidden"]):not([aria-hidden="true"]), select, textarea, button');
    found.scrollIntoView?.({ block: 'center' });
    (focusable ?? found).focus();
    setGoTo(null);
    setRowRequest(null);
  }, [goTo, tab, rowsOpened, rowRequest, p.fields]);

  const reasons = useMemo(() => checkScreen(p.definition, p.fields, p.wording), [p.definition, p.fields, p.wording]);
  if (reasons.length) {
    return (
      <Message kind="error" title="This screen cannot be drawn">
        <ul data-refusals className="m-0 flex list-disc flex-col gap-1 pl-5">{reasons.map((r) => <li key={r}>{r}</li>)}</ul>
        <p>Who can fix it: the Authoring Admin, on the template's Screens page.</p>
      </Message>
    );
  }
  const errors: Record<string, string> = Object.assign(Object.create(null) as Record<string, string>, problems, p.errors ?? {});
  const byId = new Map(p.fields.map((f) => [f.id, f]));
  const tabs = tabMarks(p.definition, p.fields, p.entered, errors);
  const here = p.definition.tabs.find((t) => t.id === tab) ?? p.definition.tabs[0];
  const title = p.definition.title ?? SCREEN_WORDS[p.definition.screen];
  const worded = (placed: PlacedField) => {
    const w = own(p.wording, placed.fieldId);
    return { label: w?.label ?? placed.label, help: w?.help ?? placed.help, helpSteps: w?.helpSteps ?? placed.helpSteps, example: w?.examples?.[0] ?? placed.examples?.[0], placeholder: w?.placeholder };
  };
  const ordered = [...p.definition.fields].sort((a, b) => p.definition.tabs.findIndex((t) => t.id === a.tab) - p.definition.tabs.findIndex((t) => t.id === b.tab) || a.order - b.order);
  const errorList: FieldError[] = ordered.flatMap((f) => errorsOf(f.fieldId, errors).map((key) => {
    const bits = key.slice(f.fieldId.length + 1).split('.').filter(Boolean);
    const rowNo = bits[0] !== undefined && /^\d+$/.test(bits[0]) ? Number(bits.shift()) + 1 : null;
    const part = bits[0];
    const where = [worded(f).label, rowNo ? `Row ${rowNo}` : null, part ? (part === 'date' || part === 'time' ? readable(part) : partLabel(f, part)) : null].filter(Boolean).join(' · ');
    return { fieldId: key, where, text: own(errors, key) ?? '', tab: f.tab };
  }));
  const missing = ordered.filter((f) => byId.get(f.fieldId)?.required && !isAnswered(byId.get(f.fieldId)!, own(p.entered, f.fieldId)));
  const submitOff = errorList.length
    ? `${errorList.length === 1 ? '1 error' : `${errorList.length} errors`} to fix`
    : missing.length
      ? `${missing.length === 1 ? `"${worded(missing[0]!).label}" is` : `${missing.length} required fields are`} not filled in`
      : p.submitOffReason;
  const bar = (place: 'top' | 'bottom') => (
    <SaveSubmit place={place} state={errorList.length ? 'errors' : p.state} savedAt={p.savedAt} savedBy={p.savedBy} errorCount={errorList.length} notReached={p.notReached} onSave={p.onSave} onSubmit={p.onSubmit} submitWord={p.submitWord} submitWillDo={p.submitWillDo} submitOffReason={submitOff} />
  );

  /** Each field in the definition's order. Simple fields that follow one another share one Form; a list or a library stands on its own, where it was placed. */
  const blocks: ReactNode[] = [];
  let run: ReactNode[] = [];
  const flush = () => {
    if (!run.length) return;
    blocks.push(<Form key={`form-${blocks.length}`} title={blocks.length ? `${here?.label ?? title}, continued` : here?.label ?? title} state={p.state} savedAt={p.savedAt} savedBy={p.savedBy}>{run}</Form>);
    run = [];
  };
  const resources = (id: string) => ({
    documents: own(p.documents, id),
    existing: own(p.existing, id),
    onUpload: () => p.onUpload?.(id),
  });
  for (const placed of placedOn(p.definition, here?.id)) {
    const field = byId.get(placed.fieldId)!;
    const w = worded(placed);
    const shared: Shared = {
      placed, field, label: w.label, help: w.help, helpSteps: w.helpSteps, value: own(p.entered, field.id), onChange: (v) => p.onEnter(field.id, v), zone: p.zone,
      error: own(errors, field.id), partErrors: errors, proposed: p.proposed?.includes(field.id), onAccept: p.onAccept ? () => p.onAccept?.(field.id) : undefined, offReason: own(p.offReasons, field.id), onProblem,
      problems, openRow: rowRequest?.fieldId === field.id ? rowRequest : undefined, onRowOpened,
    };
    const kind = controlFor(field.kind, field.choices?.length ?? 0);
    if (kind === 'table_with_row_form') { flush(); blocks.push(<ListField key={field.id} {...shared} />); }
    else if (kind === 'grouped_fields') {
      const record = (typeof shared.value === 'object' && shared.value ? shared.value : {}) as Record<string, unknown>;
      run.push(
        <FieldShell key={field.id} id={field.id} label={w.label} help={w.help} helpSteps={w.helpSteps} required={field.required} group error={shared.error} proposed={shared.proposed} onAccept={shared.onAccept} offReason={shared.offReason} readOnlyText={asWords(field, record)}>
          <div className="flex flex-col gap-4 border-l-2 border-line pl-4">
            {(field.parts ?? []).map((part) => drawControl({
              field: part, id: `${field.id}.${part.id}`, label: partLabel(placed, part.id), help: own(placed.parts, part.id)?.help, example: own(placed.parts, part.id)?.examples?.[0],
              value: own(record, part.id), onChange: (v) => shared.onChange({ ...record, [part.id]: v }), error: own(errors, `${field.id}.${part.id}`), onProblem: onProblem(`${field.id}.${part.id}`), zone: p.zone, offReason: shared.offReason,
              ...resources(`${field.id}.${part.id}`),
            }))}
          </div>
        </FieldShell>,
      );
    } else {
      if (kind === 'document_library') flush();
      const control = drawControl({ ...resources(field.id), field, id: field.id, label: w.label, help: w.help, helpSteps: w.helpSteps, example: w.example, placeholder: w.placeholder, value: shared.value, onChange: shared.onChange, error: shared.error, proposed: shared.proposed, onAccept: shared.onAccept, offReason: shared.offReason, onProblem: onProblem(field.id), zone: p.zone });
      if (kind === 'document_library') blocks.push(control);
      else run.push(control);
    }
  }
  flush();

  return (
    <div ref={root} data-renderer data-screen={p.definition.screen} data-definition-version={p.definition.version} className="flex w-full min-w-0 flex-col gap-4 pb-24 sm:pb-0">
      <ErrorSummary errors={errorList} onGoTo={(e) => { if (e.tab) setTab(e.tab); setGoTo(e.fieldId); }} />
      {bar('top')}
      <Tabs label={title} tabs={tabs} current={here?.id ?? ''} onSelect={setTab} line={here?.line ?? ''}>
        {here && p.reference?.[here.id] ? <div data-reference={here.id} className="flex min-w-0 flex-col gap-4">{p.reference[here.id]}</div> : null}
        {blocks}
        {blocks.length === 0 && !(here && p.reference?.[here.id]) ? <p className="font-sans text-base text-muted">Nothing to enter on this tab.</p> : null}
      </Tabs>
      {bar('bottom')}
    </div>
  );
}
