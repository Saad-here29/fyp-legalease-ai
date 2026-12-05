# Architecture

LegalEase AI is a **layered architecture** with three layers. Each layer may use
the layer below it and never the layer above it.

```
┌─────────────────────────────────────────────────────────────┐
│ 1. PRESENTATION      frontend/  (React 19, Vite, Tailwind)  │
└──────────────────────────────┬──────────────────────────────┘
                               │ HTTP/JSON, cookies
┌──────────────────────────────▼──────────────────────────────┐
│ 2. APPLICATION       backend/app  (FastAPI)                 │
│    api → services → ai, kb, simulator, scraping             │
│    middlewares · schemas · utils · core                     │
└──────────────────────────────┬──────────────────────────────┘
                               │
┌──────────────────────────────▼──────────────────────────────┐
│ 3. DATA     repositories → models → db · alembic · storage  │
│    PostgreSQL (app data) · files (indexes, uploads, models) │
└─────────────────────────────────────────────────────────────┘
```

## Layer 1: Presentation (`frontend/`)

A single-page React app. One folder per screen group under `src/features/`
(auth, dashboard, case management, chat, research, knowledge base, document
analysis, contract drafting, practice simulator). It talks to the backend only
through `src/api/`. It holds no business rules; the server decides who may see
what.

## Layer 2: Application (`backend/app`)

| Package | Job |
|---|---|
| `api/v1` | HTTP routers. Check the request, call a service, shape the response. |
| `middlewares` | The current user and role checks, audit helpers. |
| `schemas` | Pydantic request and response models. |
| `services` | Business rules: sign-in, cases, documents, contracts, chat, research. |
| `ai` | Model client, embeddings, citation and figure checks, document reasoning, NER. |
| `kb` | Knowledge base: section records, indexes, hybrid search, judgments, query hints. |
| `simulator` | Practice Simulator: scenarios, hearings, scoring, voices. It has its own SQLite database. |
| `scraping` | Law-update scraper: fetch, parse, stage, quarantine. |
| `utils`, `core` | Email, placeholders; settings and feature flags, security, errors, logging. |

## Layer 3: Data

| Part | Job |
|---|---|
| `models` | SQLAlchemy tables. |
| `repositories` | Data access. Today only users have one (`user_repository.py`). |
| `db` | Engine, sessions, column types. |
| `alembic/` | Database migrations. |
| `backend/storage/` | Files that are not in Git: knowledge base records, FAISS indexes, the NER model, uploads. |

## Dependency direction

```
api  →  services  →  repositories  →  models
         │
         └→  ai, kb, simulator, scraping  (called by services)
```

- A router calls services. It does not run queries.
- A service applies the rules and may call `ai`, `kb` and `simulator`.
- A repository or model never imports a service or a router.
- `core`, `schemas` and `utils` are shared by every layer and import none of them.

### Where the code does not match this yet

Said plainly, so the report does not overstate it:

- Most services (`case_service`, `contract_service`, `research_service`,
  `legal_chat_service`) run their queries through the database session
  themselves. Only `auth_service` uses a repository.
- Two routers (`documents`, `research`) open a `SessionLocal` session directly,
  and several routers import models for type hints and simple lookups.

These are known gaps. Closing them would mean adding repositories for cases,
documents and contracts. That is a refactor, not part of the cleanup.

## One request, end to end

Example: a lawyer asks the chat a question.

1. The browser sends a chat request to `/api/v1` with the login cookie.
2. The router checks the token and the role, then calls the chat service.
3. The service loads the chat history, calls `kb` to retrieve passages (vector
   search plus BM25), and calls `ai` to ask the model.
4. `ai` runs deterministic checks on the answer: citations, section numbers,
   figures.
5. The service saves the messages through the session and returns the answer
   with its sources.

More detail: [ARCHITECTURE.md](architecture/ARCHITECTURE.md),
[system-overview.md](architecture/system-overview.md),
[knowledge_base_spec.md](architecture/knowledge_base_spec.md),
[database-schema.md](architecture/database-schema.md),
[api/api-reference.md](api/api-reference.md).
