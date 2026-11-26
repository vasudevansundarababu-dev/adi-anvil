"""Hugging Face Inference Endpoint on vLLM (coordinator, 26 Nov 2026: the owner's openai/gpt-oss-120b endpoint from HF's
catalog recipe; the catalog offers vLLM, not TGI). Held for the owner's go.

1. The revision is checked through HF's Inference Endpoints API (GET /v2/endpoint/{namespace}/{name}, the owner's
   HF_TOKEN), at a fixed host: the endpoint's model repository and revision must equal the model id and the pinned
   40-character commit, and the endpoint's own URL must be the URL called. A mismatch, a missing field, "main" or no
   pin blocks (HASH_MISMATCH) before anything is sent to the model. The report says "revision per the HF Endpoints API".
2. Max context comes from vLLM's /v1/models max_model_len (in place of TGI /info) for the New-model clamp.
3. Chat goes to vLLM's OpenAI-compatible /v1/chat/completions on the owner's URL (*.endpoints.huggingface.cloud only).
4. Scale-to-zero: the first call after idle gets 503 while the endpoint wakes. The worker waits for it (GET /v1/models,
   no inference) with backoff up to 10 minutes before the episode's clock starts, so the wait is never an episode step
   or part of a timeout; the lease is extended while it waits. Test now wakes it the same way.

The fixtures follow the documented response shapes (HF Endpoints API; vLLM's OpenAI server); they were not recorded
from a live endpoint (no live calls). Field names are confirmed at the first live Test now, and every check fails
closed if a field is missing."""

import inspect
import json

import httpx
import pytest
from pydantic import SecretStr

from anvil.rlgym.common import GymError
from anvil.rlgym.live import gateway as gw

PIN = "b5c4ce1d7c0a0a6b0c1e1f9e2f3a4b5c6d7e8f90"
URL = "https://gpt-oss-120b-abc.us-east-1.aws.endpoints.huggingface.cloud"
SERVING = {"mode": "inference_endpoint", "endpoint_url": URL, "engine": "vllm", "namespace": "adi-labs",
           "endpoint_name": "gpt-oss-120b-abc"}
HF_API = {
    "name": "gpt-oss-120b-abc",
    "model": {"repository": "openai/gpt-oss-120b", "revision": PIN, "task": "text-generation",
              "framework": "pytorch", "image": {"vllm": {"url": "vllm/vllm-openai:v0.10.1"}}},
    "status": {"state": "running", "url": URL},
}
MODELS = {"object": "list", "data": [{"id": "openai/gpt-oss-120b", "object": "model", "owned_by": "vllm",
                                      "root": "openai/gpt-oss-120b", "max_model_len": 131072}]}
CHAT = {"id": "chatcmpl-1", "model": "openai/gpt-oss-120b",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "{\"ok\": true}"}}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 8, "total_tokens": 128}}


def fake(api=HF_API, models=(200, MODELS), chat=(200, CHAT)):
    seen = []
    models_answers = list(models) if isinstance(models, list) else [models]

    def handler(r):
        seen.append((r.method, str(r.url), r.headers.get("authorization")))
        if r.url.host == "api.endpoints.huggingface.cloud":
            return httpx.Response(200, json=api) if api is not None else httpx.Response(404, json={})
        if r.url.path == "/v1/models":
            code, body = models_answers.pop(0) if len(models_answers) > 1 else models_answers[0]
            return httpx.Response(code, json=body) if body is not None else httpx.Response(code, text="waking")
        if r.url.path == "/v1/chat/completions":
            return httpx.Response(chat[0], json=chat[1])
        return httpx.Response(404, json={})

    g = gw.Gateway(transport=httpx.MockTransport(handler), credentials={"huggingface": SecretStr("hf_test")})
    return g, seen


def complete(g, revision=PIN, serving=SERVING, model_id="openai/gpt-oss-120b"):
    return g.complete("huggingface", model_id, [{"role": "user", "content": "hi"}], max_output_tokens=64,
                      serving=serving, hf_revision=revision)


def test_a_matching_endpoint_is_called_through_vllm_chat():
    g, seen = fake()
    out = complete(g)
    assert out.text == '{"ok": true}' and out.tokens_in == 120 and out.tokens_out == 8
    assert out.endpoint == {"engine": "vllm", "repository": "openai/gpt-oss-120b", "revision": PIN,
                            "revision_source": "HF Endpoints API", "served_model": "openai/gpt-oss-120b",
                            "max_model_len": 131072, "state": "running"}
    chat = [s for s in seen if s[1].endswith("/v1/chat/completions")]
    assert chat and chat[0][1] == URL + "/v1/chat/completions"
    assert seen[0][1] == "https://api.endpoints.huggingface.cloud/v2/endpoint/adi-labs/gpt-oss-120b-abc"


