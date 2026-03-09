import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes.bot_runtime import router as bot_runtime_router
from app.api.routes.reddit import router as reddit_router
from app.config import get_settings
from app.core.bot_runtime import BotRuntimeService
from app.services.openrouter import OpenRouterService

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    openrouter = OpenRouterService()
    app.state.openrouter = openrouter
    app.state.bot_runtime = BotRuntimeService(openrouter=openrouter)
    try:
        yield
    finally:
        await openrouter.close()


app = FastAPI(
    title=settings.public_app_title,
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(bot_runtime_router, prefix="/api")
app.include_router(reddit_router, prefix="/api")


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": settings.public_app_title,
        "status": "ok",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check() -> dict[str, object]:
    return {
        "status": "healthy",
        "bot_runtime_secret_configured": bool(settings.bot_runtime_shared_secret),
        "reddit_auth_mode": "refresh_token" if settings.reddit_refresh_token else (
            "password" if settings.reddit_username and settings.reddit_password else "unconfigured"
        ),
        "openrouter_configured": bool(settings.openrouter_api_key),
    }
