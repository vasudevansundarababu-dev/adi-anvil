'use client';

import { SearchablePickList } from '../controls/searchable';
import type { FieldProps } from '../controls/field-shell';

export interface Existing {
  id: string;
  name: string;
  version?: string;
}

interface Props extends FieldProps {
  /** The things that already exist and may be picked. */
  items: Existing[];
  value: string;
  onChange: (id: string) => void;
}

/** The name and version a person sees for each item. */
export const existingLabel = (item: Existing) => (item.version ? `${item.name} · version ${item.version}` : item.name);

/** 5.5 Pick from a list. For choosing something that already exists: a searchable list showing name and version. Never a free-text box. */
export function PickFromList({ items, value, onChange, ...field }: Props) {
  return (
    <div data-widget="pick-from-list">
      <SearchablePickList {...field} choices={items.map((i) => ({ value: i.id, label: existingLabel(i) }))} value={value ? [value] : []} onChange={(v) => onChange(v[0] ?? '')} />
    </div>
  );
}