def test_the_token_goes_only_to_the_hf_api_and_the_allowlisted_endpoint():
    g, seen = fake()
    complete(g)
    hosts = {httpx.URL(u).host for _, u, _ in seen}
    assert hosts == {"api.endpoints.huggingface.cloud", "gpt-oss-120b-abc.us-east-1.aws.endpoints.huggingface.cloud"}
    assert all(a == "Bearer hf_test" for _, _, a in seen)


@pytest.mark.parametrize("api", [
    {**HF_API, "model": {**HF_API["model"], "revision": "f" * 40}},                    # another commit
    {**HF_API, "model": {**HF_API["model"], "repository": "openai/gpt-oss-20b"}},       # another model
    {**HF_API, "status": {**HF_API["status"], "url": URL.replace("abc", "xyz")}},       # another endpoint's URL
    {**HF_API, "model": {"repository": "openai/gpt-oss-120b"}},                          # no revision reported
    {"name": "x"},                                                                       # nothing reported
])
def test_any_mismatch_or_missing_field_blocks_before_the_model_is_called(api):
    g, seen = fake(api=api)
    with pytest.raises(GymError) as e:
        complete(g)
    assert e.value.code == "HASH_MISMATCH"
    assert not any(u.endswith("/v1/chat/completions") for _, u, _ in seen)


def test_an_unanswered_hf_api_blocks():
    g, seen = fake(api=None)
    with pytest.raises(GymError) as e:
        complete(g)
    assert e.value.code == "HASH_MISMATCH"


@pytest.mark.parametrize("revision", ["main", None, "", "b5c4ce1"])
def test_main_or_no_pin_is_blocked_with_nothing_sent(revision):
    g, seen = fake()
    with pytest.raises(GymError) as e:
        complete(g, revision=revision)
    assert e.value.code == "HASH_MISMATCH" and seen == []


def test_an_asleep_endpoint_is_refused_on_the_chat_path_not_retried():
    g, seen = fake(models=(503, None))
    with pytest.raises(GymError) as e:
        complete(g)
    assert e.value.code == "LIVE_UNAVAILABLE" and "asleep" in e.value.message
    assert not any(u.endswith("/v1/chat/completions") for _, u, _ in seen)


def test_a_503_on_the_chat_itself_is_refused_once_never_retried():
    g, seen = fake(chat=(503, {"error": "overloaded"}))
    with pytest.raises(GymError):
        complete(g)
    assert len([s for s in seen if s[1].endswith("/v1/chat/completions")]) == 1


def test_wake_waits_with_backoff_and_reads_the_context():
    g, seen = fake(models=[(503, None), (503, None), (200, MODELS)])
    slept, now = [], [0.0]

    def sleep(s):
        slept.append(s)
        now[0] += s

    out = g.hf_wake(SERVING, max_wait=600, sleep=sleep, clock=lambda: now[0])
    assert out["waited_s"] == sum(slept) and len(slept) == 2 and slept[1] >= slept[0]
    assert out["max_model_len"] == 131072 and out["served_model"] == "openai/gpt-oss-120b"
    assert all(m == "GET" for m, _, _ in seen)  # waking never sends an inference request


def test_wake_gives_up_after_ten_minutes_with_a_clear_reason():
    g, _ = fake(models=(503, None))
    now = [0.0]

    def sleep(s):
        now[0] += s

    with pytest.raises(GymError) as e:
        g.hf_wake(SERVING, max_wait=600, sleep=sleep, clock=lambda: now[0])
    assert e.value.code == "LIVE_UNAVAILABLE" and "10 min" in e.value.message
    assert now[0] <= 600 + 60


def test_serving_names_the_engine_and_the_endpoint():
    from anvil.rlgym.systems import service

    # Absent means TGI: existing models keep TGI's /info path and an unchanged TGI model keeps its config hash (D-052).
    assert "engine" not in service.hf_serving({"endpoint_url": URL})
    s = service.hf_serving(SERVING)
    assert s == SERVING
    for bad in ({**SERVING, "namespace": ""}, {**SERVING, "endpoint_name": "../x"}, {**SERVING, "engine": "sglang"}):
        with pytest.raises(GymError):
            service.hf_serving(bad)


def test_endpoint_limits_feed_the_new_model_clamp():
    from anvil.rlgym.systems import prefill

    g, _ = fake()
    limits = g.hf_limits(SERVING)
    assert limits == {"engine": "vllm", "max_total": 131072, "served_model": "openai/gpt-oss-120b"}
    c = prefill.clamp_output(50000, max_input=prefill.VLLM_INPUT_RESERVE, max_total=limits["max_total"])
    assert c["max_output_tokens"] == 50000  # 131072 - 65536 leaves room for 50000
    c = prefill.clamp_output(50000, max_input=prefill.VLLM_INPUT_RESERVE, max_total=98304)
    assert c["max_output_tokens"] == 32768 and "clamped" in c["note"]


