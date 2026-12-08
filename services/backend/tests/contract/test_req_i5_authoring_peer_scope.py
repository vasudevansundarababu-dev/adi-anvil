from unittest.mock import Mock

import pytest

from anvil.rlgym import integrations


@pytest.mark.parametrize("dedicated", [False, True])
def test_req_i5_authoring_content_and_receipt_can_use_a_separate_peer_bearer(
    monkeypatch, dedicated
):
    content = Mock(status_code=200, content=b"{}")
    content.json.return_value = {}
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.get.return_value = content
    client.post.return_value = content
    monkeypatch.setattr(integrations.httpx, "Client", Mock(return_value=client))
    monkeypatch.setenv("RLGYM_ANVIL_KEY", "fixture-studio-bearer")
    monkeypatch.setenv("RLGYM_FORGE_URL", "http://127.0.0.1:18242")
    monkeypatch.setenv("RLGYM_STUDIO_URL", "http://127.0.0.1:18080")
    monkeypatch.delenv("RLGYM_AUTHORING_ANVIL_KEY", raising=False)
    if dedicated:
        monkeypatch.setenv("RLGYM_AUTHORING_ANVIL_KEY", "fixture-authoring-bearer")
    expected = "fixture-authoring-bearer" if dedicated else "fixture-studio-bearer"

    integrations._content_read("authoring", "/scoped-review", "test review", 10)
    assert client.get.call_args.args[0] == "http://127.0.0.1:18242/scoped-review"
    assert client.get.call_args.kwargs["headers"]["Authorization"] == f"Bearer {expected}"
    integrations._content_read("studio", "/scoped-compile", "test compile", 10)
    assert client.get.call_args.args[0] == "http://127.0.0.1:18080/scoped-compile"
    assert client.get.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture-studio-bearer"

    row = {
        "id": "diagnostic-receipt",
        "topic": "forge.export_receipt",
        "destination": "forge",
        "payload": {"data": {"receipt_id": "diagnostic-receipt"}},
    }
    integrations.deliver(row)
    assert (
        client.post.call_args.args[0]
        == "http://127.0.0.1:18242/api/v1/integrations/rl-gym/export-receipts"
    )
    assert client.post.call_args.kwargs["headers"]["Authorization"] == f"Bearer {expected}"
    assert client.post.call_args.kwargs["headers"]["Idempotency-Key"] == "diagnostic-receipt"

    integrations.deliver({**row, "payload": {"data": {"_base": "http://127.0.0.1:1"}}})
    assert (
        client.post.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture-studio-bearer"
    )
