# PROPOSAL — Authoring project export by SHA-256

Authorized by A-56. Authoring publishes an immutable JSON package by calling `POST /api/v1/projects/{projectId}/rlgym-exports` with an empty object and an Idempotency-Key. Its response includes the generated `export_sha256` and initially reports `ready_for_pull`.

The existing tenant-scoped service credential can read exactly those canonical JSON bytes at `GET /api/v1/integrations/anvil/exports/projects/{projectId}/{exportSha256}`. The response includes `X-ADI-Content-SHA256`. The Gym computes SHA-256 over the received canonical bytes and compares both the requested digest and header.

The package contains the project ID, family-level Studio template key and version with its compiled bundle digest, project values revision and digest, policy library export revision and digest, and each current approved task. Task entries carry the current submission version, immutable revision chain, coverage approval ID and digest, coverage rows, exact dataset reference, SME sign-off references, and the approved authored content. It does not carry environment or run-dependent effective bindings. Gym qualifies and assembles those at run admission. No Authoring package is implied by a pending review-only binding or an unapproved or incomplete record.

Gym workspace Admins call `POST {W}/projects/{pid}/exports/pull` or `POST {W}/projects/{pid}/bind` with only `{authoring_project_id, export_sha256}` and an Idempotency-Key. Gym retains the project and each immutable task revision by exact pin. Receipt states describe the verified import. Run admission independently requires qualified environment, coverage and run-owned pins.
