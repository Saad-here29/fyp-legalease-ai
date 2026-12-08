# Project structure

A folder-by-folder tour of the repository, grouped by the three layers described in
[docs/architecture.md](architecture.md), plus a "feature → code" lookup table. Nothing here
changes behaviour — this file is documentation only.

## Presentation layer — `frontend/`

React 19 + Vite single-page app. Talks to the backend over HTTP/JSON.

| Path | What's there |
|---|---|
| `src/features/` | One folder per screen group: `auth`, `dashboard`, `case-management`, `chatbot`, `legal-research`, `knowledge-base`, `document-analysis`, `contract-drafting`, `practice-simulator`, `notifications`, `landing` |
| `src/components/` | Shared UI building blocks used across features |
| `src/layouts/` | Page shells (e.g. the authenticated app shell with sidebar/nav) |
| `src/routes/` | `AppRouter.jsx` (route table), `ProtectedRoute.jsx` (role/auth gate) |
| `src/api/` | `client.js` (the HTTP client), `endpoints.js` (URL builders) |
| `src/store/` | Client-side app state |
| `src/lib/`, `src/constants/` | Helpers and shared constant values |
| `public/`, `dist/` | Static assets; `dist/` is the build output (generated, not source) |

## Application layer — `backend/app/`

FastAPI service. Call chain is `api` → `services` → `repositories`/`models`. A router never
touches the database directly; a repository never calls a service.

| Path | What's there |
|---|---|
| `api/v1/` | HTTP routers — one file per area: `auth.py`, `cases.py`, `chat.py`, `research.py`, `documents.py`, `contracts.py`, `kb.py`, `notifications.py`, `simulator.py` |
| `services/` | Business rules and orchestration: `auth_service.py`, `case_service.py`, `legal_chat_service.py`, `research_service.py`, `contract_service.py` (+ `contract_pdf.py`, `hearing_text.py`), `notification_service.py`, `ocr_service.py`, `base.py` (shared `BaseService`, incl. the `audit()` helper) |
| `ai/` | LLM client and everything around a model call: `client.py` (`AIClient`, provider fallback), `citation_check.py`, `embeddings.py`, `ner.py`, `prompt_guard.py`, `query_rewrite.py`, `reasoning.py`, `contract_templates.py`, `section_lookup.py`, `summary_sections.py`, `family_index.py`, `model_loading.py` |
| `kb/` | Knowledge-base retrieval: `index_v2.py` (vector/FAISS search, the `_V2` index singleton), `lexical.py` (`BM25` keyword index, `rrf()` rank fusion), `records.py`, `catalog.py`, `scope.py`, `exact_lookup.py`, `query_hints.py`, `sectioner.py`, `scraped.py`, judgment-specific files |
| `simulator/` | Practice Simulator: `service.py` (`SimulatorService`), `models.py` (`SimSession`, `SimTurn`), `case_brief.py`, `facts.py` (hidden/public fact selection), `scoring.py` (rubric scoring, progress), `stt.py` / `tts.py` (voice), `hearing.py`, `prompts.py`, `glossary_ur.py`, `catalogue.py`, `case_sources.py`, `grounding.py`, `errors.py`, `db.py` |
| `scraping/` | Law-update scraper: fetch, parse, stage, quarantine, update log |
| `middlewares/` | `auth.py` (current-user dependency), `audit.py` (`write_audit()` — the activity-log writer), `security_headers.py` |
| `jobs/` | `hearing_reminders.py` — the daily (08:00 PK / 03:00 UTC) notification job |
| `utils/` | `email.py` (OTP/reset emails), `email_validator.py`, `file_check.py`, `placeholders.py` |
| `core/` | `config.py` (settings/feature flags), security, exceptions, logging, rate limiting |
| `schemas/` | Pydantic request/response models, one file per area |

## Data layer

