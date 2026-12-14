'use client';

import { useRef, useState } from 'react';
import { formatBytes } from '../format';
import { Button, cx, focusRing } from '../ui';
import { describedBy, FieldShell, type FieldProps } from './field-shell';

export interface FileKind {
  /** What a person calls it: "Word", "PDF". */
  name: string;
  /** File endings, with the dot: ".docx". */
  endings: string[];
}
export interface ChosenFile {
  name: string;
  bytes: number;
}

interface Props extends FieldProps {
  kinds: FileKind[];
  maxBytes: number;
  /** The file in place, after choosing. */
  value: ChosenFile | null;
  /** Called with a file that passed the kind and size check. */
  onChoose: (file: File) => void;
  onRemove: () => void;
  /** 0 to 100 while uploading; leave out when not uploading. */
  progress?: number;
}

/** What is allowed, stated before choosing: "Word or PDF, up to 20 MB." */
export function allowedText(kinds: FileKind[], maxBytes: number): string {
  const names = kinds.map((k) => k.name);
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}` : names[0] ?? 'Any file';
  return `${list}, up to ${formatBytes(maxBytes)}.`;
}

/** Why a file is refused, in words, or null when it may be uploaded. Never a silent failure. */
export function refuseFile(file: { name: string; size: number }, kinds: FileKind[], maxBytes: number): string | null {
  const ending = file.name.includes('.') ? file.name.slice(file.name.lastIndexOf('.')).toLowerCase() : '';
  const ok = kinds.some((k) => k.endings.some((e) => e.toLowerCase() === ending));
  if (!ok) return `"${file.name}" was not uploaded: it is not one of the allowed kinds. Allowed: ${allowedText(kinds, maxBytes)}`;
  if (file.size > maxBytes) return `"${file.name}" was not uploaded: it is ${formatBytes(file.size)}, and the most allowed is ${formatBytes(maxBytes)}.`;
  return null;
}

/**
 * File upload: one document. The allowed kinds and size are stated before choosing; progress while uploading; the
 * file name, size and Remove after. On a phone the device offers its files or camera.
 */
export function FileUpload(p: Props) {
  const input = useRef<HTMLInputElement>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const allowId = `${p.id}-allowed`;
  const error = p.error ?? refused ?? undefined;
  const uploading = p.progress !== undefined;
  return (
    <FieldShell {...p} error={error} readOnlyText={p.value ? `${p.value.name}, ${formatBytes(p.value.bytes)}` : ''}>
      <div data-control="file_upload" className="flex flex-col gap-2">
        <p id={allowId} className="font-sans text-sm text-muted">{allowedText(p.kinds, p.maxBytes)}</p>
        {p.value && !uploading ? (
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-sans text-base text-ink sm:text-sm">{p.value.name}, {formatBytes(p.value.bytes)}</span>
            <Button onClick={() => { setRefused(null); p.onRemove(); }}>Remove</Button>
          </div>
        ) : uploading ? (
          <div className="flex flex-col gap-1" role="status">
            <span className="font-sans text-sm text-ink">Uploading, {Math.round(p.progress ?? 0)}% done</span>
            <progress className="h-2 w-full accent-action" max={100} value={p.progress} />
          </div>
        ) : (
          <input
            ref={input}
            id={p.id}
            type="file"
            className={cx('block w-full min-h-11 font-sans text-base text-ink sm:text-sm', focusRing)}
            accept={p.kinds.flatMap((k) => k.endings).join(',')}
            required={p.required}
            disabled={Boolean(p.offReason)}
            aria-invalid={error ? true : undefined}
            aria-describedby={describedBy({ ...p, error }, allowId)}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              const why = refuseFile(file, p.kinds, p.maxBytes);
              setRefused(why);
              if (why) { e.target.value = ''; return; }
              p.onChoose(file);
            }}
          />
        )}
      </div>
    </FieldShell>
  );
}
