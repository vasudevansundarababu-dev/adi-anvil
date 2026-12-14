/**
 * The fixed table from a field's kind to what the screen shows (guidelines 4 and 4a, decided 12 Dec).
 * No layer chooses a widget: the kind decides. A kind that nothing covers is refused, with the reason.
 */
export const FIELD_KINDS = [
  'short_text', 'long_text', 'number', 'date', 'time', 'date_time',
  'one_of', 'several_of', 'yes_no', 'list', 'record', 'document', 'reference',
] as const;
export type FieldKind = (typeof FIELD_KINDS)[number];

export const CONTROLS = [
  'text_box', 'long_text_box', 'number_box', 'date_picker', 'time', 'date_picker_and_time',
  'choice_radio', 'pick_list', 'searchable_pick_list', 'multi_choice', 'searchable_multi_pick', 'yes_no',
  'table_with_row_form', 'grouped_fields', 'document_library', 'pick_from_list',
] as const;
export type ControlName = (typeof CONTROLS)[number];

/** Radio up to 5; pick list for 6 to 10; searchable above 10. Checkboxes up to 10; searchable multi-pick above 10. */
export const RADIO_MAX = 5;
export const PICK_LIST_MAX = 10;
export const CHECKBOX_MAX = 10;

export class Refused extends Error {
  constructor(public readonly reason: string) {
    super(reason);
    this.name = 'Refused';
  }
}

export function controlFor(kind: string, choiceCount = 0): ControlName {
  switch (kind) {
    case 'short_text': return 'text_box';
    case 'long_text': return 'long_text_box';
    case 'number': return 'number_box';
    case 'date': return 'date_picker';
    case 'time': return 'time';
    case 'date_time': return 'date_picker_and_time';
    case 'one_of': return choiceCount <= RADIO_MAX ? 'choice_radio' : choiceCount <= PICK_LIST_MAX ? 'pick_list' : 'searchable_pick_list';
    case 'several_of': return choiceCount <= CHECKBOX_MAX ? 'multi_choice' : 'searchable_multi_pick';
    case 'yes_no': return 'yes_no';
    case 'list': return 'table_with_row_form';
    case 'record': return 'grouped_fields';
    case 'document': return 'document_library';
    case 'reference': return 'pick_from_list';
    default:
      throw new Refused(`The field kind "${kind}" is refused: no standard control covers it. A raw box of JSON or code is never shown to a person.`);
  }
}
