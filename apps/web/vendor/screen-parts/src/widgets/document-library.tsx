'use client';

import type { ReactNode } from 'react';
import { StatusPill, type StatusLook } from './status-pill';
import { Table } from './table';
import { SidePanel } from './table-with-row-form';
import type { Column, Row } from './table-logic';

/** 5.4 Document library. For uploaded documents: the Table, with Upload, version, status, who and when, and Approve where the flow has one. */
export const DOCUMENT_STATES = ['uploading', 'uploaded', 'refused', 'superseded', 'approved'] as const;
export type DocumentState = (typeof DOCUMENT_STATES)[number];

export interface LibraryDocument {
  id: string;
  name: string;
  version: string;
  state: DocumentState;
  /** 0 to 100, while uploading. */
  progress?: number;
  /** Why it was refused. Always given for a refused document. */
  refusedWhy?: string;
  who: string;
  /** Already in the one date format. */
  when: string;
}

const LOOK: Record<DocumentState, StatusLook> = { uploading: 'attention', uploaded: 'good', refused: 'problem', superseded: 'neutral', approved: 'good' };

/** The state in one or two words, for the pill. */
export function documentStatePill(d: LibraryDocument): string {
  if (d.state === 'uploading') return `Uploading, ${Math.round(d.progress ?? 0)}%`;
  return d.state.charAt(0).toUpperCase() + d.state.slice(1);
}

/** The state in full, with the reason for a refusal. This is what is searched. */
export function documentStateText(d: LibraryDocument): string {
  if (d.state === 'uploading') return `Uploading, ${Math.round(d.progress ?? 0)}%`;
  if (d.state === 'refused') return `Refused: ${d.refusedWhy ?? 'the reason was not given'}`;
  return d.state.charAt(0).toUpperCase() + d.state.slice(1);
}

const COLUMNS: Column[] = [
  { id: 'name', label: 'Document', searchable: true, sortable: true },
  { id: 'version', label: 'Version', sortable: true },
  { id: 'state', label: 'Status', searchable: true, sortable: true },
  { id: 'who', label: 'Who', searchable: true, sortable: true },
  { id: 'when', label: 'When' },
];

interface Props {
  title: string;
  documents: LibraryDocument[];
  emptyText: string;
  onUploadOpen: () => void;
  /** The upload form (the File upload control), shown in the side panel while open. */
  uploadForm?: ReactNode;
  onUploadClose?: () => void;
  /** Given only where the flow has an approval. */
  onApprove?: (id: string) => void;
  /** The title is said by the field's own label just above. */
  titleHidden?: boolean;
  /** When the field cannot be used: no Upload or Approve. */
  off?: boolean;
}

export function DocumentLibrary(p: Props) {
  const rows: Row[] = p.documents.map((d) => ({ id: d.id, values: { name: d.name, version: d.version, state: documentStateText(d), who: d.who, when: d.when } }));
  const byId = new Map(p.documents.map((d) => [d.id, d]));
  return (
    <div data-widget="document-library" className="flex w-full min-w-0 flex-col items-start gap-4 sm:flex-row">
      <div className="w-full min-w-0 sm:flex-1">
        <Table
          title={p.title}
          titleHidden={p.titleHidden}
          columns={COLUMNS}
          rows={rows}
          emptyText={p.emptyText}
          mainAction={p.off ? undefined : { label: 'Upload', onAction: p.onUploadOpen }}
          rowActions={p.onApprove && !p.off ? [{ label: 'Approve', onAction: (r) => p.onApprove?.(r.id) }] : undefined}
          draw={(row, column) => {
            const d = byId.get(row.id);
            if (column.id !== 'state' || !d) return undefined;
            return (
              <span className="inline-flex flex-col items-end gap-1 sm:items-start">
                <StatusPill look={LOOK[d.state]}>{documentStatePill(d)}</StatusPill>
                {d.state === 'refused' ? <span data-refused-why className="font-sans text-sm text-ink">{d.refusedWhy ?? 'The reason was not given.'}</span> : null}
              </span>
            );
          }}
        />
      </div>
      {p.uploadForm ? <SidePanel title="Upload a document" onClose={p.onUploadClose ?? (() => undefined)}>{p.uploadForm}</SidePanel> : null}
    </div>
  );
}
