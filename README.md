# LegalEase AI

LegalEase AI is a web platform for the Pakistani legal sector. Lawyers manage
their cases and clients. Lawyers, clients and law students can:
- ask legal questions;
- search Pakistani law;
- have documents analysed;
- draft contracts.

AI answers are grounded in a knowledge base built from Pakistani laws at
section level and from court judgments. Each answer cites the passages it
used. The backend is FastAPI with PostgreSQL. The frontend is React. The
language model is reached through the Groq API.

> Final Year Project, Department of Software Engineering, NUCES (FAST) Islamabad, Session 2022–2026

**Quick start** (Windows PowerShell, from this folder; details in [Setup](#setup)):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1             # once: backend\venv, packages, .env files
powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1        # start backend :8000 + frontend :5173, all features on
powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1 -Safe  # fallback: same, all four feature flags off
```

---

## Modules

| Module | What it does |
|---|---|
| **Legal Research** | Semantic search over the knowledge base, filtered by category and jurisdiction. AI analysis of a passage. Results can be saved to a case. A Knowledge Base page lists every law, section and judgment held, with its source. |
| **AI Chat** | Answers in English or Urdu from retrieved passages, with `[n]` citations. A deterministic checker removes citation markers that point to no passage. It also flags sections, figures and legal consequences that the passages don't contain. Out-of-scope questions are declined. |
| **Document Analysis** | Text extraction from PDF, DOCX and TXT, with Tesseract OCR for scans and images. An AI summary with clauses and points to review. Entities come from a fine-tuned legal NER model. An optional reasoning view (issues, arguments, statutes cited) shows the quoted evidence for every item. |
| **Contract Drafting** | NDA, employment and service agreement templates, with version history and checks for required clauses and unfilled placeholders. |
| **Case Management** | A five-state case lifecycle, client linking by email, case documents, an activity timeline and hearing dates. |
| **Practice Simulator** | Court hearings for students and lawyers, in English and Urdu: ready-made family-law scenarios or a hearing built from one of the lawyer's own cases, voice input/output, and a rubric-based score report with student progress over time. |
| **Notifications** | In-app bell with unread count, emailed sign-up/reset codes, and a daily reminder (08:00 Pakistan time) for hearings coming up; duplicate reminders for the same hearing are skipped. |

Also built: sign-up with an emailed code, login with lockout after 5 failed
attempts, and sign-out that revokes tokens, with role-based dashboards for
lawyers, clients and students.

## Architecture

The system is a **layered architecture** with three layers. Dependencies point
only downward. The full description is in [docs/architecture.md](docs/architecture.md).

1. **Presentation:** `frontend/`, a React 19 + Vite single-page app.
2. **Application:** `backend/app`, a FastAPI service made of `api` (routers),
   `middlewares`, `schemas`, `services` (business rules), `ai`, `kb`
   (retrieval), `simulator`, `scraping`, `utils` and `core` (settings, security).
3. **Data:** `models`, `repositories`, `db`, the `alembic` migrations and
   `backend/storage` (indexes, uploads, model files).
4. The call chain is `api` → `services` → `repositories` → `models`.
5. A router never touches the database directly, and a repository never calls a service.
6. AI answers come from `kb` (retrieval) and `ai` (model call, checks).
7. Data is PostgreSQL for the app and files for the knowledge base.

```
 Browser ── React 19 + Vite (frontend/) ──HTTP/JSON, cookies──▶ FastAPI (backend/app)
                                                                  │
               ┌──────────────────────┬───────────────────────────┼──────────────────────┐
               ▼                      ▼                           ▼                      ▼
     PostgreSQL (Supabase)   Knowledge base on disk       Groq LLM API          Local models (CPU)
     users, cases, docs,     FAISS indexes + section      answers, summaries,   multilingual MiniLM
     chats, contracts,       records, judgments,          drafting, reasoning   embeddings; legal NER;
     audit log               scraped laws (storage/kb)                          Tesseract OCR
```

Each request flows from the routers (`api/v1`) to the services and repositories,
then to the database. AI features go through `ai/` and `kb/`: retrieval
(vector search plus BM25 keyword search), then the model call, then
deterministic checks on the model's output. The one-page summary, with the
chat pipeline step by step, is
[docs/architecture/ARCHITECTURE.md](docs/architecture/ARCHITECTURE.md). There's
more in [docs/architecture/system-overview.md](docs/architecture/system-overview.md)
and [docs/architecture/knowledge_base_spec.md](docs/architecture/knowledge_base_spec.md).

## Knowledge base

These numbers were read from the index files in `backend/storage/kb/` on
2026-10-08. The four optional flags in the last column default to off. The
demo script turns them on.

| Index | Contents | Searchable chunks | Used when |
|---|---|---:|---|
| Core laws (`faiss_v2`) | 35 core Pakistani laws, 3,081 section records | 11,193 | `KB_V2` |
| All laws (`faiss_v2_all`) | The 35 core laws plus 223 more from the statute corpus: 258 laws, 9,401 section records | 43,610 | `KB_V2`, when present |
| Scraped laws (`faiss_scraped`) | 724 laws from the Pakistan Code and the Khyber Pakhtunkhwa Code, 22,455 section records (32 laws marked repealed) | 82,023 | `SCRAPED_V2` |
| Judgments (`faiss_judgments`) | 400 judgments, mostly the Supreme Court of Pakistan, by paragraph | 64,322 | `JUDGMENTS_V2` |
| Scraped judgments (`faiss_scraped_judgments`) | 18 Federal Shariat Court judgments | 10,416 | `SCRAPED_V2` + `JUDGMENTS_V2` |
| Original index (`storage/faiss/legal_corpus`) | The statute corpus as plain chunks (the fallback) | 53,739 | flags off |

`GET /health` reports which of these the running server is using.

## Repository layout

A folder-by-folder tour, grouped by architecture layer, with a "feature → code"
table, is in [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md). Short version:

```
backend/
  app/
    api/v1/        HTTP routers: auth, cases, chat, research, documents, contracts, kb
    services/      business rules, role checks, AI orchestration (chat, research, cases, contracts)
    ai/            LLM client, embeddings, citation checker, document reasoning, NER, summaries
    kb/            knowledge base: records, catalog, indexes, hybrid search, judgments, query hints
    scraping/      law-update scraper: fetch, parse, stage, quarantine, update log
    models/        SQLAlchemy tables
    schemas/       Pydantic request and response models
    simulator/     Practice Simulator: scenarios, hearings, scoring, voices
    repositories/  data access for users and notifications
    middlewares/   current user, audit log writer, security headers
    jobs/          daily hearing-reminder job (notifications)
    core/          settings and feature flags, security, cookies, errors, logging
    db/            engine, sessions, column types
    utils/         email, placeholders
  tests/           pytest suite: unit/, integration/, security/, load/, fixtures/
  alembic/         database migrations
  storage/         (not in git) kb/ (records, judgments, scraped laws, FAISS indexes, vector caches),
                   faiss/ (original index), models/ (NER)
frontend/src/
  features/        one folder per screen group: auth, dashboard, case-management, chatbot,
                   legal-research, knowledge-base, document-analysis, contract-drafting, landing
  components/, layouts/, routes/, api/, store/, lib/, constants/
scripts/
  start_demo.ps1   one-command demo start (-Safe: all flags off)
  setup.ps1        first-time setup
  kb/              build records and indexes, Colab export/embed, evaluations (eval_*, measure_*)
  scraping/        scrape_laws, run_weekly, register_weekly_task, sources.json
ai-services/       original corpus builder and the NER training notebook
data/              raw and processed corpus (not in git; see data/README.md)
docs/              index in docs/README.md
  architecture.md  the layered architecture on one page
  architecture/    ARCHITECTURE.md, system overview, KB spec, scraping, schema, API, design, diagrams
  evaluation/      test plan, question sets and results (c8/, chat_quality/), reports, demo document
  runbooks/        demo runbook and brief, scraping demo, development, deployment
```

## Setup

First-time setup, on Windows.


You need:
- Python 3.11 and Node.js 20+;
- a PostgreSQL URL (the team uses Supabase);
- a Groq API key;
- the large files that aren't in git: `backend/storage/` (indexes and the
  NER model). Ask the team for these.

Tesseract with English and Urdu data is optional. It's needed only for scanned
PDFs and images.

```powershell
cd backend
python -m venv venv; venv\Scripts\activate
pip install -r requirements-dev.txt     # PyTorch comes from the CPU index
copy .env.example .env                  # fill in DATABASE_URL, SECRET_KEY, GROQ_API_KEY
alembic upgrade head

cd ..\frontend
npm install
copy .env.example .env                  # VITE_API_BASE_URL defaults to http://localhost:8000/api/v1
```

`scripts/setup.ps1` does the venv, dependency and `.env` steps in one go. You still fill in `.env` and run the migration yourself. Day-to-day work is covered in
[docs/runbooks/development-guide.md](docs/runbooks/development-guide.md).

## Running it

To start the demo:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1         # all four flags on
powershell -ExecutionPolicy Bypass -File scripts\start_demo.ps1 -Safe   # fallback: all flags off
```

The script:
1. frees ports 8000 and 5173;
2. starts the backend and the frontend in their own windows;
3. waits for `/health` and prints it, so you can see that the flags are as
   expected.

The app is at http://localhost:5173. The API docs are at
http://127.0.0.1:8000/docs, in development mode. What to show and say is in
[docs/runbooks/demo-runbook.md](docs/runbooks/demo-runbook.md) and
[docs/runbooks/demo-brief.md](docs/runbooks/demo-brief.md).

## Environment variables

Set these in `backend/.env` (copy `backend/.env.example`). Never commit that file.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `SECRET_KEY` | signs login tokens; use a long random value |
| `GROQ_API_KEY`, `GROQ_MODEL` | the language model (free tier: 8,000 tokens a minute) |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | optional fallbacks, only used if Groq is unset or failing |
| `CORS_ORIGINS` | allowed frontend addresses |
| `NER_ENABLED`, `NER_MODEL_PATH` | legal NER model; `false` skips entity extraction |
| `TESSERACT_CMD`, `TESSERACT_LANG` | OCR for scans (optional) |
| `UPLOAD_DIR`, `MAX_UPLOAD_SIZE_MB` | where uploads go and the size limit |
| `SMTP_*` | email for sign-up codes |
| `SIMULATOR_*` | Practice Simulator database, token and voice-cache limits |
| `KB_V2` | the current knowledge-base index; on by default |
| `JUDGMENTS_V2`, `SCRAPED_V2`, `REASONING_V2` | feature flags; off by default, on in `start_demo.ps1` |

The frontend reads only `VITE_API_BASE_URL` and `VITE_API_TIMEOUT_MS` (`frontend/.env`).

## Restoring the data

The legal library and models are too large for Git and are not in the clone.
Copy them from the team backup:

1. `data.zip` → extract into `data/`, so that `data/raw/statutes/` and `data/raw/qa_eval/` exist.
2. `ner_model_output.zip` → extract into `backend/storage/models/legal_ner/`.
3. If `backend/storage/faiss/` and `backend/storage/kb/` are empty, rebuild them:
   `python scripts/kb/clean_statute_corpus.py`, then
   `python ai-services/corpus_builder/build_corpus.py` (embedding is slow on a CPU; use a Colab GPU),
   then `python scripts/kb/build_records.py` and the `scripts/kb/build_index_*.py` scripts.
   See [data/README.md](data/README.md) and [ai-services/README.md](ai-services/README.md).

Without the data the app still starts, but search, chat grounding and the
Knowledge Base are empty, and about 20 tests are skipped.

## Tests

```powershell
cd backend
$env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"; $env:GROQ_API_KEY = ""
python -m pytest                  # 1,047 passed, 1 skipped, 92% coverage (offline: no AI calls, an in-memory database)
ruff check app

cd ..\frontend
npm run lint
npm run build
```

## Team

| Member | Roll No. | Lead role |
|---|---|---|
| Saadullah | 22I-8795 | Frontend / UX |
| Ali Mehmood Khan | 22I-2547 | Backend / AI |
| Muhammad Uzair Siddique | 22I-6181 | Platform / Data |

**Supervisor:** Ms. Fatima Gillani · **Co-supervisor:** Mr. Farrukh Bashir

