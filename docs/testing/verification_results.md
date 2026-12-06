# Verification results — full test, security and load run (2026-12-05/06)

Branch `test/full-verification`, off `main`. No test in this run ever calls the real Groq/LLM
service — every test and load scenario uses a fake AI/OCR/TTS/STT client (see
`backend/tests/security/fakes.py` and `scripts/dev/load_test_app.py`). All numbers below are from
runs actually executed on this machine; nothing here is an assumed or estimated result.

## Test machine

- CPU: Intel Core i5-8265U @ 1.60GHz, 4 physical cores / 8 logical cores
- RAM: 15.8 GB
- OS: Windows 11 Pro
- Python: 3.11.9
- PostgreSQL: 19.0 (local install)
- Node: used only for `npm audit` (frontend dependency check)

## Full test suite

| Engine | Collected | Passed | Skipped | Failed |
|---|---|---|---|---|
| SQLite (default, in-memory) | 1012 | 1011 | 1 | 0 |
| Local PostgreSQL (`legalease_test` DB) | 1012 | 1011 | 1 | 0 |

Identical results on both engines. The suite can run against PostgreSQL by setting
`TEST_DATABASE_URL` before `pytest` (see `backend/tests/conftest.py`); without it, SQLite
in-memory is used as before. No test, including the PostgreSQL run, makes a real LLM call.

### Part A — database

- `alembic upgrade head` ran cleanly against the local, empty `legalease` PostgreSQL database (9
  revisions, head `b7d4f1a9e8c3`).
- `scripts/dev/seed_postgres_demo.py` seeded 4 demo users (lawyer, a second lawyer, client,
  student) and 4 cases. Login was confirmed working for the seeded accounts.
- No difference in behavior or test results was found between SQLite and PostgreSQL.

## Part B — role access matrix

