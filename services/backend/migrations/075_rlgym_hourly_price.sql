-- An hourly price on live approvals, for endpoints billed by uptime (Hugging Face Inference Endpoints), not by token.
-- Additive: an approval without it prices exactly as before. The guard keeps an approval final.
ALTER TABLE systems.live_approvals
 ADD COLUMN price_per_hour_usd numeric CHECK (price_per_hour_usd >= 0);

CREATE OR REPLACE FUNCTION systems.live_approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (NEW.id, NEW.workspace_id, NEW.provider, NEW.model_id, NEW.hf_revision, NEW.uses, NEW.per_run_cap_usd,
     NEW.total_cap_usd, NEW.price_in_per_mtok_usd, NEW.price_out_per_mtok_usd, NEW.prices_note, NEW.approved_by,
     NEW.approved_at, NEW.expires_at, NEW.price_cache_write_per_mtok_usd, NEW.price_cache_read_per_mtok_usd,
     NEW.tier_threshold_tokens, NEW.price_in_above_per_mtok_usd, NEW.price_out_above_per_mtok_usd,
     NEW.price_cache_write_above_per_mtok_usd, NEW.price_cache_read_above_per_mtok_usd, NEW.price_per_hour_usd) IS DISTINCT FROM
    (OLD.id, OLD.workspace_id, OLD.provider, OLD.model_id, OLD.hf_revision, OLD.uses, OLD.per_run_cap_usd,
     OLD.total_cap_usd, OLD.price_in_per_mtok_usd, OLD.price_out_per_mtok_usd, OLD.prices_note, OLD.approved_by,
     OLD.approved_at, OLD.expires_at, OLD.price_cache_write_per_mtok_usd, OLD.price_cache_read_per_mtok_usd,
     OLD.tier_threshold_tokens, OLD.price_in_above_per_mtok_usd, OLD.price_out_above_per_mtok_usd,
     OLD.price_cache_write_above_per_mtok_usd, OLD.price_cache_read_above_per_mtok_usd, OLD.price_per_hour_usd) OR OLD.revoked_at IS NOT NULL THEN
  RAISE EXCEPTION 'a live approval is final; only an unrevoked approval can be revoked';
 END IF;
 RETURN NEW;
END $$;
