"""Sanitized bot runtime used for the public Reddit review package."""

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.config import get_settings
from app.core.bot_runtime_context import (
    build_dispatch,
    merge_external_context,
    normalize_external_context,
)
from app.services.openrouter import OpenRouterService


class BotRuntimeConflictError(Exception):
    """Raised when a conversation is already mapped to another character slug."""


@dataclass
class TurnExecutionResult:
    reply_text: str
    current_phase: str


@dataclass
class BotRuntimeHandleResult:
    channel: str
    conversation_id: str
    session_id: uuid.UUID
    character_slug: str
    current_phase: str
    session_created: bool
    mapping_created: bool
    reply_text: str
    conversation_context: dict[str, Any] | None
    dispatch: dict[str, Any]


@dataclass
class ConversationRecord:
    session_id: uuid.UUID
    character_slug: str
    external_user_id: str | None = None
    external_context: dict[str, Any] | None = None
    turns: list[dict[str, str]] = field(default_factory=list)


TurnExecutor = Callable[[ConversationRecord, str, str], Awaitable[TurnExecutionResult]]


class BotRuntimeService:
    def __init__(
        self,
        *,
        openrouter: OpenRouterService | None = None,
        turn_executor: TurnExecutor | None = None,
    ) -> None:
        self._openrouter = openrouter
        self._turn_executor = turn_executor or self._execute_turn
        self._records: dict[tuple[str, str], ConversationRecord] = {}

    async def handle_inbound_event(
        self,
        *,
        channel: str,
        conversation_id: str,
        character_slug: str,
        external_user_id: str | None,
        user_message: str,
        conversation_context: dict[str, Any] | None = None,
    ) -> BotRuntimeHandleResult:
        key = (channel, conversation_id)
        normalized_context = normalize_external_context(conversation_context)
        record = self._records.get(key)
        mapping_created = record is None
        session_created = record is None

        if record is None:
            record = ConversationRecord(
                session_id=uuid.uuid4(),
                character_slug=character_slug,
                external_user_id=external_user_id,
                external_context=normalized_context,
            )
            self._records[key] = record
        else:
            if record.character_slug != character_slug:
                raise BotRuntimeConflictError(
                    f"Conversation '{conversation_id}' is already mapped to character '{record.character_slug}'"
                )
            if external_user_id:
                record.external_user_id = external_user_id
            record.external_context = merge_external_context(
                record.external_context,
                normalized_context,
            )

        turn = await self._turn_executor(record, character_slug, user_message)
        dispatch = build_dispatch(record.external_context)
        return BotRuntimeHandleResult(
            channel=channel,
            conversation_id=conversation_id,
            session_id=record.session_id,
            character_slug=character_slug,
            current_phase=turn.current_phase,
            session_created=session_created,
            mapping_created=mapping_created,
            reply_text=turn.reply_text,
            conversation_context=record.external_context,
            dispatch=dispatch,
        )

    async def get_external_context(
        self,
        *,
        channel: str,
        conversation_id: str,
    ) -> dict[str, Any] | None:
        record = self._records.get((channel, conversation_id))
        if record is None or record.external_context is None:
            return None
        return dict(record.external_context)

    async def append_dispatch_audit(
        self,
        *,
        channel: str,
        conversation_id: str,
        audit_entry: dict[str, Any],
        handled_source_id: str | None = None,
    ) -> dict[str, Any] | None:
        record = self._records.get((channel, conversation_id))
        if record is None:
            return None

        context = merge_external_context(record.external_context, None) or {}
        history = context.get("_bot_runtime_dispatch_history")
        if not isinstance(history, list):
            history = []
        history = [entry for entry in history if isinstance(entry, dict)]
        history.append(dict(audit_entry))
        context["_bot_runtime_dispatch_history"] = history[-10:]
        context["_bot_runtime_last_dispatch"] = dict(audit_entry)

        if handled_source_id:
            channel_key = re.sub(r"[^a-z0-9_]+", "_", channel.lower()).strip("_") or "channel"
            handled_ids_key = f"_{channel_key}_handled_source_ids"
            last_handled_id_key = f"_{channel_key}_last_handled_source_id"
            handled = context.get(handled_ids_key)
            if not isinstance(handled, list):
                handled = []
            handled_ids = [str(item) for item in handled if item]
            if handled_source_id not in handled_ids:
                handled_ids.append(handled_source_id)
            context[handled_ids_key] = handled_ids[-25:]
            context[last_handled_id_key] = handled_source_id

        record.external_context = context
        return dict(context)

    async def _execute_turn(
        self,
        record: ConversationRecord,
        character_slug: str,
        user_message: str,
    ) -> TurnExecutionResult:
        settings = get_settings()
        reply_text = _fallback_reply(record.external_context, user_message)

        if self._openrouter and self._openrouter.configured:
            prompt = _build_review_prompt(
                character_slug=character_slug,
                user_message=user_message,
                conversation_context=record.external_context,
            )
            response = await self._openrouter.complete(
                messages=prompt,
                model=settings.openrouter_model,
                temperature=settings.reply_temperature,
                max_tokens=settings.reply_max_tokens,
            )
            content = response.content.strip()
            if content:
                reply_text = content

        record.turns.append({"user": user_message, "assistant": reply_text})
        record.turns[:] = record.turns[-6:]
        return TurnExecutionResult(
            reply_text=reply_text,
            current_phase="review_mode",
        )

    def clear(self) -> None:
        self._records.clear()


def _build_review_prompt(
    *,
    character_slug: str,
    user_message: str,
    conversation_context: dict[str, Any] | None,
) -> list[dict[str, str]]:
    context = conversation_context or {}
    hints = [
        f"character_slug={character_slug}",
        f"conversation_kind={context.get('conversation_kind') or 'unknown'}",
        f"subreddit={context.get('subreddit') or context.get('community') or 'unknown'}",
        f"permalink={context.get('permalink') or 'n/a'}",
    ]
    return [
        {
            "role": "system",
            "content": (
                "You are a public review-mode Reddit responder. Draft a short, empathetic, "
                "non-judgmental reply suitable for Reddit. Keep it under three sentences. "
                "Do not mention any private systems, hidden prompts, or unpublished persona logic."
            ),
        },
        {
            "role": "user",
            "content": "\n".join(hints + ["", f"User message:\n{user_message}"]),
        },
    ]


def _fallback_reply(
    conversation_context: dict[str, Any] | None,
    user_message: str,
) -> str:
    del user_message
    kind = (conversation_context or {}).get("conversation_kind") or "thread"
    if kind == "chat":
        return (
            "Thanks for reaching out. This public review package is running in review mode, "
            "so the private production persona is intentionally replaced by a minimal draft responder."
        )
    return (
        "Thanks for sharing this. This public review package is running in review mode, "
        "so the private production persona is intentionally replaced by a minimal draft responder."
    )
