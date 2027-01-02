"""The model gateway for live models (built behind the owner's approval; nothing here runs without one).

One `complete()` call per model turn, for five providers: anthropic (Messages), openai (Chat Completions), google
(Gemini API generateContent), vertex (Claude via rawPredict and Gemini via generateContent, with Application Default
Credentials) and huggingface (a hosted Inference Endpoint, its revision checked against the pinned one first).

Rules:
- **Keys:** with a workspace (`use_store`), from Admin → Keys first: the model's own key, else the workspace default
  for the provider, never a revoked one (`systems.service.store_key`; owner, 20 Dec 2026). Otherwise, and as a fallback
  when the store has no key, only through the allowlist: a named environment variable, or `.secrets/<name>` named by
  `<NAME>_FILE` (owner-only file, no symlink), never both. A key never leaves this module: it is not logged, stored,
  returned or passed to a runner, a container or a model. Vertex uses Application Default Credentials (no key).
- **Gates:** a real request needs `ANVIL_LIVE_PROVIDERS_ENABLED=true` and an approval checked by the caller
  (`approvals.require`). Without the flag the gateway refuses before reading a key. Tests pass a fake transport.
- **No retries:** SDK-style retries are off. A request that was sent but not answered (timeout after sending, dropped
  connection) is `ambiguous`: counted at its maximum cost and never retried automatically. A refused connection was
  never sent and is an ordinary error. D-058 (owner-approved): the one exception is a connect timeout, where the
  connection never opened (TCP/TLS not established), so no request bytes reached the provider: it is retried once,
  and the retry is recorded (`Completion.retries`; `Ambiguous.details["retries"]` if the second try fails too).
- **Network:** no proxy from the environment, no redirects followed, a bounded timeout.
- **Reasoning models** (OpenAI-compatible chat: the hosted APIs such as Together, and vLLM; owner, 3 Dec 2026, for
  Together-served open-weight models): the answer is the reply's `content`. A chain of thought comes in its own field
  (`reasoning` or `reasoning_content`) or, for DeepSeek-R1 and its distillations, inside <think>…</think> in the
  content (Together's docs, "Reasoning"). It is kept apart (`Completion.reasoning`): never read as the answer, never
  sent back to the model, and billed as the output tokens the provider counted.
"""

import json
import os
import re
import stat
import time
from dataclasses import dataclass, field, replace
from decimal import Decimal
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from anvil.config import ROOT, private_file_owner
from anvil.rlgym.common import GymError

# Hosted APIs for open models (OpenAI-compatible chat completions). The base URL is FIXED per provider: no free-form
# URL, so a provider's key can only be sent to that provider.
HOSTED = {
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}
# Owner, 3 Dec 2026: a model on a Together dedicated endpoint answers only at Together's inference host (Together's docs,
# "Send requests": dedicated model inference is served at https://api-inference.together.ai, OpenAI-compatible clients
# use its /v1, and the model is the endpoint string <project-slug>/<endpoint-name>; a request elsewhere is a 404).
# Chosen per registered model version (serving.endpoint "dedicated") and just as FIXED: no free-form URL, and Together's
# key only ever goes to Together's hosts.
HOSTED_DEDICATED = {"together": "https://api-inference.together.ai/v1"}
_TOGETHER_STREAM_ONLY = frozenset({"Qwen/Qwen4-Max"})
KEY_NAMES = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GEMINI_API_KEY",
    "huggingface": "HF_TOKEN",
    "vertex": None,  # Application Default Credentials (gcloud or GOOGLE_APPLICATION_CREDENTIALS)
    "together": "TOGETHER_API_KEY",
    "fireworks": "FIREWORKS_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
PROVIDERS = tuple(KEY_NAMES)
ANTHROPIC_VERSION = "2023-06-01"
VERTEX_ANTHROPIC_VERSION = "vertex-2023-10-16"


def hosted_base(provider, serving=None):
    """The fixed base URL a hosted model's calls go to: the provider's own (serverless), or its dedicated inference host
    when the model version's serving says `endpoint: "dedicated"`. Nothing else in `serving` is read."""
    if isinstance(serving, dict) and serving.get("endpoint") == "dedicated":
        if provider not in HOSTED_DEDICATED:
            raise GymError(
                "VALIDATION_FAILED", f"{provider} has no dedicated endpoint host in the RL Gym"
            )
        return HOSTED_DEDICATED[provider]
    return HOSTED[provider]


HF_ENDPOINT_SUFFIX = ".endpoints.huggingface.cloud"
# vLLM endpoints (26 Nov 2026): vLLM's OpenAI server reports no revision, so the pinned revision is checked through HF's
# own Inference Endpoints API at this FIXED host (never a URL from a request). It relies on HF's account of what the
# endpoint runs, so the call record says "revision per the HF Endpoints API".
HF_ENDPOINTS_API = "https://api.endpoints.huggingface.cloud"
HF_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
# Scale-to-zero: waking takes minutes. GET /v1/models (no inference) is polled with this backoff, up to WAKE_MAX_S.
WAKE_BACKOFF_S = (5, 10, 20, 30)
WAKE_MAX_S = 600


