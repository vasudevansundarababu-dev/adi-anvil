-- Hosted APIs for open models (OpenAI-compatible, fixed base URL per provider): Together, Fireworks, Groq, OpenRouter.
-- Widens the provider lists only; no row is changed.
ALTER TABLE systems.provider_keys DROP CONSTRAINT provider_keys_provider_check;
ALTER TABLE systems.provider_keys ADD CONSTRAINT provider_keys_provider_check CHECK (provider IN
 ('huggingface','openai','google','anthropic','mistral','vertex','mock','together','fireworks','groq','openrouter'));
ALTER TABLE systems.live_approvals DROP CONSTRAINT live_approvals_provider_check;
ALTER TABLE systems.live_approvals ADD CONSTRAINT live_approvals_provider_check CHECK (provider IN
 ('anthropic','openai','google','vertex','huggingface','together','fireworks','groq','openrouter'));
