-- Delete a single archived Gym project. The published audit trail and shared catalog survive.
CREATE FUNCTION projects.delete_archived_project(p_project text, p_actor uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path TO pg_catalog AS $$
DECLARE
    ws uuid := infra.current_workspace();
    target projects.projects%ROWTYPE;
    suite_ids uuid[];
    task_ids uuid[];
    payload_hashes text[];
    legacy_ids text[];
    v4_run_ids uuid[];
    episode_ids text[];
    judge_ids uuid[];
    evaluator_ids uuid[];
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM admin.users
        WHERE workspace_id = ws AND id = p_actor AND status = 'active' AND profile = 'admin'
    ) THEN
        RAISE insufficient_privilege USING MESSAGE = 'Only an Admin can delete a project';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('v3-export:' || ws::text || ':' || p_project, 0));
    SELECT * INTO target FROM projects.projects
    WHERE workspace_id = ws AND project_id = p_project FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'missing';
    ELSIF target.state <> 'archived' THEN
        RETURN 'active';
    END IF;

    SELECT array_agg(id) INTO suite_ids FROM suites.suite_versions WHERE workspace_id = ws AND project_id = p_project;
    SELECT array_agg(id), array_agg(package_sha256::text) INTO task_ids, payload_hashes
    FROM projects.task_imports WHERE workspace_id = ws AND project_id = p_project;
    SELECT coalesce(array_agg(id), '{}') INTO legacy_ids FROM runs.runs WHERE workspace_id = ws AND project_id = p_project;
    SELECT coalesce(array_agg(id), '{}') INTO v4_run_ids FROM results.v4_runs WHERE workspace_id = ws AND project_id = p_project;
    SELECT array_agg(id) INTO episode_ids FROM runs.episodes WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    SELECT array_agg(id) INTO judge_ids FROM catalog.judge_versions WHERE workspace_id = ws AND project_id = p_project;
    SELECT array_agg(id) INTO evaluator_ids FROM catalog.custom_evaluators WHERE workspace_id = ws AND project_id = p_project;

    IF EXISTS (
        SELECT 1 FROM results.packages
        WHERE workspace_id = ws AND results.packages.run_ids && legacy_ids AND NOT results.packages.run_ids <@ legacy_ids
        UNION ALL
        SELECT 1 FROM suites.suite_tasks t JOIN suites.suite_versions v ON v.id = t.suite_version_id
        WHERE t.workspace_id = ws AND t.task_import_id = ANY(task_ids) AND v.project_id <> p_project
    ) THEN
        RETURN 'in_use';
    END IF;

    PERFORM pg_catalog.set_config('rlgym.project_delete', 'on', true);

    -- Delete owned children from the leaves up. Foreign keys from kept records
    -- deliberately remain restrictive and roll back the entire operation.
    DELETE FROM admin.notifications WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.custom_evaluator_checks WHERE workspace_id = ws AND evaluator_id = ANY(evaluator_ids);
    DELETE FROM catalog.custom_evaluator_events WHERE workspace_id = ws AND evaluator_id = ANY(evaluator_ids);
    DELETE FROM catalog.custom_evaluator_jobs WHERE workspace_id = ws AND evaluator_id = ANY(evaluator_ids);
    DELETE FROM catalog.dataset_request_receipts WHERE workspace_id = ws AND request_id IN (SELECT request_id FROM catalog.dataset_request_jobs WHERE workspace_id = ws AND project_id = p_project);
    DELETE FROM suites.dataset_pins WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.dataset_safety_revisions WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.environment_readiness_jobs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.eval_readiness_receipts WHERE workspace_id = ws AND job_id IN (SELECT id FROM catalog.eval_readiness_jobs WHERE workspace_id = ws AND project_id = p_project);
    DELETE FROM catalog.grader_drafts WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.grader_promotions WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.judge_approvals WHERE workspace_id = ws AND judge_version_id = ANY(judge_ids);
    DELETE FROM catalog.judge_labels WHERE workspace_id = ws AND batch_id IN (SELECT b.id FROM catalog.judge_batches b JOIN catalog.judge_sets s ON s.id=b.set_id WHERE b.workspace_id = ws AND s.workspace_id = ws AND s.judge_version_id = ANY(judge_ids));
    DELETE FROM catalog.judge_calibrations WHERE workspace_id = ws AND judge_version_id = ANY(judge_ids);
    DELETE FROM catalog.judge_results WHERE workspace_id = ws AND judge_version_id = ANY(judge_ids);
    DELETE FROM catalog.rule_studio_reviews WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.rule_studio_suite_receipts WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_case_answers WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_data_requests WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_export_intakes WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_gradings WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_judge_settlements WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_plan_approvals WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_plan_changes WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_scenario_reviews WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_scenarios WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_send_back_receipts WHERE workspace_id = ws AND send_back_id IN (SELECT id FROM catalog.zen_send_backs WHERE workspace_id = ws AND project_id = p_project);
    DELETE FROM projects.evaluator_selection_rules WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.v4_export_snapshots WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.project_template_moves WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.rule_overrides WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.selection_rules WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.v4_export_arrivals WHERE workspace_id = ws AND 'prj_' || replace(authoring_project_id::text, '-', '') = p_project;
    DELETE FROM results.diagnoses WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM results.packages WHERE workspace_id = ws AND cardinality(results.packages.run_ids) > 0 AND results.packages.run_ids <@ legacy_ids;
    DELETE FROM results.report_jobs WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM results.report_renders WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM results.reviewed_scores WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM results.v4_case_reviews WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM results.v4_reports WHERE workspace_id = ws AND run_id = ANY(v4_run_ids);
    DELETE FROM results.v4_safety_outcomes WHERE workspace_id = ws AND run_id = ANY(v4_run_ids);
    DELETE FROM results.v4_step_results WHERE workspace_id = ws AND run_id = ANY(v4_run_ids);
    DELETE FROM results.validation_links WHERE item_id IN (SELECT i.id FROM results.sme_review_items i JOIN results.sme_review_batches b ON b.id=i.batch_id WHERE i.workspace_id = ws AND b.workspace_id = ws AND b.project_id = p_project) AND validation_run_id = ANY(legacy_ids);
    DELETE FROM runs.action_jobs WHERE workspace_id = ws AND kind IN ('rescore', 'draft_rescore') AND subject = ANY(legacy_ids);
    DELETE FROM runs.comparisons WHERE workspace_id = ws AND baseline_run_id = ANY(legacy_ids) AND compared_run_id = ANY(legacy_ids);
    DELETE FROM runs.episode_attempts WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM runs.episode_records WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM runs.gate9_certificates WHERE workspace_id = ws AND reference_run_id = ANY(legacy_ids);
    DELETE FROM runs.governed_run_inputs WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM runs.paired_fault_receipts WHERE workspace_id = ws AND reference_run_id = ANY(legacy_ids);
    DELETE FROM runs.run_lanes WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM runs.run_validity_notes WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM runs.sealed_evidence WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM scoring.criterion_receipts WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM scoring.episode_scores WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM scoring.refused_episodes WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM scoring.safety_outcomes WHERE workspace_id = ws AND episode_id = ANY(episode_ids);
    DELETE FROM suites.data_plan_cells WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.suite_bindings WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.suite_criterion_bindings WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.suite_library_pins WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM suites.suite_tasks WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.ts_categories WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM suites.ts_prompts WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM verification.jobs WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM verification.lookup_runs WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM verification.reference_confirmations WHERE workspace_id = ws AND task_import_id = ANY(task_ids);
    DELETE FROM verification.reference_runs WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM verification.reports WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM catalog.custom_evaluator_versions WHERE workspace_id = ws AND evaluator_id = ANY(evaluator_ids);
    DELETE FROM catalog.dataset_request_jobs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.eval_readiness_jobs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.judge_batches WHERE workspace_id = ws AND set_id IN (SELECT id FROM catalog.judge_sets WHERE workspace_id = ws AND judge_version_id = ANY(judge_ids));
    DELETE FROM catalog.rule_studio_drafts WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_check_receipts WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_private_case_checks WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_send_backs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.project_exports WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM results.reports WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM results.v4_gradings WHERE workspace_id = ws AND run_id = ANY(v4_run_ids);
    DELETE FROM results.sme_review_items WHERE workspace_id = ws AND batch_id IN (SELECT id FROM results.sme_review_batches WHERE workspace_id = ws AND project_id = p_project);
    DELETE FROM runs.run_manifests WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM runs.instances WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM suites.data_plans WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM projects.task_policy_maps WHERE workspace_id = ws AND task_import_id = ANY(task_ids);
    DELETE FROM suites.ts_plans WHERE workspace_id = ws AND suite_version_id = ANY(suite_ids);
    DELETE FROM catalog.custom_evaluators WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.inbox_items WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.judge_sets WHERE workspace_id = ws AND judge_version_id = ANY(judge_ids);
    DELETE FROM catalog.rule_studio_jobs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_fact_maps WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.dataset_versions WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_plans WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM scoring.scoring_passes WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM results.sme_review_batches WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM results.v4_episodes WHERE workspace_id = ws AND run_id = ANY(v4_run_ids);
    DELETE FROM runs.episodes WHERE workspace_id = ws AND run_id = ANY(legacy_ids);
    DELETE FROM catalog.judge_versions WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM catalog.zen_libraries WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM results.v4_runs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.task_imports WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM runs.runs WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.task_payloads WHERE workspace_id = ws AND package_sha256 = ANY(payload_hashes) AND NOT EXISTS (SELECT 1 FROM projects.task_imports t WHERE t.workspace_id = ws AND t.package_sha256 = task_payloads.package_sha256);
    DELETE FROM suites.suite_versions WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM suites.suites WHERE workspace_id = ws AND project_id = p_project;
    DELETE FROM projects.projects WHERE workspace_id = ws AND project_id = p_project;

    PERFORM pg_catalog.set_config('rlgym.project_delete', 'off', true);
    INSERT INTO admin.audit_events(workspace_id, actor, actor_kind, action, subject, details)
    VALUES (ws, p_actor::text, 'person', 'project.deleted', p_project,
            jsonb_build_object('name', target.name, 'previous_state', target.state));
    RETURN 'deleted';
