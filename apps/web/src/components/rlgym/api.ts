// RL Gym v2 client: reads view endpoints only; every write sends CSRF and an Idempotency-Key.
export type ApiError = {
  code: string;
  message: string;
  details?: Record<string, unknown>;
  status: number;
};

export class GymApiError extends Error {
  error: ApiError;
  constructor(error: ApiError) {
    super(error.message);
    this.error = error;
  }
}

const MESSAGES: Record<string, string> = {
  NOT_FOUND: 'Not found or no longer available',
  REGISTRY_UNAVAILABLE: "Studio's registry is not answering; try again",
  FORGE_UNAVAILABLE: 'Authoring is not answering; try again',
  TENANT_SCOPE_VIOLATION: 'Not in this workspace',
  UNAUTHENTICATED: 'Sign in required',
};

function csrf() {
  return (
    document.cookie
      .split('; ')
      .find((x) => x.startsWith('anvil_csrf='))
      ?.slice('anvil_csrf='.length) ?? ''
  );
}

// D-079 / "JSON not valid" (26 Nov 2026): an answer that isn't the API's JSON (a proxy's plain-text 500, an empty
// 504, a dropped connection) is a readable NO_ANSWER error, never a raw parse error. For a write it may still have
// finished on the server, so the message says to check before trying again.
const NO_ANSWER = 'NO_ANSWER';

function noAnswer(status: number, write: boolean) {
  return new GymApiError({
    code: NO_ANSWER,
    message: write
      ? `No answer from the server${status ? ` (HTTP ${status})` : ''}. The action may still have finished: reload the page and check before trying again.`
      : `No answer from the server${status ? ` (HTTP ${status})` : ''}; try again.`,
    status,
  });
}

async function parse(res: Response, write = false) {
  const text = await res.text();
  let json: any = {};
  try {
    json = text ? JSON.parse(text) : {};
  } catch {
    throw noAnswer(res.status, write);
  }
  if (!res.ok && !json?.error && !(typeof json?.detail === 'string') && res.status >= 500) {
    throw noAnswer(res.status, write);
  }
  if (!res.ok) {
    const e = json.error ?? {};
    throw new GymApiError({
      code: e.code ?? `HTTP_${res.status}`,
      message:
        MESSAGES[e.code] ??
        e.message ??
        (typeof json.detail === 'string' ? json.detail : res.statusText),
      details: e.details,
      status: res.status,
    });
  }
  return json.data;
}

export function wsBase(ws: string) {
  return `/api/v1/workspaces/${encodeURIComponent(ws)}`;
}

export async function get<T = any>(path: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw noAnswer(0, false);
  }
  return parse(res);
}

// D-079: every write reports busy → done (with its data) or error, so the shell can show progress, confirm with a
// link, or show the server's message. A check that isn't an action (admission check, suggestions) passes quiet.
export type Activity = {
  id: number | string;
  phase: 'busy' | 'done' | 'error';
  method: string;
  path: string;
  data?: any;
  error?: ApiError;
  // D-082 background actions: the job's own label, state (queued/running) and the link to its result.
  label?: string;
  state?: string;
  href?: string | null;
};
const listeners = new Set<(a: Activity) => void>();
export function onActivity(fn: (a: Activity) => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
function report(a: Activity) {
  for (const fn of listeners) {
    try {
      fn(a);
    } catch {
      // a listener never breaks the write
    }
  }
}
let seq = 0;

// After an ambiguous failure (no readable answer) the same request keeps its Idempotency-Key for 15 minutes: a retry
// then gets the stored result if the first attempt finished, instead of doing the work twice (e.g. a second pass).
const pinned = new Map<string, { key: string; until: number }>();
const PIN_MS = 15 * 60 * 1000;

export async function send<T = any>(
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body: unknown,
  key?: string,
  opts: { quiet?: boolean } = {},
): Promise<T> {
  const payload = JSON.stringify(body ?? {});
  const sig = `${method} ${path} ${payload}`;
  const pin = pinned.get(sig);
  const idem = key ?? (pin && pin.until > Date.now() ? pin.key : crypto.randomUUID());
  const id = ++seq;
  if (!opts.quiet) report({ id, phase: 'busy', method, path });
  try {
    let res: Response;
    try {
      res = await fetch(path, {
        method,
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrf(),
          'Idempotency-Key': idem,
        },
        body: payload,
      });
    } catch {
      throw noAnswer(0, true);
    }
    const data = await parse(res, true);
    pinned.delete(sig);
    if (!opts.quiet) report({ id, phase: 'done', method, path, data });
    return data;
  } catch (e) {
    const err =
      e instanceof GymApiError
        ? e
        : new GymApiError({
            code: 'CLIENT_ERROR',
            message: String((e as Error)?.message ?? e),
            status: 0,
          });
    if (err.error.code === NO_ANSWER) pinned.set(sig, { key: idem, until: Date.now() + PIN_MS });
    else pinned.delete(sig);
    if (!opts.quiet) report({ id, phase: 'error', method, path, error: err.error });
    throw err;
  }
}

