# UC1 reporting attachments

The case report and PDF use the same authenticated report lookup. After that lookup the backend can read a private attachment under `.local/rlgym/reporting-attachments/<workspace UUID>/<run ID>/<pass UUID>/`. The file is local to the service account and is outside artifact exports and the official scoring store.

## Provider-free qualification reference

Use a disposable workspace and controlled run manifest explicitly marked `uc1-approved-provider-free-replay.v1`. The trusted qualification process loads the approved compiled Steps 3–5 manifest, approved evaluator pins, and the scoped report data. Call `reporting_attachment.prepare`, generate receipts with `Bundle.record`, and call `reporting_attachment.publish` with the separately approved checksums. The final marker pins the workspace, run, manifest and official scoring pass. A missing or rejected receipt is unavailable. Promptfoo responses in this mode are injected fixtures.

Reproduce the normal authenticated case and PDF route proof with `zsh scripts/verify-uc1-reporting-attachment.sh <locked Python> <absolute output PDF>`. The script starts a fresh disposable PostgreSQL instance from a cached image with inference and the runner disabled. The checked fixture receipt is separate from exact UC1 evidence replays.

## Future eligible UC1 run

After the official pass is complete, the trusted operator must use exact approved pins for the run's suite, task revision, rubric, protocol, environment and selected dataset/library. Use the `rlgym.deterministic-reporting-pins.v1` schema and `provider_free_deterministic` mode. Only pinned GoRules ZEN checks are eligible in this mode. Invoke the approved evidence adapter against same-attempt observations through `Bundle.record`; the registered local verifier runs network-disabled. An injected executor and fixture judge labels are rejected. Steps 3–5 use the approved compiled manifest and read only the matching sealed evidence and official receipts of that pass.

Publish locally through the same trusted qualification process. Automatic post-run generation and live-judge measurement require separate work and qualification. Reports show unavailable when the required inputs or attachment are missing. The report and qualification routes leave historical manifests, results and official scoring receipts untouched. No public upload route accepts reporting verdicts.

PDF details carry scope labels. The standard report remains 11 pages. E13 requires a real inference ledger and is unmeasured on provider-free qualification.