END $$;
REVOKE ALL ON FUNCTION projects.delete_archived_project(text, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION projects.delete_archived_project(text, uuid) TO anvil_app;

-- Even a client that controls its own transaction settings cannot authorize
-- an immutable delete. Only the narrowly scoped definer function runs with its owner's identity.
CREATE FUNCTION projects.in_archived_project_delete(relation oid) RETURNS boolean
LANGUAGE sql STABLE SET search_path TO pg_catalog AS $$
    SELECT current_setting('rlgym.project_delete', true) = 'on'
       AND current_user = pg_get_userbyid((SELECT proowner FROM pg_proc
           WHERE oid = 'projects.delete_archived_project(text, uuid)'::regprocedure))
       AND relation = ANY (ARRAY[
           'catalog.custom_evaluator_checks'::regclass,
           'catalog.custom_evaluator_events'::regclass,
           'catalog.custom_evaluator_versions'::regclass,
           'catalog.custom_evaluators'::regclass,
           'catalog.dataset_request_receipts'::regclass,
           'catalog.dataset_versions'::regclass,
           'catalog.eval_readiness_receipts'::regclass,
           'catalog.grader_drafts'::regclass,
           'catalog.judge_approvals'::regclass,
           'catalog.judge_batches'::regclass,
           'catalog.judge_calibrations'::regclass,
           'catalog.judge_labels'::regclass,
           'catalog.judge_results'::regclass,
           'catalog.judge_sets'::regclass,
           'catalog.judge_versions'::regclass,
           'catalog.rule_studio_drafts'::regclass,
           'catalog.rule_studio_reviews'::regclass,
           'catalog.rule_studio_suite_receipts'::regclass,
           'catalog.zen_case_answers'::regclass,
           'catalog.zen_check_receipts'::regclass,
           'catalog.zen_data_requests'::regclass,
           'catalog.zen_export_intakes'::regclass,
           'catalog.zen_fact_maps'::regclass,
           'catalog.zen_gradings'::regclass,
           'catalog.zen_judge_settlements'::regclass,
           'catalog.zen_libraries'::regclass,
           'catalog.zen_plan_approvals'::regclass,
           'catalog.zen_plan_changes'::regclass,
           'catalog.zen_plans'::regclass,
           'catalog.zen_private_case_checks'::regclass,
           'catalog.zen_scenario_reviews'::regclass,
           'catalog.zen_scenarios'::regclass,
           'catalog.zen_send_back_receipts'::regclass,
           'catalog.zen_send_backs'::regclass,
           'projects.project_exports'::regclass,
           'projects.project_template_moves'::regclass,
           'projects.task_imports'::regclass,
           'projects.task_payloads'::regclass,
           'projects.task_policy_maps'::regclass,
           'projects.v4_export_snapshots'::regclass,
           'results.packages'::regclass,
           'results.report_renders'::regclass,
           'results.reports'::regclass,
           'results.sme_review_items'::regclass,
           'results.v4_gradings'::regclass,
           'results.v4_safety_outcomes'::regclass,
           'results.v4_step_results'::regclass,
           'runs.episode_records'::regclass,
           'runs.gate9_certificates'::regclass,
           'runs.governed_run_inputs'::regclass,
           'runs.paired_fault_receipts'::regclass,
           'runs.run_manifests'::regclass,
           'runs.sealed_evidence'::regclass,
           'scoring.criterion_receipts'::regclass,
           'scoring.episode_scores'::regclass,
           'scoring.refused_episodes'::regclass,
           'scoring.safety_outcomes'::regclass,
           'suites.data_plan_cells'::regclass,
           'suites.data_plans'::regclass,
           'suites.dataset_pins'::regclass,
           'suites.dataset_safety_revisions'::regclass,
           'suites.suite_bindings'::regclass,
           'suites.suite_criterion_bindings'::regclass,
           'suites.suite_library_pins'::regclass,
           'suites.suite_tasks'::regclass,
           'suites.suite_versions'::regclass,
           'suites.ts_categories'::regclass,
           'suites.ts_plans'::regclass,
           'suites.ts_prompts'::regclass,
           'verification.lookup_runs'::regclass,
           'verification.reference_confirmations'::regclass,
           'verification.reference_runs'::regclass,
           'verification.reports'::regclass
       ]::oid[])
$$;

CREATE INDEX audit_deleted_project ON admin.audit_events(workspace_id, subject)
    WHERE action = 'project.deleted';

CREATE FUNCTION projects.refuse_deleted_project() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM admin.audit_events
        WHERE workspace_id = NEW.workspace_id AND subject = NEW.project_id AND action = 'project.deleted'
    ) THEN
        RAISE check_violation USING MESSAGE = 'This project was permanently deleted';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER refuse_deleted_project AFTER INSERT ON projects.projects
    FOR EACH ROW EXECUTE FUNCTION projects.refuse_deleted_project();