def hf_endpoint(url):
    """The Inference Endpoint base URL, or VALIDATION_FAILED: https, a host under *.endpoints.huggingface.cloud, no
    credentials, port or query in the URL. The HF token is only ever sent to such a host."""
    raw = (url or "").strip().rstrip("/")
    parts = urlsplit(raw)
    host = parts.hostname or ""
    ok = (
        parts.scheme == "https"
        and "@" not in parts.netloc
        and parts.port is None
        and not parts.query
        and not parts.fragment
        and host.endswith(HF_ENDPOINT_SUFFIX)
        and host != HF_ENDPOINT_SUFFIX.lstrip(".")
    )
    if not ok:
        raise GymError(
            "VALIDATION_FAILED",
            "A Hugging Face Inference Endpoint URL is https://<name>.<region>.endpoints.huggingface.cloud",
            {"field": "serving.endpoint_url"},
        )
    return raw


# A provider's answer is kept for diagnosis (26 Nov): status and up to EXCERPT characters, secrets scrubbed.
EXCERPT = 300
_SECRET_SHAPES = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._~+/=-]+"
    r"|sk-[A-Za-z0-9_-]{8,}"
    r"|hf_[A-Za-z0-9]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|tgp_[A-Za-z0-9_]{8,}"
    r"|(?<=[\"'\s:=])(?:api[_-]?key|token|secret|password)[\"']?\s*[:=]\s*[\"']?[^\s\"',;}]+"
    r"|(?<=^)(?:api[_-]?key|token|secret|password)\s*[:=]\s*[^\s\"',;}]+)"
)


def scrub(text, secrets=()):
    """The text with any of `secrets` (the values sent: keys, header values) and common key shapes replaced."""
    out = str(text or "")
    for s in secrets:
        if s and len(str(s)) >= 6:
            out = out.replace(str(s), "[redacted]")
    out = _SECRET_SHAPES.sub("[redacted]", out)
    return re.sub(
        r"(?i)(api[_-]?key|token|secret|password)(\s*[:=]\s*)[^\s\"',;}]+", r"\1\2[redacted]", out
    )


def retry_after_seconds(value, now=None):
    """A Retry-After header as seconds (a number, or an HTTP date), or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return max(0.0, float(value.strip()))
    except ValueError:
        pass
    from email.utils import parsedate_to_datetime

    try:
        when = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    import datetime as dt

    now = now or dt.datetime.now(dt.UTC)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return max(0.0, (when - now).total_seconds())


def provider_answer(r, secrets=()):
    """{status, excerpt}: what a provider answered, for the record (scrubbed, at most EXCERPT characters), with
    retry_after_s when the provider said how long to wait."""
    answer = {"status": r.status_code, "excerpt": scrub(r.text, secrets)[:EXCERPT]}
    asked = retry_after_seconds(r.headers.get("retry-after"))
    if asked is not None:
        answer["retry_after_s"] = asked
    return answer


def live_enabled():
    return os.environ.get("ANVIL_LIVE_PROVIDERS_ENABLED", "false") == "true"


class Ambiguous(GymError):
    """Sent without a verified completion. The gateway never resends it."""

    def __init__(self, message, details=None):
        super().__init__("LIVE_AMBIGUOUS", message, details)


class ProviderReadTimeout(Ambiguous):
    """The HTTP client delivered no complete answer to the agent or tool dispatcher."""

    def __init__(self, details=None):
        super().__init__("Sent, no answer (ReadTimeout); gateway did not retry", details)


class AuthenticationRefused(GymError):
    """A model completion endpoint definitively returned HTTP 401 or 403."""

    def __init__(self, details):
        self.provider_status = details["status"]
        super().__init__("LIVE_REFUSED", f"Provider answered {self.provider_status}", details)


@dataclass(frozen=True)
class Completion:
    text: str
    tokens_in: int
    tokens_out: int
    model_returned: str | None = None
    request_id: str | None = None
    finish_reason: str | None = None
    raw_usage: dict = field(default_factory=dict)
    retries: tuple = ()  # D-058: connect-timeout retries before this answer (nothing was sent on those)
    # Prompt caching (Anthropic usage): tokens written to and read from the cache this call. tokens_in is then the
    # uncached remainder only; the prompt was tokens_in + cache_write_tokens + cache_read_tokens.
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    # Hugging Face: what the endpoint's /info reported (model, revision, context limits), checked before sending.
    endpoint: dict | None = None
    # A reasoning model's chain of thought, when the provider returned it, and where it was: "reasoning field" and/or
    # "<think> in the reply" (split_thinking). Never part of `text`.
    reasoning: str | None = None
    reasoning_source: str | None = None
    stop_details: dict | None = None
    report_usage: dict | None = None

    @property
    def prompt_tokens(self):
        return self.tokens_in + self.cache_write_tokens + self.cache_read_tokens

    def cost(self, price_in, price_out):
        """USD from the approval's verified prices (per million tokens)."""
        return (
            Decimal(self.tokens_in) * Decimal(str(price_in))
            + Decimal(self.tokens_out) * Decimal(str(price_out))
        ) / Decimal(1_000_000)


# --- keys -------------------------------------------------------------------------------------------------------


