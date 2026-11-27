"""Database connection drops seen as "signed out" (27 Nov 2026, found in the D-120 and backing deploys; D-number to be
assigned). Docker Desktop's port forward on 5542 drops new connections for a while, minutes after a restart too, and
Postgres never sees them. D-107's retry covered RL Gym's own connect only; the sign-in lookup (anvil.db.transaction)
had none, and RL Gym's scope() turned that failure into 401 "Sign in required": the researcher's pages lost their
data and help, with no server error logged.

Fix: one connect-with-retry (about 12 s of backoff, connect only, never after a statement) for both paths, and a
database failure during sign-in answers 503 DATABASE_UNAVAILABLE, never 401."""

from types import SimpleNamespace

import psycopg
import pytest

from anvil import db
from anvil.rlgym import common
from anvil.rlgym.common import GymError


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr(db.time, "sleep", lambda s: waits.append(s))
    monkeypatch.setattr(db, "setting", lambda name: "postgresql://x")
    return waits


def test_both_paths_share_one_backoff_of_about_12_seconds():
    assert common.CONNECT_BACKOFF_S is db.CONNECT_BACKOFF_S
    assert 8 <= sum(db.CONNECT_BACKOFF_S) <= 15


def test_the_sign_in_lookup_retries_a_dropped_connect(monkeypatch, no_sleep):
    calls = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a, **k):
            return None

    def connect(*a, **k):
        calls.append(1)
        if len(calls) < 4:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return Conn()

    monkeypatch.setattr(db.psycopg, "connect", connect)
    with db.transaction() as c:
        assert isinstance(c, Conn)
    assert len(calls) == 4 and no_sleep == list(db.CONNECT_BACKOFF_S[:3])


def test_the_sign_in_lookup_gives_up_and_raises(monkeypatch, no_sleep):
    def connect(*a, **k):
        raise psycopg.OperationalError("down")

    monkeypatch.setattr(db.psycopg, "connect", connect)
    with pytest.raises(psycopg.OperationalError):
        with db.transaction():
            pass
    assert no_sleep == list(db.CONNECT_BACKOFF_S)


def test_a_database_failure_during_sign_in_is_503_not_401(monkeypatch):
    def identity(request):
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    monkeypatch.setattr(common.auth, "identity", identity)
    request = SimpleNamespace(headers={})
    with pytest.raises(GymError) as e:
        with common.scope(request, "adi-labs-research"):
            pass
    assert e.value.code == "DATABASE_UNAVAILABLE" and e.value.status == 503


def test_a_real_sign_in_failure_is_still_401(monkeypatch):
    class Unauthorized(Exception):
        status_code, detail = 401, "Sign in required"

    def identity(request):
        raise Unauthorized()

    monkeypatch.setattr(common.auth, "identity", identity)
    with pytest.raises(GymError) as e:
        with common.scope(SimpleNamespace(headers={}), "adi-labs-research"):
            pass
    assert e.value.code == "UNAUTHENTICATED" and e.value.status == 401