CREATE OR REPLACE FUNCTION infra.forbid_change()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
 IF TG_OP = 'DELETE' AND projects.in_archived_project_delete(TG_RELID) THEN
  RETURN OLD;
 END IF;
 RAISE EXCEPTION 'immutable record: % on %.%', TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $function$;

CREATE OR REPLACE FUNCTION suites.saved_is_final()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE sv uuid; st text;
BEGIN
 IF TG_OP = 'DELETE' AND projects.in_archived_project_delete(TG_RELID) THEN
  RETURN OLD;
 END IF;
 sv := CASE WHEN TG_OP = 'DELETE' THEN OLD.suite_version_id ELSE NEW.suite_version_id END;
 SELECT state INTO st FROM suites.suite_versions WHERE id = sv;
 IF st = 'saved' THEN RAISE EXCEPTION 'saved suite version % is final; edit a draft', sv; END IF;
 RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $function$;

CREATE OR REPLACE FUNCTION suites.version_guard()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
BEGIN
 IF TG_OP = 'DELETE' AND projects.in_archived_project_delete(TG_RELID) THEN
  RETURN OLD;
 END IF;
 IF TG_OP = 'DELETE' THEN
  IF OLD.state = 'saved' THEN RAISE EXCEPTION 'saved suite version is final'; END IF;
  RETURN OLD;
 END IF;
 IF OLD.state = 'saved' THEN RAISE EXCEPTION 'saved suite version is final'; END IF;
 RETURN NEW;
