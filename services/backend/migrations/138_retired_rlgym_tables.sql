-- Keep any retired table with history. Never cascade to dependent objects.
-- Project deletion still uses grader_drafts, grader_promotions, and comparisons.
SET LOCAL row_security = off;

DO $$
DECLARE
    occupied boolean;
BEGIN
    IF to_regclass('infra.inbox') IS NULL THEN
        RETURN;
    END IF;
    LOCK TABLE infra.inbox IN ACCESS EXCLUSIVE MODE;
    SELECT EXISTS (SELECT FROM infra.inbox) INTO occupied;
    IF NOT occupied THEN
        BEGIN
            DROP TABLE infra.inbox RESTRICT;
        EXCEPTION WHEN dependent_objects_still_exist THEN
            RAISE NOTICE 'Retaining retired table infra.inbox because it has dependencies';
        END;
    END IF;
END $$;
