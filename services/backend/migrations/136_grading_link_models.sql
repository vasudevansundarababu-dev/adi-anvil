CREATE TABLE catalog.grading_link_models (
    registry text NOT NULL,
    ref text NOT NULL,
    model_id text NOT NULL,
    version bigint NOT NULL CHECK (version > 0),
    sha256 text NOT NULL,
    model jsonb NOT NULL,
    PRIMARY KEY (registry, ref)
);

CREATE TABLE catalog.grading_link_model_events (
    registry text NOT NULL,
    id uuid NOT NULL,
    ref text NOT NULL,
    PRIMARY KEY (registry, id),
    FOREIGN KEY (registry, ref) REFERENCES catalog.grading_link_models (registry, ref)
);

GRANT SELECT, INSERT ON catalog.grading_link_models, catalog.grading_link_model_events TO anvil_app;
GRANT SELECT ON catalog.grading_link_models TO anvil_worker;

CREATE TRIGGER grading_link_models_append_only BEFORE UPDATE OR DELETE ON catalog.grading_link_models
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
CREATE TRIGGER grading_link_model_events_append_only BEFORE UPDATE OR DELETE ON catalog.grading_link_model_events
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