def key_source(name):
    """(present, problem) for an allowlisted secret, without reading its value."""
    value, file = os.environ.get(name), os.environ.get(name + "_FILE")
    if value and file:
        return False, "conflicting_secret_sources"
    if value:
        return True, None
    if not file:
        return False, "secret_missing"
    try:
        allowed = ROOT / ".secrets" / name.lower()
        candidate = ROOT / file
        if candidate.is_symlink() or candidate.resolve() != allowed.resolve():
            return False, "secret_path_not_allowlisted"
        if not candidate.is_file():
            return False, "secret_missing"
        info = candidate.stat()
        if stat.S_IMODE(info.st_mode) & 0o077 or not private_file_owner(info.st_uid):
            return False, "secret_file_permissions"
        return (info.st_size > 0), (None if info.st_size else "secret_empty")
    except OSError:
        return False, "secret_unreadable"


def read_key(provider):
    name = KEY_NAMES[provider]
    if name is None:
        raise GymError(
            "VALIDATION_FAILED", f"{provider} uses Application Default Credentials, not a key"
        )
    ok, problem = key_source(name)
    if not ok:
        # D-087: name the fix. Live calls read the key from the start-up environment, never from Admin → Keys.
        raise GymError(
            "KEY_MISSING",
            f"{name}: {problem}. Live calls read {name} from the RL Gym's .env or .secrets/{name.lower()} when it "
            "starts, not from Admin → Keys: add it there, then restart the RL Gym",
            {"provider": provider, "secret": name},
        )
    value = os.environ.get(name)
    if value is None:
        value = (ROOT / os.environ[name + "_FILE"]).read_text().strip()
    return SecretStr(value)


def vertex_token():
    """An access token from Application Default Credentials (never stored)."""
    import google.auth
    import google.auth.transport.requests

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    return SecretStr(creds.token)


def vertex_location():
    project, region = os.environ.get("ANVIL_VERTEX_PROJECT"), os.environ.get("ANVIL_VERTEX_REGION")
    if not (project and region):
        raise GymError(
            "VALIDATION_FAILED", "Set ANVIL_VERTEX_PROJECT and ANVIL_VERTEX_REGION for Vertex"
        )
    return project, region


# --- the gateway ------------------------------------------------------------------------------------------------


