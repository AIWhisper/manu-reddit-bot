"""Sanitized normalized bot-runtime HTTP surface for Reddit review."""

import secrets
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.config import get_settings
from app.core.bot_runtime import BotRuntimeConflictError, BotRuntimeService

router = APIRouter(prefix="/bot-runtime", tags=["bot-runtime"])


class BotRuntimeMessage(BaseModel):
    id: str | None = Field(default=None, min_length=1, max_length=255)
    text: str = Field(..., min_length=1, max_length=5000)


class BotRuntimeConversationContext(BaseModel):
    conversation_kind: Literal["post", "comment", "chat"] | None = None
    community: str | None = Field(default=None, min_length=1, max_length=100)
    subreddit: str | None = Field(default=None, min_length=1, max_length=100)
    post_id: str | None = Field(default=None, min_length=1, max_length=255)
    post_title: str | None = Field(default=None, min_length=1, max_length=300)
    comment_id: str | None = Field(default=None, min_length=1, max_length=255)
    parent_comment_id: str | None = Field(default=None, min_length=1, max_length=255)
    thread_depth: int | None = Field(default=None, ge=0, le=1000)
    chat_thread_id: str | None = Field(default=None, min_length=1, max_length=255)
    chat_message_id: str | None = Field(default=None, min_length=1, max_length=255)
    parent_message_id: str | None = Field(default=None, min_length=1, max_length=255)
    author_username: str | None = Field(default=None, min_length=1, max_length=255)
    account_id: str | None = Field(default=None, min_length=1, max_length=255)
    account_username: str | None = Field(default=None, min_length=1, max_length=255)
    permalink: str | None = Field(default=None, min_length=1, max_length=1000)


class BotRuntimeInboundEvent(BaseModel):
    channel: str = Field(..., min_length=1, max_length=50)
    character_slug: str = Field(..., min_length=1, max_length=50)
    conversation_id: str = Field(..., min_length=1, max_length=255)
    user_id: str | None = Field(default=None, min_length=1, max_length=255)
    message: BotRuntimeMessage
    context: BotRuntimeConversationContext | None = None


class BotRuntimeReplyMessage(BaseModel):
    type: str = "text"
    text: str


class BotRuntimeReplyPayload(BaseModel):
    messages: list[BotRuntimeReplyMessage]


class BotRuntimeDispatch(BaseModel):
    mode: Literal["reply", "new_comment"]
    target_kind: Literal["post", "comment", "chat"] | None = None
    target_post_id: str | None = None
    target_comment_id: str | None = None
    parent_comment_id: str | None = None
    target_chat_thread_id: str | None = None
    target_message_id: str | None = None
    parent_message_id: str | None = None


class BotRuntimeResponse(BaseModel):
    channel: str
    conversation_id: str
    session_id: uuid.UUID
    character_slug: str
    current_phase: str
    session_created: bool
    mapping_created: bool
    context: BotRuntimeConversationContext | None = None
    dispatch: BotRuntimeDispatch
    reply: BotRuntimeReplyPayload


def verify_bot_runtime_secret(request: Request) -> None:
    expected = get_settings().bot_runtime_shared_secret.strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Bot runtime secret is not configured",
        )

    provided = request.headers.get("x-bot-runtime-secret", "")
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid bot runtime secret")


async def get_bot_runtime_service(request: Request) -> BotRuntimeService:
    service = getattr(request.app.state, "bot_runtime", None)
    if service is None:
        service = BotRuntimeService(
            openrouter=getattr(request.app.state, "openrouter", None),
        )
        request.app.state.bot_runtime = service
    return service


@router.post("/inbound", response_model=BotRuntimeResponse)
async def inbound_event(
    body: BotRuntimeInboundEvent,
    _: None = Depends(verify_bot_runtime_secret),
    service: BotRuntimeService = Depends(get_bot_runtime_service),
) -> BotRuntimeResponse:
    try:
        result = await service.handle_inbound_event(
            channel=body.channel,
            conversation_id=body.conversation_id,
            character_slug=body.character_slug,
            external_user_id=body.user_id,
            user_message=body.message.text,
            conversation_context=(
                body.context.model_dump(exclude_none=True) if body.context else None
            ),
        )
    except BotRuntimeConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return BotRuntimeResponse(
        channel=result.channel,
        conversation_id=result.conversation_id,
        session_id=result.session_id,
        character_slug=result.character_slug,
        current_phase=result.current_phase,
        session_created=result.session_created,
        mapping_created=result.mapping_created,
        context=result.conversation_context,
        dispatch=result.dispatch,
        reply=BotRuntimeReplyPayload(
            messages=[BotRuntimeReplyMessage(text=result.reply_text)]
        ),
    )
