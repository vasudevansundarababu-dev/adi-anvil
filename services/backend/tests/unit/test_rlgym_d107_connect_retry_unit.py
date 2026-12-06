"""D-107 (night e2e, 26 Nov 2026): after each RL Gym restart, new Postgres connections through Docker's port forward
fail for a few seconds with "server closed the connection unexpectedly". The background loops logged it, and six real
page requests (GET .../catalog/evaluators) answered 500 at 17:48. Postgres itself logged nothing.

Fix: `_connect()` retries a failed *connect* (no statement has been sent, so it is safe) with a short backoff (about
4 s at first, about 12 s since 27 Nov), then raises as before. Errors after the connection is made are never retried here."""

import psycopg
import pytest

from anvil.rlgym import common


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr(common.time, "sleep", lambda s: waits.append(s))
    monkeypatch.setattr(common, "setting", lambda name: "postgresql://x")
    return waits


def test_a_connect_that_fails_briefly_is_retried(monkeypatch, no_sleep):
    calls = []

    def connect(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return "conn"

    monkeypatch.setattr(common.psycopg, "connect", connect)
    assert common._connect() == "conn"
    assert len(calls) == 3 and no_sleep == list(common.CONNECT_BACKOFF_S[:2])


def test_it_gives_up_after_the_backoff_and_raises(monkeypatch, no_sleep):
    def connect(*a, **k):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(common.psycopg, "connect", connect)
    with pytest.raises(psycopg.OperationalError):
        common._connect()
    assert no_sleep == list(common.CONNECT_BACKOFF_S)
    assert (
        sum(common.CONNECT_BACKOFF_S) <= 15
    )  # shared with the sign-in lookup since 27 Nov (about 12 s)


def test_other_errors_are_not_retried(monkeypatch, no_sleep):
    calls = []

    def connect(*a, **k):
        calls.append(1)
        raise psycopg.ProgrammingError("bad dsn")

    monkeypatch.setattr(common.psycopg, "connect", connect)
    with pytest.raises(psycopg.ProgrammingError):
        common._connect()
    assert len(calls) == 1 and no_sleep == []
