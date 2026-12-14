/** Made-up, neutral content for the sample page. It names no use case, no template and no organisation. */
import type { ChartSpec, Existing, LibraryDocument, MenuItem, Notification, Row, ScreenDefinition, Skill, TemplateField } from '../src';

export const PRODUCTS = {
  studio: { name: 'Studio', role: 'Studio Admin', skills: true, help: false, menu: ['Templates', 'Environments', 'Skill runs', 'Human review', 'Admin'] },
  authoring: { name: 'Authoring', role: 'Admin', skills: true, help: false, menu: ['Home', 'Projects', 'Templates', 'People'] },
  rlgym: { name: 'RL Gym', role: 'RL Admin', skills: true, help: false, menu: ['Home', 'Projects', 'Runs', 'Admin'] },
  sme: { name: 'SME app', role: 'SME', skills: false, help: true, menu: ['My tasks', 'My reviews', 'Help'] },
} as const;
export type ProductKey = keyof typeof PRODUCTS;

export const menuFor = (key: ProductKey): MenuItem[] => PRODUCTS[key].menu.map((label, i) => ({ label, href: `#${label.toLowerCase().replace(/\s+/g, '-')}`, current: i === 0 }));

export const NOTIFICATIONS: Notification[] = [
  { id: 'n1', text: 'Example task 4 was assigned to you', href: '#', at: '2026-12-12T09:10:00Z', when: '12 Dec 2026, 14:40 Asia/Kolkata' },
  { id: 'n2', text: 'Example project 2 is ready to confirm', href: '#', at: '2026-12-12T11:30:00Z', when: '12 Dec 2026, 17:00 Asia/Kolkata' },
];

export const SKILLS: Skill[] = [
  { id: 'skill-a', name: 'Example skill A', what: 'Sets up something from a document you give it.' },
  { id: 'skill-b', name: 'Example skill B', what: 'Checks something and lists what is missing.' },
  { id: 'skill-c', name: 'Example skill C', what: 'Prepares something for a person to approve.' },
];

const few = (n: number) => Array.from({ length: n }, (_, i) => ({ value: `option-${i + 1}`, label: `Option ${i + 1}` }));
export const CHOICES_3 = few(3);
export const CHOICES_4 = few(4);
export const CHOICES_7 = few(7);
export const CHOICES_14 = few(14);

export const ROWS: Row[] = Array.from({ length: 34 }, (_, i) => ({
  id: `row-${i + 1}`,
  values: { name: `Example item ${i + 1}`, group: ['Group A', 'Group B', 'Group C'][i % 3]!, count: (i * 7) % 23, state: i % 5 === 0 ? 'Needs approval' : 'Complete' },
}));

export const DOCUMENTS: LibraryDocument[] = [
  { id: 'd1', name: 'Example procedure', version: '3', state: 'approved', who: 'Example Admin', when: '10 Dec 2026' },
  { id: 'd2', name: 'Example procedure', version: '2', state: 'superseded', who: 'Example Admin', when: '02 Dec 2026' },
  { id: 'd3', name: 'Example reference list', version: '1', state: 'uploaded', who: 'Example PM', when: '11 Dec 2026' },
  { id: 'd4', name: 'Example scan', version: '1', state: 'refused', refusedWhy: 'it is a picture, and only Word or PDF is accepted', who: 'Example PM', when: '11 Dec 2026' },
  { id: 'd5', name: 'Example notes', version: '1', state: 'uploading', progress: 40, who: 'Example PM', when: '12 Dec 2026' },
];

export const EXISTING: Existing[] = Array.from({ length: 12 }, (_, i) => ({ id: `thing-${i + 1}`, name: `Example thing ${i + 1}`, version: String((i % 3) + 1) }));

const three = ['Example A', 'Example B', 'Example C'];
export const CHARTS: ChartSpec[] = [
  { kind: 'bars', title: 'Items finished, by group', data: { rows: ['Group one', 'Group two', 'Group three'], series: three.map((name, i) => ({ name, values: [62 + i * 9, 48 + i * 11, 71 - i * 6] })), unit: '%', from: 0, to: 100 } },
  { kind: 'dot_plot', title: 'Share correct on each part, by example', data: { rows: ['Part one', 'Part two', 'Part three', 'Part four', 'Part five'], series: three.map((name, i) => ({ name, values: [70 + i * 8, 64 + i * 5, 88 - i * 7, 59 + i * 12, 77 + i * 3] })), unit: '%', from: 50, to: 100 } },
  { kind: 'scatter', title: 'Share finished against time taken', data: { points: three.map((name, i) => ({ name, x: 12 + i * 9, y: 61 + i * 11 })), xLabel: 'Minutes for each item', yLabel: 'Share finished', yUnit: '%' } },
  { kind: 'stacked_bar', title: 'How each example\'s 24 items ended', data: { rows: three, series: [{ name: 'Finished', values: [15, 18, 20] }, { name: 'Stopped early', values: [6, 4, 3] }, { name: 'Not started', values: [3, 2, 1] }], to: 24 } },
  { kind: 'heat_map', title: 'Share correct, part by group', data: { rows: ['Part one', 'Part two', 'Part three', 'Part four'], columns: ['Group one', 'Group two', 'Group three', 'Group four'], values: [[62, 74, 81, 96], [55, 68, null, 90], [71, 79, 88, 93], [48, 66, 72, 85]], unit: '%', from: 40, to: 100 } },
];

