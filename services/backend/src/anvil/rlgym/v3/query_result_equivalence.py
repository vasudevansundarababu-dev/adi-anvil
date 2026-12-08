"""Deterministic record-set grading against an immutable replay snapshot."""

import sqlite3
from collections import Counter, defaultdict
from contextlib import closing

from anvil.rlgym.plugins.contract import jcs, jcs_sha256


def _identifier(value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Invalid replay identifier")
    return '"' + value.replace('"', '""') + '"'


def _replay(snapshot, query, allowed_ops, blocked_functions, max_steps):
    table = _identifier(snapshot["table"])
    columns = snapshot["columns"]
    if not columns or len(set(columns)) != len(columns):
        raise ValueError("Replay columns must be distinct")
    layout = ", ".join(_identifier(name) for name in columns)
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute(f"CREATE TABLE {table} ({layout})")
        marks = ", ".join("?" for _ in columns)
        rows = snapshot["rows"]
        if any(set(row) != set(columns) for row in rows):
            raise ValueError("Replay row differs from pinned column layout")
        connection.executemany(
            f"INSERT INTO {table} VALUES ({marks})",
            [tuple(row[name] for name in columns) for row in rows],
        )
        connection.execute("PRAGMA query_only = ON")
        remaining = max_steps

        def budget():
            nonlocal remaining
            remaining -= 1
            return int(remaining <= 0)

        def authorize(operation, _first, second, *_):
            if operation not in allowed_ops or (
                operation == sqlite3.SQLITE_FUNCTION and (second or "").lower() in blocked_functions
            ):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(authorize)
        connection.set_progress_handler(budget, 1000)
        cursor = connection.execute(query)
        names = [str(column[0]) for column in cursor.description]
        if len(set(names)) != len(names):
            raise ValueError("Replay query returned duplicate column names")
        return [dict(zip(names, row, strict=True)) for row in cursor]


def _by_key(rows, columns):
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not all(column in row for column in columns) for row in rows
    ):
        raise ValueError("Record results must contain the declared key columns")
    grouped = defaultdict(Counter)
    for row in rows:
        grouped[jcs([row[column] for column in columns])][jcs(row)] += 1
    return grouped


def _difference(expected, actual):
    missing = extra = differing = 0
    for key in expected.keys() | actual.keys():
        want, got = expected.get(key, Counter()), actual.get(key, Counter())
        removed = (want - got).total()
        added = (got - want).total()
        changed = min(removed, added)
        missing += removed - changed
        extra += added - changed
        differing += changed
    return {"missing": missing, "extra": extra, "differing": differing}


def problems(config):
    columns = config.get("key_columns")
    if not (
        isinstance(columns, list)
        and columns
        and all(isinstance(name, str) and name for name in columns)
        and len(columns) == len(set(columns))
        and all(
            isinstance(config.get(name), str) and config[name] for name in ("field", "from_key")
        )
    ):
        return ["Record equivalence requires output and reference paths and distinct key columns"]
    return []


def _record_array(snapshot, selector):
    key, column = selector["primary_key"], selector["column"]
    rows = [row for row in snapshot["rows"] if row[key] == selector["record_id"]]
    if len(rows) != 1 or not isinstance(rows[0][column], list):
        raise ValueError("The pinned record array must be present on one exact snapshot row")
    return rows[0][column]


def verified_reference(config, replay, pinned):
    from anvil.rlgym.scoring import kinds

    snapshot = replay["snapshot"]
    if jcs_sha256(snapshot) != replay["snapshot_sha256"]:
        raise ValueError("The replay snapshot does not match its pin")
    columns = config["key_columns"]
    rows = (
        _record_array(snapshot, replay["selector"])
        if replay.get("kind") == "native_record_array"
        else _replay(
            snapshot,
            replay["query"],
            kinds._SQLITE_READS,
            kinds._UNSTABLE | frozenset(kinds._TIME_FUNCTIONS) | frozenset(kinds._CURRENT),
            kinds._SQLITE_STEPS,
        )
    )
    expected = _by_key(rows, columns)
    if expected != _by_key(pinned, columns):
        raise ValueError("The replay result differs from pinned case truth")
    return expected


def grade(config, evidence, key, context):
    from anvil.rlgym.scoring import kinds

    if issues := problems(config):
        return kinds._line("blocked", None, None, *issues)
    columns = config.get("key_columns")
    replay = (context or {}).get("query_replays", {}).get(config.get("from_key"))
    if not columns or not replay:
        return kinds._line(
            "blocked", None, None, "The selected check has no verified replay binding"
        )
    try:
        expected = verified_reference(config, replay, kinds.resolve(key, config["from_key"]))
    except (KeyError, TypeError, ValueError, sqlite3.Error) as exc:
        reason = str(exc)
        if reason not in (
            "The replay snapshot does not match its pin",
            "The replay result differs from pinned case truth",
        ):
            reason = "The pinned replay could not be verified"
        return kinds._line("blocked", None, None, reason)
    try:
        actual = _by_key(kinds.resolve(evidence.get("final"), config["field"]), columns)
    except (KeyError, TypeError, ValueError):
        return kinds._line(
            "fail", None, None, "The reported records do not have the required key layout"
        )
    differences = _difference(expected, actual)
    verdict = "fail" if any(differences.values()) else "pass"
    return kinds._line(
        verdict, None, differences, "Compared frozen replay and reported keyed row multisets"
    )
