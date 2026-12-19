import asyncio

import pytest

from anvil.request_limits import RequestLimits


@pytest.mark.parametrize(
    "headers,chunks,status",
    [
        ([(b"content-length", b"1048577")], [], 413),
        ([], [b"x" * 600000, b"y" * 600000], 413),
        ([(b"content-length", b"-1")], [], 400),
        ([(b"content-length", b"1"), (b"content-length", b"2")], [], 400),
        ([(b"content-length", b"invalid")], [], 400),
        ([], [b"{}"], 200),
    ],
)
def test_size_limit_precedes_parser(headers, chunks, status):
    sent, invoked = [], []

    async def app(scope, receive, send):
        invoked.append(True)
        body = await receive()
        assert body["body"] == b"{}"
        await send({"type": "http.response.start", "status": 200})

    async def receive():
        chunk = chunks.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    async def send(message):
        sent.append(message)

    asyncio.run(
        RequestLimits(app)(
            {"type": "http", "method": "POST", "path": "/api/v1/test", "headers": headers},
            receive,
            send,
        )
    )
    assert sent[0]["status"] == status
    assert bool(invoked) == (status == 200)


@pytest.mark.parametrize("path,length,status", [
    ("/api/v1/workspaces/w/projects/p/zen-grading/intake", 2 * 1024 * 1024, 200),
    ("/api/v1/workspaces/w/projects/p/zen-grading/intake", 8 * 1024 * 1024 + 1, 413),
    ("/api/v1/workspaces/w/projects/p/zen-grading/plan", 2 * 1024 * 1024, 413),
])
def test_library_intake_has_a_larger_limit(path, length, status):
    sent = []

    async def app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200})

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(RequestLimits(app)({"type": "http", "method": "POST", "path": path,
                                    "headers": [(b"content-length", str(length).encode())]}, receive, send))
    assert sent[0]["status"] == status
