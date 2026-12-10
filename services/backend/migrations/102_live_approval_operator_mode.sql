ALTER TABLE systems.live_approvals
ADD COLUMN approval_mode text NOT NULL DEFAULT 'dual_control'
CHECK (approval_mode IN ('dual_control', 'single_operator'));

CREATE FUNCTION systems.live_approval_operator_mode_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.approval_mode IS DISTINCT FROM OLD.approval_mode THEN
  RAISE EXCEPTION 'a Live Approval operator mode is immutable';
 END IF;
 RETURN NEW;
END $$;

CREATE TRIGGER live_approval_operator_mode_final BEFORE UPDATE OF approval_mode ON systems.live_approvals
 FOR EACH ROW EXECUTE FUNCTION systems.live_approval_operator_mode_guard();
