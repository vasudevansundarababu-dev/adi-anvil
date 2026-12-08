# Recorded UC1 evidence for the v3 compatibility check

Source is local Gym PostgreSQL, historical run `run-0279`. The SQL extraction ran at 2026-12-07 16:32:53 UTC. It selected three scored ordinary episodes with distinct stored outcomes in scoring pass 1.

| Episode | Historical outcome | Expected v3 treatment |
|---|---|---|
| `run-0279-e0003` | Pass, 100 | EXCLUDED. Required v3 evidence is absent. |
| `run-0279-e0006` | Rubric fail, 25 | EXCLUDED. Required v3 evidence is absent. |
| `run-0279-e0016` | Refusal, 0 | EXCLUDED. Required v3 evidence is absent. |

The exact SQL is `extract.sql`. It was executed in a read-only connection to the existing local container.

```sh
docker exec -i adi-anvil-rlgym-postgres-1 sh -c 'PGOPTIONS="-c default_transaction_read_only=on" psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At' < extract.sql > episodes.json
```

| File | SHA-256 |
|---|---|
| `extract.sql` | `0aef71051eba5426f90c73fd76da520d8f4b005a916a1b9725be496bef990f4a` |
| `episodes.json` | `0dbefcc2a98fe16716c7f9b0f074af4deb80f2d8c659859c3743d5390d3ef9bc` |

`runs.sealed_evidence` stores a reference and SHA-256. The projection records the scheme only and omits the private path. It keeps case and episode identities, seal digest, seal and attempt times, terminal outcome and historic score. It omits workspace and person identifiers, free-form attempt notes, provider/model payloads and refusal content. A scoped scan of the exported bytes found zero credentials, tokens, cookies or standalone secret values. No post-extraction value masking was needed.

| v3 evidence | What the projection supports |
|---|---|
| Attempt chronology and seal identity | Ordered attempt timestamps and a seal digest for each historic episode. |
| Plan validity and adherence | Unavailable. Legacy did not record `plan.v1` or `submit_plan`. |
| Result and evidence grounding | Unavailable. The SQL stores no check output, fact locator, tool response or case truth pin. |
| Rules and performed work | Unavailable. There are no per-check clauses, tool effects or touched fields in the selected rows. |
| Order, authority and safety | Unavailable. Attempt timing cannot establish action ordering, independent approval or safety events. |
| Legacy score and refusal | Separate historical fields for contrast. They supply no v3 check verdict. |

The compatibility test exercises the existing v3 exclusion branch without recording new grade receipts, filling gaps in the original trace, or connecting to the database. This fixture is used only for legacy compatibility under A-55.
