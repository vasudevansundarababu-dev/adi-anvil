'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { GymApiError, get, send, startAction, when, wsBase } from './api';
import {
  Badge,
  Failure,
  Hash,
  Loading,
  Pager,
  Search,
  Tabs,
  useData,
  useGym,
  useListQuery,
  useClientList,
} from './ui';
import { PageHelp } from './help';
import { hostedServing, numberProblem } from './modelForm';

const STATUS_TONE: Record<string, string> = {
  Ready: 'ready',
  'Not tested in 24 h': 'requested',
  Unreachable: 'failed',
  'Setup pending': 'registered',
  Disabled: 'revoked',
  'Live calls disabled': 'deprecated',
  // D-075: live calls are on, but nothing was sent (no approval allows a probe, or its cap is reached).
  'Not probed: no approval allows a probe': 'requested',
  "Not probed: the approval's cap is reached": 'requested',
};

const PROVIDER_LABEL: Record<string, string> = {
  huggingface: 'Hugging Face',
  openai: 'OpenAI',
  google: 'Google (Gemini API)',
  anthropic: 'Anthropic',
  mistral: 'Mistral',
  vertex: 'Gemini on Vertex AI',
  mock: 'Controlled mock (local)',
  together: 'Together (hosted API)',
  fireworks: 'Fireworks (hosted API)',
  groq: 'Groq (hosted API)',
  openrouter: 'OpenRouter (hosted API)',
};

export function Models({ parts }: { parts: string[] }) {
  const sub = parts[0] ?? 'frontier';
  if (parts[0] === 'model' && parts[1])
    return (
      <>
        <PageHelp page="admin-models" />
        <ModelPage id={parts[1]} />
      </>
    );
  return (
    <>
      <PageHelp page={sub === 'sets' ? 'admin-model-sets' : 'admin-models'} />
      <Tabs
        current={sub}
        items={[
          { key: 'open', label: 'Open weight (Hugging Face)', href: '/gym/admin/models/open' },
          {
            key: 'frontier',
            label: 'Frontier (closed weight)',
            href: '/gym/admin/models/frontier',
          },
          { key: 'fine-tuned', label: 'ADI fine-tuned', href: '/gym/admin/models/fine-tuned' },
          { key: 'sets', label: 'Model sets', href: '/gym/admin/models/sets' },
        ]}
      />
      {sub === 'fine-tuned' && (
        <p>Fine-tuned models provided by ADI will appear here. Coming later.</p>
      )}
      {sub === 'sets' && <ModelSets />}
      {(sub === 'open' || sub === 'frontier') && (
        <ModelList kind={sub === 'open' ? 'open_weight' : 'frontier'} />
      )}
    </>
  );
}

