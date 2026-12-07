'use client';

// Admin → Evaluators → Plugins tab (D22, D-197 layout): installed verifier plug-in versions, install from a manifest,
// re-test, deprecate, revoke. A version is qualified only when its own known cases pass; Studio lists qualified versions
// for S7 blocks. UI standard 3a: toolbar (search, state filter, the one primary action at the right), the table, then the
// pager under it; the same empty and loading states as the other Evaluators tabs. The calls are unchanged.
import { useEffect, useState } from 'react';
import { GymApiError, send, wsBase } from './api';
import { Badge, Failure, Loading, useData, useGym, useClientList } from './ui';

const PLUGIN_STATES = ['qualified', 'deprecated', 'revoked'] as const;

export default function PluginsPanel() {
  const { ws, me, say } = useGym();
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/evaluators/plugins?all=true`);
  const [manifest, setManifest] = useState('');
  const [installing, setInstalling] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [stateFilter, setStateFilterValue] = useState('');
  const admin = me.profile === 'admin';
  useEffect(() => {
    setStateFilterValue(new URLSearchParams(window.location.search).get('plugins_state') ?? '');
  }, []);
  async function act(path: string, body: object, done: string) {
    setFailure(null);
    try {
      await send('POST', `${wsBase(ws)}${path}`, body);
      say(done);
      reload();
      return true;
    } catch (e) {
      setFailure(e as GymApiError);
      return false;
    }
  }
  const rows = (data?.items ?? []).filter((p: any) => !stateFilter || p.state === stateFilter);
  const list = useClientList<any>(rows, {
    name: 'plugins',
    text: (r) => `${r.id ?? ''} ${r.name ?? ''} ${r.version ?? ''}`,
    alwaysSearch: true,
  });
  const setStateFilter = (v: string) => {
    const p = new URLSearchParams(window.location.search);
    if (v) p.set('plugins_state', v);
    else p.delete('plugins_state');
    p.delete('plugins_page');
    const qs = p.toString();
    window.history.replaceState(
      window.history.state,
      '',
      window.location.pathname + (qs ? `?${qs}` : ''),
    );
    setStateFilterValue(v);
    list.setPage(1);
  };
  return (
    <>
      <div className="toolbar">
        {list.search('Search plug-ins')}
        <label>
          <small>State</small>
          <select
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value)}
            aria-label="Plug-in state"
          >
            <option value="">All</option>
            {PLUGIN_STATES.map((s) => (
              <option key={s} value={s}>
                {s[0].toUpperCase() + s.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <button
          className="primary"
          disabled={!admin}
          title={admin ? undefined : 'Only an Admin can install a plug-in version'}
          aria-expanded={installing}
          onClick={() => setInstalling(!installing)}
        >
          Install plug-in version…
        </button>
      </div>
      {!admin && (
        <small>Only an Admin can install, re-test, deprecate or revoke a plug-in version.</small>
      )}
      {admin && installing && (
        <section className="card">
          <label>
            Paste the plug-in&apos;s adi.verifier-plugin.v1 manifest. Its image must already be in
            local Docker.
            <textarea rows={4} value={manifest} onChange={(e) => setManifest(e.target.value)} />
          </label>
          <div className="row">
            <button
              disabled={!manifest.trim()}
              onClick={async () => {
                let parsed: object;
                try {
                  parsed = JSON.parse(manifest);
                } catch {
                  say('The manifest is not valid JSON.');
                  return;
                }
                if (
                  await act(
                    '/evaluators/plugins',
                    { manifest: parsed },
                    'Plug-in installed and tested.',
                  )
                ) {
                  setManifest('');
                  setInstalling(false);
                }
              }}
            >
              Install and test
            </button>
            <button onClick={() => setInstalling(false)}>Cancel</button>
          </div>
        </section>
      )}
      <small>
        Each plug-in runs in its own sandbox image with no network, a read-only file system and
        limits. A version is qualified when its known cases give their expected verdicts.
      </small>
      <Loading data={data} error={error}>
        {() => (
          <>
            {list.visible.length === 0 ? (
              list.q || stateFilter ? (
                <p className="wait">
                  {list.q ? <>No matches for &lsquo;{list.q}&rsquo;.</> : 'Nothing in this state.'}{' '}
                  <button
                    className="link"
                    onClick={() => (list.q ? list.setSearch('') : setStateFilter(''))}
                  >
                    {list.q ? 'Clear search' : 'Clear filter'}
                  </button>
                </p>
              ) : (
                <p className="wait">
                  No plug-in versions yet. An Admin installs one with Install plug-in version.
                </p>
              )
            ) : (
              <div className="table-wrap">
                <table className="blocks">
                  <thead>
                    <tr>
                      <th>Plug-in</th>
                      <th>Version</th>
                      <th>Upstream</th>
                      <th>Image</th>
                      <th>Known cases</th>
                      <th>State</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.visible.map((p: any) => (
                      <tr key={`${p.id}-${p.version}`}>
                        <td>
                          {p.name} <code>{p.id}</code>
                        </td>
                        <td>{p.version}</td>
                        <td>{p.upstream ? `${p.upstream.package} ${p.upstream.version}` : '—'}</td>
                        <td>
                          <code>{String(p.image).slice(0, 19)}…</code>
                        </td>
                        <td>
                          {(p.known_case_results ?? [])
                            .map((k: any) => `${k.name}: ${k.result}`)
                            .join(' · ')}
                        </td>
                        <td>
                          <Badge
                            state={
                              p.state === 'qualified'
                                ? 'ready'
                                : p.state === 'revoked'
                                  ? 'failed'
                                  : 'deprecated'
                            }
                            label={p.state}
                          />
                        </td>
                        <td>
                          {admin && p.state !== 'revoked' && (
                            <span className="row">
                              <button
                                onClick={() =>
                                  act(
                                    `/evaluators/plugins/${p.id}/${p.version}/test`,
                                    {},
                                    `${p.id} ${p.version} tested.`,
                                  )
                                }
                              >
                                Re-test
                              </button>
                              {(['deprecate', 'revoke'] as const).map((a) => (
                                <button
                                  key={a}
                                  onClick={() => {
                                    const reason = window.prompt(
                                      `Reason to ${a} ${p.id} ${p.version}`,
                                    );
                                    if (reason)
                                      act(
                                        `/evaluators/plugins/${p.id}/${p.version}/${a}`,
                                        { reason },
                                        `${p.id} ${p.version}: ${a}d.`,
                                      );
                                  }}
                                >
                                  {a === 'deprecate' ? 'Deprecate' : 'Revoke'}
                                </button>
                              ))}
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {list.pager}
          </>
        )}
      </Loading>
      <Failure error={failure} />
    </>
  );
}
