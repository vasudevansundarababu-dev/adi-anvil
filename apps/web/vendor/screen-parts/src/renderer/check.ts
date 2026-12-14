import { controlFor, Refused } from '../controls/control-for';
import type { ProjectWording, ScreenDefinition, TemplateField } from './definition';

/** The seventeen standard widgets (guidelines section 5). A dynamic screen may use these and nothing else. */
export const WIDGETS = [
  'form', 'table', 'table_with_row_form', 'document_library', 'pick_from_list', 'request_form_with_preview', 'judgement_control',
  'record_view', 'readiness_card', 'status_pill', 'headline_figure_tile', 'key_findings_card', 'chart',
  'tabs', 'progress_indicator', 'message', 'floating_help',
] as const;
export type WidgetName = (typeof WIDGETS)[number];

/** Refuses a widget that is not one of the seventeen. A need for a new one is reported, never invented. */
export function standardWidget(name: string): WidgetName {
  if (!(WIDGETS as readonly string[]).includes(name)) throw new Refused(`The widget "${name}" is refused: it is not one of the seventeen standard widgets. New widget needed: ask the owner.`);
  return name as WidgetName;
}

const LOOKS = ['widget', 'control', 'colour', 'color', 'font', 'spacing', 'style', 'className', 'layout', 'width'];
const TEMPLATE_OWNED = ['kind', 'required', 'choices'];
const WORDING_ALLOWED = ['label', 'help', 'helpSteps', 'examples', 'placeholder'];

/**
 * The fit check the renderer makes before it draws anything. Every reason it finds is returned, in plain words.
 * It refuses: a definition that names a widget or anything about looks; a field the template does not have; a
 * required field left out; a field placed twice or on a tab that does not exist; a field kind no control covers;
 * and project wording that changes anything other than wording.
 */
export function checkScreen(definition: ScreenDefinition, fields: TemplateField[], wording?: ProjectWording): string[] {
  const reasons: string[] = [];
  const byId = new Map(fields.map((f) => [f.id, f]));
  const tabs = new Set(definition.tabs.map((t) => t.id));
  const seen = new Set<string>();

  for (const key of Object.keys(definition)) {
    if (LOOKS.includes(key)) reasons.push(`The screen definition is refused: it sets "${key}". A definition never says how the screen looks.`);
  }
  for (const placed of definition.fields) {
    const extra = Object.keys(placed).filter((k) => LOOKS.includes(k));
    if (extra.includes('widget') || extra.includes('control')) {
      const named = String((placed as unknown as Record<string, unknown>).widget ?? (placed as unknown as Record<string, unknown>).control);
      reasons.push(`The field "${placed.fieldId}" is refused: the definition names the widget "${named}". The field's kind decides its widget; a definition never chooses one.`);
    }
    for (const k of extra.filter((x) => x !== 'widget' && x !== 'control')) reasons.push(`The field "${placed.fieldId}" is refused: the definition sets "${k}". Colours, fonts and spacing belong to the theme.`);
    for (const k of Object.keys(placed).filter((x) => TEMPLATE_OWNED.includes(x))) reasons.push(`The field "${placed.fieldId}" is refused: the definition sets "${k}", which belongs to the template.`);
    if (!byId.has(placed.fieldId)) reasons.push(`The field "${placed.fieldId}" is refused: the template does not have it.`);
    if (definition.fields.some((other) => other !== placed && other.tab === placed.tab && other.order === placed.order)) reasons.push(`The field "${placed.fieldId}" is refused: another field on the tab "${placed.tab}" has the same order (${placed.order}).`);
    if (seen.has(placed.fieldId)) reasons.push(`The field "${placed.fieldId}" is refused: it is placed more than once.`);
    seen.add(placed.fieldId);
    if (!tabs.has(placed.tab)) reasons.push(`The field "${placed.fieldId}" is refused: its tab "${placed.tab}" is not one of the screen's tabs.`);
    if (!placed.label || !placed.label.trim()) reasons.push(`The field "${placed.fieldId}" is refused: it has no label.`);
  }
  for (const f of fields) {
    if (f.required && !seen.has(f.id)) reasons.push(`The screen is refused: the required field "${f.id}" is not on it.`);
  }
  const kinds = (list: TemplateField[], inside?: string) => {
    for (const f of list) {
      try { controlFor(f.kind, f.choices?.length ?? 0); } catch (e) { reasons.push(e instanceof Refused ? `${inside ? `In "${inside}", the` : 'The'} field "${f.id}": ${e.reason}` : String(e)); }
      if ((f.kind === 'record' || f.kind === 'list') && !(f.parts && f.parts.length)) reasons.push(`The field "${f.id}" is refused: a ${f.kind === 'record' ? 'record' : 'list'} must say what its parts are.`);
      if ((f.kind === 'one_of' || f.kind === 'several_of') && !(f.choices && f.choices.length)) reasons.push(`The field "${f.id}" is refused: it has no choices.`);
      if (f.parts) kinds(f.parts, f.id);
    }
  };
  kinds(fields);
  for (const [fieldId, words] of Object.entries(wording ?? {})) {
    if (!byId.has(fieldId)) reasons.push(`The project wording for "${fieldId}" is refused: the template does not have that field.`);
    for (const k of Object.keys(words).filter((x) => !WORDING_ALLOWED.includes(x))) reasons.push(`The project wording for "${fieldId}" is refused: it changes "${k}". A project may change labels, help text and help steps, examples and placeholder text only.`);
  }
  return reasons;
}
