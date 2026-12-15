CREATE TABLE catalog.v4_registry_snapshots (
    registry text NOT NULL,
    release_id uuid NOT NULL,
    is_publication boolean NOT NULL,
    seq bigint NOT NULL CHECK (seq >= 1),
    event_id uuid NOT NULL,
    body_sha256 text NOT NULL,
    document jsonb NOT NULL,
    PRIMARY KEY (registry, release_id, is_publication, seq),
    UNIQUE (registry, event_id),
    CHECK (NOT is_publication OR seq = 1)
);
GRANT SELECT, INSERT ON catalog.v4_registry_snapshots TO anvil_app;
