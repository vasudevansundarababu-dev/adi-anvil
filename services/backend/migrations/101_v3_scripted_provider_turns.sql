-- Ordinary provider-free replay uses the ledger ingestion method with a distinct estimate partition.
-- Live Approval charges and reservations continue to read systems.live_calls only.
CREATE TABLE systems.scripted_provider_turns (
    workspace_id uuid NOT NULL,
    run_id text NOT NULL REFERENCES runs.runs(id),
    episode_id text NOT NULL REFERENCES runs.episodes(id),
    turn_number integer NOT NULL CHECK (turn_number > 0),
    turn_count integer NOT NULL CHECK (turn_count >= turn_number),
    billed_provider text NOT NULL CHECK (length(trim(billed_provider)) > 0),
    model_id text NOT NULL CHECK (length(trim(model_id)) > 0),
    catalog_version text NOT NULL CHECK (length(trim(catalog_version)) > 0),
    tokens_in integer NOT NULL CHECK (tokens_in >= 0),
    tokens_out integer NOT NULL CHECK (tokens_out >= 0),
    replay_latency_ms integer NOT NULL CHECK (replay_latency_ms >= 0),
    estimated_usd numeric NOT NULL CHECK (estimated_usd >= 0 AND estimated_usd < 'Infinity'::numeric),
    transcript_sha256 char(64) NOT NULL CHECK (transcript_sha256 ~ '^[0-9a-f]{64}$'),
    tokenizer_sha256 char(64) NOT NULL CHECK (tokenizer_sha256 ~ '^[0-9a-f]{64}$'),
    tokenizer_name text NOT NULL CHECK (length(trim(tokenizer_name)) > 0),
    approximate_tokenizer boolean NOT NULL,
    price_card_sha256 char(64) NOT NULL CHECK (price_card_sha256 ~ '^[0-9a-f]{64}$'),
    price_checked_on date NOT NULL,
    price_source_url text NOT NULL CHECK (price_source_url LIKE 'https://%'),
    PRIMARY KEY (workspace_id, run_id, episode_id, catalog_version, turn_number)
);
CREATE TRIGGER scripted_provider_turns_final BEFORE UPDATE OR DELETE ON systems.scripted_provider_turns
    FOR EACH ROW EXECUTE FUNCTION infra.forbid_change();
ALTER TABLE systems.scripted_provider_turns ENABLE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON systems.scripted_provider_turns
    USING (workspace_id = infra.current_workspace())
    WITH CHECK (workspace_id = infra.current_workspace());
GRANT SELECT, INSERT ON systems.scripted_provider_turns TO anvil_app;
