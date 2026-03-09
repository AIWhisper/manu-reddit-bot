"""Reddit adapter auth, polling, and ingress routes."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.routes.bot_runtime import (
    BotRuntimeConversationContext,
    BotRuntimeDispatch,
    BotRuntimeReplyMessage,
    BotRuntimeReplyPayload,
    BotRuntimeResponse,
    get_bot_runtime_service,
    verify_bot_runtime_secret,
)
from app.config import get_settings
from app.core.bot_runtime import BotRuntimeHandleResult, BotRuntimeService
from app.core.reddit_adapter import (
    assess_reddit_opportunity,
    match_reddit_context_allowlist,
    RedditNormalizedEvent,
    match_reddit_allowlist,
    normalize_reddit_inbound_event,
    normalize_reddit_listing_item,
    reddit_source_id,
)
from app.services.reddit import RedditService, RedditServiceError

router = APIRouter(prefix="/bot-runtime/reddit", tags=["bot-runtime", "reddit"])


class RedditInboundEvent(BaseModel):
    kind: Literal["post", "comment", "chat"]
    text: str = Field(..., min_length=1, max_length=20000)
    author: str | None = Field(default=None, min_length=1, max_length=255)
    author_id: str | None = Field(default=None, min_length=1, max_length=255)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=255)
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
    permalink: str | None = Field(default=None, min_length=1, max_length=1000)


class RedditIngestRequest(BaseModel):
    character_slug: str = Field(..., min_length=1, max_length=50)
    event: RedditInboundEvent


class RedditPollRequest(BaseModel):
    subreddits: list[str] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=100)
    include_posts: bool = True
    include_comments: bool = True
    include_inbox: bool = True


class RedditPollItem(BaseModel):
    source: Literal["post", "comment", "inbox"]
    conversation_id: str
    external_user_id: str | None = None
    user_message: str
    context: BotRuntimeConversationContext | None = None


class RedditPollResponse(BaseModel):
    auth_mode: str
    subreddits: list[str]
    limit: int
    items: list[RedditPollItem]


class RedditAuthStatusResponse(BaseModel):
    configured: bool
    authenticated: bool
    auth_mode: str
    username: str | None = None
    scan_subreddits: list[str]
    scan_thread_ids: list[str]
    scan_chat_thread_ids: list[str]
    poll_limit: int
    autonomous_enabled: bool
    default_require_approval: bool
    allowlist_subreddits: list[str]
    allowlist_thread_ids: list[str]
    allowlist_chat_thread_ids: list[str]
    kill_switch_enabled: bool
    dispatch_cooldown_seconds: int
    dispatch_window_seconds: int
    max_dispatches_per_conversation_window: int
    error: str | None = None


class RedditDispatchOverride(BaseModel):
    mode: Literal["reply", "new_comment"] | None = None
    target_kind: Literal["post", "comment", "chat"] | None = None
    target_post_id: str | None = Field(default=None, min_length=1, max_length=255)
    target_comment_id: str | None = Field(default=None, min_length=1, max_length=255)
    parent_comment_id: str | None = Field(default=None, min_length=1, max_length=255)
    target_chat_thread_id: str | None = Field(default=None, min_length=1, max_length=255)
    target_message_id: str | None = Field(default=None, min_length=1, max_length=255)
    parent_message_id: str | None = Field(default=None, min_length=1, max_length=255)


class RedditPreparedDraft(BaseModel):
    conversation_id: str = Field(..., min_length=1, max_length=255)
    reply_text: str = Field(..., min_length=1, max_length=20000)
    dispatch: BotRuntimeDispatch
    context: BotRuntimeConversationContext | None = None


class RedditDispatchRequest(BaseModel):
    character_slug: str = Field(..., min_length=1, max_length=50)
    event: RedditInboundEvent | None = None
    draft: RedditPreparedDraft | None = None
    require_approval: bool | None = None
    reply_override: str | None = Field(default=None, min_length=1, max_length=20000)
    dispatch_override: RedditDispatchOverride | None = None
    operator_note: str | None = Field(default=None, max_length=500)
    operator_override: bool = False


class RedditDeliveryResult(BaseModel):
    target_fullname: str
    posted_fullname: str | None = None
    posted_id: str | None = None
    posted_kind: str | None = None
    permalink: str | None = None


class RedditDispatchResponse(BaseModel):
    decision: Literal["draft", "posted", "blocked"]
    approval_required: bool
    audit_logged: bool
    conversation_id: str
    character_slug: str
    session_id: uuid.UUID | None = None
    current_phase: str | None = None
    dispatch: BotRuntimeDispatch
    reply: BotRuntimeReplyPayload
    delivery: RedditDeliveryResult | None = None
    used_reply_override: bool = False
    used_dispatch_override: bool = False
    allowlist_match: Literal["subreddit", "thread", "chat"] | None = None
    control_reasons: list[str] = Field(default_factory=list)
    retry_after_seconds: int | None = None
    operator_override_applied: bool = False


class RedditAuditResponse(BaseModel):
    conversation_id: str
    dispatch_history: list[dict[str, Any]] = Field(default_factory=list)
    last_dispatch: dict[str, Any] | None = None
    handled_source_ids: list[str] = Field(default_factory=list)
    last_handled_source_id: str | None = None


class RedditScanRequest(BaseModel):
    character_slug: str = Field(..., min_length=1, max_length=50)
    subreddits: list[str] = Field(default_factory=list)
    thread_ids: list[str] = Field(default_factory=list)
    chat_thread_ids: list[str] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=100)
    include_posts: bool = True
    include_comments: bool = True
    include_inbox: bool = True
    autonomous: bool = False
    require_approval: bool | None = None
    max_actions: int = Field(default=3, ge=1, le=20)


class RedditOpportunity(BaseModel):
    source: Literal["post", "comment", "inbox"]
    matched_target: Literal["subreddit", "thread", "chat"]
    conversation_id: str
    source_id: str | None = None
    external_user_id: str | None = None
    user_message: str
    signals: list[str]
    already_handled: bool = False
    context: BotRuntimeConversationContext | None = None
    outcome: RedditDispatchResponse | None = None


class RedditScanResponse(BaseModel):
    auth_mode: str
    subreddits: list[str]
    thread_ids: list[str]
    chat_thread_ids: list[str]
    approval_required: bool
    autonomous_requested: bool
    autonomous_enabled: bool
    actions_taken: int
    opportunities: list[RedditOpportunity]


async def get_reddit_service() -> AsyncIterator[RedditService]:
    service = RedditService()
    try:
        yield service
    finally:
        await service.close()


@router.get("/auth/status", response_model=RedditAuthStatusResponse)
async def reddit_auth_status(
    _: None = Depends(verify_bot_runtime_secret),
    reddit_service: RedditService = Depends(get_reddit_service),
) -> RedditAuthStatusResponse:
    settings = get_settings()
    response = RedditAuthStatusResponse(
        configured=reddit_service.configured,
        authenticated=False,
        auth_mode=reddit_service.auth_mode,
        scan_subreddits=list(getattr(settings, "reddit_scan_subreddit_list", [])),
        scan_thread_ids=list(getattr(settings, "reddit_scan_thread_id_list", [])),
        scan_chat_thread_ids=list(
            getattr(settings, "reddit_scan_chat_thread_id_list", [])
        ),
        poll_limit=getattr(settings, "reddit_poll_limit", 10),
        autonomous_enabled=bool(getattr(settings, "reddit_autonomous_enabled", False)),
        default_require_approval=bool(
            getattr(settings, "reddit_default_require_approval", True)
        ),
        allowlist_subreddits=_control_allowlist_subreddits(settings),
        allowlist_thread_ids=_control_allowlist_thread_ids(settings),
        allowlist_chat_thread_ids=_control_allowlist_chat_thread_ids(settings),
        kill_switch_enabled=bool(getattr(settings, "reddit_kill_switch_enabled", False)),
        dispatch_cooldown_seconds=max(
            int(getattr(settings, "reddit_dispatch_cooldown_seconds", 0)),
            0,
        ),
        dispatch_window_seconds=max(
            int(getattr(settings, "reddit_dispatch_window_seconds", 3600)),
            0,
        ),
        max_dispatches_per_conversation_window=max(
            int(getattr(settings, "reddit_max_dispatches_per_conversation_window", 0)),
            0,
        ),
    )
    if not reddit_service.configured:
        return response

    try:
        me = await reddit_service.get_me()
    except RedditServiceError as exc:
        response.error = str(exc)
        return response

    response.authenticated = True
    response.username = me.get("name")
    return response


@router.post("/poll", response_model=RedditPollResponse)
async def poll_reddit(
    body: RedditPollRequest,
    _: None = Depends(verify_bot_runtime_secret),
    reddit_service: RedditService = Depends(get_reddit_service),
) -> RedditPollResponse:
    try:
        raw_items = await reddit_service.poll_items(
            subreddits=body.subreddits,
            limit=body.limit,
            include_posts=body.include_posts,
            include_comments=body.include_comments,
            include_inbox=body.include_inbox,
        )
    except RedditServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    items: list[RedditPollItem] = []
    for raw_item in raw_items:
        normalized = normalize_reddit_listing_item(
            source=raw_item["source"],
            payload=raw_item["payload"],
        )
        if normalized is None:
            continue
        items.append(_build_poll_item(source=raw_item["source"], normalized=normalized))

    return RedditPollResponse(
        auth_mode=reddit_service.auth_mode,
        subreddits=body.subreddits or list(get_settings().reddit_scan_subreddit_list),
        limit=body.limit or get_settings().reddit_poll_limit,
        items=items,
    )


@router.post("/ingest", response_model=BotRuntimeResponse)
async def ingest_reddit_event(
    body: RedditIngestRequest,
    _: None = Depends(verify_bot_runtime_secret),
    bot_runtime_service: BotRuntimeService = Depends(get_bot_runtime_service),
) -> BotRuntimeResponse:
    try:
        normalized = normalize_reddit_inbound_event(body.event.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    result = await bot_runtime_service.handle_inbound_event(
        channel="reddit",
        conversation_id=normalized.conversation_id,
        character_slug=body.character_slug,
        external_user_id=normalized.external_user_id,
        user_message=normalized.user_message,
        conversation_context=normalized.context,
    )
    return _build_bot_runtime_response(result)


@router.post("/dispatch", response_model=RedditDispatchResponse)
async def dispatch_reddit(
    body: RedditDispatchRequest,
    _: None = Depends(verify_bot_runtime_secret),
    bot_runtime_service: BotRuntimeService = Depends(get_bot_runtime_service),
    reddit_service: RedditService = Depends(get_reddit_service),
) -> RedditDispatchResponse:
    if (body.event is None) == (body.draft is None):
        raise HTTPException(status_code=422, detail="Provide exactly one of event or draft")
    if body.operator_override and not (body.operator_note or "").strip():
        raise HTTPException(
            status_code=422,
            detail="operator_note is required when operator_override is true",
        )

    if body.event is not None:
        try:
            normalized = normalize_reddit_inbound_event(body.event.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await _dispatch_from_event(
            character_slug=body.character_slug,
            normalized=normalized,
            bot_runtime_service=bot_runtime_service,
            reddit_service=reddit_service,
            approval_required=_resolve_approval_required(body.require_approval),
            reply_override=body.reply_override,
            dispatch_override=body.dispatch_override,
            operator_note=body.operator_note,
            operator_override=body.operator_override,
            allow_post=True,
        )

    draft = body.draft
    assert draft is not None
    return await _dispatch_from_draft(
        character_slug=body.character_slug,
        conversation_id=draft.conversation_id,
        base_dispatch=draft.dispatch.model_dump(exclude_none=True),
        base_context=draft.context.model_dump(exclude_none=True) if draft.context else None,
        reply_text=draft.reply_text,
        bot_runtime_service=bot_runtime_service,
        reddit_service=reddit_service,
        approval_required=_resolve_approval_required(body.require_approval),
        reply_override=body.reply_override,
        dispatch_override=body.dispatch_override,
        operator_note=body.operator_note,
        operator_override=body.operator_override,
        allow_post=True,
        session_id=None,
        current_phase=None,
    )


@router.get("/audit", response_model=RedditAuditResponse)
async def reddit_audit(
    conversation_id: str,
    _: None = Depends(verify_bot_runtime_secret),
    bot_runtime_service: BotRuntimeService = Depends(get_bot_runtime_service),
) -> RedditAuditResponse:
    context = await bot_runtime_service.get_external_context(
        channel="reddit",
        conversation_id=conversation_id,
    )
    if context is None:
        raise HTTPException(status_code=404, detail="Reddit conversation audit not found")

    return RedditAuditResponse(
        conversation_id=conversation_id,
        dispatch_history=_dispatch_history(context),
        last_dispatch=_last_dispatch(context),
        handled_source_ids=sorted(_handled_source_ids(context)),
        last_handled_source_id=context.get("_reddit_last_handled_source_id"),
    )


@router.post("/scan", response_model=RedditScanResponse)
async def scan_reddit(
    body: RedditScanRequest,
    _: None = Depends(verify_bot_runtime_secret),
    bot_runtime_service: BotRuntimeService = Depends(get_bot_runtime_service),
    reddit_service: RedditService = Depends(get_reddit_service),
) -> RedditScanResponse:
    settings = get_settings()
    effective_subreddits = body.subreddits or list(
        getattr(settings, "reddit_scan_subreddit_list", [])
    )
    effective_thread_ids = body.thread_ids or list(
        getattr(settings, "reddit_scan_thread_id_list", [])
    )
    effective_chat_thread_ids = body.chat_thread_ids or list(
        getattr(settings, "reddit_scan_chat_thread_id_list", [])
    )
    requested_approval = _resolve_approval_required(body.require_approval)
    autonomous_enabled = bool(body.autonomous and getattr(settings, "reddit_autonomous_enabled", False))

    try:
        raw_items = await reddit_service.poll_items(
            subreddits=effective_subreddits,
            limit=body.limit,
            include_posts=body.include_posts,
            include_comments=body.include_comments,
            include_inbox=body.include_inbox,
        )
    except RedditServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    actions_taken = 0
    opportunities: list[RedditOpportunity] = []
    for raw_item in raw_items:
        normalized = normalize_reddit_listing_item(
            source=raw_item["source"],
            payload=raw_item["payload"],
        )
        if normalized is None:
            continue

        matched_target = match_reddit_allowlist(
            normalized=normalized,
            subreddits=effective_subreddits,
            thread_ids=effective_thread_ids,
            chat_thread_ids=effective_chat_thread_ids,
        )
        if matched_target is None:
            continue

        assessment = assess_reddit_opportunity(normalized)
        if not assessment["likely_fit"]:
            continue

        existing_context = await bot_runtime_service.get_external_context(
            channel="reddit",
            conversation_id=normalized.conversation_id,
        )
        handled_source_ids = existing_context.get("_reddit_handled_source_ids", []) if existing_context else []
        source_id = reddit_source_id(normalized.context)
        already_handled = bool(source_id and source_id in handled_source_ids)
        outcome: RedditDispatchResponse | None = None

        if body.autonomous and not already_handled and actions_taken < body.max_actions:
            outcome = await _dispatch_from_event(
                character_slug=body.character_slug,
                normalized=normalized,
                bot_runtime_service=bot_runtime_service,
                reddit_service=reddit_service,
                approval_required=requested_approval or not autonomous_enabled,
                reply_override=None,
                dispatch_override=None,
                operator_note="scan-autonomy",
                operator_override=False,
                allow_post=autonomous_enabled,
            )
            if outcome.decision != "blocked":
                actions_taken += 1

        opportunities.append(
            RedditOpportunity(
                source=raw_item["source"],
                matched_target=matched_target,
                conversation_id=normalized.conversation_id,
                source_id=source_id,
                external_user_id=normalized.external_user_id,
                user_message=normalized.user_message,
                signals=list(assessment["signals"]),
                already_handled=already_handled,
                context=(
                    BotRuntimeConversationContext.model_validate(normalized.context)
                    if normalized.context
                    else None
                ),
                outcome=outcome,
            )
        )

    return RedditScanResponse(
        auth_mode=reddit_service.auth_mode,
        subreddits=effective_subreddits,
        thread_ids=effective_thread_ids,
        chat_thread_ids=effective_chat_thread_ids,
        approval_required=requested_approval,
        autonomous_requested=body.autonomous,
        autonomous_enabled=autonomous_enabled,
        actions_taken=actions_taken,
        opportunities=opportunities,
    )


def _build_poll_item(*, source: str, normalized: RedditNormalizedEvent) -> RedditPollItem:
    return RedditPollItem(
        source=source,
        conversation_id=normalized.conversation_id,
        external_user_id=normalized.external_user_id,
        user_message=normalized.user_message,
        context=(
            BotRuntimeConversationContext.model_validate(normalized.context)
            if normalized.context
            else None
        ),
    )


def _build_bot_runtime_response(result: BotRuntimeHandleResult) -> BotRuntimeResponse:
    return BotRuntimeResponse(
        channel=result.channel,
        conversation_id=result.conversation_id,
        session_id=result.session_id,
        character_slug=result.character_slug,
        current_phase=result.current_phase,
        session_created=result.session_created,
        mapping_created=result.mapping_created,
        context=(
            BotRuntimeConversationContext.model_validate(result.conversation_context)
            if result.conversation_context
            else None
        ),
        dispatch=BotRuntimeDispatch.model_validate(result.dispatch),
        reply=BotRuntimeReplyPayload(
            messages=[BotRuntimeReplyMessage(text=result.reply_text)]
        ),
    )


async def _dispatch_from_event(
    *,
    character_slug: str,
    normalized: RedditNormalizedEvent,
    bot_runtime_service: BotRuntimeService,
    reddit_service: RedditService,
    approval_required: bool,
    reply_override: str | None,
    dispatch_override: RedditDispatchOverride | None,
    operator_note: str | None,
    operator_override: bool,
    allow_post: bool,
) -> RedditDispatchResponse:
    result = await bot_runtime_service.handle_inbound_event(
        channel="reddit",
        conversation_id=normalized.conversation_id,
        character_slug=character_slug,
        external_user_id=normalized.external_user_id,
        user_message=normalized.user_message,
        conversation_context=normalized.context,
    )
    return await _dispatch_from_draft(
        character_slug=character_slug,
        conversation_id=normalized.conversation_id,
        base_dispatch=result.dispatch,
        base_context=result.conversation_context,
        reply_text=result.reply_text,
        bot_runtime_service=bot_runtime_service,
        reddit_service=reddit_service,
        approval_required=approval_required,
        reply_override=reply_override,
        dispatch_override=dispatch_override,
        operator_note=operator_note,
        operator_override=operator_override,
        allow_post=allow_post,
        session_id=result.session_id,
        current_phase=result.current_phase,
    )


async def _dispatch_from_draft(
    *,
    character_slug: str,
    conversation_id: str,
    base_dispatch: dict[str, Any],
    base_context: dict[str, Any] | None,
    reply_text: str,
    bot_runtime_service: BotRuntimeService,
    reddit_service: RedditService,
    approval_required: bool,
    reply_override: str | None,
    dispatch_override: RedditDispatchOverride | None,
    operator_note: str | None,
    operator_override: bool,
    allow_post: bool,
    session_id: uuid.UUID | None,
    current_phase: str | None,
) -> RedditDispatchResponse:
    final_text = (reply_override or reply_text).strip()
    if not final_text:
        raise HTTPException(status_code=422, detail="Reply text cannot be empty")

    dispatch = _merge_dispatch(base_dispatch, dispatch_override)
    control_context = _build_control_context(
        base_context=base_context,
        dispatch=dispatch.model_dump(exclude_none=True),
    )
    settings = get_settings()
    existing_context = await bot_runtime_service.get_external_context(
        channel="reddit",
        conversation_id=conversation_id,
    )
    allowlist_match = match_reddit_context_allowlist(
        conversation_id=conversation_id,
        context=control_context,
        subreddits=_control_allowlist_subreddits(settings),
        thread_ids=_control_allowlist_thread_ids(settings),
        chat_thread_ids=_control_allowlist_chat_thread_ids(settings),
    )
    source_id = reddit_source_id(control_context)
    control_reasons: list[str] = []
    if allowlist_match is None:
        control_reasons.append("allowlist_blocked")
    if bool(getattr(settings, "reddit_kill_switch_enabled", False)):
        control_reasons.append("kill_switch_enabled")
    if source_id and source_id in _handled_source_ids(existing_context):
        control_reasons.append("duplicate_source")
    retry_after_seconds = _retry_after_seconds(existing_context, settings)
    if retry_after_seconds is not None:
        control_reasons.append("rate_limited")

    operator_override_applied = bool(operator_override and control_reasons)
    blocked = bool(control_reasons and not operator_override)
    effective_approval_required = approval_required or not allow_post
    delivery: RedditDeliveryResult | None = None
    if not blocked and not effective_approval_required:
        try:
            delivery = RedditDeliveryResult.model_validate(
                await reddit_service.dispatch_reply(
                    text=final_text,
                    dispatch=dispatch.model_dump(exclude_none=True),
                )
            )
        except RedditServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    decision: Literal["draft", "posted", "blocked"]
    if blocked:
        decision = "blocked"
    else:
        decision = "posted" if delivery else "draft"

    audit_entry = {
        "created_at": _utc_now().isoformat(),
        "decision": decision,
        "approval_required": effective_approval_required,
        "dispatch": dispatch.model_dump(exclude_none=True),
        "reply_text": final_text,
        "operator_note": operator_note,
        "delivery": delivery.model_dump(exclude_none=True) if delivery else None,
        "used_reply_override": bool(reply_override),
        "used_dispatch_override": bool(dispatch_override),
        "allowlist_match": allowlist_match,
        "control_reasons": list(control_reasons),
        "retry_after_seconds": retry_after_seconds,
        "operator_override_applied": operator_override_applied,
    }
    audit_context = await bot_runtime_service.append_dispatch_audit(
        channel="reddit",
        conversation_id=conversation_id,
        audit_entry=audit_entry,
        handled_source_id=source_id if decision in {"draft", "posted"} else None,
    )

    return RedditDispatchResponse(
        decision=decision,
        approval_required=effective_approval_required,
        audit_logged=audit_context is not None,
        conversation_id=conversation_id,
        character_slug=character_slug,
        session_id=session_id,
        current_phase=current_phase,
        dispatch=dispatch,
        reply=BotRuntimeReplyPayload(messages=[BotRuntimeReplyMessage(text=final_text)]),
        delivery=delivery,
        used_reply_override=bool(reply_override),
        used_dispatch_override=bool(dispatch_override),
        allowlist_match=allowlist_match,
        control_reasons=control_reasons,
        retry_after_seconds=retry_after_seconds,
        operator_override_applied=operator_override_applied,
    )


def _resolve_approval_required(requested_value: bool | None) -> bool:
    if requested_value is not None:
        return requested_value
    return bool(getattr(get_settings(), "reddit_default_require_approval", True))


def _merge_dispatch(
    base_dispatch: dict[str, Any],
    override: RedditDispatchOverride | None,
) -> BotRuntimeDispatch:
    merged = dict(base_dispatch)
    if override is not None:
        merged.update(override.model_dump(exclude_none=True))
    return BotRuntimeDispatch.model_validate(merged)


def _control_allowlist_subreddits(settings: Any) -> list[str]:
    return list(
        getattr(settings, "reddit_allowlist_subreddit_list", None)
        or getattr(settings, "reddit_scan_subreddit_list", [])
        or []
    )


def _control_allowlist_thread_ids(settings: Any) -> list[str]:
    return list(
        getattr(settings, "reddit_allowlist_thread_id_list", None)
        or getattr(settings, "reddit_scan_thread_id_list", [])
        or []
    )


def _control_allowlist_chat_thread_ids(settings: Any) -> list[str]:
    return list(
        getattr(settings, "reddit_allowlist_chat_thread_id_list", None)
        or getattr(settings, "reddit_scan_chat_thread_id_list", [])
        or []
    )


def _build_control_context(
    *,
    base_context: dict[str, Any] | None,
    dispatch: dict[str, Any],
) -> dict[str, Any]:
    context = dict(base_context or {})
    if dispatch.get("target_post_id") and not context.get("post_id"):
        context["post_id"] = dispatch["target_post_id"]
    if dispatch.get("target_comment_id") and not context.get("comment_id"):
        context["comment_id"] = dispatch["target_comment_id"]
    if dispatch.get("target_chat_thread_id") and not context.get("chat_thread_id"):
        context["chat_thread_id"] = dispatch["target_chat_thread_id"]
    if dispatch.get("target_message_id") and not context.get("chat_message_id"):
        context["chat_message_id"] = dispatch["target_message_id"]
    if dispatch.get("target_kind") and not context.get("conversation_kind"):
        context["conversation_kind"] = dispatch["target_kind"]
    return context


def _dispatch_history(context: dict[str, Any] | None) -> list[dict[str, Any]]:
    history = context.get("_bot_runtime_dispatch_history", []) if context else []
    if not isinstance(history, list):
        return []
    return [dict(entry) for entry in history if isinstance(entry, dict)]


def _last_dispatch(context: dict[str, Any] | None) -> dict[str, Any] | None:
    last_dispatch = context.get("_bot_runtime_last_dispatch") if context else None
    return dict(last_dispatch) if isinstance(last_dispatch, dict) else None


def _handled_source_ids(context: dict[str, Any] | None) -> set[str]:
    handled = context.get("_reddit_handled_source_ids", []) if context else []
    if not isinstance(handled, list):
        return set()
    return {str(item) for item in handled if item}


def _retry_after_seconds(context: dict[str, Any] | None, settings: Any) -> int | None:
    cooldown_seconds = max(int(getattr(settings, "reddit_dispatch_cooldown_seconds", 0)), 0)
    window_seconds = max(int(getattr(settings, "reddit_dispatch_window_seconds", 3600)), 0)
    max_dispatches = max(
        int(getattr(settings, "reddit_max_dispatches_per_conversation_window", 0)),
        0,
    )
    if cooldown_seconds <= 0 and max_dispatches <= 0:
        return None

    now = _utc_now()
    posted_times: list[datetime] = []
    for entry in _dispatch_history(context):
        if entry.get("decision") != "posted":
            continue
        timestamp = _parse_audit_timestamp(entry.get("created_at"))
        if timestamp is not None:
            posted_times.append(timestamp)
    if not posted_times:
        return None

    retry_candidates: list[int] = []
    latest_post = max(posted_times)
    if cooldown_seconds > 0:
        elapsed = (now - latest_post).total_seconds()
        if elapsed < cooldown_seconds:
            retry_candidates.append(max(int(cooldown_seconds - elapsed), 1))

    if max_dispatches > 0 and window_seconds > 0:
        within_window = [
            posted_time
            for posted_time in posted_times
            if (now - posted_time).total_seconds() < window_seconds
        ]
        if len(within_window) >= max_dispatches:
            oldest_relevant = min(within_window)
            elapsed = (now - oldest_relevant).total_seconds()
            retry_candidates.append(max(int(window_seconds - elapsed), 1))

    if not retry_candidates:
        return None
    return max(retry_candidates)


def _parse_audit_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _utc_now() -> datetime:
    return datetime.now(UTC)