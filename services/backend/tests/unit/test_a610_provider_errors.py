import json
import logging
from urllib.parse import quote

import anthropic
import httpx
import pytest
from google import genai

from anvil.rlgym import integrations
from anvil.rlgym.common import GymError
from anvil.rlgym.judge import providers

CREDENTIAL = "fixture/credential+value"
CASE = {"case_id": "fixture"}
OPERATIONS = (
    ("anthropic_judge", "Anthropic judge"),
    ("anthropic_writer", "Anthropic calibration writer"),
    ("gemini_judge", "Google Gemini judge"),
    ("gemini_writer", "Google Gemini calibration writer"),
)
REFUSALS = (
    (400, "invalid_request_error", "INVALID_ARGUMENT", "The model cannot process this request."),
    (403, "permission_error", "PERMISSION_DENIED", "This model is unavailable to the project."),
    (404, "not_found_error", "NOT_FOUND", "The named model was not found."),
    (429, "rate_limit_error", "RESOURCE_EXHAUSTED", "The request exceeded the quota."),
)


@pytest.fixture
def invoke(monkeypatch):
    monkeypatch.setattr(providers, "_private_values", lambda: {
        "RLGYM_JUDGE_ANTHROPIC_KEY": CREDENTIAL,
        "RLGYM_JUDGE_GOOGLE_KEY": CREDENTIAL,
        "RLGYM_JUDGE_GOOGLE_MODEL": "gemini-fixture",
    })
    monkeypatch.setattr(integrations, "_headers", lambda extra, **_: {**extra, "Authorization": f"Bearer {CREDENTIAL}"})
    monkeypatch.setattr(integrations, "forge_url", lambda: "https://authoring.invalid")
    anthropic_client, google_client, http_client = anthropic.Anthropic, genai.Client, httpx.Client

    def run(operation, transport):
        with http_client(transport=httpx.MockTransport(transport)) as client:
            if operation.startswith("anthropic"):
                monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: anthropic_client(http_client=client, **kwargs))
                if operation == "anthropic_writer":
                    return providers.AnthropicWriter().write(CASE, [], [])
                return providers.AnthropicJudge().complete("Fixture system", "Fixture input")
            if operation == "gemini_judge":
                monkeypatch.setattr(genai, "Client", lambda **kwargs: google_client(
                    http_options=genai.types.HttpOptions(httpx_client=client), **kwargs,
                ))
                return providers.GeminiJudge().complete("Fixture system", "Fixture input")
            monkeypatch.setattr(httpx, "Client", lambda **kwargs: http_client(
                transport=httpx.MockTransport(transport), **kwargs,
            ))
            writer = providers.AuthoringGeminiWriter.__new__(providers.AuthoringGeminiWriter)
            writer.export_sha256, writer.workspace = "fixture-export", "fixture"
            return writer.write(CASE, [], [])

    return run


def refusal(operation, status, code, message):
    if operation.startswith("anthropic"):
        return httpx.Response(status, json={
            "type": "error", "error": {"type": code, "message": message}, "debug": "PRIVATE WIRE DETAIL",
        })
    if operation == "gemini_judge":
        return httpx.Response(status, json={
            "error": {"code": status, "status": code, "message": message, "details": ["PRIVATE WIRE DETAIL"]},
        })
    return httpx.Response(502, json={
        "error": "CALIBRATION_VERTEX_FAILED",
        "message": "The Gemini calibration writer failed.",
        "details": {"status": status, "code": code, "message": message},
    })


@pytest.mark.parametrize(("operation", "label"), OPERATIONS)
@pytest.mark.parametrize(("status", "anthropic_code", "google_code", "message"), REFUSALS)
def test_provider_status_is_shown_and_logged_once(invoke, caplog, operation, label, status, anthropic_code, google_code, message):
    code = anthropic_code if operation.startswith("anthropic") else google_code
    attempts = []

    def reject(request):
        attempts.append(request.method)
        assert json.loads(request.content)
        return refusal(operation, status, code, f"   {message}\n ")

    with caplog.at_level(logging.WARNING, logger=providers.__name__), pytest.raises(GymError) as caught:
        invoke(operation, reject)

    assert caught.value.code == "CONTENT_BLOCKED"
    assert caught.value.message == f"{label} failed: HTTP {status} · {code} · {message}"
    assert [record.message for record in caplog.records if record.name == providers.__name__] == [caught.value.message]
    assert attempts == ["POST"]
    assert caught.value.__suppress_context__


@pytest.mark.parametrize(("operation", "label"), OPERATIONS)
def test_diagnostic_redacts_credentials_and_queries_before_trimming(invoke, caplog, operation, label):
    message = (
        f"Rejected {CREDENTIAL} and {quote(CREDENTIAL, safe='')} "
        'access_token="secret-token-value" Bearer fixture-bearer '
        "https://user:fixture-password@provider.invalid/v1/model?arbitrary=fixture-query&other=value "
        "\n" + "x" * 400 + "tail"
    )
    with pytest.raises(GymError) as caught:
        invoke(operation, lambda _: refusal(operation, 403, "PERMISSION_DENIED", message))

    assert caught.value.message.startswith(f"{label} failed: HTTP 403")
    assert "https://provider.invalid/v1/model" in caught.value.message
    assert "tail" not in caught.value.message
    assert "\n" not in caught.value.message
    for value in (CREDENTIAL, quote(CREDENTIAL, safe=""), "secret-token-value", "fixture-bearer",
                  "fixture-password", "fixture-query"):
        assert value not in caught.value.message and value not in caplog.text
    assert caught.value.message in caplog.text


@pytest.mark.parametrize(("operation", "label"), OPERATIONS)
def test_network_errors_are_shown_and_logged(invoke, caplog, operation, label):
    def fail(request):
        raise httpx.ConnectError(f"DNS failed for https://provider.invalid?debug={CREDENTIAL}", request=request)

    with pytest.raises(GymError) as caught:
        invoke(operation, fail)
    assert caught.value.message.startswith(label if operation != "gemini_writer" else "Authoring connection")
    assert "Connection error." in caught.value.message or "DNS failed" in caught.value.message
    assert "HTTP" not in caught.value.message
    assert CREDENTIAL not in caplog.text and "?debug=" not in caplog.text
    assert caught.value.message in caplog.text


def test_vertex_network_error_crosses_authoring(invoke, caplog):
    with pytest.raises(GymError) as caught:
        invoke("gemini_writer", lambda _: refusal("gemini_writer", None, "TimeoutError", "The request timed out."))

    assert caught.value.message == "Google Gemini calibration writer failed: TimeoutError · The request timed out."
    assert caught.value.message in caplog.text
