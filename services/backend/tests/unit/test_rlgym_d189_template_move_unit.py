"""D-189 (owner: the same use case carries forward): an existing project accepts an export whose template is a later
active version of the same template_id. The move is recorded append-only (who, from, to, why: the Authoring export id)
in projects.project_template_moves, the project then reads the new version, template-default environment rules follow
the new version's defaults (an override is kept), and criteria the new version adds get their initial rule. Runs,
suites, exports and scores on the earlier version stay as history: a run's manifest froze its template, and a suite
version made before the move is refused at admission (a new suite version is on the new template). A different
template_id, or an earlier version, is still refused. Synthetic data only."""

import inspect
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from export_source import calls_in_order, export_source  # noqa: E402

from anvil.rlgym.common import Actor
from anvil.rlgym.projects import service as projects
from anvil.rlgym.runs import service as runs
from anvil.rlgym.suites import service as suites

T0 = datetime(2026, 11, 28, 17, 36, tzinfo=timezone.utc)
PROJECT = {
    "workspace_id": "ws",
    "project_id": "prj_d189test",
    "template_id": "tpl_x",
    "template_version": 4,
    "spec_sha256": "4" * 64,
    "forge_template_id": "forge-x",
    "forge_version": 6,
    "state": "ready",
}
OLD_RULE = {"kind": "same_data", "seed_family": "cases@3.1.0"}
NEW_RULE = {"kind": "same_data", "seed_family": "cases@3.2.0"}
ACTIVATION = {
    "template_id": "tpl_x",
    "version": 5,
    "state": "active",
    "spec_sha256": "5" * 64,
    "default_bindings": [
        {"alias": "kyc", "contract_id": "kyc-openenv", "rule": NEW_RULE},
        {"alias": "web", "contract_id": "web-openenv", "rule": {"kind": "latest"}},
    ],
}
TEMPLATE = {"id": "tpl_x", "version": 5, "forge_template_id": "forge-x", "forge_version": 7}
ADMIN = Actor("adi-forge", "service", "ADI Forge")


def env_rule(alias, rule, override_id=None):
    return {
        "workspace_id": "ws",
        "project_id": PROJECT["project_id"],
        "alias": alias,
        "contract_id": "kyc-openenv",
        "kind": rule["kind"],
        "pinned_version_id": rule.get("pinned_version_id"),
        "seed_family": rule.get("seed_family"),
        "template_rule": rule,
        "override_id": override_id,
        "resolved_version_id": "env@31",
        "change_cause": "initial",
        "change_note": "initial",
        "valid_from": T0,
        "valid_to": None,
    }


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class Conn:
    """Answers what move_project / template_version_at ask; records every statement."""

    def __init__(
        self,
        env_rules=(),
        eval_criteria=("tool_calls",),
        criteria=("tool_calls", "new_one"),
        moves=(),
    ):
        self.env_rules, self.eval_criteria = list(env_rules), list(eval_criteria)
        self.criteria, self.moves, self.sql = list(criteria), list(moves), []

    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        s = " ".join(sql.split())
        if s.startswith("SELECT * FROM projects.selection_rules"):
            return Rows(self.env_rules)
        if s.startswith("SELECT * FROM projects.evaluator_selection_rules"):
            return Rows([{"criterion_id": k} for k in self.eval_criteria])
        if "FROM catalog.template_criteria" in s:
            return Rows(
                [{"criterion_id": k, "configuration_id": f"cfg:{k}"} for k in self.criteria]
            )
        if "FROM projects.project_template_moves" in s:
            return Rows(self.moves)
        if "INSERT INTO admin.audit_events" in s or s.startswith("INSERT INTO admin.outbox"):
            return Rows([])
        return Rows([])

    def writes(self):
        return [
            " ".join(s.split()) for s, _ in self.sql if not s.lstrip().upper().startswith("SELECT")
        ]

    def params_of(self, prefix):
        return [p for s, p in self.sql if " ".join(s.split()).startswith(prefix)]


@pytest.fixture(autouse=True)
def resolvers(monkeypatch):
    monkeypatch.setattr(
        projects.selection, "resolve_environment", lambda c, rule: ({"id": "env@32"}, None, None)
    )
    monkeypatch.setattr(
        projects.selection, "resolve_evaluator", lambda c, ws, rule: ({"version": 3}, None, None)
    )
    monkeypatch.setattr(projects, "emit", lambda *a, **k: None)


# --- which exports an existing project accepts ------------------------------------------------------------------


def test_the_same_version_and_a_later_version_of_the_same_template_are_accepted():
    assert projects.template_move_problem(PROJECT, {"id": "tpl_x", "version": 4}) is None
    assert projects.template_move_problem(PROJECT, {"id": "tpl_x", "version": "5"}) is None