| Path | What's there |
|---|---|
| `backend/app/models/` | SQLAlchemy tables: `user.py`, `lawyer.py`, `client.py`, `student.py`, `case.py`, `document.py` (`Document`, `DocumentAnalysis`), `chat.py` (`ChatSession`, `ChatMessage`), `contract.py`, `notification.py`, `audit.py` (`ActivityLog`), `legal_corpus.py`, `scraping.py`, `enums.py` |
| `backend/app/repositories/` | Data-access classes: `base.py` (`BaseRepository`), `user_repository.py` (`UserRepository`), `notification_repository.py` (`NotificationRepository`). Cases and contracts are queried directly from their service — there's no `CaseRepository`/`ContractRepository` |
| `backend/app/db/` | Engine/session setup, column types |
| `backend/alembic/` | Database migrations (10 revisions as of this branch) |
| `backend/storage/` *(not in git)* | `kb/` (FAISS indexes, metadata, section records, judgments, vector caches), `faiss/` (the original v1 index), `models/legal_ner/` (the fine-tuned NER model), `simulator/` (simulator SQLite DBs, TTS cache), `demo/` (demo SQLite DB) |
| `backend/uploads/` *(not in git)* | User-uploaded documents, encrypted at rest |

## Tests — `backend/tests/`

| Path | What it tests |
|---|---|
| `unit/` | Service- and function-level tests, one file per feature/bug fix, offline (fake AI client, in-memory SQLite) |
| `integration/` | Cross-layer flows through the FastAPI test client |
| `security/` | The 320-check role/ownership access matrix, the 22 attack tests, rate limiting, headers |
| `load/` | `locustfile.py` + results CSVs from `scripts/dev/load_test_app.py` runs (fake AI, real DB/auth/search) |
| `fixtures/` | Shared test fixtures/data |

## Feature → where is the code

| Feature | API file | Service file | Model file | Test file(s) |
|---|---|---|---|---|
| Auth | `app/api/v1/auth.py` | `app/services/auth_service.py` (`AuthService`) | `app/models/user.py` | `tests/unit/test_auth_service.py`, `test_signup_pending.py`, `test_logout_revocation.py` |
| Case management | `app/api/v1/cases.py` | `app/services/case_service.py` (`CaseService`) | `app/models/case.py` | `tests/security/test_access_matrix.py`, case unit tests under `tests/unit/` |
| AI chat | `app/api/v1/chat.py` | `app/services/legal_chat_service.py` (`LegalChatService`) | `app/models/chat.py` (`ChatSession`, `ChatMessage`) | `tests/unit/test_chat_language.py`, `test_c8_chat.py`, `test_chat_index_ready.py` |
| Legal research | `app/api/v1/research.py`, `app/api/v1/kb.py` | `app/services/research_service.py` (`ResearchService`) + `app/kb/index_v2.py`, `app/kb/lexical.py` | `app/models/legal_corpus.py` | `tests/unit/test_kb_api.py`, `test_kb_judgments_c2.py` |
| Document analysis | `app/api/v1/documents.py` | *(logic in the route)* + `app/services/ocr_service.py` (`OCRService`), `app/ai/ner.py` | `app/models/document.py` (`Document`, `DocumentAnalysis`) | `tests/unit/test_ocr_service.py`, `test_ner.py`, `test_file_encryption.py` |
| Contract drafting | `app/api/v1/contracts.py` | `app/services/contract_service.py` (`ContractService`) | `app/models/contract.py` | `tests/unit/test_contract_edit.py`, `test_contract_pdf_diff_suggestions.py` |
| Practice simulator | `app/api/v1/simulator.py` | `app/simulator/service.py` (`SimulatorService`) | `app/simulator/models.py` (`SimSession`, `SimTurn`) | `tests/unit/test_simulator.py`, `test_simulator_case_brief.py` |
| Notifications | `app/api/v1/notifications.py` | `app/services/notification_service.py` (`NotificationService`) + `app/jobs/hearing_reminders.py` | `app/models/notification.py` | `tests/unit/test_notifications.py` |
