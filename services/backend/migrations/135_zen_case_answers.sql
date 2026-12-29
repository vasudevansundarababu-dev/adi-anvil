CREATE TABLE catalog.zen_case_answers (
    workspace_id uuid NOT NULL,
    project_id text NOT NULL,
    check_receipt_id uuid NOT NULL REFERENCES catalog.zen_check_receipts,
    case_id text NOT NULL,
    answer jsonb NOT NULL,
    sha256 char(64) NOT NULL,
    PRIMARY KEY (workspace_id, project_id, check_receipt_id, case_id),
    FOREIGN KEY (workspace_id, project_id) REFERENCES projects.projects
);

ALTER TABLE catalog.zen_case_answers ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON catalog.zen_case_answers
    USING (workspace_id = infra.current_workspace())
    WITH CHECK (workspace_id = infra.current_workspace());
CREATE TRIGGER zen_case_answers_append_only BEFORE UPDATE OR DELETE ON catalog.zen_case_answers
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
GRANT SELECT, INSERT ON catalog.zen_case_answers TO anvil_app, anvil_worker;
