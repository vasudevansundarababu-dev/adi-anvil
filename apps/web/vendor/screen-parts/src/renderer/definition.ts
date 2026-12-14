/**
 * What the renderer reads, in its own words. A stored screen definition, project wording and template fields reach
 * it through ONE adapter file, `c1-adapter.ts`, which reads the shared contracts of task C1 and turns them into
 * these shapes. Nothing else in the package knows the contracts' shape.
 */
import type { FieldKind } from '../controls/control-for';

/** A field as the template declares it: its id, its kind, whether required, its choices. Never how it looks. */
export interface TemplateField {
  id: string;
  kind: FieldKind | (string & {});
  required?: boolean;
  /** For "one of a list" and "several of a list". */
  choices?: Array<{ value: string; label: string }>;
  /** A default for "one of a list". Not in C1's contract today (reported); a product may supply one. */
  defaultValue?: string;
  /** For a number: its unit, range and whether a decimal point is allowed. Not in C1's contract today (reported). */
  unit?: string;
  min?: number;
  max?: number;
  decimals?: boolean;
  /** For text: the most characters. Not in C1's contract today (reported). */
  limit?: number;
  /** For a date: the earliest and latest allowed. Not in C1's contract today (reported). */
  earliest?: string;
  latest?: string;
  /** For a record with parts, and for each row of a list of values. */
  parts?: TemplateField[];
}

/** Where one field sits and what it is called. Named by the field's id in the template. */
export interface PlacedField {
  fieldId: string;
  /** The tab it is on. */
  tab: string;
  order: number;
  label: string;
  help?: string;
  helpSteps?: string[];
  examples?: string[];
  /** For a record or a list: the label and help of each part. Not in C1's contract today (reported); without it a part is labelled by its id made readable. */
  parts?: Record<string, { label: string; help?: string; examples?: string[] }>;
}

export interface ScreenTab {
  id: string;
  label: string;
  /** One line under the tabs saying what to do on this tab (C1: `what_to_do`). */
  line: string;
  /** The tab group it sits in, as a person reads it. On the SME task screen only. */
  group?: string;
}

export interface ScreenDefinition {
  /** Which template and template version it fits. */
  template: { key: string; version: number };
  /** Which screen it is for. */
  screen: 'sme_task' | 'project_setup';
  /** Its own version. Changing it never makes a new template version. */
  version: number;
  /** Whether it is the default built by fixed rules. */
  isDefault: boolean;
  /** Who approved it and when. Absent on the default. */
  approved?: { by: string; at: string };
  /** A name for the screen as a whole. Not in C1's contract; the renderer falls back to the screen's own name. */
  title?: string;
  tabs: ScreenTab[];
  fields: PlacedField[];
}

/** The project's wording, beside the definition: for a field, its label, help text and help steps, examples and placeholder text. Nothing else. */
export type ProjectWording = Record<string, { label?: string; help?: string; helpSteps?: string[]; examples?: string[]; placeholder?: string }>;

/**
 * What a person entered, stored against the field's id, never against its position.
 * A time is stored with its zone: `{ time: '14:02', zone: 'Asia/Kolkata' }`; a date with time as
 * `{ date: '2026-12-12', time: '14:02', zone: 'Asia/Kolkata' }`.
 */
export type Entered = Record<string, unknown>;
export interface TimeValue { time: string; zone: string }
export interface DateTimeValue { date: string; time: string; zone: string }
