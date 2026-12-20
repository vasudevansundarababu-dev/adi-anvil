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


ARRIVAL = "/api/v1/workspaces/w/v4-export-arrivals/0b0f0c0e-0000-4000-8000-000000000001/" + "a" * 64


@pytest.mark.parametrize("method,path,length,status", [
    ("POST", ARRIVAL, 1_300_000, 200),  # a V4 export with the rule library catalog and fact map
    ("POST", ARRIVAL, 8 * 1024 * 1024, 200),
    ("POST", ARRIVAL, 8 * 1024 * 1024 + 1, 413),
    ("POST", ARRIVAL + "/retry", 1_300_000, 413),  # the retry carries no export
    ("GET", ARRIVAL, 1_300_000, 413),
    ("POST", "/api/v1/workspaces/w/projects/p/exports", 1_300_000, 413),  # other routes stay at 1 MB
    ("POST", "/api/v1/workspaces/w/v4-export-arrivals", 1_300_000, 413),
])
def test_v4_export_arrival_has_the_library_limit(method, path, length, status):
    sent = []

    async def app(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200})

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(RequestLimits(app)(
        {"type": "http", "method": method, "path": path, "headers": [(b"content-length", str(length).encode())]},
        receive, send,
    ))
    assert sent[0]["status"] == status


def test_v4_export_arrival_streamed_body_is_bounded_too():
    """Without a Content-Length, the body read is counted: 1.3 MB passes, 8 MB + 1 is refused."""
    for size, status in ((1_300_000, 200), (8 * 1024 * 1024 + 1, 413)):
        sent, chunks = [], [b"x" * (size // 2), b"x" * (size - size // 2)]

        async def app(scope, receive, send):
            body = await receive()
            assert len(body["body"]) == size
            await send({"type": "http.response.start", "status": 200})

        async def receive(chunks=chunks):
            chunk = chunks.pop(0)
            return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

        async def send(message, sent=sent):
            sent.append(message)

        asyncio.run(RequestLimits(app)({"type": "http", "method": "POST", "path": ARRIVAL, "headers": []},
                                       receive, send))
        assert sent[0]["status"] == status
