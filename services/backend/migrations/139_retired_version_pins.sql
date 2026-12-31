-- Pin writers share the same lock as the cross-workspace clearance scan.
CREATE FUNCTION catalog.guard_retired_version_pin() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    subject_key text;
    template_key text;
BEGIN
    PERFORM pg_advisory_xact_lock_shared(hashtextextended('studio-version-clearance', 0));
    IF TG_TABLE_SCHEMA = 'projects' THEN
        IF TG_TABLE_NAME = 'v4_export_snapshots' THEN
            subject_key := 'retirement:template:' || (NEW.document #>> '{template,key}') || '@'
                || (NEW.document #>> '{template,version}');
        ELSE
            IF TG_OP = 'UPDATE' AND (OLD.template_id, OLD.template_version) IS NOT DISTINCT FROM
                (NEW.template_id, NEW.template_version) THEN
                RETURN NEW;
            END IF;
            subject_key := 'retirement:template:' || NEW.template_id || '@' || NEW.template_version;
        END IF;
    ELSIF TG_TABLE_NAME = 'suite_bindings' THEN
        IF TG_OP = 'UPDATE' AND OLD.pinned_version_id IS NOT DISTINCT FROM NEW.pinned_version_id THEN
            RETURN NEW;
        END IF;
        subject_key := 'retirement:environment:' || NEW.pinned_version_id;
    ELSE
        IF TG_OP = 'INSERT' THEN
            SELECT 'retirement:template:' || template_id || '@' || template_version INTO template_key
            FROM projects.projects WHERE workspace_id = NEW.workspace_id AND project_id = NEW.project_id;
        ELSIF OLD.planned_on_env_version IS NOT DISTINCT FROM NEW.planned_on_env_version THEN
            RETURN NEW;
        END IF;
        subject_key := 'retirement:environment:' || NEW.planned_on_env_version;
    END IF;

    IF EXISTS (
        SELECT 1 FROM (
            SELECT DISTINCT ON (registry, subject) payload FROM catalog.registry_events
            WHERE subject IN (subject_key, template_key) AND type = 'version.registered'
              AND payload->>'source' = 'studio' AND payload->'data' ? 'retired'
            ORDER BY registry, subject, seq DESC
        ) latest WHERE payload #> '{data,retired}' = 'true'::jsonb
    ) THEN
        RAISE check_violation USING CONSTRAINT = 'studio_version_retired',
            MESSAGE = 'This Studio version is retired. Choose an active version.';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER guard_retired_project_template
BEFORE INSERT OR UPDATE OF template_id, template_version ON projects.projects
FOR EACH ROW EXECUTE FUNCTION catalog.guard_retired_version_pin();
CREATE TRIGGER guard_retired_export_template
BEFORE INSERT ON projects.v4_export_snapshots
FOR EACH ROW EXECUTE FUNCTION catalog.guard_retired_version_pin();
CREATE TRIGGER guard_retired_suite_environment
BEFORE INSERT OR UPDATE OF planned_on_env_version ON suites.suite_versions
FOR EACH ROW EXECUTE FUNCTION catalog.guard_retired_version_pin();
CREATE TRIGGER guard_retired_binding_environment
BEFORE INSERT OR UPDATE OF pinned_version_id ON suites.suite_bindings
FOR EACH ROW EXECUTE FUNCTION catalog.guard_retired_version_pin();
