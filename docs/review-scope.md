# Public review scope

This repo was built as a clean-room public extraction for Reddit application review.

## Included

- Reddit adapter routes, normalization helpers, and API client
- Sanitized bot-runtime HTTP contract
- Sanitized in-memory runtime service and optional OpenRouter responder
- Public-safe app/config wiring
- Focused unit tests for review

## Omitted

- Private MANU character engine and Eli DNA
- X/Twitter code
- Admin/chat UI
- Database models, migrations, and persistence layer
- Workspace planning/history files

## Shared-file sanitization decisions

- `backend/app/api/routes/bot_runtime.py`: narrowed to Reddit-safe conversation and dispatch fields only.
- `backend/app/core/bot_runtime.py`: rewritten to use an in-memory conversation store and a review responder instead of the private session pipeline.
- `backend/app/core/bot_runtime_context.py`: removed tweet/DM/X fields and generalized audit-key handling without shipping X/Twitter branches.
- `backend/app/config.py`: removed database, Chroma, admin-password, and X/Twitter settings.
- `backend/app/main.py`: removed UI/static/admin routes and bootstraps only health + Reddit bot-runtime surfaces.
- `backend/app/services/openrouter.py`: replaced MANU-branded outbound headers with public-repo metadata.
