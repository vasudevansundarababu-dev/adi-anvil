# Benchmark v3 questions for RL Gym

The T0 questions and evidence are in [M1 assumptions](M1-ASSUMPTIONS.md).
The Coordinator records shared questions and approved answers in the handover.

- E-1 leaves Studio's existing v2 binding call pending its v3 replacement. M1 adds no Gym route.
- A-11 and A-12 supersede the E-2 fixture hold. Gym verified Studio's eight
  folders and invalid fixture set at the canonical T6 pin documented in
  [M1-REPORT.md](M1-REPORT.md). The synthetic scope is preserved in the fixture READMEs.

## I9 · A-400 Studio peer readbacks

**Q-I9-STUDIO-PUBLICATION.** Which approved Studio endpoint serves the exact V4
release and publication receipt to the Gym's existing build peer? The Gym can fetch
the canonical Authoring export (`services/backend/src/anvil/rlgym/integrations.py:384–387`),
but its current Studio verifier requires an active V3 compiled bundle
(`services/backend/src/anvil/rlgym/projects/export_v3.py:365–379`). Studio stores the
exact V4 receipt after verifying it (`api/utility/releases/v4.py:162–168,218–228`).
Its release-status endpoint requires a human and returns display fields
(`api/utility/templates/v4_fit_routes.py:49,517–526`,
`api/utility/releases/v4.py:116–133`). It provides neither the full receipt nor the
procedure bytes for independent verification.

**Q-I9-STUDIO-SUITE-INPUTS.** Which approved Studio endpoints serve the saved I2
environment versions and scoped C3 cases to that peer? The I2 registry read
requires a human (`api/utility/templates/v4_fit_routes.py:49,237–248`). The C3 HTTP
route returns a summary to human Admins only
(`api/utility/synthetic_bank/routes.py:12–30`). Scoped bank reads are inside
Studio (`api/utility/synthetic_bank/reads.py`), and no peer case-selection route
was found. Supplying these artifacts would require a Studio-side change as far
as the pinned source shows. Confirm the routes and authorized scope before work
resumes if they need an authorization change.

Studio source pin `7b87aaafa94ad5142f86a4a6916aee96df540614`. Searches ran in
the Studio repository from Git objects:

```sh
git grep -n -E 'v4.*release|environment.*versions|synthetic-bank' 7b87aaa -- web/lib/api/route-manifest.json
git grep -n -E 'V4TemplatePublication|synthetic_bank\.reads|from .*synthetic_bank import' 7b87aaa -- api/utility
git show 7b87aaa:api/utility/templates/v4_fit_routes.py
git show 7b87aaa:api/utility/synthetic_bank/routes.py
```

These two readback questions are resolved by A-401. The Studio route manifest
lists the three peer GETs under `/registry/v4/`. Gym arrival uses the verified
publication route with the existing Studio bearer.

## I9 · A-401 suite proof inputs

**Q-I9-EPISODE-RESET.** Which qualified executable environment and scoped case
reset input correspond to a saved I2 environment version? Studio
`api/utility/persistence/models.py:1748–1765` stores the model, catalog and
operations. I2's release Fit list supplies that version's ID and name
(`api/utility/releases/v4.py:40–56`). It does not link an OpenEnv image,
executable spec, qualification receipt or case reset document. The existing
Gym verifier requires an exact spec and scoped reset body
(`services/backend/src/anvil/rlgym/v3/environment_actions.py:470–528`).
Which approved artifact ties those inputs and their allowed reads and
transitions to I2? Please identify it or authorize an explicit link before the
Gym signs a solvability check. A Fit result does not show replay to the required
end state.

**Q-I9-CASE-VARIATION.** What is the authoritative variation for each selected
C3 case? Studio's `contracts/schemas/shared/suite.v1.schema.json:256–291`
requires a variation and `contracts/shared_rules.py:331–345` checks that it
does not cross splits. The C3 case root
(`simulator/src/adi_simulator/domain_models/banking-canonical.v4.json:287–308`)
records case type, trigger and references, and its seed
(`api/utility/synthetic_bank/seed.py:378–397`) supplies no variation field.
Please identify the source or confirm whether the RL Admin or Engineer defines
and records the grouping while making the owner's split selection. A case kind
is a selection scope and does not establish two cases as independent variations.

Source-only searches at Studio `7b87aaa` and Gym `f2f055d9`:

```sh
git grep -n -i -e variation 7b87aaa -- api/utility/synthetic_bank simulator/src/adi_simulator/domain_models/banking-canonical.v4.json
git grep -n -e V4EnvironmentVersion -e environment_version_id 7b87aaa -- api/utility/templates/v4_fit_routes.py api/utility/releases/v4.py api/utility/persistence/models.py
git grep -n -e 'def reset' -e environment_spec -e spec_sha256 f2f055d9 -- services/backend/src/anvil/rlgym/v3/environment_actions.py
```

No suite, proof, or fourth-check result is issued from these inputs. Keep the
suite and C5 views pending under CODEX-RULES §6 while the owner settles the
source of the missing inputs.