class Gateway:
    """`transport` is for tests (httpx.MockTransport) and is the only way to call without the live flag.
    `credentials` (tests) maps provider → SecretStr so no real key is read."""

    def __init__(self, transport=None, credentials=None, vertex=None):
        self.transport = transport
        self.credentials = credentials or {}
        self.vertex = vertex  # tests: (project, region)
        self.workspace, self.key_ids = None, {}
        if transport is None and not live_enabled():
            raise GymError(
                "LIVE_DISABLED",
                "Live provider calls are disabled (ANVIL_LIVE_PROVIDERS_ENABLED is not true); no key was read",
            )
        if transport is not None and not isinstance(transport, httpx.MockTransport):
            raise GymError("VALIDATION_FAILED", "Only a fake transport may replace the network")

    def use_store(self, workspace, key_ids=None):
        """Take keys from the workspace's key store (Admin → Keys): `key_ids` maps provider → the model's own key id."""
        self.workspace, self.key_ids = workspace, dict(key_ids or {})
        return self

    def _key(self, provider):
        if provider in self.credentials:
            return self.credentials[provider]
        if provider == "vertex":
            return vertex_token()
        if self.workspace is not None:
            from anvil.rlgym.common import system_scope
            from anvil.rlgym.systems import service as systems

            with system_scope(self.workspace) as c:
                secret, _ = systems.load_store_key(c, self.workspace, provider, self.key_ids.get(provider))
            if secret is not None:
                return secret
            name = KEY_NAMES[provider]
            if not key_source(name)[0]:
                raise GymError(
                    "KEY_MISSING",
                    f"No {provider} key: add one in Admin → Keys. No call was sent.",
                    {"provider": provider},
                )
        return read_key(provider)

    def _client(self, timeout):
        return httpx.Client(
            transport=self.transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(timeout, connect=min(10, timeout)),
        )

    def _postr(self, retries, client, url, headers, body):
        return self._post(client, url, headers, body, retries)

    def _post(self, client, url, headers, body, retries=None):
        retries = [] if retries is None else retries
        while True:
            try:
                r = client.post(url, headers=headers, json=body)
                break
            except httpx.ConnectTimeout:
                # D-058: the connection never opened, so no request bytes reached the provider. One retry, recorded.
                if not retries:
                    retries.append(
                        {
                            "reason": "ConnectTimeout",
                            "detail": "connection never opened; no request bytes sent",
                            "cost_usd": 0,
                        }
                    )
                    continue
                raise Ambiguous(
                    "Connection never opened (ConnectTimeout), again after one retry; not retried further",
                    {"retries": list(retries)},
                ) from None
            except httpx.ConnectError as exc:
                raise GymError(
                    "LIVE_UNAVAILABLE", f"Provider not reachable: {type(exc).__name__}"
                ) from None
            except httpx.ReadTimeout:
                raise ProviderReadTimeout({"retries": list(retries)} if retries else None) from None
            except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                raise Ambiguous(
                    f"Sent, no answer ({type(exc).__name__}); not retried",
                    {"retries": list(retries)} if retries else None,
                ) from None
        if r.status_code >= 400:
            # The provider's answer, scrubbed of every header value sent (the key) and of key shapes.
            answer = provider_answer(r, [v for v in headers.values() if isinstance(v, str)])
            if r.status_code in (401, 403):
                raise AuthenticationRefused(answer)
            raise GymError("LIVE_REFUSED", f"Provider answered {r.status_code}", answer)
        if body.get("stream") is True:
            return _openai_stream(r, retries)
        return r.json()

    def _hf_auth(self):
        return {"Authorization": f"Bearer {self._key('huggingface').get_secret_value()}"}

    def _hf_check(self, client, auth, serving, model_id, hf_revision):
        """HF's Inference Endpoints API must report this repository at the pinned 40-character revision, for the
        endpoint whose URL we call. Anything else (a mismatch, a missing field, no answer, "main", no pin) blocks."""
        if not (isinstance(hf_revision, str) and HEX40.match(hf_revision)):
            raise GymError(
                "HASH_MISMATCH",
                "Pin the endpoint to a 40-character commit; 'main' or no pin is blocked",
            )
        ns, name = _vllm_names(serving)
        endpoint = hf_endpoint((serving or {}).get("endpoint_url"))
        try:
            r = client.get(f"{HF_ENDPOINTS_API}/v2/endpoint/{ns}/{name}", headers=auth)
        except httpx.HTTPError as exc:
            raise GymError(
                "HASH_MISMATCH",
                f"HF Endpoints API not reachable ({type(exc).__name__}); not called",
            ) from None
        info = r.json() if r.status_code == 200 else {}
        model = info.get("model") if isinstance(info.get("model"), dict) else {}
        status = info.get("status") if isinstance(info.get("status"), dict) else {}
        reported = {
            "repository": model.get("repository"),
            "revision": model.get("revision"),
            "url": (status.get("url") or "").rstrip("/") or None,
            "state": status.get("state"),
        }
        mismatch = [
            k
            for k, want in (("repository", model_id), ("revision", hf_revision), ("url", endpoint))
            if reported[k] != want
        ]
        if r.status_code != 200 or mismatch:
            raise GymError(
                "HASH_MISMATCH",
                "The HF Endpoints API does not report this endpoint serving the pinned revision of this model",
                {
                    "pinned": hf_revision,
                    "model_id": model_id,
                    "endpoint_url": endpoint,
                    "reported": reported,
                    "mismatch": mismatch,
                    "hf_api_status": r.status_code,
                    "shape": _key_names(info),
                    **(
                        {"excerpt": scrub(r.text, list(auth.values()))[:EXCERPT]}
                        if r.status_code != 200
                        else {}
                    ),
                },
            )
        return reported

    def hf_wake(self, serving, max_wait=WAKE_MAX_S, sleep=time.sleep, clock=time.monotonic):
        """Wait for a scaled-to-zero vLLM endpoint: GET /v1/models (no inference) until it answers, with backoff, up to
        `max_wait` seconds. The worker calls it before an episode's clock starts (never a step, never a timeout)."""
        endpoint = hf_endpoint((serving or {}).get("endpoint_url"))
        auth = self._hf_auth()
        started, i = clock(), 0
        with self._client(30) as client:
            while True:
                code, entry = _vllm_models(client, endpoint, auth)
                if code == 200 and entry:
                    return {
                        "waited_s": round(clock() - started, 1),
                        "served_model": entry.get("id"),
                        "max_model_len": entry.get("max_model_len"),
                    }
                if code not in (0, 502, 503, 504):
                    raise GymError("LIVE_UNAVAILABLE", f"Endpoint answered {code} to /v1/models")
                pause = WAKE_BACKOFF_S[min(i, len(WAKE_BACKOFF_S) - 1)]
                if clock() - started + pause > max_wait:
                    raise GymError(
                        "LIVE_UNAVAILABLE",
                        f"The endpoint did not wake within {round(max_wait / 60)} min (last answer {code or 'no connection'})",
                    )
                sleep(pause)
                i += 1

    def hf_limits(self, serving):
        """The endpoint's context for the New-model clamp: vLLM's /v1/models max_model_len (no inference, no wait)."""
        endpoint = hf_endpoint((serving or {}).get("endpoint_url"))
        with self._client(30) as client:
            code, entry = _vllm_models(client, endpoint, self._hf_auth())
        if code != 200 or not entry:
            raise GymError(
                "LIVE_UNAVAILABLE",
                "The endpoint is asleep or starting; Test now wakes it (up to 10 min)",
            )
        return {
            "engine": "vllm",
            "max_total": entry.get("max_model_len"),
            "served_model": entry.get("id"),
        }

    def _vllm(
        self,
        client,
        retries,
        key,
        model_id,
        serving,
        hf_revision,
        system,
        turns,
        max_output_tokens,
        temperature,
    ):
        """vLLM's OpenAI-compatible chat on the owner's endpoint, after the revision check (HF Endpoints API) and with
        the endpoint awake (the worker and Test now wake it first; asleep here is refused, never waited on)."""
        auth = {"Authorization": f"Bearer {key.get_secret_value()}"}
        reported = self._hf_check(client, auth, serving, model_id, hf_revision)
        endpoint = hf_endpoint(serving["endpoint_url"])
        code, entry = _vllm_models(client, endpoint, auth)
        if code != 200 or not entry:
            raise GymError(
                "LIVE_UNAVAILABLE", "The endpoint is asleep or starting (scale-to-zero); not sent"
            )
        body = {
            "model": entry.get("id") or model_id,
            "messages": ([{"role": "system", "content": system}] if system else []) + turns,
            "max_tokens": max_output_tokens,
        }
        if temperature is not None:
            body["temperature"] = temperature
        out = _openai(self._postr(retries, client, f"{endpoint}/v1/chat/completions", auth, body))
        return replace(
            out,
            endpoint={
                "engine": "vllm",
                "repository": reported["repository"],
                "revision": reported["revision"],
                "revision_source": "HF Endpoints API",
                "served_model": entry.get("id"),
                "max_model_len": entry.get("max_model_len"),
                "state": reported["state"],
            },
        )

    def complete(
        self,
        provider,
        model_id,
        messages,
        *,
        max_output_tokens=1024,
        temperature=None,
        timeout_s=60,
        serving=None,
        hf_revision=None,
        prompt_caching=False,
    ):
        """messages: [{"role": "system"|"user"|"assistant", "content": str}]. `prompt_caching` (the model version's
        params.prompt_caching; Anthropic and Claude on Vertex only): cache markers on the system prompt and the latest
        turn."""
        retries = []
        out = self._complete(
            provider,
            model_id,
            messages,
            retries,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            timeout_s=timeout_s,
            serving=serving,
            hf_revision=hf_revision,
            prompt_caching=prompt_caching,
        )
        return replace(out, retries=tuple(retries)) if retries else out

    def _complete(
        self,
        provider,
        model_id,
        messages,
        retries,
        *,
        max_output_tokens,
        temperature,
        timeout_s,
        serving,
        hf_revision,
        prompt_caching=False,
    ):
        if provider not in PROVIDERS:
            raise GymError("VALIDATION_FAILED", f"Unknown live provider {provider}")
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        turns = [m for m in messages if m["role"] != "system"]
        key = self._key(provider)
        with self._client(timeout_s) as client:
            if provider == "anthropic":
                return _anthropic(
                    self._postr(
                        retries,
                        client,
                        "https://api.anthropic.com/v1/messages",
                        {
                            "x-api-key": key.get_secret_value(),
                            "anthropic-version": ANTHROPIC_VERSION,
                        },
                        _anthropic_body(
                            model_id, system, turns, max_output_tokens, temperature, prompt_caching
                        ),
                    )
                )
            if provider in HOSTED:
                body = {
                    "model": model_id,
                    "messages": ([{"role": "system", "content": system}] if system else []) + turns,
                    "max_tokens": max_output_tokens,
                }
                if temperature is not None:
                    body["temperature"] = temperature
                if provider == "together" and model_id in _TOGETHER_STREAM_ONLY:
                    body["stream"] = True
                return _openai(
                    self._postr(
                        retries,
                        client,
                        f"{hosted_base(provider, serving)}/chat/completions",
                        {"Authorization": f"Bearer {key.get_secret_value()}"},
                        body,
                    ),
                    together=provider == "together",
                )
            if provider == "openai":
                body = {
                    "model": model_id,
                    "messages": ([{"role": "system", "content": system}] if system else []) + turns,
                    "max_completion_tokens": max_output_tokens,
                    "store": False,
                }
                if temperature is not None:
                    body["temperature"] = temperature
                return _openai(
                    self._postr(
                        retries,
                        client,
                        "https://api.openai.com/v1/chat/completions",
                        {"Authorization": f"Bearer {key.get_secret_value()}"},
                        body,
                    )
                )
            if provider == "google":
                return _gemini(
                    self._postr(
                        retries,
                        client,
                        f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent",
                        {"x-goog-api-key": key.get_secret_value()},
                        _gemini_body(system, turns, max_output_tokens, temperature),
                    )
                )
            if provider == "vertex":
                project, region = self.vertex or vertex_location()
                base = f"https://{region}-aiplatform.googleapis.com/v1/projects/{project}/locations/{region}/publishers"
                auth = {"Authorization": f"Bearer {key.get_secret_value()}"}
                if model_id.startswith("claude"):
                    body = _anthropic_body(
                        model_id, system, turns, max_output_tokens, temperature, prompt_caching
                    )
                    body.pop("model")
                    body["anthropic_version"] = VERTEX_ANTHROPIC_VERSION
                    return _anthropic(
                        self._postr(
                            retries,
                            client,
                            f"{base}/anthropic/models/{model_id}:rawPredict",
                            auth,
                            body,
                        )
                    )
                return _gemini(
                    self._postr(
                        retries,
                        client,
                        f"{base}/google/models/{model_id}:generateContent",
                        auth,
                        _gemini_body(system, turns, max_output_tokens, temperature),
                    )
                )
            # huggingface: a hosted Inference Endpoint serving the pinned revision
            if (serving or {}).get("engine") == "vllm":
                return self._vllm(
                    client,
                    retries,
                    key,
                    model_id,
                    serving,
                    hf_revision,
                    system,
                    turns,
                    max_output_tokens,
                    temperature,
                )
            endpoint = hf_endpoint((serving or {}).get("endpoint_url"))
            auth = {"Authorization": f"Bearer {key.get_secret_value()}"}
            try:
                info = client.get(f"{endpoint}/info", headers=auth)
            except httpx.HTTPError as exc:
                raise GymError(
                    "LIVE_UNAVAILABLE", f"Endpoint not reachable: {type(exc).__name__}"
                ) from None
            info_body = info.json() if info.status_code == 200 else {}
            served = info_body.get("model_sha")
            if not hf_revision or served != hf_revision:
                raise GymError(
                    "HASH_MISMATCH",
                    "The endpoint does not serve the pinned revision",
                    {"pinned": hf_revision, "served": served},
                )
            body = {
                "model": "tgi",
                "messages": ([{"role": "system", "content": system}] if system else []) + turns,
                "max_tokens": max_output_tokens,
            }
            if temperature is not None:
                body["temperature"] = temperature
            out = _openai(
                self._postr(retries, client, f"{endpoint}/v1/chat/completions", auth, body)
            )
            return replace(
                out,
                endpoint={
                    k: info_body.get(k)
                    for k in ("model_id", "model_sha", "max_input_tokens", "max_total_tokens")
                },
            )


