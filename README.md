# api-contract-tests-py

[![CI](https://github.com/lana-20/api-contract-tests-py/actions/workflows/ci.yml/badge.svg)](https://github.com/lana-20/api-contract-tests-py/actions/workflows/ci.yml)
[![Report](https://img.shields.io/badge/report-Allure-orange)](https://lana-20.github.io/api-contract-tests-py/allure/)
[![API reference](https://img.shields.io/badge/API-Swagger%20UI-85ea2d)](https://lana-20.github.io/api-contract-tests-py/swagger/)

API contract testing the Python way: a small FastAPI "contacts and messages" API, tested
with **Python Requests + pytest over real HTTP**, response validation against the
**OpenAPI** document the server publishes, consumer-side **Pydantic** models,
**Schemathesis** property-based tests, and a live check of the **GitHub REST API**
against the spec GitHub publishes. Every failing API test prints a **ready-to-run curl
command** that reproduces it.

Companion repos:
[api-contract-tests-ts](https://github.com/lana-20/api-contract-tests-ts) (the same ideas
in TypeScript with Vitest, Pact and oasdiff) and
[backend-tests-py](https://github.com/lana-20/backend-tests-py) (GraphQL, databases and
Linux servers).

## The layers

| Layer | Tool | Risk it covers | Cost |
| --- | --- | --- | --- |
| curl smoke test ([`scripts/smoke.sh`](scripts/smoke.sh)) | curl, Bash | The API is down, or auth or a main path is broken after a deploy. | 8 checks, about a second. Runs first in CI, so a broken build fails fast. |
| API tests ([`tests/api`](tests/api)) | Requests, pytest | Wrong status codes, headers, bodies or error shapes; auth holes; broken pagination or idempotency. | 75 tests in under a second. Hand-written, so each one needs maintenance, but each failure is easy to read. |
| Response contracts (inside the API tests) | jsonschema, Pydantic | The response drifts from the published OpenAPI document, or from what a consumer expects. | Almost free once written: one line per test. |
| Auth and error matrix ([`test_auth_matrix.py`](tests/api/test_auth_matrix.py), [`test_error_matrix.py`](tests/api/test_error_matrix.py)) | `pytest.mark.parametrize` | A missing scope check on one endpoint; inconsistent 4xx shapes. | One table row per case. A guard test fails if a new endpoint is not in the table. |
| Property-based ([`tests/schemathesis`](tests/schemathesis)) | Schemathesis | Inputs nobody thought to write a test for: edge-case strings, odd methods, invalid data that is accepted, sequences of calls. | About 2 seconds for 50 examples per operation plus stateful runs. Findings need judgment: some are spec bugs, some are API bugs. |
| Live third-party contract ([`tests/live`](tests/live)) | jsonschema, GitHub's OpenAPI | A provider we don't control drifts from its own published spec. | 3 real requests, network-dependent, so it is skipped (not failed) on network errors or rate limits. Opt-in with `-m live`. |
| Unit tests for the test tools ([`tests/unit`](tests/unit)) | pytest | The curl builder or the spec checker is wrong, so the tests above lie. | 21 tests, milliseconds. |

### Bugs these tests caught while the repo was being built

These were real, not staged, and each one is now a regression test:

- **A required field silently dropped.** The app serialized with `exclude_none`, which
  also removed `next_cursor: null` from the last page. The schema says the field is
  required, and the jsonschema check failed. Fixed with `exclude_unset`.
- **405 without an `Allow` header** (RFC 9110 requires it), found by Schemathesis
  sending `TRACE` and `OPTIONS`. Starlette's own header also listed only one route's
  methods, so the app now collects them from every route.
- **The spec and the server disagreed on an email regex.** `\s` means different
  characters in JSON Schema (ECMA-262) and in Pydantic's Rust regex engine, so
  Schemathesis found an address the spec allowed and the API rejected.
- **Unknown query parameters were ignored**, so `?limt=5` looked like it worked.
  Schemathesis flagged it as "schema-violating request accepted"; they now get a 422.
- **A flaky property test**, caused by generated examples sharing server state (a
  reused `Idempotency-Key`). Resetting the store per example fixed it.

## Swagger and OpenAPI

**OpenAPI** is the specification format: a machine-readable description of an HTTP API.
**Swagger** is the original name of that format (up to version 2.0) and now the name of
SmartBear's tools around it, such as Swagger UI, the interactive documentation page.

Here FastAPI generates an OpenAPI 3.1 document from the code and serves it at
`/openapi.json`, with Swagger UI at `/docs`. The tests load the document from
`/openapi.json` over HTTP, just as an external client would. CI also publishes a static,
read-only [Swagger UI of the spec](https://lana-20.github.io/api-contract-tests-py/swagger/).

## Quickstart

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                   # install pinned dependencies from uv.lock
uv run uvicorn app.main:app --port 8000   # start the API; Swagger UI at http://127.0.0.1:8000/docs
```

In another terminal, every endpoint with curl. The demo seeds these tokens:
`alice-token` (all scopes), `alice-read-only`, `alice-no-scopes`, `alice-expired` and
`bob-token`.

```bash
export BASE=http://127.0.0.1:8000
export TOKEN=alice-token

# Health check (no token needed)
curl -i "$BASE/health"

# List contacts, two per page; pass next_cursor back as ?cursor= for the next page
curl -i -H "Authorization: Bearer $TOKEN" "$BASE/contacts?limit=2"

# Create a contact (201, with a Location header)
curl -i -X POST "$BASE/contacts" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  --data-raw '{"name": "Mary Jackson", "email": "mary@example.com", "phone": "+15551234567"}'

# Get, update and delete one contact
curl -i -H "Authorization: Bearer $TOKEN" "$BASE/contacts/c_1"
curl -i -X PATCH "$BASE/contacts/c_1" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' --data-raw '{"phone": "+15550001111"}'
curl -i -X DELETE -H "Authorization: Bearer $TOKEN" "$BASE/contacts/c_2"

# Send a message. Repeat the exact command: the second response is a replay
# (Idempotent-Replayed: true), and no second message is sent.
curl -i -X POST "$BASE/contacts/c_1/messages" -H "Authorization: Bearer $TOKEN" \
  -H 'Idempotency-Key: 7c1e7d2e-0b7a-4c55-9f0e-3f1a0c9b2d11' \
  -H 'Content-Type: application/json' --data-raw '{"body": "See you at 10."}'

# Error cases: every error is RFC 9457 application/problem+json
curl -i "$BASE/contacts"                                                   # 401, no token
curl -i -X POST "$BASE/contacts" -H 'Authorization: Bearer alice-read-only' \
  -H 'Content-Type: application/json' --data-raw '{"name": "X", "email": "x@example.com"}'   # 403, missing scope
curl -i -H "Authorization: Bearer $TOKEN" "$BASE/contacts/c_4"             # 404, it's bob's contact
curl -i -X POST "$BASE/contacts" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' --data-raw '{"name": "", "email": "nope"}'            # 422, with field pointers
```

## Running the tests

```bash
uv run pytest                       # everything except live tests (about 3 seconds)
uv run pytest -m smoke              # the three fastest checks
uv run pytest tests/api             # Requests + pytest layer
uv run pytest tests/schemathesis    # property-based layer
uv run pytest -m live               # live GitHub contract check (needs internet)
scripts/smoke.sh                    # curl smoke test against a running server
uv run ruff check . && uv run ruff format --check . && uv run mypy app tests
```

Markers (`smoke`, `contract`, `live`) are declared in `pyproject.toml` and enforced with
`--strict-markers`, so a typo in a marker name is an error, not a silently skipped test.

To see the Allure report locally: `uv run pytest --alluredir=allure-results`, then
`npx allure@3.33.0 generate allure-results --open`.

## How the API tests work

**Real HTTP, no test client.** [`tests/conftest.py`](tests/conftest.py) starts the app with
uvicorn once per session, in a background thread, on a port the OS picks (port 0), so
runs never collide. Tests talk to it with Requests, exactly as a real client would:
real sockets, real serialization, real headers. FastAPI's `TestClient` would skip all
of that.

**Fresh data for every test.** The API uses an in-memory store with fixed seed data and
a fake clock. An autouse fixture resets it before each test, so tests are independent and
can run in any order. Because the server runs in the same process, tests can also break
the store on purpose (`monkeypatch`) to check that a 500 leaks nothing.

**Fixture design.** Scopes follow cost and safety: the server and the parsed spec are
session-scoped (expensive, read-only); data, clients and tokens are function-scoped
(cheap, and must not leak). Fixtures are small and composable: `make_client` (a factory)
→ `client_as(token)` → `api` (alice), plus data fixtures like `ada` (a seeded contact)
and `new_contact` (one created through the API).

**A typed client** ([`tests/support/client.py`](tests/support/client.py)) wraps
`requests.Session`: base URL, auth header, timeouts on every call, and `urllib3.Retry`
on 502/503/504 for idempotent methods only. POST and PATCH are not retried, because a
retry could create a second contact. That is the reason the messages endpoint takes an
`Idempotency-Key`.

**Two contracts per response.**
[`OpenApiContract`](tests/support/openapi_contract.py) checks the response against the
spec the server publishes: documented status, media type, required headers, body schema.
[`contracts.py`](tests/support/contracts.py) holds Pydantic models written from the
consumer's side. They are deliberately not imported from the app: if the tests reused
the provider's models, a breaking change would change the test too, and nothing would fail.

### curl reproductions on failure

When an API test fails, a pytest hook adds every request the test sent, as curl
commands, to the failure output and to the Allure report, with the token redacted:

```text
------------------------------ curl reproduction -------------------------------
# Set TOKEN to a valid token (alice-token for the demo API). The test server used a
# random port; against `uv run uvicorn app.main:app`, use http://127.0.0.1:8000.
export TOKEN=...

# request 1 of 1
curl -i -X POST http://127.0.0.1:54123/contacts \
  -H 'Accept: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  --data-raw '{"name": "A", "email": "a@example.com", "phone": "555-1234"}'
```

A developer can paste it and see the bug, without reading the test code. The builder,
[`to_curl()`](tests/support/curl.py), has its own unit tests, including shell quoting
(a name like `O'Brien`) and a check that the real token never appears.

## Schemathesis

[`tests/schemathesis`](tests/schemathesis) loads `/openapi.json` and generates requests
for every operation: valid ones that must succeed and invalid ones that must get a 4xx,
never a 500. It checks status codes, headers, content types and schemas, and that
endpoints really reject requests without a token. A stateful test follows the OpenAPI
`links` on `createContact` to chain calls (create, then get, update, message, delete).

One honest limit: the pagination cursor is opaque, so no schema can say which strings
are valid. The test swaps generated cursors for a real one and leaves pagination to the
example-based tests.

### Schemathesis or Pact?

| | Schemathesis (here) | Pact ([TS repo](https://github.com/lana-20/api-contract-tests-ts)) |
| --- | --- | --- |
| Starts from | The provider's OpenAPI spec | Each consumer's real expectations |
| Answers | "Does the API do what its spec says, for any input?" | "Will this change break a consumer that exists today?" |
| Finds | Crashes, spec/implementation mismatches, edge cases | Breaking changes to fields and behavior that consumers actually use |
| Needs | A good spec | Consumer teams writing tests, and usually a Pact Broker |
| Pick it when | The API is public or has many unknown consumers, or the spec is the product | You own both sides, or consumers are known services that deploy independently |

They answer different questions, so a mature setup often uses both.

## The live GitHub check

[`tests/live/test_github_contract.py`](tests/live/test_github_contract.py) sends three
unauthenticated requests to `api.github.com` and validates each response against
[github/rest-api-description](https://github.com/github/rest-api-description), pinned to
a commit so the expected contract only changes when we choose to update it. The same
`OpenApiContract` checker is used for our own API and for GitHub's.

It is rate-limit friendly (one of the three calls, `/rate_limit`, is free), caches the
14 MB spec on disk and in CI, and skips with a reason on network errors or an exhausted
rate limit, because those say nothing about the contract. CI also runs it weekly, to
notice drift even when this repo doesn't change.

## CI

GitHub Actions ([`ci.yml`](.github/workflows/ci.yml)): lint and type-check; the curl smoke
test against a started server; then the pytest layers as parallel jobs. On `main`, the
Allure results from every job are merged into one report and published to
[GitHub Pages](https://lana-20.github.io/api-contract-tests-py/) together with the static
Swagger UI. Dependencies are pinned in `uv.lock` (CI fails if it is stale) and kept up
to date by Dependabot.

## Project layout

```text
app/                  the FastAPI app (system under test)
  main.py             routes, the OpenAPI customizations, idempotency
  models.py           Pydantic models: the provider's contract
  auth.py             bearer tokens and scopes (RFC 6750)
  problems.py         RFC 9457 errors
  store.py            in-memory store, seed data, fake clock
tests/
  conftest.py         live server, spec, client factory, curl-on-failure hook
  api/                Requests + pytest layer (contracts, auth and error matrices)
  schemathesis/       property-based layer
  live/               GitHub contract check
  unit/               tests for the test helpers
  support/            client, curl builder, spec checker, consumer models
scripts/smoke.sh      curl smoke test
site/                 GitHub Pages landing page and Swagger UI shell
```

## What I'd add at scale

- **Breaking-change detection on the spec**: export `/openapi.json` in CI and diff it
  against `main` with oasdiff, as the TS repo does.
- **Pact for known consumers**, with a Pact Broker and `can-i-deploy` before each release.
- **Parallel runs** with pytest-xdist. The fixtures already allow it: each worker starts
  its own server on its own port with its own store.
- **Contract checks in staging**: run the same `OpenApiContract` against a deployed
  environment, with real tokens from a secret store.

---

By [Lana Begunova](https://github.com/lana-20). MIT license.
