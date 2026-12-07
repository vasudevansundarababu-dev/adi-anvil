-- D-189 (owner, 28 Nov 2026: the same use case carries forward): an existing project may take an export whose
-- template is a later active version of the same template_id. Each move is one append-only row: who, from which
-- version to which, and why (the Authoring export id). Additive only: one new table; no existing row is changed or
-- removed, and no run, suite, export, score or receipt is touched. Runs keep the template their manifest froze.
CREATE TABLE projects.project_template_moves(
 id uuid PRIMARY KEY,
 workspace_id uuid NOT NULL,
 project_id text NOT NULL,
 template_id text NOT NULL,
 from_version int NOT NULL,
 from_spec_sha256 char(64) NOT NULL,
 from_forge_version int NOT NULL,
 to_version int NOT NULL,
 to_spec_sha256 char(64) NOT NULL,
 to_forge_version int NOT NULL,
 export_id text NOT NULL,
 moved_by text NOT NULL,
 reason text NOT NULL,
 moved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK (to_version > from_version),
 UNIQUE (workspace_id, project_id, export_id),
 FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects);
CREATE INDEX project_template_moves_project ON projects.project_template_moves(workspace_id, project_id, moved_at);
CREATE TRIGGER project_template_moves_append_only BEFORE UPDATE OR DELETE ON projects.project_template_moves
 FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE projects.project_template_moves ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON projects.project_template_moves USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON projects.project_template_moves TO anvil_app;