END $function$;

CREATE OR REPLACE FUNCTION results.sme_item_guard()
 RETURNS trigger
 LANGUAGE plpgsql
AS $function$
DECLARE st text;
BEGIN
 IF TG_OP = 'DELETE' AND projects.in_archived_project_delete(TG_RELID) THEN
  RETURN OLD;
 END IF;
 SELECT state INTO st FROM results.sme_review_batches WHERE id = CASE WHEN TG_OP = 'DELETE' THEN OLD.batch_id ELSE NEW.batch_id END;
 IF TG_OP IN ('INSERT','DELETE') AND st <> 'building' THEN RAISE EXCEPTION 'a sent SME review batch is immutable'; END IF;
 IF TG_OP = 'UPDATE' AND (NEW.batch_id, NEW.episode_id, NEW.task_id, NEW.task_revision, NEW.suspected_cause)
    IS DISTINCT FROM (OLD.batch_id, OLD.episode_id, OLD.task_id, OLD.task_revision, OLD.suspected_cause) AND st <> 'building'
   THEN RAISE EXCEPTION 'a sent SME review batch is immutable'; END IF;
 IF TG_OP = 'UPDATE' AND OLD.decision IS NOT NULL AND NEW.decision IS DISTINCT FROM OLD.decision
   THEN RAISE EXCEPTION 'an SME decision is final'; END IF;
 RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $function$;
