import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import anthropic
import httpx
import pytest

from anvil.rlgym.common import GymError
from anvil.rlgym.judge import calibration_set, providers, readiness
from anvil.rlgym.judge.families import GOOGLE

KEY = "synthetic-claude-writer-key"
CASE = {"case_id": "case-1", "facts": {"name": "PRIVATE CASE FACT"}, "right_answer": "PRIVATE ANSWER"}
POINT = {"id": "p1", "text": "PRIVATE COVER TEXT"}


@pytest.fixture(autouse=True)
def fake_settings(monkeypatch):
    monkeypatch.setattr(providers, "_private_values", lambda: {"RLGYM_JUDGE_ANTHROPIC_KEY": KEY})


@pytest.mark.parametrize(("model", "supports_temperature"), [
    ("claude-sonnet-5-5", False),
    ("claude-fable-5", False),
    ("claude-opus-5-1", False),
    ("claude-haiku-5", False),
    ("claude-haiku-4-5", True),
])
def test_claude_judge_and_writer_share_sampling_rules(monkeypatch, model, supports_temperature):
    usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    reply = SimpleNamespace(content=[SimpleNamespace(type="text", text="Narrative.")], usage=usage)
    create = Mock(return_value=reply)
    client = Mock(return_value=SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(anthropic, "Anthropic", client)

    assert providers.AnthropicJudge(model).complete("judge system", "judge input") == "Narrative."
    assert providers.AnthropicWriter(model).write(CASE, [POINT], []) == "Narrative."

    for call, temperature in zip(create.call_args_list, (0, 0.7), strict=True):
        parameters = call.kwargs
        assert parameters["model"] == model
        sampling = {key: parameters[key] for key in ("temperature", "top_k", "top_p") if key in parameters}
        assert sampling == ({"temperature": temperature} if supports_temperature else {})
    assert all(call.kwargs["max_retries"] == 0 for call in client.call_args_list)


def test_writer_rejection_becomes_the_calibration_step_gap(monkeypatch):
    def reject(request):
        payload = json.loads(request.content)
        return httpx.Response(400, json={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": (
                    f"Model is unavailable. {KEY} {CASE['facts']['name']}\n"
                    f"{payload['system']}\n{payload['messages'][0]['content']}"
                ),
            },
            "debug": "PRIVATE RESPONSE DETAIL",
        })

    real_client = anthropic.Anthropic
    with httpx.Client(transport=httpx.MockTransport(reject)) as transport:
        monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real_client(http_client=transport, **kw))
        writer = providers.AnthropicWriter()
        step = {"name": "Decide"}
        item = {"step": step["name"], "evaluator_id": readiness.WORDING, "judge_points": [POINT]}
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = {"slug": "workspace"}
        conn.transaction.return_value = nullcontext()
        monkeypatch.setattr(readiness, "system_scope", lambda _: nullcontext(conn))
        monkeypatch.setattr(readiness, "_export", lambda *_: ({}, []))
        monkeypatch.setattr(readiness, "_document", lambda *_: {"points": [POINT]})
        monkeypatch.setattr(calibration_set, "ensure_version", lambda *_: {
            "id": "judge-version", "document": {"points": [POINT]},
        })
        existing = {"id": "other", "document": {"writing": {"contract": 2}}}
        monkeypatch.setattr(calibration_set, "latest_set", lambda *args: None if args[-1] == GOOGLE else existing)
        save = Mock()
        monkeypatch.setattr(calibration_set, "save_set", save)

        readiness.prepare(
            {"workspace_id": "ws", "project_id": "project", "export_id": "export", "actor_name": "Operator"},
            [item], {"template": {"steps": [step]}}, [], cases=[CASE],
            make_writers=lambda *_: {GOOGLE: writer},
        )

    assert item["status"] == "Blocked"
    assert "Model is unavailable." in item["gap"]
    assert KEY not in item["gap"] and "PRIVATE" not in item["gap"]
    assert providers.WRITER_SYSTEM not in item["gap"]
    save.assert_not_called()


@pytest.mark.parametrize(("failure", "reason"), [
    ("unstructured", "HTTP 400"),
    ("connection", "Connection error."),
])
def test_writer_handles_unstructured_and_connection_errors(monkeypatch, failure, reason):
    def reject(request):
        if failure == "connection":
            raise httpx.ConnectError("PRIVATE CONNECTION DETAIL")
        return httpx.Response(400, text="PRIVATE RESPONSE DETAIL")

    real_client = anthropic.Anthropic
    with httpx.Client(transport=httpx.MockTransport(reject)) as transport:
        monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real_client(http_client=transport, **kw))
        with pytest.raises(GymError, match=reason) as error:
            providers.AnthropicWriter().write(CASE, [POINT], [])

    assert error.value.code == "CONTENT_BLOCKED"
    assert "PRIVATE" not in error.value.message
