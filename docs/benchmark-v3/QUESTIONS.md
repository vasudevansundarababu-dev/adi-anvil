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

Gym I9 stops at these readback blockers. Arrival, the suite, the four checks and
the C5 views remain pending. No Studio route, peer credential or scope was changed.
