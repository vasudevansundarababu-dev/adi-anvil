"""The framework engines the code runs itself reach every deployed database: `migrate` adds the installed engines of
`framework_seed()` that the database lacks (insert only, never an update), right after the schema upgrade. Found in
the UC2–UC4 rehearsal: grader-kinds 1 (E-022) was only in the one-time setup seed, so the local stack refused every
grader-kind configuration as "Framework grader-kinds 1 is not installed". No database here: a recording connection."""

import hashlib

import pytest

import anvil.cli as cli
from anvil.rlgym.admin import users


class Cursor:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class Recording:
    """A connection that records each statement; an INSERT returns a row only for the ids in `missing`."""

    def __init__(self, missing=(), dbname="anvil_local", log=None):
        self.missing, self.calls = set(missing), log if log is not None else []
        self.info = type("Info", (), {"dbname": dbname})()

    def execute(self, sql, params=None):
        text = str(sql)
        self.calls.append(("sql", text, params))
        if "INSERT INTO catalog.framework_versions" in text:
            return Cursor((params[0],) if params[0] in self.missing else None)
        return Cursor((1,))  # e.g. the role exists

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_only_the_installed_engines_are_added_and_nothing_is_ever_updated():
    c = Recording(missing={"fw-grader-kinds-1"})
    assert users.ensure_frameworks(c) == ["fw-grader-kinds-1"]
    inserts = [(sql, p) for _, sql, p in c.calls]
    installed = [r for r in users.framework_seed() if r[5]]
    # The sandboxed Python runner and the grader-kinds engine; the not-installed placeholders stay the setup seed's.
    assert (
        [p[0] for _, p in inserts]
        == [r[0] for r in installed]
        == ["fw-python-1.0.0", "fw-grader-kinds-1"]
    )
    for sql, p in inserts:
        assert "ON CONFLICT DO NOTHING" in sql and "UPDATE" not in sql.upper().replace(
            "ON CONFLICT DO NOTHING", ""
        )
        assert p[8] == p[9] == "platform-admin:migrate"  # state_changed_by, created_by
    kinds = next(p for _, p in inserts if p[0] == "fw-grader-kinds-1")
    source = (users.GRADER_KINDS).read_bytes()
    assert kinds[1:4] == ("grader-kinds", "1", "sha256:" + hashlib.sha256(source).hexdigest())
    assert kinds[4] == ["transcript", "final_output", "state"] and kinds[7] == "qualified"


def test_nothing_missing_adds_nothing():
    assert users.ensure_frameworks(Recording()) == []


@pytest.fixture
def migrate_world(monkeypatch):
    log = []
    conn = Recording(log=log)
    monkeypatch.setattr(cli, "setting", lambda name: f"<{name}>")
    monkeypatch.setattr(cli, "CLOUD", False)
    monkeypatch.setattr(cli.psycopg, "connect", lambda *a, **k: conn)

    class Saver:
        def __init__(self, c):
            assert c is conn

        def setup(self):
            log.append(("checkpoints",))

    monkeypatch.setattr(cli, "PostgresSaver", Saver)
    import alembic.command

    monkeypatch.setattr(alembic.command, "upgrade", lambda cfg, rev: log.append(("upgrade", rev)))

    def ensure(c):
        assert c is conn
        log.append(("ensure_frameworks",))
        return ["fw-grader-kinds-1"]

    monkeypatch.setattr(users, "ensure_frameworks", ensure)
    return log


def test_migrate_adds_missing_engines_right_after_the_schema_upgrade(migrate_world, capsys):
    cli.migrate()
    steps = [e[0] if e[0] != "sql" else e[1] for e in migrate_world]
    upgrade, ensure = steps.index("upgrade"), steps.index("ensure_frameworks")
    search_path = steps.index("SET search_path TO anvil_checkpoints")
    assert upgrade < ensure < search_path < steps.index("checkpoints")
    assert "Framework engines in the code: added fw-grader-kinds-1." in capsys.readouterr().out