// D-082: actions that make live calls (re-score, draft re-score, evaluator fix version and known-case tests, Test now,
// key test) run as background jobs. POST /actions answers at once with the job (or the job already open for the same
// action and subject); GET /actions/{id} is followed until done (its result, with a link) or failed (the server's
// message and code). A job is followed once however many buttons or reloads ask for it.
export type ActionKind =
  | 'rescore'
  | 'draft_rescore'
  | 'evaluator_fix'
  | 'evaluator_test'
  | 'system_probe'
  | 'key_test';

const following = new Map<string, Promise<any>>();
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function followAction(ws: string, job: any, opts: { pollMs?: number } = {}): Promise<any> {
  const known = following.get(job.id);
  if (known) return known;
  const pollMs = opts.pollMs ?? 1500;
  const name = `${job.label ?? job.kind} ${job.subject}`;
  const path = `${wsBase(ws)}/actions/${encodeURIComponent(job.id)}`;
  const p = (async () => {
    let state = job.state;
    report({
      id: job.id,
      phase: 'busy',
      method: 'POST',
      path,
      state,
      label: job.already_open ? `${name} (already running; following it)` : name,
    });
    let cur = job;
    let misses = 0;
    while (cur.state === 'queued' || cur.state === 'running') {
      await sleep(pollMs);
      try {
        cur = await get(path);
        misses = 0;
      } catch (e) {
        // No answer or a server error this time (a restart, a dropped database connection, a proxy hiccup): the job
        // itself decides the outcome, so keep following. After many misses in a row, say we lost track (not that
        // the action failed). Anything else (e.g. NOT_FOUND) ends the follow.
        const retry =
          e instanceof GymApiError && (e.error.code === NO_ANSWER || e.error.status >= 500);
        if (!retry) throw e;
        misses += 1;
        if (misses >= 40) {
          const error: ApiError = {
            code: 'LOST_TRACK',
            message: `Lost track of ${name} (the server isn't answering). It may still finish: reload the page to see it.`,
            status: 0,
          };
          report({ id: job.id, phase: 'error', method: 'POST', path, error, label: name });
          throw new GymApiError(error);
        }
        continue;
      }
      if (cur.state !== state && (cur.state === 'queued' || cur.state === 'running')) {
        state = cur.state;
        report({ id: job.id, phase: 'busy', method: 'POST', path, state, label: name });
      }
    }
    if (cur.state === 'done') {
      report({
        id: job.id,
        phase: 'done',
        method: 'POST',
        path,
        data: cur.result,
        href: cur.href,
        label: name,
      });
      return cur.result;
    }
    const error: ApiError = {
      code: cur.error_code ?? 'ACTION_FAILED',
      message: cur.error ?? `${name} failed`,
      status: 0,
    };
    report({ id: job.id, phase: 'error', method: 'POST', path, error, label: name });
    throw new GymApiError(error);
  })();
  following.set(job.id, p);
  p.catch(() => undefined).finally(() => following.delete(job.id));
  return p;
}

export async function startAction(
  ws: string,
  kind: ActionKind,
  subject: string,
  params: Record<string, unknown> = {},
  opts: { pollMs?: number } = {},
): Promise<any> {
  // quiet: the job itself is reported (queued, running, done or failed), not the POST that queues it.
  const job = await send('POST', `${wsBase(ws)}/actions`, { kind, subject, params }, undefined, {
    quiet: true,
  });
  return followAction(ws, job, opts);
}

export function short(versionId?: string | null) {
  return versionId ? versionId.replace('@', ' ') : '—';
}

export function when(value?: string | null) {
  if (!value) return '—';
  const d = new Date(value);
  return d.toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function age(value?: string | null) {
  if (!value) return '';
  const minutes = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 60000));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.round(hours / 24)} days`;
}

// "golden-kyc-openenv@11" → "@11" (the contract is named once, in the rule).
export function at(versionId?: string | null) {
  return versionId ? `@${versionId.split('@').pop()}` : '—';
}

// Environment versions the owner has said not to bind (24 Nov 2026: "Don't bind any project or suite to it [@9]").
// Pickers show them greyed out with this reason; nothing here changes what the RL Gym will bind by rule.
export const HELD_VERSIONS: Record<string, string> = {
  'golden-kyc-openenv@9':
    "Held by the owner (24 Nov 2026): don't bind any project or suite to @9. Its leak fix is partial (D-039: the passport_only shape remains).",
};
