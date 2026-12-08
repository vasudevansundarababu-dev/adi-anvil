# PROPOSAL — RL Gym Authoring export receipt by SHA-256

Authorized by A-56. Gym notifies Authoring with `POST /api/v1/integrations/rl-gym/export-receipts` under its existing service credential, submitting exactly `{export_sha256,receipt_id,receipt_sha256}`. Authorization is tenant-scoped and the notification is idempotent by receipt ID. The notification carries no receipt content.

Authoring reads `GET {W}/projects/{pid}/exports/{export_sha256}/receipt` from the exact workspace and Gym project recorded when the export was published. Gym returns canonical JSON bytes with `X-ADI-Content-SHA256`. At minimum the immutable body contains `export_sha256`, `receipt_id`, and `state` in `imported | superseding | unchanged | blocked`. Authoring verifies the digest, header, identity, and disposition before recording the receipt. Until this read succeeds the export remains ready for Gym pull.
