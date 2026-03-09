# Backend overview

This backend is the public Reddit review package for `manu-reddit-bot`.

It keeps the Reddit adapter routes and a sanitized bot-runtime seam, but it does **not**
include the private MANU character pipeline, database schema, or browser/admin surfaces.

## Run

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8080
```

## Tests

```bash
python -m unittest tests.unit.test_bot_runtime tests.unit.test_reddit_adapter tests.unit.test_reddit_service -v
```
