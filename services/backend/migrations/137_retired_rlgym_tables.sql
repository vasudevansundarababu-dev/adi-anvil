-- Keep any retired table with history. Never cascade to dependent objects.
SET LOCAL row_security = off;

DO $$
DECLARE
    relation text;
    occupied boolean;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'infra.inbox',
        'catalog.grader_promotions',
        'catalog.grader_drafts',
        'runs.comparisons'
    ]
    LOOP
        IF to_regclass(relation) IS NULL THEN
            CONTINUE;
        END IF;
        EXECUTE format('LOCK TABLE %s IN ACCESS EXCLUSIVE MODE', relation);
        EXECUTE format('SELECT EXISTS (SELECT FROM %s)', relation) INTO occupied;
        IF NOT occupied THEN
            BEGIN
                EXECUTE format('DROP TABLE %s RESTRICT', relation);
            EXCEPTION WHEN dependent_objects_still_exist THEN
                RAISE NOTICE 'Retaining retired table % because it has dependencies', relation;
            END;
        END IF;
    END LOOP;
END $$;
