-- Prompt caching and prompt tiers on live approvals; cached tokens in the call ledger. Additive: an approval without
-- the new prices prices exactly as before; existing ledger rows read 0 cached tokens.
-- price_cache_write / price_cache_read: per MTok for a token written to / read from the provider's prompt cache.
-- tier_threshold_tokens + *_above prices: a call whose prompt (uncached + cache write + cache read tokens) is over the
-- threshold is priced at the higher tier (Claude Haiku 5.5: <=100K / >100K prompt tokens).
ALTER TABLE systems.live_approvals
 ADD COLUMN price_cache_write_per_mtok_usd numeric CHECK (price_cache_write_per_mtok_usd >= 0),
 ADD COLUMN price_cache_read_per_mtok_usd numeric CHECK (price_cache_read_per_mtok_usd >= 0),
 ADD COLUMN tier_threshold_tokens integer CHECK (tier_threshold_tokens > 0),
 ADD COLUMN price_in_above_per_mtok_usd numeric CHECK (price_in_above_per_mtok_usd >= 0),
 ADD COLUMN price_out_above_per_mtok_usd numeric CHECK (price_out_above_per_mtok_usd >= 0),
 ADD COLUMN price_cache_write_above_per_mtok_usd numeric CHECK (price_cache_write_above_per_mtok_usd >= 0),
 ADD COLUMN price_cache_read_above_per_mtok_usd numeric CHECK (price_cache_read_above_per_mtok_usd >= 0),
 ADD CONSTRAINT live_approval_tier_complete CHECK (
   (tier_threshold_tokens IS NULL AND price_in_above_per_mtok_usd IS NULL AND price_out_above_per_mtok_usd IS NULL
    AND price_cache_write_above_per_mtok_usd IS NULL AND price_cache_read_above_per_mtok_usd IS NULL)
   OR (tier_threshold_tokens IS NOT NULL AND price_in_above_per_mtok_usd IS NOT NULL
       AND price_out_above_per_mtok_usd IS NOT NULL));

-- An approval stays final: the new prices are covered by the same guard (only revocation changes a row).
CREATE OR REPLACE FUNCTION systems.live_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.id, NEW.workspace_id, NEW.provider, NEW.model_id, NEW.hf_revision, NEW.uses, NEW.per_run_cap_usd,
     NEW.total_cap_usd, NEW.price_in_per_mtok_usd, NEW.price_out_per_mtok_usd, NEW.prices_note, NEW.approved_by,
     NEW.approved_at, NEW.expires_at, NEW.price_cache_write_per_mtok_usd, NEW.price_cache_read_per_mtok_usd,
     NEW.tier_threshold_tokens, NEW.price_in_above_per_mtok_usd, NEW.price_out_above_per_mtok_usd,
     NEW.price_cache_write_above_per_mtok_usd, NEW.price_cache_read_above_per_mtok_usd) IS DISTINCT FROM
    (OLD.id, OLD.workspace_id, OLD.provider, OLD.model_id, OLD.hf_revision, OLD.uses, OLD.per_run_cap_usd,
     OLD.total_cap_usd, OLD.price_in_per_mtok_usd, OLD.price_out_per_mtok_usd, OLD.prices_note, OLD.approved_by,
     OLD.approved_at, OLD.expires_at, OLD.price_cache_write_per_mtok_usd, OLD.price_cache_read_per_mtok_usd,
     OLD.tier_threshold_tokens, OLD.price_in_above_per_mtok_usd, OLD.price_out_above_per_mtok_usd,
     OLD.price_cache_write_above_per_mtok_usd, OLD.price_cache_read_above_per_mtok_usd) OR OLD.revoked_at IS NOT NULL THEN
  RAISE EXCEPTION 'a live approval is final; only an unrevoked approval can be revoked';
 END IF;
 RETURN NEW;
END $$;

-- The call ledger keeps the cached tokens beside the uncached ones (tokens_in is the uncached remainder).
ALTER TABLE systems.live_calls
 ADD COLUMN cache_write_tokens integer NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
 ADD COLUMN cache_read_tokens integer NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0);
