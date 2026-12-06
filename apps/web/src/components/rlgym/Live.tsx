'use client';

// Admin → Live approvals: the owner's written permission for one provider and model, with caps and verified prices.
// Nothing here calls a model; live calls also need ANVIL_LIVE_PROVIDERS_ENABLED=true and a key in the allowlist.
import { useState } from 'react';
import { GymApiError, get, send, when, wsBase } from './api';
import { Badge, Failure, Loading, Pager, Search, useData, useGym, useListQuery } from './ui';

const PROVIDERS = [
  'anthropic',
  'openai',
  'google',
  'vertex',
  'huggingface',
  'together',
  'fireworks',
  'groq',
  'openrouter',
];
const USES = ['agent', 'judge', 'generator', 'probe', 'key_test'];

export default function LiveApprovals() {
  const { ws, me, say } = useGym();
  // B: search (id, provider, model, state), a state filter and the page kept in the URL; 25 per page.
  const lq = useListQuery(['state']);
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/live/approvals?${lq.params}`);
  const [form, setForm] = useState<any>({
    provider: 'anthropic',
    model_id: '',
    hf_revision: '',
    uses: ['agent'],
    per_run_cap_usd: '',
    total_cap_usd: '',
    price_in_per_mtok_usd: '',
    price_out_per_mtok_usd: '',
    // Optional (prompt caching and prompt tiers): empty is not recorded.
    price_cache_write_per_mtok_usd: '',
    price_cache_read_per_mtok_usd: '',
    tier_threshold_tokens: '',
    price_in_above_per_mtok_usd: '',
    price_out_above_per_mtok_usd: '',
    price_cache_write_above_per_mtok_usd: '',
    price_cache_read_above_per_mtok_usd: '',
    // A dedicated endpoint billed per hour (Hugging Face Inference Endpoint): metered by wall time.
    price_per_hour_usd: '',
    prices_note: '',
    expires_at: '',
  });
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const admin = me.profile === 'admin';
  // Owner, 26 Nov: choosing a model fills provider, exact id, revision, uses and prices from the RL Gym's dated,
  // sourced price table (empty with "verify price" when it has no verified source). Suggestions only: the owner
  // checks them, fills "Where and when you verified the prices", and records the approval.
  const models = useData<any>(admin ? `${wsBase(ws)}/systems` : null);
  const [suggested, setSuggested] = useState<any>(null);
  async function fillFrom(systemId: string) {
    const m = (models.data?.items ?? []).find((x: any) => x.system_id === systemId);
    if (!m?.latest) return;
    setFailure(null);
    try {
      const d = await get<any>(
        `${wsBase(ws)}/live/approval-defaults?provider=${encodeURIComponent(m.latest.provider)}&model_id=${encodeURIComponent(m.latest.model_id)}`,
      );
      const blank = Object.fromEntries(
        Object.keys(form)
          .filter((k) => k.startsWith('price_') || k === 'tier_threshold_tokens')
          .map((k) => [k, '']),
      );
      setForm({
        ...form,
        ...blank,
        provider: d.provider,
        model_id: d.model_id,
        hf_revision: m.latest.hf_revision ?? '',
        uses: d.uses,
        ...Object.fromEntries(Object.entries(d.prices).map(([k, v]) => [k, String(v)])),
      });
      setSuggested({ ...d, model: `${m.name} v${m.latest.version}` });
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  const set = (k: string) => (e: { target: { value: string } }) =>
    setForm({ ...form, [k]: e.target.value });
  return (
    <Loading data={data} error={error}>
      {() =>
        data && (
          <>
            <p>
              A live approval names the exact provider and model, what it may be used for, a per-run
              cap and a total cap, and the prices you verified. A live run is refused without one,
              or when its estimate is over a cap, and it stops at its cap. The person who records an
              approval cannot also start the live run.{' '}
              <Badge
                state={data.live_enabled ? 'ready' : 'draft'}
                label={
                  data.live_enabled ? 'Live calls enabled locally' : 'Live calls disabled locally'
                }
              />
            </p>
            <div className="toolbar">
              <Search
                value={lq.q}
                onChange={(v) => lq.set('q', v)}
                placeholder="Search approvals"
              />
              <label>
                <small>State</small>
                <select
                  value={lq.get('state')}
                  onChange={(e) => lq.set('state', e.target.value)}
                  aria-label="Approval state"
                >
                  <option value="">All</option>
                  <option value="active">Active</option>
                  <option value="revoked">Revoked</option>
                  <option value="expired">Expired</option>
                </select>
              </label>
            </div>
            <table className="blocks">
              <thead>
                <tr>
                  <th>Approval</th>
                  <th>Provider · model</th>
                  <th>Uses</th>
                  <th>Caps (run · total)</th>
                  <th>Spent · left</th>
                  <th>Prices / Mtok (in · out)</th>
                  <th>Approved by · expires</th>
                  <th>State</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.items.map((a: any) => (
                  <tr key={a.id}>
                    <td>
                      <code>{a.id}</code>
                    </td>
                    <td>
                      {a.provider} · <code>{a.model_id}</code>
                      {a.hf_revision && <small> @{a.hf_revision.slice(0, 12)}</small>}
                    </td>
                    <td>{a.uses.join(', ')}</td>
                    <td>
                      ${Number(a.per_run_cap_usd)} · ${Number(a.total_cap_usd)}
                    </td>
                    <td>
                      ${Number(a.spent_usd).toFixed(4)} · ${Number(a.remaining_usd).toFixed(4)}
                    </td>
                    <td>
                      ${Number(a.price_in_per_mtok_usd)} · ${Number(a.price_out_per_mtok_usd)}
                      {a.price_cache_read_per_mtok_usd != null && (
                        <small>
                          {' '}
                          cache write ${Number(a.price_cache_write_per_mtok_usd ?? 0)} · read $
                          {Number(a.price_cache_read_per_mtok_usd)}
                        </small>
                      )}
                      {a.price_per_hour_usd != null && (
                        <small>
                          {' '}
                          · ${Number(a.price_per_hour_usd)} / hour (metered by wall time)
                        </small>
                      )}
                      {a.tier_threshold_tokens != null && (
                        <small>
                          {' '}
                          above {Number(a.tier_threshold_tokens).toLocaleString()} prompt tokens: $
                          {Number(a.price_in_above_per_mtok_usd)} · $
                          {Number(a.price_out_above_per_mtok_usd)}
                          {a.price_cache_read_above_per_mtok_usd != null &&
                            ` · cache write $${Number(a.price_cache_write_above_per_mtok_usd ?? 0)} · read $${Number(a.price_cache_read_above_per_mtok_usd)}`}
                        </small>
                      )}
                      <small>{a.prices_note}</small>
                    </td>
                    <td>
                      {a.approved_by} · {when(a.expires_at)}
                    </td>
                    <td>
                      <Badge
                        state={a.state === 'active' ? 'ready' : 'deprecated'}
                        label={a.state}
                      />
                    </td>
                    <td>
                      {admin && a.state === 'active' && (
                        <button
                          onClick={async () => {
                            const reason = window.prompt('Reason for revoking');
                            if (!reason) return;
                            try {
                              await send('POST', `${wsBase(ws)}/live/approvals/${a.id}/revoke`, {
                                reason,
                              });
                              say(`Approval ${a.id} revoked.`);
                              reload();
                            } catch (e) {
                              setFailure(e as GymApiError);
                            }
                          }}
                        >
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {data.items.length === 0 && (
              <small>No live approvals. Runs use the controlled mock.</small>
            )}
            <Pager page={data.page} onPage={lq.setPage} />
            {admin && (
              <section className="card">
                <h4>Record a live approval</h4>
                <label>
                  Fill from a model (suggestions; check before recording)
                  <select value="" onChange={(e) => e.target.value && fillFrom(e.target.value)}>
                    <option value="">Choose a model…</option>
                    {(models.data?.items ?? [])
                      .filter((m: any) => m.latest && m.latest.provider !== 'mock')
                      .map((m: any) => (
                        <option key={m.system_id} value={m.system_id}>
                          {m.name} (v{m.latest.version}, {m.latest.provider})
                        </option>
                      ))}
                  </select>
                </label>
                {suggested && (
                  <p className="banner" role="note">
                    Filled from {suggested.model}.{' '}
                    {suggested.source
                      ? `Prices from ${suggested.source.where}, read ${suggested.source.read_on}; verify them on ${suggested.source.url} and say where and when below.`
                      : `${suggested.note ?? 'Verify price.'}`}
                  </p>
                )}
                <div className="row">
                  <label>
                    Provider
                    <select value={form.provider} onChange={set('provider')}>
                      {PROVIDERS.map((p) => (
                        <option key={p}>{p}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Exact model id
                    <input value={form.model_id} onChange={set('model_id')} />
                  </label>
                  {form.provider === 'huggingface' && (
                    <label>
                      Revision (40 hex)
                      <input value={form.hf_revision} onChange={set('hf_revision')} />
                    </label>
                  )}
                </div>
                <div className="row">
                  {USES.map((u) => (
                    <label key={u}>
                      <input
                        type="checkbox"
                        checked={form.uses.includes(u)}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            uses: e.target.checked
                              ? [...form.uses, u]
                              : form.uses.filter((x: string) => x !== u),
                          })
                        }
                      />{' '}
                      {u}
                    </label>
                  ))}
                </div>
                <div className="row">
                  <label>
                    Per-run cap (USD)
                    <input value={form.per_run_cap_usd} onChange={set('per_run_cap_usd')} />
                  </label>
                  <label>
                    Total cap (USD)
                    <input value={form.total_cap_usd} onChange={set('total_cap_usd')} />
                  </label>
                  <label>
                    Input price per million tokens (USD)
                    <input
                      value={form.price_in_per_mtok_usd}
                      onChange={set('price_in_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Output price per million tokens (USD)
                    <input
                      value={form.price_out_per_mtok_usd}
                      onChange={set('price_out_per_mtok_usd')}
                    />
                  </label>
                </div>
                <p>
                  <small>
                    Optional. Prompt caching: what a cached token costs to write and to read.
                    Without them a cached token is counted at the input price (a write at
                    1.25&times;). Prompt tiers: a model priced higher once a call&rsquo;s prompt is
                    over a size (Haiku 5.5: 100,000 tokens) has a threshold and the prices above it.
                  </small>
                </p>
                <div className="row">
                  <label>
                    Hourly price (USD per hour)
                    <input value={form.price_per_hour_usd} onChange={set('price_per_hour_usd')} />
                    <small>
                      For a model billed by the hour (Hugging Face Inference Endpoint). We count the
                      time from start-up to the run&rsquo;s last call, with no gaps, plus 15 minutes
                      of idle time at the end. Set the token prices to 0.
                    </small>
                  </label>
                </div>
                <div className="row">
                  <label>
                    Cache write price per million tokens (USD)
                    <input
                      value={form.price_cache_write_per_mtok_usd}
                      onChange={set('price_cache_write_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Cache read price per million tokens (USD)
                    <input
                      value={form.price_cache_read_per_mtok_usd}
                      onChange={set('price_cache_read_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Tier threshold (prompt tokens)
                    <input
                      type="number"
                      min={1}
                      value={form.tier_threshold_tokens}
                      onChange={set('tier_threshold_tokens')}
                    />
                  </label>
                </div>
                <div className="row">
                  <label>
                    Input price above the threshold
                    <input
                      value={form.price_in_above_per_mtok_usd}
                      onChange={set('price_in_above_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Output price above the threshold
                    <input
                      value={form.price_out_above_per_mtok_usd}
                      onChange={set('price_out_above_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Cache write price above the threshold
                    <input
                      value={form.price_cache_write_above_per_mtok_usd}
                      onChange={set('price_cache_write_above_per_mtok_usd')}
                    />
                  </label>
                  <label>
                    Cache read price above the threshold
                    <input
                      value={form.price_cache_read_above_per_mtok_usd}
                      onChange={set('price_cache_read_above_per_mtok_usd')}
                    />
                  </label>
                </div>
                <label>
                  Where and when you verified the prices
                  <input value={form.prices_note} onChange={set('prices_note')} />
                </label>
                <label>
                  Expires (within 31 days)
                  <input
                    type="datetime-local"
                    value={form.expires_at}
                    onChange={set('expires_at')}
                  />
                </label>
                <button
                  className="primary"
                  disabled={!form.model_id || !form.prices_note || !form.expires_at}
                  onClick={async () => {
                    setFailure(null);
                    try {
                      const out = await send('POST', `${wsBase(ws)}/live/approvals`, {
                        ...form,
                        hf_revision: form.provider === 'huggingface' ? form.hf_revision : undefined,
                        tier_threshold_tokens:
                          String(form.tier_threshold_tokens).trim() === ''
                            ? undefined
                            : Number(form.tier_threshold_tokens),
                        expires_at: new Date(form.expires_at).toISOString(),
                      });
                      say(`Live approval ${out.id} recorded.`);
                      reload();
                    } catch (e) {
                      setFailure(e as GymApiError);
                    }
                  }}
                >
                  Record approval
                </button>
                <Failure error={failure} />
              </section>
            )}
          </>
        )
      }
    </Loading>
  );
}