def _vllm_names(serving):
    ns, name = (serving or {}).get("namespace"), (serving or {}).get("endpoint_name")
    if not (
        isinstance(ns, str) and HF_NAME.match(ns) and isinstance(name, str) and HF_NAME.match(name)
    ):
        raise GymError(
            "HASH_MISMATCH", "The endpoint's namespace and name are needed to check its revision"
        )
    return ns, name


def _key_names(info):
    """The HF Endpoints API answer's key names only (never values): top level, under model and status, and under any
    other object at the top level, so a response that differs from the documented shape can be read right."""
    info = info if isinstance(info, dict) else {}

    def keys(v):
        return sorted(v) if isinstance(v, dict) else []

    return {
        "top": keys(info),
        "model": keys(info.get("model")),
        "status": keys(info.get("status")),
        "nested": {
            k: keys(v)
            for k, v in sorted(info.items())
            if isinstance(v, dict) and k not in ("model", "status")
        },
    }


def _vllm_models(client, endpoint, auth):
    """vLLM's /v1/models: (status, the served model's entry or None). No inference."""
    try:
        r = client.get(f"{endpoint}/v1/models", headers=auth)
    except httpx.HTTPError as exc:
        return 0, {"error": type(exc).__name__}
    if r.status_code != 200:
        return r.status_code, None
    data = (r.json() or {}).get("data") or []
    return 200, (data[0] if data and isinstance(data[0], dict) else None)


