# Shared canonical-hash vectors (copied, read-only)

`vectors.json` is copied byte for byte from Studio's `contracts/canonical/vectors.json` (adi-BenchmarkUtil, branch
forge-v2-studio-e014, 30 Nov 2026), the hash rule Studio, Authoring and the RL Gym share (contracts-e022 §0.2). The RL
Gym's JCS implementation (`anvil/rlgym/runs/content.py`) must reproduce every vector. When the shared file changes,
copy it again; never edit it here.
