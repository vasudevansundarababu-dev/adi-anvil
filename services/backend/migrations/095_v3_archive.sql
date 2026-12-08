DO $$
BEGIN
 IF NOT EXISTS (
  SELECT 1 FROM pg_constraint
  WHERE conrelid = 'projects.projects'::regclass AND conname = 'projects_state_check'
    AND pg_get_constraintdef(oid) LIKE '%archived%'
 ) THEN
  ALTER TABLE projects.projects DROP CONSTRAINT projects_state_check;
  ALTER TABLE projects.projects ADD CONSTRAINT projects_state_check
   CHECK (state IN ('ready','blocked','running','revoked','archived'));
  UPDATE projects.projects SET state = 'archived', state_reason = 'pre-v3';
 END IF;
END $$;
