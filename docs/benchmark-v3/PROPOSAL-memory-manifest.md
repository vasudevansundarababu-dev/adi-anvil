# Proposal for a Training memory manifest

A-47 assigns outcome provenance to the Gym's immutable run records. The v3 pilot runs with `effective-binding.v2.memory_snapshot=null`. This proposal defines a later Training dependency and introduces no producer, endpoint, or training behavior in v3.

The memory owner records the snapshot ID and a sorted, unique inventory of all case IDs whose outcomes informed that snapshot. The immutable manifest carries source run IDs and verdict hashes so a grader can verify each inventory row against the run ledger. The content owner returns canonical JSON by the snapshot manifest hash. The Gym verifies the body digest, snapshot identity, and all source records before it accepts the pin in `effective-binding.v2`. Studio continues to return the independently pinned, sorted held-out membership through `GET /api/v1/held-out-sets/{sha256}`.

Admission intersects the two verified case-ID sets. A nonempty intersection invalidates the run. Missing or inconsistent source receipts, noncanonical inventories, or mismatched identities refuse admission before any candidate receives the snapshot. The planned Training milestone owns the wire schema, artifact authentication, lifetime, storage, and qualification tests.