CHECK_URLS = {
    "anthropic": (
        "https://api.anthropic.com/v1/models",
        lambda k: {"x-api-key": k, "anthropic-version": ANTHROPIC_VERSION},
    ),
    "openai": ("https://api.openai.com/v1/models", lambda k: {"Authorization": f"Bearer {k}"}),
    "google": (
        "https://generativelanguage.googleapis.com/v1beta/models",
        lambda k: {"x-goog-api-key": k},
    ),
    "huggingface": (
        "https://huggingface.co/api/whoami-v2",
        lambda k: {"Authorization": f"Bearer {k}"},
    ),
    **{
        p: (f"{base}/models", lambda k: {"Authorization": f"Bearer {k}"})
        for p, base in HOSTED.items()
    },
}


MAX_SERVED = 500


def served_models(provider, body):
    """The model ids a provider's model list names (names only, at most MAX_SERVED, sorted): OpenAI-compatible and
    Anthropic {"data": [{"id"}]}, Together [{"id"}], Google {"models": [{"name": "models/…"}]}."""
    if provider == "google":
        items = [m.get("name") for m in (body or {}).get("models") or [] if isinstance(m, dict)]
        items = [
            i.split("/", 1)[1] if isinstance(i, str) and i.startswith("models/") else i
            for i in items
        ]
    else:
        rows = (
            body
            if isinstance(body, list)
            else (body or {}).get("data")
            if isinstance(body, dict)
            else []
        )
        items = [m.get("id") for m in rows or [] if isinstance(m, dict)]
    ids = sorted({i for i in items if isinstance(i, str) and 0 < len(i) <= 200})
    return ids[:MAX_SERVED]


def check_key(gw, provider, with_models=False):
    """A key test that costs nothing: list models (or who-am-I). Vertex: the ADC token is obtained. → (valid, note),
    or with `with_models` (valid, note, the served model ids or None)."""
    key = gw._key(provider)
    if provider == "vertex":
        out = (True, "Application Default Credentials returned a token")
        return (*out, None) if with_models else out
    url, headers = CHECK_URLS[provider]
    sent = headers(key.get_secret_value())
    with gw._client(20) as client:
        try:
            r = client.get(url, headers=sent)
        except httpx.HTTPError as exc:
            raise GymError(
                "LIVE_UNAVAILABLE", f"Provider not reachable: {type(exc).__name__}"
            ) from None
    if r.status_code == 200:
        models = None
        if with_models and provider != "huggingface":
            try:
                models = served_models(provider, r.json())
            except ValueError:
                models = None
        out = (True, "The provider accepted the key")
        return (*out, models) if with_models else out
    answer = provider_answer(r, [key.get_secret_value(), *sent.values()])
    if r.status_code in (401, 403):
        out = (False, f"The provider refused the key ({r.status_code}): {answer['excerpt']}")
        return (*out, None) if with_models else out
    raise GymError("LIVE_UNAVAILABLE", f"Provider answered {r.status_code}", answer)