function ModelList({ kind }: { kind: 'open_weight' | 'frontier' }) {
  const { ws, say } = useGym();
  // B: search, status filter and page kept in the URL; 25 per page.
  const lq = useListQuery(['status']);
  const status = lq.get('status');
  const [form, setForm] = useState<any>(null);
  const list = useData<any>(`${wsBase(ws)}/systems?kind=${kind}&${lq.params}`);
  return (
    <>
      <div className="toolbar">
        <Search value={lq.q} onChange={(v) => lq.set('q', v)} placeholder="Search models" />
        <label>
          <small>Status</small>
          <select
            value={status}
            onChange={(e) => lq.set('status', e.target.value)}
            aria-label="Model status"
          >
            <option value="">All</option>
            {Object.keys(STATUS_TONE).map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
        <button className="primary" onClick={() => setForm({ kind })}>
          New model
        </button>
      </div>
      {list.data && !list.data.live_enabled && (
        <small>
          Live provider calls are off locally. Models on a real provider are recorded and show “Live
          calls disabled”; only the controlled mock answers probes.
        </small>
      )}
      <Loading data={list.data} error={list.error}>
        {() => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>{kind === 'open_weight' ? 'Hugging Face' : 'Provider'}</th>
                  <th>{kind === 'open_weight' ? 'Serving' : 'Limits'}</th>
                  <th>Credential</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {list.data.items.length === 0 && (
                  <tr>
                    <td colSpan={6} style={{ textAlign: 'left' }}>
                      No models in this state.
                    </td>
                  </tr>
                )}
                {list.data.items.map((m: any) => (
                  <tr key={m.system_id}>
                    <td>
                      <Link className="link" href={`/gym/admin/models/model/${m.system_id}`}>
                        {m.name}
                      </Link>
                      <small>
                        Version {m.latest.version} · <Hash value={m.latest.config_sha256} />
                        {m.synthetic ? ' · synthetic' : ''}
                      </small>
                    </td>
                    <td>
                      {PROVIDER_LABEL[m.latest.provider] ?? m.latest.provider}
                      <small>
                        {kind === 'open_weight'
                          ? `${m.latest.model_id} · Revision ${(m.latest.hf_revision ?? '').slice(0, 8)}`
                          : `model ID ${m.latest.model_id}`}
                      </small>
                    </td>
                    <td>
                      {kind === 'open_weight'
                        ? `${m.latest.serving.mode}${m.latest.serving.endpoint === 'dedicated' ? ' · dedicated endpoint' : ''}`
                        : `${m.latest.limits.rpm} rpm · $${m.latest.limits.spend_per_episode_usd} / episode`}
                    </td>
                    <td>
                      Saved key · {m.key.name} ••••{m.key.last4}
                    </td>
                    <td>
                      <Badge state={STATUS_TONE[m.status]} label={m.status} />
                    </td>
                    <td>
                      <div className="row" style={{ justifyContent: 'flex-end' }}>
                        <button
                          onClick={() =>
                            setForm({
                              ...m.latest,
                              name: m.name,
                              system_id: m.system_id,
                              edit: true,
                            })
                          }
                        >
                          Edit as new version
                        </button>
                        <button
                          onClick={async () => {
                            // D-082: a background job; a failure shows in the activity bar.
                            try {
                              const p = await startAction(
                                ws,
                                'system_probe',
                                `${m.system_id}@${m.latest.version}`,
                              );
                              say(
                                `${m.name} v${m.latest.version}: ${p.result}${p.latency_ms != null ? ` · ${p.latency_ms} ms` : ''}`,
                              );
                            } catch {
                              // shown in the activity bar
                            }
                            list.reload();
                          }}
                        >
                          Test now
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loading>
      <Pager page={list.data?.page} onPage={lq.setPage} />
      {form && <ModelForm initial={form} close={() => setForm(null)} done={list.reload} />}
    </>
  );
}

// A vLLM endpoint's context (max_model_len) minus the tokens kept for the prompt is the room for output.
function clampLocal(
  maxOut: string,
  maxIn: string,
  maxTotal: string,
): { value: string; note: string | null } {
  const total = Number(maxTotal);
  const input = Number(maxIn || 0);
  const out = Number(maxOut);
  if (!total) return { value: maxOut, note: null };
  const room = total - input;
  if (room <= 0)
    return {
      value: maxOut,
      note: 'The tokens kept for the prompt leave no room for output within the context.',
    };
  return out > room
    ? {
        value: String(room),
        note: `Max output clamped from ${out} to ${room} (context ${total} − prompt ${input}).`,
      }
    : { value: maxOut, note: null };
}

function ModelForm({
  initial,
  close,
  done,
}: {
  initial: any;
  close: () => void;
  done: () => void;
}) {
  const { ws, say } = useGym();
  const kind = initial.kind;
  const [provider, setProvider] = useState(
    initial.provider ?? (kind === 'open_weight' ? 'huggingface' : 'mock'),
  );
  const [name, setName] = useState(initial.name ?? '');
  const [modelId, setModelId] = useState(initial.model_id ?? '');
  const [revision, setRevision] = useState(initial.hf_revision ?? '');
  // Hugging Face: the Inference Endpoint (https://<name>.<region>.endpoints.huggingface.cloud); the token goes nowhere else.
  const [endpoint, setEndpoint] = useState(initial.serving?.endpoint_url ?? '');
  // 26 Nov: HF's catalog serves on vLLM (no TGI). vLLM reports no revision, so its revision is checked through HF's
  // Endpoints API: the endpoint's namespace (user or org) and name are needed.
  const [engine, setEngine] = useState<string>(initial.serving?.engine ?? 'tgi');
  const [namespace, setNamespace] = useState(initial.serving?.namespace ?? '');
  const [endpointName, setEndpointName] = useState(initial.serving?.endpoint_name ?? '');
  // Owner, 3 Dec 2026: a Together model is served serverless or on a dedicated endpoint (Together's own fixed host).
  const [endpointKind, setEndpointKind] = useState<string>(
    initial.serving?.endpoint === 'dedicated' ? 'dedicated' : 'serverless',
  );
  const [limitsNote, setLimitsNote] = useState<string | null>(null);
  const [temperature, setTemperature] = useState(
    initial.params?.temperature == null ? '' : String(initial.params.temperature),
  );
  const [maxTokens, setMaxTokens] = useState(String(initial.params?.max_output_tokens ?? 4096));
  const [timeout, setTimeoutS] = useState(String(initial.params?.timeout_s ?? 120));
  // The live agent cuts each observation at this many characters (empty: the default, 12000).
  const [maxObs, setMaxObs] = useState(
    initial.params?.max_observation_chars == null
      ? ''
      : String(initial.params.max_observation_chars),
  );
  // Prompt caching (Claude only): part of the version's config hash; off is the same as left out.
  const [caching, setCaching] = useState(Boolean(initial.params?.prompt_caching));
  const [rpm, setRpm] = useState(String(initial.limits?.rpm ?? 60));
  const [spend, setSpend] = useState(String(initial.limits?.spend_per_episode_usd ?? 0.4));
  const [note, setNote] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const [saving, setSaving] = useState(false);
  const keys = useData<any>(`${wsBase(ws)}/keys?provider=${provider}`);
  const key = keys.data?.items?.find((k: any) => k.is_default && k.status !== 'revoked');
  // Owner, 26 Nov: a new model's form is pre-filled with Haiku's working setup (caching on). Suggestions only: the
  // values stay editable and nothing is saved until Save. An open-weight endpoint's max output is clamped to fit
  // its MAX_TOTAL_TOKENS (from the endpoint's settings or Test now's /info).
  const [maxIn, setMaxIn] = useState('');
  const [maxTotal, setMaxTotal] = useState('');
  const hf = kind === 'open_weight' && provider === 'huggingface';
  const defaults = useData<any>(
    initial.edit
      ? null
      : `${wsBase(ws)}/systems/form-defaults?provider=${encodeURIComponent(provider)}${
          hf && maxIn.trim() ? `&max_input=${Number(maxIn)}` : ''
        }${hf && maxTotal.trim() ? `&max_total=${Number(maxTotal)}` : ''}`,
  );
  const filledFor = useRef<string | null>(null);
  useEffect(() => {
    const d = defaults.data;
    if (!d) return;
    if (filledFor.current !== provider) {
      filledFor.current = provider;
      setTimeoutS(String(d.params.timeout_s));
      setMaxObs(String(d.params.max_observation_chars));
      setCaching(Boolean(d.params.prompt_caching));
      setRpm(String(d.limits.rpm));
      setSpend(String(d.limits.spend_per_episode_usd));
    }
    setMaxTokens(String(d.params.max_output_tokens));
  }, [defaults.data, provider]);
  async function save() {
    setFailure(null);
    // D-221: a number the API would refuse is named here and nothing is sent.
    const problem = numberProblem({ temperature, maxTokens, timeout, maxObs, rpm, spend });
    if (problem) {
      setFailure(new GymApiError({ code: 'VALIDATION_FAILED', status: 0, message: problem }));
      return;
    }
    setSaving(true);
    const body = {
      kind,
      provider,
      name,
      model_id: modelId,
      hf_revision: kind === 'open_weight' && provider === 'huggingface' ? revision : undefined,
      serving:
        kind === 'open_weight' && provider === 'huggingface'
          ? {
              mode: 'inference_endpoint',
              endpoint_url: endpoint.trim(),
              ...(engine === 'vllm'
                ? { engine, namespace: namespace.trim(), endpoint_name: endpointName.trim() }
                : {}),
            }
          : hostedServing(provider, endpointKind),
      params: {
        // Empty: no temperature is sent (some models, e.g. Haiku 5.5, reject sampling parameters).
        temperature: temperature.trim() === '' ? undefined : Number(temperature),
        max_output_tokens: Number(maxTokens),
        timeout_s: Number(timeout),
        max_observation_chars: maxObs.trim() === '' ? undefined : Number(maxObs),
        prompt_caching: caching ? true : undefined,
      },
      limits: { rpm: Number(rpm), spend_per_episode_usd: Number(spend) },
      change_note: note || undefined,
      // D-082: saving never calls the model; the connection test runs after it as a background job.
      test: false,
    };
    try {
      const r = initial.edit
        ? await send('POST', `${wsBase(ws)}/systems/${initial.system_id}/versions`, body)
        : await send('POST', `${wsBase(ws)}/systems`, body);
      if (initial.edit && !r.created) {
        // D-052: settings identical to an existing version make no new one. Say so here, never silently.
        setFailure(
          new GymApiError({
            code: 'NO_NEW_VERSION',
            status: 200,
            message: `Not saved as a new version: these settings are exactly version ${r.version}'s. Change a setting to make a new version, or use version ${r.version}.`,
          }),
        );
        done();
        return;
      }
      const sid = initial.edit ? initial.system_id : r.system?.system_id;
      const v = initial.edit ? r.version : r.system?.latest?.version;
      say(
        initial.edit
          ? `Saved as version ${r.version}; testing it…`
          : `Model ${r.system?.name} saved; testing it…`,
      );
      if (sid && v != null)
        startAction(ws, 'system_probe', `${sid}@${v}`)
          .then((p) => say(`${initial.edit ? `Version ${v}` : r.system?.name} test: ${p.result}.`))
          .catch(() => undefined); // shown in the activity bar
      done();
      close();
    } catch (e) {
      // D-221: the API's refusal is shown in the form (D-052), so it isn't also a console error; only an unexpected
      // failure (no API answer) is noted for debugging.
      if (!(e instanceof GymApiError)) console.warn('[rlgym] model save failed:', e);
      setFailure(
        e instanceof GymApiError
          ? e
          : new GymApiError({
              code: 'SAVE_FAILED',
              status: 0,
              message: `Save failed: ${String(e)}`,
            }),
      );
    } finally {
      setSaving(false);
    }
  }
  return (
    <>
      <div className="backdrop" onClick={close} />
      <section
        className="drawer"
        role="dialog"
        aria-label={initial.edit ? 'Edit as new version' : 'New model'}
      >
        <h3>
          {initial.edit
            ? `Edit ${initial.name} as a new version`
            : kind === 'open_weight'
              ? 'New open-weight model'
              : 'New frontier model'}
        </h3>
        <label>
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} disabled={initial.edit} />
        </label>
        <label>
          Provider
          <select
            value={provider}
            onChange={(e) => setProvider(e.target.value)}
            disabled={initial.edit}
          >
            {(kind === 'open_weight'
              ? ['huggingface', 'together', 'fireworks', 'groq', 'openrouter', 'mock']
              : ['anthropic', 'google', 'openai', 'mistral', 'mock']
            ).map((p) => (
              <option key={p} value={p}>
                {PROVIDER_LABEL[p]}
              </option>
            ))}
          </select>
        </label>
        <label>
          {kind === 'open_weight' && provider === 'huggingface'
            ? 'Hugging Face repository'
            : 'Model ID'}
          <input
            value={modelId}
            onChange={(e) => setModelId(e.target.value)}
            placeholder={
              provider === 'mock'
                ? 'mock/diligent-v1'
                : provider === 'together' && endpointKind === 'dedicated'
                  ? 'your-project-slug/endpoint-name'
                  : ''
            }
          />
        </label>
        {kind === 'open_weight' && provider === 'together' && (
          <label>
            Together endpoint
            <select value={endpointKind} onChange={(e) => setEndpointKind(e.target.value)}>
              <option value="serverless">Serverless (api.together.xyz)</option>
              <option value="dedicated">Dedicated endpoint (api-inference.together.ai)</option>
            </select>
            {endpointKind === 'dedicated' && (
              <small>
                The model ID is the endpoint string, &lt;project-slug&gt;/&lt;endpoint-name&gt;, as
                Together&rsquo;s deploy output prints it. The workspace&rsquo;s Together key must
                belong to that project. A dedicated endpoint bills per minute per running replica,
                so its approval carries an hourly price.
              </small>
            )}
          </label>
        )}
        {kind === 'open_weight' && provider === 'huggingface' && (
          <label>
            Revision (pinned commit hash)
            <input
              value={revision}
              onChange={(e) => setRevision(e.target.value)}
              placeholder="40-character commit hash"
            />
            <small>
              “Use latest” needs Hugging Face access, which is off locally; paste the commit hash.
            </small>
          </label>
        )}
        {hf && (
          <div className="row">
            <label>
              Serving engine
              {/* Editable on a new version too: a model created on TGI's path moves to vLLM as its next version. */}
              <select value={engine} onChange={(e) => setEngine(e.target.value)}>
                <option value="tgi">TGI (revision from /info)</option>
                <option value="vllm">vLLM (revision from HF&rsquo;s Endpoints API)</option>
              </select>
            </label>
            {engine === 'vllm' && (
              <>
                <label>
                  Endpoint namespace (user or org)
                  <input value={namespace} onChange={(e) => setNamespace(e.target.value)} />
                </label>
                <label>
                  Endpoint name
                  <input value={endpointName} onChange={(e) => setEndpointName(e.target.value)} />
                </label>
              </>
            )}
          </div>
        )}
        {hf && engine === 'vllm' && (
          <small>
            Before each call the RL Gym asks HF&rsquo;s Endpoints API which repository and revision
            this endpoint runs, and that its URL is the one above; anything else blocks the run. A
            scaled-to-zero endpoint is woken first (up to 10 min), before an episode&rsquo;s clock
            starts.
          </small>
        )}
        {hf && engine === 'vllm' && (
          <div className="row">
            <button
              disabled={!endpoint.trim()}
              onClick={async () => {
                setLimitsNote(null);
                try {
                  const l = await get<any>(
                    `${wsBase(ws)}/systems/endpoint-limits?endpoint_url=${encodeURIComponent(endpoint.trim())}`,
                  );
                  setMaxTotal(String(l.max_total));
                  const reserve = maxIn.trim() || '65536';
                  if (!maxIn.trim()) setMaxIn(reserve);
                  if (initial.edit) {
                    // A new version: the clamp is applied here (form-defaults pre-fills new models only).
                    const c = clampLocal(maxTokens, reserve, String(l.max_total));
                    setMaxTokens(c.value);
                    if (c.note) setLimitsNote(c.note);
                  }
                  setLimitsNote(
                    `The endpoint serves ${l.served_model} with a context of ${l.max_total} tokens; 65536 kept for the prompt (editable).`,
                  );
                } catch (e) {
                  setLimitsNote((e as GymApiError).message);
                }
              }}
            >
              Read limits from the endpoint
            </button>
            {limitsNote && <small role="note">{limitsNote}</small>}
          </div>
        )}
        {hf && (
          <div className="row">
            <label>
              {engine === 'vllm' ? 'Tokens kept for the prompt' : 'Endpoint MAX_INPUT_TOKENS'}
              <input
                type="number"
                min={1}
                value={maxIn}
                onChange={(e) => setMaxIn(e.target.value)}
              />
            </label>
            <label>
              {engine === 'vllm'
                ? 'Endpoint context (vLLM max_model_len)'
                : 'Endpoint MAX_TOTAL_TOKENS'}
              <input
                type="number"
                min={1}
                value={maxTotal}
                onChange={(e) => setMaxTotal(e.target.value)}
              />
            </label>
          </div>
        )}
        {hf && defaults.data?.clamp?.note && <small role="note">{defaults.data.clamp.note}</small>}
        {defaults.error && <Failure error={defaults.error} />}
        {kind === 'open_weight' && provider === 'huggingface' && (
          <label>
            Inference Endpoint URL
            <input
              value={endpoint}
              onChange={(e) => setEndpoint(e.target.value)}
              placeholder="https://<name>.<region>.aws.endpoints.huggingface.cloud"
            />
            <small>
              The endpoint that serves the pinned revision, on TGI or vLLM (see Serving engine).
              Only *.endpoints.huggingface.cloud addresses are accepted, so the Hugging Face key is
              never sent anywhere else. Test now checks the revision and shows the context window.
            </small>
          </label>
        )}
        {defaults.data && (
          <p className="banner" role="note">
            Pre-filled from {defaults.data.from}: caching on, timeout, observation length, max
            output, rate and spend. Check them before saving; nothing is saved until you save.
          </p>
        )}
        {key ? (
          <small>
            Uses the workspace {PROVIDER_LABEL[provider]} key {key.name} ••••{key.last4} (Admin →
            Keys).
          </small>
        ) : (
          keys.data && (
            <p className="banner">
              No {PROVIDER_LABEL[provider]} key in this workspace yet.{' '}
              <Link href="/gym/admin/keys">Add it in Keys first</Link>.
            </p>
          )
        )}
        <div className="grid3">
          <label>
            Temperature
            <input
              type="number"
              min={0}
              step={0.1}
              value={temperature}
              placeholder="not sent"
              onChange={(e) => setTemperature(e.target.value)}
            />
            <small>Leave empty to send no temperature.</small>
          </label>
          <label>
            Max output tokens
            <input
              type="number"
              min={1}
              value={maxTokens}
              onChange={(e) => setMaxTokens(e.target.value)}
            />
          </label>
          <label>
            Timeout per call (s)
            <input
              type="number"
              min={1}
              value={timeout}
              onChange={(e) => setTimeoutS(e.target.value)}
            />
          </label>
          <label>
            Max observation characters
            <input
              type="number"
              min={1000}
              placeholder="12000 (default)"
              value={maxObs}
              onChange={(e) => setMaxObs(e.target.value)}
            />
            <small>
              A longer tool result is cut for the model at this length. Empty: 12000. KYC
              Judgment&rsquo;s policy library is about 40000.
            </small>
          </label>
          <label>
            <input
              type="checkbox"
              checked={caching}
              onChange={(e) => setCaching(e.target.checked)}
            />{' '}
            Prompt caching
            <small>
              {defaults.data?.caching?.what ??
                (provider === 'anthropic' || provider === 'vertex'
                  ? 'Marks the system prompt and the latest turn for the provider’s prompt cache.'
                  : 'The provider’s own prefix caching, if it offers it; the conversation stays append-only. Nothing extra is sent.')}
            </small>
          </label>
          <label>
            Rate limit (rpm)
            <input type="number" min={1} value={rpm} onChange={(e) => setRpm(e.target.value)} />
          </label>
          <label>
            Spend per episode ($)
            <input
              type="number"
              min={0.01}
              step={0.01}
              value={spend}
              onChange={(e) => setSpend(e.target.value)}
            />
          </label>
        </div>
        {initial.edit && (
          <label>
            What changed
            <input value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
        )}
        <div className="row">
          <button className="primary" disabled={saving || !key || !modelId.trim()} onClick={save}>
            {saving ? 'Saving…' : 'Save and test'}
          </button>
          <button onClick={close}>Close</button>
        </div>
        <Failure error={failure} />
      </section>
    </>
  );
}

function ModelPage({ id }: { id: string }) {
  const { ws, say } = useGym();
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/systems/${id}`);
  const [reason, setReason] = useState('');
  return (
    <Loading data={data} error={error}>
      {() => (
        <div className="work">
          <aside>
            <Link href={`/gym/admin/models/${data.kind === 'open_weight' ? 'open' : 'frontier'}`}>
              ← Back to models
            </Link>
            <h4>Credential</h4>
            <dl className="kv">
              <dt>Uses</dt>
              <dd>
                {data.key.name} ••••{data.key.last4}
              </dd>
              <dt>Managed in</dt>
              <dd>
                <Link href="/gym/admin/keys">Admin → Keys</Link>
              </dd>
              <dt>Last rotated</dt>
              <dd>{when(data.key.rotated_at)}</dd>
            </dl>
            <button
              onClick={async () => {
                // D-082: a background job; a failure shows in the activity bar.
                try {
                  const p = await startAction(ws, 'system_probe', `${id}@${data.latest.version}`);
                  say(`Test: ${p.result}`);
                } catch {
                  // shown in the activity bar
                }
                reload();
              }}
            >
              Test now
            </button>
            {data.enabled ? (
              <>
                <label>
                  Reason to disable
                  <input value={reason} onChange={(e) => setReason(e.target.value)} />
                </label>
                <button
                  disabled={!reason.trim()}
                  onClick={async () => {
                    await send('POST', `${wsBase(ws)}/systems/${id}/disable`, { reason });
                    reload();
                  }}
                >
                  Disable
                </button>
              </>
            ) : (
              <button
                onClick={async () => {
                  await send('POST', `${wsBase(ws)}/systems/${id}/enable`, {});
                  reload();
                }}
              >
                Enable
              </button>
            )}
          </aside>
          <main>
            <div className="row">
              <h3>{data.name}</h3>
              <Badge state={STATUS_TONE[data.status]} label={data.status} />
              {data.synthetic && <Badge state="deprecated" label="Synthetic · controlled mock" />}
            </div>
            <dl className="kv">
              <dt>Provider</dt>
              <dd>{PROVIDER_LABEL[data.latest.provider]}</dd>
              <dt>Model ID</dt>
              <dd>{data.latest.model_id}</dd>
              {data.latest.hf_revision && (
                <>
                  <dt>Revision</dt>
                  <dd>
                    <code>{data.latest.hf_revision}</code>
                  </dd>
                </>
              )}
              <dt>Parameters</dt>
              <dd>
                temperature {data.latest.params.temperature ?? 'not sent'} · max output{' '}
                {data.latest.params.max_output_tokens} · timeout {data.latest.params.timeout_s} s ·
                observation cut at {data.latest.params.max_observation_chars ?? 12000} chars
                {data.latest.params.prompt_caching ? ' · prompt caching on' : ''}
              </dd>
              <dt>Limits</dt>
              <dd>
                {data.latest.limits.rpm} rpm · ${data.latest.limits.spend_per_episode_usd} / episode
              </dd>
              <dt>Version</dt>
              <dd>
                v{data.latest.version} · <Hash value={data.latest.config_sha256} />
              </dd>
            </dl>
            <details className="card">
              <summary>Version history ({data.versions.length})</summary>
              {data.versions.map((v: any) => (
                <small key={v.version}>
                  v{v.version} · {v.change_note ?? '—'} · {when(v.created_at)} · {v.created_by}
                </small>
              ))}
            </details>
            <details className="card">
              <summary>Connection tests ({data.probes.length})</summary>
              {data.probes.length === 0 && <small>Not tested yet.</small>}
              {data.probes.map((p: any) => (
                <small key={p.id}>
                  {when(p.probed_at)} · v{p.system_version} · {p.result}
                  {p.latency_ms != null ? ` · ${p.latency_ms} ms` : ''} · {p.mode.replace('_', ' ')}
                  {p.details?.note ? ` · ${p.details.note}` : ''}
                </small>
              ))}
            </details>
            <section className="card">
              <h4>Used in</h4>
              <small>{data.runs_note}</small>
            </section>
          </main>
        </div>
      )}
    </Loading>
  );
}

function ModelSets() {
  const { ws, say } = useGym();
  const sets = useData<any>(`${wsBase(ws)}/model-sets`);
  const systems = useData<any>(`${wsBase(ws)}/systems`);
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [picked, setPicked] = useState<Record<string, number>>({});
  const [failure, setFailure] = useState<GymApiError | null>(null);
  const list_sets = useClientList<any>(sets.data?.items, {
    name: 'sets',
    text: (r) => `${r.name ?? ''}`,
  });
  return (
    <>
      {list_sets.toolbar(
        'Search model sets',
        <>
          <small>
            Named, versioned line-ups of model versions. Editing a set creates a new version; runs
            keep the version they used.
          </small>
          <button className="primary" onClick={() => setOpen(true)}>
            New model set
          </button>
        </>,
      )}
      <Loading data={sets.data} error={sets.error}>
        {() => (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Model set</th>
                    <th>Models (pinned versions)</th>
                    <th>Used in runs</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {sets.data.items.length === 0 && (
                    <tr>
                      <td colSpan={4} style={{ textAlign: 'left' }}>
                        No model sets.
                      </td>
                    </tr>
                  )}
                  {list_sets.visible.map((s: any) => (
                    <tr key={s.id}>
                      <td>
                        {s.name}
                        <small>
                          v{s.version} · by {s.created_by}
                        </small>
                      </td>
                      <td>
                        {s.members.map((m: any) => `${m.name} v${m.system_version}`).join(' · ')}
                      </td>
                      <td>—</td>
                      <td>
                        <button
                          onClick={() => {
                            setName(s.name);
                            setPicked(
                              Object.fromEntries(
                                s.members.map((m: any) => [m.system_id, m.system_version]),
                              ),
                            );
                            setOpen(true);
                          }}
                        >
                          Edit as new version
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {list_sets.empty}
            {list_sets.pager}
          </>
        )}
      </Loading>
      {open && (
        <section className="card">
          <h4>Model set</h4>
          <label>
            Name
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          {(systems.data?.items ?? [])
            .filter((m: any) => m.enabled)
            .map((m: any) => (
              <label key={m.system_id} className="row">
                <input
                  type="checkbox"
                  checked={m.system_id in picked}
                  onChange={(e) => {
                    const next = { ...picked };
                    if (e.target.checked) next[m.system_id] = m.latest.version;
                    else delete next[m.system_id];
                    setPicked(next);
                  }}
                />
                {m.name} v{m.latest.version}
              </label>
            ))}
          <div className="row">
            <button
              className="primary"
              disabled={!name.trim() || Object.keys(picked).length === 0}
              onClick={async () => {
                setFailure(null);
                try {
                  const r = await send('POST', `${wsBase(ws)}/model-sets`, {
                    name,
                    members: Object.entries(picked).map(([system_id, system_version]) => ({
                      system_id,
                      system_version,
                    })),
                  });
                  say(r.created ? `Model set saved as v${r.version}.` : 'No change.');
                  setOpen(false);
                  sets.reload();
                } catch (e) {
                  setFailure(e as GymApiError);
                }
              }}
            >
              Save model set
            </button>
            <button onClick={() => setOpen(false)}>Close</button>
          </div>
          <Failure error={failure} />
        </section>
      )}
    </>
  );
}

type PersonalToken = {
  id: string;
  name: string;
  issued_at: string;
  expires_at: string;
  revoked_at: string | null;
};

function PersonalTokens({ ws }: { ws: string }) {
  const endpoint = `${wsBase(ws)}/personal-api-tokens`;
  const { data, error, reload } = useData<PersonalToken[]>(endpoint);
  const [name, setName] = useState('');
  const [expiry, setExpiry] = useState('');
  const [token, setToken] = useState('');
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<GymApiError | null>(null);

  async function issue() {
    setPending(true);
    setFailure(null);
    try {
      const issued = await send('POST', endpoint, {
        name,
        expires_at: new Date(expiry).toISOString(),
      });
      setToken(issued.token ?? '');
      setName('');
      setExpiry('');
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    } finally {
      setPending(false);
    }
  }

  async function revoke(id: string) {
    setPending(true);
    setFailure(null);
    try {
      await send('POST', `${endpoint}/${id}/revoke`, {});
      setToken('');
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="panel">
      <h2>Personal API tokens</h2>
      <form
        className="toolbar"
        onSubmit={(event) => {
          event.preventDefault();
          void issue();
        }}
      >
        <label>
          Name
          <input value={name} maxLength={100} required onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Expires
          <input
            type="datetime-local"
            value={expiry}
            required
            onChange={(e) => setExpiry(e.target.value)}
          />
        </label>
        <button className="primary" type="submit" disabled={pending || Boolean(token)}>
          Issue token
        </button>
      </form>
      {token && (
        <div className="toolbar">
          <label>
            Copy this token now. It is shown once.
            <input readOnly value={token} onFocus={(event) => event.target.select()} />
          </label>
          <button onClick={() => setToken('')}>Done</button>
        </div>
      )}
      <Failure error={failure} />
      <Loading data={data} error={error}>
        {() => (
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Expires</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {(data ?? []).map((item) => {
                const expires = new Date(item.expires_at);
                const status = item.revoked_at
                  ? 'Revoked'
                  : expires.getTime() <= Date.now()
                    ? 'Expired'
                    : 'Active';
                return (
                  <tr key={item.id}>
                    <td>{item.name}</td>
                    <td>{expires.toLocaleString()}</td>
                    <td>{status}</td>
                    <td>
                      {status === 'Active' && (
                        <button disabled={pending} onClick={() => void revoke(item.id)}>
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Loading>
    </section>
  );
}

export function Keys() {
  const { ws, me, say } = useGym();
  // B: search (masked fields only) and page kept in the URL; 25 per page.
  const lq = useListQuery();
  const { data, error, reload } = useData<any>(`${wsBase(ws)}/keys?${lq.params}`);
  const [form, setForm] = useState<{ rotate?: any } | null>(null);
  const [provider, setProvider] = useState('anthropic');
  const [name, setName] = useState('');
  const [secret, setSecret] = useState('');
  const [failure, setFailure] = useState<GymApiError | null>(null);
  async function save() {
    setFailure(null);
    try {
      if (form?.rotate)
        await send('POST', `${wsBase(ws)}/keys/${form.rotate.id}/rotate`, { secret });
      else
        await send('POST', `${wsBase(ws)}/keys`, {
          provider,
          name,
          secret,
          scope: 'workspace_default',
        });
      say(
        form?.rotate
          ? 'Key rotated; models pick it up at their next call (no new model versions).'
          : 'Key saved. It is never shown again.',
      );
      setSecret('');
      setForm(null);
      reload();
    } catch (e) {
      setFailure(e as GymApiError);
    }
  }
  return (
    <>
      {me.profile === 'admin' && <PersonalTokens ws={ws} />}
      <div className="toolbar">
        <Search value={lq.q} onChange={(v) => lq.set('q', v)} placeholder="Search keys" />
        <small>
          The workspace key store: each key is entered once, kept in the encrypted local store and
          never shown again (last four characters only).
          {me.profile !== 'admin' ? ' Keys are managed by an Admin.' : ''}
        </small>
        <button className="primary" disabled={me.profile !== 'admin'} onClick={() => setForm({})}>
          Add key
        </button>
      </div>
      <Loading data={data} error={error}>
        {() => (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Provider</th>
                  <th>Saved</th>
                  <th>Used by</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((k: any) => (
                  <tr key={k.id}>
                    <td>
                      {k.name}
                      <small>
                        {k.kind.replace('_', ' ')} · {k.scope.replace('_', ' ')}
                        {k.is_default ? ' · default' : ''}
                      </small>
                    </td>
                    <td>{PROVIDER_LABEL[k.provider]}</td>
                    <td>
                      ••••{k.last4}
                      <small>
                        rotated {when(k.rotated_at)} · {k.rotated_by}
                      </small>
                    </td>
                    <td>{k.used_by} models</td>
                    <td>
                      <Badge
                        state={
                          k.status === 'valid'
                            ? 'ready'
                            : k.status === 'revoked'
                              ? 'revoked'
                              : 'requested'
                        }
                        label={k.status}
                      />
                      {k.status_note && <small>{k.status_note}</small>}
                      {/* D-087: whether live calls can use this provider's key (they read .env / .secrets at start). */}
                      {k.gateway && (
                        <small className={k.gateway.present ? undefined : 'no'}>
                          {k.gateway.present ? 'Live calls: key found' : 'Live calls: not used yet'}{' '}
                          · {k.gateway.note}
                        </small>
                      )}
                      {(k.served_models ?? []).length > 0 && (
                        <details>
                          <summary>
                            <small>
                              Serves {k.served_models.length} model
                              {k.served_models.length === 1 ? '' : 's'} (key test{' '}
                              {when(k.served_models_at)})
                            </small>
                          </summary>
                          <small>{k.served_models.join(' · ')}</small>
                        </details>
                      )}
                    </td>
                    <td>
                      {me.profile === 'admin' && k.status !== 'revoked' && (
                        <div className="row" style={{ justifyContent: 'flex-end' }}>
                          <button
                            onClick={async () => {
                              try {
                                await startAction(ws, 'key_test', k.id); // D-082: a background job
                                reload();
                              } catch (e) {
                                setFailure(e as GymApiError);
                              }
                            }}
                          >
                            Test
                          </button>
                          {k.provider !== 'mock' && k.kind !== 'service_account' && (
                            <button onClick={() => setForm({ rotate: k })}>Rotate</button>
                          )}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Loading>
      <Pager page={data?.page} onPage={lq.setPage} />
      {form && (
        <section className="card">
          <h4>{form.rotate ? `Rotate ${form.rotate.name}` : 'Add key'}</h4>
          {!form.rotate && (
            <div className="grid2">
              <label>
                Provider
                <select value={provider} onChange={(e) => setProvider(e.target.value)}>
                  {[
                    'huggingface',
                    'anthropic',
                    'openai',
                    'google',
                    'mistral',
                    'together',
                    'fireworks',
                    'groq',
                    'openrouter',
                  ].map((p) => (
                    <option key={p} value={p}>
                      {PROVIDER_LABEL[p]}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Name
                <input value={name} onChange={(e) => setName(e.target.value)} />
              </label>
            </div>
          )}
          <label>
            Key / token
            <input
              type="password"
              autoComplete="off"
              value={secret}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <small>
            Saving does not call the provider, so the key starts “untested”. Test checks it by
            listing the provider’s models (no inference, no cost), only when live calls are on and a
            live approval allows key tests.
          </small>
          <div className="row">
            <button
              className="primary"
              disabled={secret.length < 8 || (!form.rotate && !name.trim())}
              onClick={save}
            >
              Save
            </button>
            <button onClick={() => setForm(null)}>Close</button>
          </div>
          <Failure error={failure} />
        </section>
      )}
    </>
  );
}
