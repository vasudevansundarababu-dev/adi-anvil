# M1-T6 REQ-I2 test receipt

The corrected 85-file pack passed the combined isolated Gym tests and route comparison. The initial 84-file pack failed the offline reference test at five references to common.v1.

```text
$ cd services/backend
$ env -i PATH="$runtime/venv/bin" ANVIL_ROOT="$runtime/migration-root" ANVIL_ENV=local WEB_ORIGIN=http://127.0.0.1:3202 ANVIL_M1_ARCHIVE_TEST_DSN=postgresql://postgres@127.0.0.1:45542/anvil_archive_fixture ANVIL_LIVE_PROVIDERS_ENABLED=false "$runtime/venv/bin/python" -BI -m pytest -q -p no:cacheprovider tests/contract tests/unit -k "req_b2 or req_i2 or req_g3"
........................................................................ [ 56%]
........................................................                 [100%]
=============================== warnings summary ===============================
src/anvil/auth.py:7
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/rlgym/services/backend/src/anvil/auth.py:7: AuthlibDeprecationWarning: authlib.jose module is deprecated, please use joserfc instead.
  It will be compatible before version 2.0.0.
    from authlib.jose import JsonWebToken

src/anvil/api.py:247
  /Users/vasudevansundarababu/Documents/Codex/2026-12-05/this-chat-is-named-coordinator-wait/work/benchmark-v3/rlgym/services/backend/src/anvil/api.py:247: DeprecationWarning:
          on_event is deprecated, use lifespan event handlers instead.

          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).

    @app.on_event("startup")

../../../../../../../../../../../private/tmp/anvil-m1-runtime.nNztDt/venv/lib/python3.12/site-packages/fastapi/applications.py:4681
  /private/tmp/anvil-m1-runtime.nNztDt/venv/lib/python3.12/site-packages/fastapi/applications.py:4681: DeprecationWarning:
          on_event is deprecated, use lifespan event handlers instead.

          Read more about it in the
          [FastAPI docs for Lifespan Events](https://fastapi.tiangolo.com/advanced/events/).

    return self.router.on_event(event_type)  # ty: ignore[deprecated]

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
128 passed, 2354 deselected, 3 warnings in 5.10s
$ cd ../..
$ "$runtime/venv/bin/python" -BI docs/benchmark-v3/SNAPSHOT-BASE/make_snapshot.py --routes-only --output "$runtime/t6-final-routes"
318 HTTP method/path pairs
$ diff -u docs/benchmark-v3/SNAPSHOT-BASE/routes.json "$runtime/t6-final-routes/routes.json"
$ git diff --quiet HEAD -- contracts/studio-v3/fixtures/v3
$ (cd contracts/studio-v3 && shasum -a 256 -c SHA256SUMS)
85 OK, zero mismatches (exit 0)
$ shasum -a 256 contracts/studio-v3/SHA256SUMS
f4357c6eb3b60e5ecbdf93b379d2cad2afc4abb0c90124f453019ab76ca172dd  contracts/studio-v3/SHA256SUMS
```