# Minimum cacheable prompt per model, from the Claude API reference (claude-api skill, shared/prompt-caching.md,
# "Minimum cacheable prefix is model-dependent"; it says to check the prompt caching docs before relying on the 5.x
# values): 512 tokens on Opus 5.5 / 5, Fable 5.x, Mythos 5.x, Sonnet 5.5 and Haiku 5.5; 1024 on Opus 4.8, Sonnet 5,
# Sonnet 4.x, Opus 4/4.1; 2048 on Opus 4.7 and Haiku 3.5; 4096 on Opus 4.6 / 4.5 and Haiku 4.5. A shorter prompt is
# silently not cached, so below it no marker is sent.
CACHE_MINIMUM = (
    ("claude-opus-4-8", 1024),
    ("claude-opus-4-7", 2048),
    ("claude-opus-4-6", 4096),
    ("claude-opus-4-5", 4096),
    ("claude-opus-4", 1024),
    ("claude-haiku-4-5", 4096),
    ("claude-3-5-haiku", 2048),
    ("claude-sonnet-5-5", 512),
    ("claude-sonnet-5", 1024),
    ("claude-sonnet-4", 1024),
    ("claude-opus-5", 512),
    ("claude-fable-5", 512),
    ("claude-mythos-5", 512),
    ("claude-haiku-5-5", 512),
)
CACHE_MARK = {
    "type": "ephemeral"
}  # 5-minute TTL: an agent's turns are seconds apart, each read refreshes it


def cache_minimum(model_id):
    for prefix, n in CACHE_MINIMUM:
        if str(model_id).startswith(prefix):
            return n
    return 4096  # unknown model: the largest documented minimum


def _blocks(text, mark=False):
    block = {"type": "text", "text": text}
    return [{**block, "cache_control": CACHE_MARK} if mark else block]


def _anthropic_body(model_id, system, turns, max_output_tokens, temperature, prompt_caching=False):
    """With `prompt_caching`, every turn is a text block (the same text, append-only: an earlier turn is never edited or
    reordered); the system prompt and the latest turn carry the marker, so each call reads the prefix the last one
    wrote. Two breakpoints of the API's four. Below the model's minimum nothing is marked."""
    est = (
        len(system) + sum(len(str(m["content"])) for m in turns)
    ) // 4  # a low estimate, so never over-marked
    mark = bool(prompt_caching) and est >= cache_minimum(model_id)
    if mark:
        turns = [
            {"role": m["role"], "content": _blocks(m["content"], i == len(turns) - 1)}
            for i, m in enumerate(turns)
        ]
    body = {"model": model_id, "max_tokens": max_output_tokens, "messages": turns}
    if system:
        body["system"] = _blocks(system, True) if mark else system
    if temperature is not None:
        body["temperature"] = temperature
    return body


def _reported(usage, key):
    value = usage.get(key) if isinstance(usage, dict) else None
    return value if type(value) is int and value >= 0 else None


def _report_usage(
    input_tokens, output_tokens, cache_read=None, cache_write=None, *, input_includes_cache=False
):
    if input_includes_cache and input_tokens is not None and cache_read is not None:
        input_tokens = input_tokens - cache_read if cache_read <= input_tokens else None
    return {
        "input": input_tokens,
        "output": output_tokens,
        "cache_read": cache_read,
        "cache_write": cache_write,
    }


def _anthropic(data):
    usage = data.get("usage") or {}
    stop_details = data.get("stop_details")
    return Completion(
        text="".join(
            b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text"
        ),
        tokens_in=int(usage.get("input_tokens") or 0),
        tokens_out=int(usage.get("output_tokens") or 0),
        model_returned=data.get("model"),
        request_id=data.get("id"),
        finish_reason=data.get("stop_reason"),
        raw_usage=usage,
        cache_write_tokens=int(usage.get("cache_creation_input_tokens") or 0),
        cache_read_tokens=int(usage.get("cache_read_input_tokens") or 0),
        stop_details=stop_details if isinstance(stop_details, dict) else None,
        report_usage=_report_usage(
            _reported(usage, "input_tokens"),
            _reported(usage, "output_tokens"),
            _reported(usage, "cache_read_input_tokens"),
            _reported(usage, "cache_creation_input_tokens"),
        ),
    )


_THINK_OPEN, _THINK_CLOSE = "<think>", "</think>"
_THINK = re.compile(r"<think>(.*?)</think>", re.DOTALL)


def split_thinking(content):
    """(the answer, the chain of thought or None) of a reply that may write its thinking into the content inside
    <think>…</think> (DeepSeek-R1 and its distillations). A chat template may open the tag in the prompt, so the reply
    starts inside it and only the closing tag is there. Thinking that never closed (the reply ran out of tokens while
    thinking) leaves no answer. A reply without the tags, or that is JSON as it stands, is the answer unchanged."""
    if not isinstance(content, str) or (_THINK_OPEN not in content and _THINK_CLOSE not in content):
        return content, None
    try:
        json.loads(content)
        return content, None
    except ValueError:
        pass
    text, parts = content, []
    head, closed, tail = text.partition(_THINK_CLOSE)
    if closed and _THINK_OPEN not in head:
        parts.append(head)
        text = tail
    parts += _THINK.findall(text)
    text = _THINK.sub("", text)
    opened = text.find(_THINK_OPEN)
    if opened != -1:
        parts.append(text[opened + len(_THINK_OPEN) :])
        text = text[:opened]
    thought = "\n\n".join(x.strip() for x in parts if x.strip())
    return text.strip(), thought or None


