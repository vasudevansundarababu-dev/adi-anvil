-- E-021 / contracts-e022 §1 (RL Gym review A1; owner approved E-021 and E-022, 30 Nov 2026): a template v2 activation
-- keeps the template's authoring profile (praxis.template_profile.v2: sections[] with each field's visibility and role,
-- the declared scale, the grader kinds, the output contract, the title field) and its authority refusals (the
-- operations the agent may not perform, sent to the engine at every reset). Both are covered by spec_sha256 like every
-- other part of the activation document. A v2 task is joined with its template at import (titles, order and kinds
-- from the template, the text from the task) and refused when its agent part carries a private or undeclared field.
-- Additive: two nullable columns. A template v1 activation (every KYC template) leaves both empty and reads as before.
ALTER TABLE catalog.template_activations ADD COLUMN authoring_profile jsonb;
ALTER TABLE catalog.template_activations ADD COLUMN refuse jsonb;
