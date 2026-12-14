/**
 * The one theme's values as data, for tests and for anything that cannot read CSS (a PDF, a chart export).
 * theme.css is what screens use; a test keeps the two equal. Values approved by the owner on 12 Dec 2026; a change to any value needs his word.
 */
export const THEME_NAMES = [
  'page', 'panel', 'ink', 'muted', 'line', 'action',
  'good', 'attention', 'problem', 'neutral', 'proposed',
  'series-1', 'series-2', 'series-3', 'series-4', 'series-5', 'series-6', 'series-7', 'series-8',
  'skills',
] as const;
export const HELPER_NAMES = [
  'on-action', 'skills-ink', 'control', 'field', 'focus', 'bar', 'on-bar',
  'bar-rule-from', 'bar-rule-mid', 'bar-rule-to', 'on-heat',
] as const;
export type ThemeName = (typeof THEME_NAMES)[number];
export type HelperName = (typeof HELPER_NAMES)[number];
export type ThemeValues = Record<ThemeName | HelperName, string>;

export const theme: { light: ThemeValues; dark: ThemeValues } = {
  light: {
    page: '#ffffff', panel: '#ffffff', ink: '#0a2170', muted: '#5b6b77', line: '#dde4ec', action: '#8126af',
    good: '#15803d', attention: '#b45309', problem: '#b91c1c', neutral: '#5b6b77', proposed: '#3fac95',
    'series-1': '#257de0', 'series-2': '#f47230', 'series-3': '#00b894', 'series-4': '#f2a600',
    'series-5': '#ee7fac', 'series-6': '#008a17', 'series-7': '#6a4ce2', 'series-8': '#ec4647',
    skills: '#f36402',
    'on-action': '#ffffff', 'skills-ink': '#621600', control: '#8597a3', field: '#f5f7fa', focus: '#2a80d0',
    bar: '#082044', 'on-bar': '#ffffff', 'bar-rule-from': '#5b21b6', 'bar-rule-mid': '#8126af', 'bar-rule-to': '#b77ae8',
    'on-heat': '#ffffff',
  },
  dark: {
    page: '#212227', panel: '#2c2e36', ink: '#e6eaee', muted: '#8a9ca8', line: '#363944', action: '#b87ce9',
    good: '#4ade80', attention: '#fbbf24', problem: '#f87171', neutral: '#8a9ca8', proposed: '#3fac95',
    'series-1': '#338ced', 'series-2': '#e76624', 'series-3': '#00a888', 'series-4': '#d28e05',
    'series-5': '#e24d8b', 'series-6': '#0aac23', 'series-7': '#9887ef', 'series-8': '#eb6263',
    skills: '#f36402',
    'on-action': '#212227', 'skills-ink': '#621600', control: '#3a3d46', field: '#2a2c33', focus: '#5aa3e6',
    bar: '#082044', 'on-bar': '#ffffff', 'bar-rule-from': '#5b21b6', 'bar-rule-mid': '#8126af', 'bar-rule-to': '#b77ae8',
    'on-heat': '#212227',
  },
};

/** The three typefaces: text, headings and the main button, numbers. */
export const typefaces = { text: 'Inter', display: 'Geist', numbers: 'Geist Mono' } as const;

/** WCAG contrast ratio of two #rrggbb colours. */
export function contrast(a: string, b: string): number {
  const lum = (hex: string) => {
    const n = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    const [r, g, bl] = n.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)) as [number, number, number];
    return 0.2126 * r + 0.7152 * g + 0.0722 * bl;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}