/** A made-up template's fields, one of every kind, and a made-up screen definition that places them. */
export const FIELDS: TemplateField[] = [
  { id: 'title', kind: 'short_text', required: true, limit: 80 },
  { id: 'summary', kind: 'long_text', required: true, limit: 400 },
  { id: 'amount', kind: 'number', required: true, unit: 'units', min: 1, max: 5000 },
  { id: 'starts', kind: 'date', required: true, earliest: '2026-01-01', latest: '2027-12-31' },
  { id: 'opens', kind: 'time' },
  { id: 'level', kind: 'one_of', required: true, choices: CHOICES_3 },
  { id: 'area', kind: 'one_of', choices: CHOICES_7 },
  { id: 'place', kind: 'one_of', choices: CHOICES_14 },
  { id: 'covers', kind: 'several_of', choices: CHOICES_7 },
  { id: 'tags', kind: 'several_of', choices: CHOICES_14 },
  { id: 'checked', kind: 'yes_no' },
  { id: 'contact', kind: 'record', parts: [{ id: 'role', kind: 'short_text', required: true }, { id: 'hours', kind: 'number', unit: 'hours' }] },
  { id: 'steps', kind: 'list', required: true, parts: [{ id: 'step', kind: 'short_text', required: true }, { id: 'needs', kind: 'one_of', choices: CHOICES_3 }, { id: 'reviewed', kind: 'yes_no' }] },
  { id: 'papers', kind: 'document' },
  { id: 'based_on', kind: 'reference', required: true },
];

export const DEFINITION: ScreenDefinition = {
  template: { key: 'example-template', version: 2 },
  screen: 'sme_task',
  version: 3,
  isDefault: false,
  approved: { by: 'Example Admin', at: '2026-12-12T09:00:00Z' },
  title: 'Example task',
  tabs: [
    { id: 'read', label: 'Read first', line: 'Read this first. Nothing to enter on this tab.', group: 'Understand' },
    { id: 'basics', label: 'Basics', line: 'Say what this piece of work is.', group: 'Author' },
    { id: 'choices', label: 'Choices', line: 'Choose what applies.', group: 'Author' },
    { id: 'steps', label: 'Steps', line: 'Enter each step in the order it is done.', group: 'Author' },
    { id: 'papers', label: 'Papers', line: 'Add the documents this work relies on.', group: 'Author' },
  ],
  fields: [
    { fieldId: 'title', tab: 'basics', order: 1, label: 'Title', help: 'A few words a colleague would recognise.', examples: ['Example title'] },
    { fieldId: 'summary', tab: 'basics', order: 2, label: 'Summary', help: 'What is done, in two or three sentences.' },
    { fieldId: 'amount', tab: 'basics', order: 3, label: 'Amount', help: 'How many are handled in one go.' },
    { fieldId: 'starts', tab: 'basics', order: 4, label: 'Starts on' },
    { fieldId: 'opens', tab: 'basics', order: 5, label: 'Opens at', help: 'The time work begins each day.' },
    { fieldId: 'contact', tab: 'basics', order: 6, label: 'Who to ask', help: 'The role, not a person\'s name.', parts: { role: { label: 'Role' }, hours: { label: 'Hours available each week' } } },
    { fieldId: 'based_on', tab: 'basics', order: 7, label: 'Based on', help: 'Pick the thing this work is based on.' },
    { fieldId: 'level', tab: 'choices', order: 1, label: 'Level', help: 'Choose one.' },
    { fieldId: 'area', tab: 'choices', order: 2, label: 'Area' },
    { fieldId: 'place', tab: 'choices', order: 3, label: 'Place', help: 'Type to search.' },
    { fieldId: 'covers', tab: 'choices', order: 4, label: 'Covers', help: 'Tick all that apply.' },
    { fieldId: 'tags', tab: 'choices', order: 5, label: 'Tags', help: 'Type to search. Choose as many as apply.' },
    { fieldId: 'checked', tab: 'choices', order: 6, label: 'I have read the reference material' },
    { fieldId: 'steps', tab: 'steps', order: 1, label: 'Steps', help: 'One action in each step, starting with a verb.', parts: { step: { label: 'Step', help: 'One action, starting with a verb.' }, needs: { label: 'Needs first' }, reviewed: { label: 'A person reviews this step first' } } },
    { fieldId: 'papers', tab: 'papers', order: 1, label: 'Papers', help: 'Word or PDF only.' },
  ],
};
