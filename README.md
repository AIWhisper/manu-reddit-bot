# manu-reddit-bot

Public review package for the Reddit integration behind the MANU project.

This repository is a **fresh-history, sanitized Reddit-only extraction** created for
Reddit application review. It publishes the Reddit adapter/control plane and a
normalized bot-runtime surface, while **intentionally omitting** the private MANU
character engine, Eli DNA, X/Twitter code, UI/admin surfaces, and mixed migration
history from the private workspace.

## What is included

- A small FastAPI app exposing:
  - `GET /health`
  - `POST /api/bot-runtime/inbound`
  - `GET|POST /api/bot-runtime/reddit/*`
- Reddit auth, polling, ingest, approval, dispatch, audit, and scan routes.
- A sanitized shared bot-runtime contract for Reddit posts, comments, and chats.
- A sanitized in-memory runtime service with an **optional OpenRouter responder**.
- Focused unit tests for the bot-runtime surface, Reddit adapter, and Reddit API client.

## What is intentionally omitted

This public repo does **not** ship the private production runtime in full. Specifically omitted:

- MANU browser chat UI, admin UI, and internal testing pages.
- Eli character DNA and the wider private character system.
- The private observer/director/memory/performer pipeline.
- Chroma, PostgreSQL, and the mixed private Alembic migration chain.
- X/Twitter adapters and any unrelated workspace/planning files.

## Truthful tradeoff

The private production bot uses a broader MANU runtime than this repo publishes. In this
review package, the private character pipeline is replaced by a **sanitized review responder**:

- If `OPENROUTER_API_KEY` is configured, the runtime can draft short Reddit replies through a
  neutral OpenRouter client.
- If it is not configured, the runtime returns a deterministic **review-mode draft** so the
  adapter and approval controls remain inspectable without exposing the private bot brain.

That means this repo is truthful about the Reddit integration and control flow, but it is **not a
verbatim dump of the live MANU backend**.

## Sanitized replacements in this repo

The following shared files were rewritten as public-safe replacements instead of copied raw from MANU:

- `backend/app/api/routes/bot_runtime.py`
- `backend/app/core/bot_runtime.py`
- `backend/app/core/bot_runtime_context.py`
- `backend/app/config.py`
- `backend/app/main.py`
- `backend/app/services/openrouter.py`

The Reddit-specific files were manually reviewed and copied over because they are already Reddit-only:

- `backend/app/api/routes/reddit.py`
- `backend/app/core/reddit_adapter.py`
- `backend/app/services/reddit.py`

## Running locally

1. Create a virtual environment.
2. Install `backend/requirements.txt`.
3. Copy `.env.example` to `backend/.env` or export the variables.
4. Run:

```bash
cd backend
uvicorn app.main:app --reload --port 8080
```

The app exposes `/health` and the Reddit bot-runtime routes under `/api`.

## Safety controls preserved for review

- Shared-secret gate on bot-runtime routes via `x-bot-runtime-secret`
- Reddit allowlists for subreddits, threads, and chat threads
- Approval-required default for outbound dispatch
- Kill switch and dispatch-rate controls
- Dispatch audit history in the stored conversation context

## Tests

From `backend/`:

```bash
python -m unittest           tests.unit.test_bot_runtime           tests.unit.test_reddit_adapter           tests.unit.test_reddit_service -v
```

## Repo purpose

This repository is meant to be the public code artifact linked from the Reddit application form.
It is intentionally narrow, reviewable, and free of the unrelated/private history from the main MANU workspace.