def test_a_different_template_id_is_still_refused():
    why = projects.template_move_problem(PROJECT, {"id": "tpl_other", "version": 5})
    assert why and "tpl_other" in why and "tpl_x" in why


def test_an_earlier_version_is_refused():
    why = projects.template_move_problem(PROJECT, {"id": "tpl_x", "version": 3})
    assert why and "v3" in why and "v4" in why


def test_receive_export_moves_only_through_the_check_and_the_move():
    import inspect

    from anvil.rlgym.projects import export_v2

    # Both export versions check the activation before they create or move the project.
    for receive in (projects.receive_export, export_v2.receive):
        assert calls_in_order(inspect.getsource(receive), "active_template(", "project_for_export(")
    src = export_source()
    assert "why = template_move_problem(project, t)" in src
    assert 'move_project(c, ws, actor, project, activation, t, body["export_id"])' in src
    # The activation was already checked active, on the right channel and with the right fingerprint.
    assert src.index('activation["state"] != "active"') < src.index("template_move_problem")
    assert src.index("template_hash_matches") < src.index("template_move_problem")
    # Receipts keep their shape when nothing moved.
    assert '**({"template_moved": moved} if moved else {})' in src


# --- the move itself --------------------------------------------------------------------------------------------


def test_the_move_is_recorded_append_only_and_the_project_reads_the_new_version():
    c = Conn(env_rules=[env_rule("kyc", OLD_RULE)])
    moved = projects.move_project(
        c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-49a34bffb0777d29"
    )
    assert moved == {
        "from": "tpl_x@4",
        "to": "tpl_x@5",
        "export_id": "exp-49a34bffb0777d29",
        "environment_rules": ["kyc", "web"],
        "kept_overrides": [],
        "new_criteria": ["new_one"],
    }
    (p,) = c.params_of("INSERT INTO projects.project_template_moves")
    assert p[1:] == (
        "ws",
        PROJECT["project_id"],
        "tpl_x",
        4,
        "4" * 64,
        6,
        5,
        "5" * 64,
        7,
        "exp-49a34bffb0777d29",
        "adi-forge",
        "Authoring export exp-49a34bffb0777d29 moved the project to tpl_x@5",
    )
    (u,) = c.params_of("UPDATE projects.projects")
    assert u == (5, "5" * 64, "forge-x", 7, "ws", PROJECT["project_id"])
    assert any("INSERT INTO admin.audit_events" in w for w in c.writes())