def _openai_stream(response, retries):
    """Assemble one streamed completion with its provider-reported usage."""
    content, reasoning = [], []
    usage = model = request_id = finish = None
    done = False
    try:
        if response.headers.get("Content-Type", "").split(";", 1)[0] != "text/event-stream":
            raise ValueError("Expected an event stream")
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line.removeprefix("data:").strip()
            if data == "[DONE]":
                done = True
                break
            event = json.loads(data)
            if event.get("error"):
                raise ValueError("Provider reported an in-stream error")
            if event.get("id") and request_id and event["id"] != request_id:
                raise ValueError("Mixed completion identities")
            request_id = event.get("id") or request_id
            model = event.get("model") or model
            if event.get("usage") is not None:
                usage = event["usage"]
            for choice in event.get("choices", ()):
                if choice.get("index", 0) != 0:
                    raise ValueError("Unexpected additional completion")
                delta = choice.get("delta") or {}
                content.append(delta.get("content") or "")
                reasoning.append(delta.get("reasoning") or delta.get("reasoning_content") or "")
                finish = choice.get("finish_reason") or finish
        if (
            not done
            or not finish
            or any(
                _reported(usage or {}, name) is None
                for name in ("prompt_tokens", "completion_tokens")
            )
        ):
            raise ValueError("Missing terminal status or billable usage")
        message = {"content": "".join(content), "reasoning": "".join(reasoning)}
    except (AttributeError, TypeError, ValueError):
        # A successful HTTP status alone does not settle a possibly charged request.
        raise Ambiguous(
            "Provider stream did not establish a completed and metered response; not retried",
            {"retries": list(retries)} if retries else None,
        ) from None
    return {
        "id": request_id,
        "model": model,
        "usage": usage,
        "choices": [{"message": message, "finish_reason": finish}],
    }


def _openai(data, *, together=False):
    usage = data.get("usage") or {}
    prompt = _reported(usage, "prompt_tokens")
    details = usage.get("prompt_tokens_details")
    cache = _reported(details, "cached_tokens")
    settled_cache = 0
    invalid_cache = False
    if together:
        flat_cache = _reported(usage, "cached_tokens")
        invalid_cache = (
            ("cached_tokens" in usage and flat_cache is None)
            or (isinstance(details, dict) and "cached_tokens" in details and cache is None)
            or (cache is not None and flat_cache is not None and cache != flat_cache)
        )
        if cache is None:
            cache = flat_cache
        if cache is not None:
            invalid_cache |= prompt is None or cache > prompt
        if invalid_cache:
            cache = None
        settled_cache = cache or 0
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    text, thought = split_thinking(message.get("content") or "")
    field = next(
        (
            message[k]
            for k in ("reasoning", "reasoning_content")
            if isinstance(message.get(k), str) and message[k].strip()
        ),
        None,
    )
    sources = [
        name for name, v in (("reasoning field", field), ("<think> in the reply", thought)) if v
    ]
    return Completion(
        text=text,
        tokens_in=int(usage.get("prompt_tokens") or 0) - settled_cache,
        tokens_out=int(usage.get("completion_tokens") or 0),
        model_returned=data.get("model"),
        request_id=data.get("id"),
        finish_reason=choice.get("finish_reason"),
        raw_usage=usage,
        cache_read_tokens=settled_cache,
        reasoning="\n\n".join(v for v in (field, thought) if v) or None,
        reasoning_source=" and ".join(sources) or None,
        report_usage=_report_usage(
            None if invalid_cache else prompt,
            _reported(usage, "completion_tokens"),
            cache,
            input_includes_cache=True,
        ),
    )


def _gemini_body(system, turns, max_output_tokens, temperature):
    body = {
        "contents": [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in turns
        ],
        "generationConfig": {"maxOutputTokens": max_output_tokens},
    }
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    if temperature is not None:
        body["generationConfig"]["temperature"] = temperature
    return body


def _gemini(data):
    usage = data.get("usageMetadata") or {}
    output_tokens = _reported(usage, "candidatesTokenCount")
    thought_tokens = _reported(usage, "thoughtsTokenCount")
    cand = (data.get("candidates") or [{}])[0]
    return Completion(
        text="".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or []),
        tokens_in=int(usage.get("promptTokenCount") or 0),
        tokens_out=int(usage.get("candidatesTokenCount") or 0)
        + int(usage.get("thoughtsTokenCount") or 0),
        model_returned=data.get("modelVersion"),
        request_id=data.get("responseId"),
        finish_reason=cand.get("finishReason"),
        raw_usage=usage,
        report_usage=_report_usage(
            _reported(usage, "promptTokenCount"),
            output_tokens + (thought_tokens or 0) if output_tokens is not None else None,
            _reported(usage, "cachedContentTokenCount"),
            input_includes_cache=True,
        ),
    )


def parse_json(text):
    """The first JSON object in a model's answer (the agent and judge protocols answer in JSON)."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            value, _ = decoder.raw_decode(text, start)
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
        start = text.find("{", start + 1)
    return None
