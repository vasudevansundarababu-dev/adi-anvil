-- E-020 §6.5 (owner approved E-021 and E-022, 30 Nov 2026): an episode attempt that ended on an error keeps the error's
-- code beside its note, so a report can keep environment errors (pinned content the engine didn't load: CONTENT_BLOCKED;
-- a library revision it couldn't serve: LIBRARY_REVISION_BLOCKED) apart from model failures and from other errors,
-- without reading the note's words. Additive: one nullable column; attempts before it read as before (no code).
ALTER TABLE runs.episode_attempts ADD COLUMN error_code text;
