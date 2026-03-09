"""Neutral OpenRouter client used by the public review responder."""

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import get_settings


@dataclass
class OpenRouterResponse:
    content: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0


class OpenRouterService:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._client: httpx.AsyncClient | None = None

    @property
    def configured(self) -> bool:
        return bool(self.settings.openrouter_api_key.strip())

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.settings.openrouter_base_url.rstrip("/"),
                headers={
                    "Authorization": f"Bearer {self.settings.openrouter_api_key}",
                    "HTTP-Referer": self.settings.public_app_url,
                    "X-Title": self.settings.public_app_title,
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(self.settings.openrouter_timeout, connect=10.0),
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def complete(
        self,
        *,
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        extra: dict[str, Any] | None = None,
    ) -> OpenRouterResponse:
        client = await self._get_client()
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if extra:
            payload.update(extra)

        start = time.monotonic()
        response = await client.post("/chat/completions", json=payload)
        if response.status_code >= 400:
            raise RuntimeError(
                f"OpenRouter error {response.status_code}: {response.text[:500]}"
            )

        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise RuntimeError("Invalid JSON from OpenRouter") from exc

        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError("OpenRouter response did not include any choices")

        content = choices[0].get("message", {}).get("content", "")
        return OpenRouterResponse(
            content=content,
            model=data.get("model", model),
            usage=data.get("usage", {}),
            latency_ms=(time.monotonic() - start) * 1000,
        )