Every API route tested as: no login, the resource's owner, another lawyer, that owner's client,
a student, and a second ("stranger") lawyer/client/student pair used for IDOR checks (user B
trying to open user A's case, document, chat, contract, or simulator session).

**Result: 320/320 checks pass, 0 leaked another user's data.** Full table:
[docs/testing/access_matrix.md](access_matrix.md).

Two real bugs were found and fixed on this branch (both are the IDOR class the user asked to
check for specifically — not incidental cleanup):

1. **`backend/app/api/v1/documents.py`, `upload_document()`** — uploading a document with
   someone else's `case_id` did not check that the case belonged to the caller. Fixed by calling
   `CaseService(db).get(case_id, user)` (the same ownership check already used elsewhere) before
   the file is written, so it now returns 403/404 instead of attaching the file to another
   lawyer's case.
2. **`backend/app/services/legal_chat_service.py`, `send()`** — starting a new chat session with
   someone else's `case_id` had the same gap. Fixed the same way.

One production-code change was needed purely to make a test possible, not fixed, as instructed:
`backend/app/api/v1/documents.py`'s `analyze_document()` opens its own `SessionLocal()` instead of
using the request's injected session, so a test using an in-memory/test database can't see it
through the normal `get_db` override. This is a pre-existing pattern (an existing unit test,
`test_analyze_no_text.py`, already works around it the same way) — the access-matrix test
monkeypatches `documents_api.SessionLocal` to the test engine rather than changing the route.

## Part C — attack tests

All local, all with the fake AI client. **Result: 22/22 pass.** Full table:
[docs/testing/attack_tests.md](attack_tests.md).

Covers: upload attacks (renamed `.exe`, wrong magic bytes, oversized file, path traversal in the
filename, a PDF with embedded JavaScript, an inflated DOCX), prompt injection (chat message,
uploaded document text, simulator evidence text), login (lockout after repeated wrong passwords,
token reuse after logout, expired JWT, tampered/re-signed JWT), input handling (a 100,000-char
message, 4 SQL-injection-style case titles, an HTML/`<script>` case title), security headers, and
CORS for an origin not in `CORS_ORIGINS`.

### Dependency audit

**pip-audit** (backend, 8 packages flagged — full raw output:
[docs/testing/pip_audit.json](pip_audit.json)):

| Package | Installed | Flagged advisories |
|---|---|---|
| starlette | 0.38.6 | multiple (DoS / request-smuggling class CVEs) |
| pyjwt | 2.9.0 | multiple |
| transformers | 4.57.6 | multiple (deserialization-class CVEs) |
| pillow | 10.4.0 | multiple (image-parsing CVEs) |
| python-multipart | 0.0.10 | multiple |
| sentence-transformers | 3.1.1 | 1 |
| python-dotenv | 1.0.1 | 1 |
| pypdf2 | 3.0.1 | 1 |

**npm audit** (frontend, full raw output: [docs/testing/npm_audit.json](npm_audit.json)):
12 findings — **3 high** (`react-router`, `vite`, `zod`), **9 moderate** (`@tailwindcss/typography`,
`esbuild`, `eslint`, `file-entry-cache`, `flat-cache`, `glob`, `postcss-selector-parser`,
`react-router-dom`, `rimraf`). None were fixed on this branch — version bumps across this many
packages (several are dev/build tooling, some are direct runtime deps) are a separate task, not a
"clear bug" fix.

## Part D — load test

Locust, `backend/tests/load/locustfile.py`, against `scripts/dev/load_test_app.py` (fake
AI/OCR/TTS/STT; real DB, real auth, real rate limiter, real embedding/FAISS search), on a
dedicated throwaway PostgreSQL database (`legalease_load`), never the real `.env` database.
Scenarios per simulated user: dashboard, case list, case detail, document list, knowledge-base
search, one fake-AI chat message, notification poll. 1–3s think time between tasks.

### 1 worker

| Users | Requests | Errors | Error rate | Req/s | Median | p95 | p99 | Peak CPU | Peak RAM |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 722 | 0 | 0.0% | 6.1 | 20ms | 82ms | 130ms | 672% | 1746 MB |
| 25 | 1,750 | 0 | 0.0% | 14.7 | 20ms | 110ms | 190ms | (within run) | (within run) |
| 50 | 3,525 | 0 | 0.0% | 29.6 | 19ms | 140ms | 520ms | (within run) | (within run) |
| 100 | 4,983 | 10 | 0.2% | 41.7 | 38ms | 770ms | 30,000ms | (within run) | (within run) |
| 200 | 329 | 108 | 32.8% | 3.5 | 2,200ms | 90,000ms | 91,000ms | (within run) | (within run) |

(Peak CPU/RAM sampled across the whole 1-worker test sequence, not per step — the server process
peaked at 672% CPU and 1,746 MB RSS at some point during the 10–200 sequence.)

At u=200 the request COUNT collapses (329 total over 2 minutes, vs. ~5,000 at u=100) because most
requests simply time out waiting rather than completing — this is saturation, not a clean
rejection.

**300-user overload (1 worker):** every one of the 46 requests that completed in the 90s run
failed; median response time 76,000ms (76s). Cause, from the server log: SQLAlchemy
`QueuePool limit of size 10 overflow 20 reached` — the connection pool fills up, waiting requests
time out, and the client sees a plain, unhandled HTTP 500 (not a graceful 429/503). This is a
genuine resilience gap (no backpressure before the DB pool is exhausted) — reported, not fixed,
since Part D asks what happens under overload, not for a redesign of connection handling.

**Knowledge-base search is the first scenario to blow past 2 seconds.** At u=50 its own p95 is
310ms (fine). At u=100 its p95 jumps to 31,000ms while every *other* scenario is still under
600ms. The embedding search (SentenceTransformer + FAISS over 99,948 chunks) is the bottleneck,
not the rest of the app.

**Highest user count with p95 < 2s, 1 worker: 50 users for every scenario including
knowledge-base search; 100 users if knowledge-base search is set aside (it alone exceeds 2s
starting at u=100, while the other 7 scenarios stay under ~800ms at u=100).**

### 1 worker, after the pool-timeout and search-overload fix (2026-12-06)

Re-run on `fix/overload-and-search` (DB pool: `pool_size=10, max_overflow=20, pool_timeout=30`,
unchanged, now just returns 503 instead of 500 when it times out; search: 4 concurrent
embeddings max, 60s query cache, 429 after a 1s queue wait) — same scenarios, same server
(`scripts/dev/load_test_app.py`), same throwaway `legalease_load` database, tokens regenerated
before this run.

| Users | Requests | Errors | Error rate | Req/s | Median | p95 | p99 |
|---|---|---|---|---|---|---|---|
| 10 | 462 | 0 | 0.0% | 5.3 | 38ms | 270ms | 430ms |
| 50 | 2,270 | 0 | 0.0% | 25.8 | 140ms | 870ms | 2,100ms |
| 100 | 1,882 | 16 | 0.85% | 21.3 | 1,200ms | 31,000ms | 34,000ms |
| 200 | 199 | 71 | 35.7% | 3.0 | 2,700ms | 62,000ms | 63,000ms |
| 300 | 4 | 4 | 100% | 0.05 | 87,660ms | 87,660ms | 87,660ms |

**Before vs. after, same step (old table used u=25/200 where this one uses u=50/300, so only
10/100/200 line up exactly):**

| Users | Before: errors | Before: how they failed | After: errors | After: how they failed |
|---|---|---|---|---|
| 10 | 0 | — | 0 | — |
| 100 | 10 (0.2%) | plain `500` | 16 (0.85%) | `503 db_busy` / `429 search_overloaded`, both with `Retry-After` |
| 200 | 108 (32.8%) | requests simply time out, no clean error | 71 (35.7%) | same saturation, but every failure is now a clean `503`/`429` |
| 300 | 46/46 (100%) | unhandled `500` from the raw `QueuePool limit ... reached` exception | 4/4 (100%) | `503 db_busy`, the pool-exhaustion case the fix targets |

The throughput ceiling at high concurrency is unchanged (still one `uvicorn` worker, still a
10+20 connection pool, still one embedding model) — this fix does not raise capacity, it only
changes what a client sees once that capacity is exceeded: a clean `503`/`429` with
`Retry-After` instead of a raw `500` or an indefinite hang. The slightly higher error *count* at
u=100 (16 vs. 10) is the search semaphore now proactively rejecting a few requests with `429`
once its queue wait passes, rather than letting them queue silently behind the old uncapped
embedding calls.

### 4 workers

| Users | Requests | Errors | Error rate | Req/s | Median | p95 | p99 |
|---|---|---|---|---|---|---|---|
| 10 | 508 | 51 | 10.0% | 4.3 | 20ms | 3,700ms | 12,000ms |
| 25 | 1,398 | 147 | 10.5% | 11.7 | 20ms | 3,500ms | 6,300ms |
| 50 | 2,111 | 230 | 10.9% | 17.7 | 16ms | 7,700ms | 19,000ms |
| 100 | 3,245 | 3,174 | 97.8% | 27.0 | 1,900ms | 3,600ms | 5,200ms |
| 200 | 3,656 | 3,443 | 94.2% | 30.8 | 4,300ms | 8,200ms | 9,900ms |

Peak CPU/RSS sampled on the python.exe processes during this sequence stayed low by the numbers
(≤6% CPU, ≤56 MB RSS) — because the processes spent most of their time blocked on an error, not
doing work; this figure does not mean the config was healthy.

**The 4-worker configuration never meets the 2-second p95 bar, even at u=10.** Root cause from the
server log: `OSError: The paging file is too small for this operation to complete (os error
1455)`, thrown while `SentenceTransformer` loads its embedding model — each of the 4 uvicorn
worker processes is a separate OS process that independently loads its own full copy of the model
into memory, with no sharing across processes, which exhausts this machine's Windows pagefile. The
knowledge-base-search scenario fails 100% of the time from the very first, lightest step (u=10:
51/51 failed); the other scenarios degrade and then collapse as concurrency rises. This is a
sizing/deployment issue (4 worker processes × 1 embedding model each, on a machine with 15.8 GB
RAM and a modest pagefile), not a one-line code bug, and was not fixed.

**300-user overload (4 workers):** by this point the surviving worker processes (2 of the
original group remained alive from the earlier steps in this sequence) returned **401
Unauthorized on every authenticated route** (10,906 of 13,816 requests) plus **429 Too Many
Requests** on knowledge-base search and chat (2,170 requests) — a 100% failure rate across all
13,816 requests in the 90s run. This reflects the workers' already-degraded state carried over
from the pagefile exhaustion earlier in the sequence, not a fresh finding distinct from the u=10
result above.

### Login rate limit (separate, small check)

Using pre-made tokens for every other scenario (so the main runs above never touch `/auth/login`
and can't trip this limit), a dedicated 5-user Locust population hit `/api/v1/auth/login` with a
wrong password repeatedly. **Result: exactly the first 10 requests got 401 (wrong password,
correctly under the limit), and every request after that got 429 (Too Many Requests)** — the
10-per-minute-per-IP limit works as configured.

## Known limits of this verification

- **Knowledge-base chat ("still being built")**: diagnosed in an earlier, separate session (not
  part of this branch) — the chat endpoint can return a canned "still being built" reply when the
  v1 FAISS index/flag combination it checks doesn't match what's actually enabled; not fixed on
  this branch, and not exercised by the fake-AI load/attack tests here since those bypass the real
  AI client entirely.
- **SQLAlchemy pool exhaustion under overload** (Part D, 1-worker 300-user run): unhandled 500s
  instead of a graceful 429/503 once the connection pool is exhausted. **Fixed on
  `fix/overload-and-search`** (2026-12-06): pool timeouts now return `503 db_busy` with
  `Retry-After`, and `app.ai.embeddings.embed_query` caps concurrent embeddings and returns
  `429 search_overloaded` with `Retry-After` once its queue wait passes. See the re-run table
  above — the throughput ceiling itself is unchanged, only the failure mode.
- **4-worker embedding-model memory blowup** (Part D): each worker process loads its own full
  copy of the sentence-embedding model; on this machine that exhausts the pagefile under any real
  concurrency. Reported, not fixed — needs either a shared embedding service process or fewer
  workers with more RAM/pagefile, which is a deployment decision, not a bug fix.
- **Dependency audit findings** (Part C): 8 flagged backend packages, 12 flagged frontend packages
  (3 high). Listed with raw audit output, not remediated — upgrading several of them (`starlette`,
  `transformers`, `react-router`, `vite`) is itself a non-trivial, separately-scoped task.
- **Simulator end/report/case-briefs routes under the fake AI client** (Part B): these can return
  502 even for the owner, because the fake AI's `complete_json` returns `"{}"`, which fails the
  route's own schema validation. Accepted as a known limitation of the fake client, not a security
  finding — a schema-valid fake JSON payload was judged not worth building just for an
  access-control test.
