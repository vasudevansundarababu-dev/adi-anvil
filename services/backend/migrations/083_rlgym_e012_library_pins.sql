-- E-012 step 5 (owner's go, 29 Nov 2026; numbered 083, after E-017's 082): a suite version pins one policy-library revision (id, number, sha256), for
-- environment versions that load their library at run time. Additive only: one new table. No existing suite, run,
-- episode, receipt or score is changed; a suite without a pin reads and hashes exactly as before.

CREATE TABLE suites.suite_library_pins(
 suite_version_id uuid PRIMARY KEY REFERENCES suites.suite_versions,
 workspace_id uuid NOT NULL,
 revision_id text NOT NULL CHECK (length(trim(revision_id)) > 0),
 number int,
 sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
 project_id text,
 rule_count int,
 approved_for_runs_at text,
 pinned_by text NOT NULL,
 pinned_at timestamptz NOT NULL DEFAULT clock_timestamp());

-- A saved suite version is final: its pin can't be added, changed or removed (the same guard as its other parts).
CREATE TRIGGER saved_is_final BEFORE INSERT OR UPDATE OR DELETE ON suites.suite_library_pins
 FOR EACH ROW EXECUTE FUNCTION suites.saved_is_final();
ALTER TABLE suites.suite_library_pins ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON suites.suite_library_pins
 USING (workspace_id = infra.current_workspace()) WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT, UPDATE, DELETE ON suites.suite_library_pins TO anvil_app;