def test_the_worker_wakes_the_endpoint_before_the_episode_clock_starts():
    from anvil.rlgym.runs import worker

    src = inspect.getsource(worker.execute)
    assert src.index("_wake_endpoint(") < src.index("started = time.monotonic()")
    wake = inspect.getsource(worker._wake_endpoint)
    assert "lease_until" in wake and "hf_wake(" in wake


def test_test_now_wakes_a_vllm_endpoint_first():
    from anvil.rlgym.systems import service

    assert "_live_probe(" in inspect.getsource(service.probe_system)
    assert "hf_wake(" in inspect.getsource(service._live_probe)


def test_the_hf_api_host_is_fixed():
    assert gw.HF_ENDPOINTS_API == "https://api.endpoints.huggingface.cloud"
    assert json.dumps(SERVING)  # the serving record holds no secret


def test_the_form_records_the_engine_and_the_endpoint_names():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym/Models.tsx").read_text()
    assert "engine, namespace: namespace.trim(), endpoint_name: endpointName.trim()" in src
    assert "/systems/endpoint-limits?endpoint_url=" in src
    # A model created on the TGI path (e.g. the owner's gpt-oss row, 26 Nov) moves to vLLM as a new version.
    assert "<select value={engine} onChange={(e) => setEngine(e.target.value)}>" in src
    from anvil.rlgym.systems import routes

    route_src = inspect.getsource(routes)
    assert route_src.index('"/systems/endpoint-limits"') < route_src.index('"/systems/{sid}"')


def test_read_limits_is_offered_on_edit_as_new_version_too():
    """26 Nov: the owner moved gpt-oss to vLLM with Edit as new version and found no "Read limits" button: it was shown
    for new models only. On a new version the limits are read too and the clamp applies in the form."""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[4] / "apps/web/src/components/rlgym/Models.tsx").read_text()
    i = src.index("Read limits from the endpoint")
    block = src[src.rindex("{hf &&", 0, i):i]
    assert "!initial.edit" not in block and "engine === 'vllm'" in block
    assert "clampLocal(" in src  # on a new version the clamp is applied in the form (no form-defaults call)


def test_a_failed_revision_check_keeps_what_hf_reported(monkeypatch):
    """The probe keeps the HF Endpoints API's account (repository, revision, url, state; no secret), so a mismatch says
    which field differs."""
    from anvil.rlgym.systems import service

    src = inspect.getsource(service._live_probe)
    assert '"reported"' in src and '"pinned"' in src
    g, _ = fake(api={**HF_API, "status": {**HF_API["status"], "url": URL.replace("abc", "xyz")}})
    with pytest.raises(GymError) as e:
        complete(g)
    assert e.value.details["reported"]["url"].endswith("xyz.us-east-1.aws.endpoints.huggingface.cloud")
    assert e.value.details["mismatch"] == ["url"]


def test_a_failed_check_records_the_responses_key_names_only():
    """If HF's response differs from the documented shape, the probe shows its key names (never values): top level and
    under model and status, so the right field can be read."""
    other = {"name": "x", "modelInfo": {"repo": "openai/gpt-oss-120b", "sha": PIN, "token": "hf_SECRETVALUE123"},
             "status": {"state": "running", "urls": [URL]}}
    g, _ = fake(api=other)
    with pytest.raises(GymError) as e:
        complete(g)
    shape = e.value.details["shape"]
    assert shape == {"top": ["modelInfo", "name", "status"], "model": [], "status": ["state", "urls"],
                     "nested": {"modelInfo": ["repo", "sha", "token"]}}
    assert "hf_SECRETVALUE123" not in json.dumps(e.value.details)


def test_a_refused_hf_api_lookup_says_so_not_mismatch():
    """26 Nov, the owner's gpt-oss: HF's Endpoints API answered 403 "missing permissions: inference.endpoints.read"
    (the token can call the endpoint but not read its details). That is a refused lookup, not a mismatch."""
    forbidden = {"error": "Forbidden: You don't have the required permissions to complete this action, missing "
                          "permissions: inference.endpoints.read", "code": "FORBIDDEN"}

    def handler(r):
        if r.url.host == "api.endpoints.huggingface.cloud":
            return httpx.Response(403, json=forbidden)
        return httpx.Response(200, json=MODELS)

    g = gw.Gateway(transport=httpx.MockTransport(handler), credentials={"huggingface": SecretStr("hf_test")})
    with pytest.raises(GymError) as e:
        complete(g)
    assert e.value.code == "HASH_MISMATCH"  # still blocked, never sent
    assert "refused the lookup (403)" in e.value.message and "inference.endpoints.read" in e.value.message
    assert e.value.details["mismatch"] == []
