// One build (owner, 3 Dec 2026; Studio v6 §2): a task case's script, as the reviewer reads it on the task page. Two
// forms reach the RL Gym, both kept exactly as Authoring exported them:
// - v1: [{operation_id, call_n, returns}] (the Nth call of an operation answers `returns`);
// - v2: {script_version: 2, clock?: {horizon}, scripts: [{operation, match?, calls: [{reply?, outcome?, then?:
//   [{after: {days?, hours?, minutes?}, outcome, fields?}]}], otherwise?}]} (an outcome that changes as the clock moves).

function plain(v: any): string {
  if (v === null || v === undefined || v === '') return '';
  if (typeof v === 'string') return v;
  return JSON.stringify(v);
}

function returned(got: any): string {
  if (!got || typeof got !== 'object') return plain(got);
  return ['receipt_status', 'status']
    .filter((k) => got[k] !== undefined)
    .map((k) => `${k} ${plain(got[k])}`)
    .join(', ');
}

/** "36 h", "1 d 2 h", "30 min" */
export function duration(after: any): string {
  if (!after || typeof after !== 'object') return plain(after);
  const parts: [string, string][] = [
    ['days', 'd'],
    ['hours', 'h'],
    ['minutes', 'min'],
  ];
  const out = parts
    .filter(([k]) => typeof after[k] === 'number' && after[k] > 0)
    .map(([k, u]) => `${after[k]} ${u}`);
  return out.join(' ') || plain(after);
}

function v2Call(c: any): string {
  if (!c || typeof c !== 'object') return plain(c);
  const first = [c.reply, c.outcome]
    .filter((x) => x !== undefined && x !== null && x !== '')
    .map(plain);
  const head = first.length === 2 ? `${first[0]} → ${first[1]}` : first.join('');
  const later = (Array.isArray(c.then) ? c.then : []).map(
    (t: any) => `then ${plain(t?.outcome)} after ${duration(t?.after)}`,
  );
  return [head, ...later].filter(Boolean).join(', ');
}

/** One line per scripted operation, in order; [] for no script. */
export function scriptLines(script: any): string[] {
  if (Array.isArray(script)) {
    return script.map((s: any) => `${s?.operation_id} call ${s?.call_n} → ${returned(s?.returns)}`);
  }
  if (!script || typeof script !== 'object') return [];
  const steps = Array.isArray(script.scripts) ? script.scripts : [];
  const lines = steps.map((s: any) => {
    const match =
      s?.match && typeof s.match === 'object' && Object.keys(s.match).length
        ? ` ${JSON.stringify(s.match)}`
        : '';
    const calls = (Array.isArray(s?.calls) ? s.calls : []).map(
      (c: any, i: number) => `call ${i + 1}: ${v2Call(c) || 'as the environment answers'}`,
    );
    const otherwise = s?.otherwise !== undefined ? [`otherwise ${plain(s.otherwise)}`] : [];
    return `${s?.operation}${match}: ${[...calls, ...otherwise].join('; ') || 'scripted'}`;
  });
  const horizon = script.clock && typeof script.clock === 'object' && script.clock.horizon;
  return horizon ? [...lines, `clock runs to ${horizon}`] : lines;
}