def test_a_template_default_environment_rule_follows_the_new_defaults():
    c = Conn(env_rules=[env_rule("kyc", OLD_RULE)])
    projects.move_project(c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-1")
    closes = [w for w in c.writes() if w.startswith("UPDATE projects.selection_rules SET valid_to")]
    assert len(closes) == 1
    inserts = [
        (s, p)
        for s, p in c.sql
        if " ".join(s.split()).startswith("INSERT INTO projects.selection_rules")
    ]
    assert len(inserts) == 2
    by_alias = {p[2]: (s, p) for s, p in inserts}
    sql, params = by_alias["kyc"]
    cols = [k.strip() for k in sql[sql.index("(") + 1 : sql.index(")")].split(",")]
    kyc = dict(zip(cols, params))
    assert kyc["seed_family"] == "cases@3.2.0" and kyc["resolved_version_id"] == "env@32"
    assert (
        kyc["change_cause"] == "automatic_new_version" and "tpl_x@4 → tpl_x@5" in kyc["change_note"]
    )
    assert "valid_from" not in kyc  # the database sets it
    # An alias only the new version has gets its initial rule.
    sql, params = by_alias["web"]
    assert "'initial'" in sql and params[4] == "latest" and params[8] == "env@32"


def test_an_overridden_environment_rule_is_kept():
    c = Conn(
        env_rules=[env_rule("kyc", {"kind": "pinned", "pinned_version_id": "env@30"}, "ovr-1")]
    )
    moved = projects.move_project(c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-1")
    assert moved["kept_overrides"] == ["kyc"]
    assert not [w for w in c.writes() if w.startswith("UPDATE projects.selection_rules")]


def test_an_unchanged_default_rule_is_left_as_it_is():
    c = Conn(env_rules=[env_rule("kyc", NEW_RULE)])
    moved = projects.move_project(c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-1")
    assert moved["environment_rules"] == ["web"]
    assert not [w for w in c.writes() if w.startswith("UPDATE projects.selection_rules")]


def test_existing_evaluator_rules_carry_forward_and_new_criteria_get_their_initial_rule():
    c = Conn(env_rules=[env_rule("kyc", NEW_RULE)])
    projects.move_project(c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-1")
    added = c.params_of("INSERT INTO projects.evaluator_selection_rules")
    assert [p[2] for p in added] == ["new_one"]
    assert not [w for w in c.writes() if w.startswith("UPDATE projects.evaluator_selection_rules")]


def test_history_is_never_touched():
    c = Conn(env_rules=[env_rule("kyc", OLD_RULE)])
    projects.move_project(c, "ws", ADMIN, PROJECT, ACTIVATION, TEMPLATE, "exp-1")
    for w in c.writes():
        assert not w.startswith("DELETE")
        for table in (
            "runs.",
            "suites.",
            "scoring.",
            "results.",
            "projects.project_exports",
            "projects.task_imports",
        ):
            assert table not in w.split(" WHERE ")[0], w


def test_the_migration_is_additive_and_append_only():
    sql = (
        Path(__file__).resolve().parents[2] / "migrations/081_rlgym_d189_template_moves.sql"
    ).read_text()
    assert "CREATE TABLE projects.project_template_moves(" in sql
    assert "BEFORE UPDATE OR DELETE ON projects.project_template_moves" in sql
    assert "infra.forbid_change()" in sql
    assert "ENABLE ROW LEVEL SECURITY" in sql and "workspace_isolation" in sql
    assert "GRANT SELECT, INSERT ON projects.project_template_moves TO anvil_app" in sql
    body = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    for word in (
        "DROP ",
        "TRUNCATE",
        "ALTER TABLE projects.projects",
        "INSERT INTO",
        "UPDATE projects",
    ):
        assert word not in body
    alembic = (
        Path(__file__).resolve().parents[2] / "alembic/versions/081_rlgym_d189_template_moves.py"
    )
    assert 'down_revision = "080"' in alembic.read_text()


# --- suites made before the move stay history ---------------------------------------------------------------------


def moved_project():
    return {**PROJECT, "template_version": 5}


MOVE = {
    "from_version": 4,
    "to_version": 5,
    "moved_at": T0 + timedelta(hours=3),
    "export_id": "exp-1",
}


def test_the_template_version_at_a_moment():
    c = Conn(moves=[MOVE])
    assert projects.template_version_at(c, "ws", moved_project(), T0) == (4, MOVE)
    assert projects.template_version_at(c, "ws", moved_project(), T0 + timedelta(hours=4)) == (
        5,
        None,
    )
    assert projects.template_version_at(Conn(), "ws", PROJECT, T0) == (4, None)


def test_a_suite_version_made_before_the_move_is_refused_with_its_reason():
    c = Conn(moves=[MOVE])
    why = projects.suite_template_problem(
        c, "ws", moved_project(), {"suite_id": "s", "version": 2, "created_at": T0}
    )
    assert why and "v4" in why and "v5" in why and "exp-1" in why and "new suite version" in why
    later = {"suite_id": "s", "version": 3, "created_at": T0 + timedelta(hours=4)}
    assert projects.suite_template_problem(c, "ws", moved_project(), later) is None
    assert projects.suite_template_problem(Conn(), "ws", PROJECT, {"created_at": T0}) is None


def test_admission_and_the_default_suite_use_it():
    src = inspect.getsource(runs.admission_check)
    assert "projects.suite_template_problem(ctx.c, ctx.ws, project, sv)" in src
    d = inspect.getsource(suites.ensure_default)
    assert "suite_template_problem" in d


# --- D-191: the moving export's own default suite version is on the new version ------------------------------


def test_a_suite_version_saved_by_the_moving_export_is_on_the_new_version():
    # The 29 Nov case: v3 was saved in the move's own transaction (created_at = the export's received_at = now()),
    # while the move row's moved_at is a clock time 10 ms later.
    received = T0 + timedelta(hours=3)
    move = {**MOVE, "moved_at": received + timedelta(milliseconds=10), "received_at": received}
    c = Conn(moves=[move])
    v3 = {"suite_id": "s", "version": 3, "created_at": received}
    assert projects.template_version_at(c, "ws", moved_project(), received) == (5, None)
    assert projects.suite_template_problem(c, "ws", moved_project(), v3) is None
    before = {"suite_id": "s", "version": 2, "created_at": received - timedelta(minutes=1)}
    assert projects.suite_template_problem(c, "ws", moved_project(), before)


def test_before_the_move_is_judged_by_the_export_received_time():
    src = inspect.getsource(projects.template_version_at)
    assert "LEFT JOIN projects.project_exports x" in src
    assert 'at < (m.get("received_at") or m["moved_at"])' in src
