"""Reddit-safe context normalization and dispatch helpers."""

from typing import Any


CONVERSATION_CONTEXT_KEYS = {
    "conversation_kind",
    "community",
    "subreddit",
    "post_id",
    "post_title",
    "comment_id",
    "parent_comment_id",
    "thread_depth",
    "chat_thread_id",
    "chat_message_id",
    "parent_message_id",
    "author_username",
    "account_id",
    "account_username",
    "permalink",
}


def compose_external_user_id(
    *,
    channel: str,
    external_user_id: str | None,
    conversation_id: str,
) -> str:
    if external_user_id:
        return f"bot:{channel}:user:{external_user_id}"
    return f"bot:{channel}:conversation:{conversation_id}"


def normalize_external_context(
    conversation_context: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not conversation_context:
        return None

    normalized = {
        key: value for key, value in conversation_context.items() if value is not None
    }
    if not normalized:
        return None

    if normalized.get("subreddit") and not normalized.get("community"):
        normalized["community"] = normalized["subreddit"]

    if normalized.get("chat_thread_id") and not normalized.get("conversation_kind"):
        normalized["conversation_kind"] = "chat"
    elif normalized.get("comment_id") and not normalized.get("conversation_kind"):
        normalized["conversation_kind"] = "comment"
    elif normalized.get("post_id") and not normalized.get("conversation_kind"):
        normalized["conversation_kind"] = "post"

    return normalized


def merge_external_context(
    existing_context: dict[str, Any] | None,
    conversation_context: dict[str, Any] | None,
) -> dict[str, Any] | None:
    normalized = normalize_external_context(conversation_context)
    merged = {
        key: value
        for key, value in (existing_context or {}).items()
        if key not in CONVERSATION_CONTEXT_KEYS
    }
    if normalized:
        merged.update(normalized)
    return merged or normalized


def build_dispatch(conversation_context: dict[str, Any] | None) -> dict[str, Any]:
    context = conversation_context or {}
    chat_thread_id = context.get("chat_thread_id")
    chat_message_id = context.get("chat_message_id")
    comment_id = context.get("comment_id")
    post_id = context.get("post_id")

    if chat_thread_id or context.get("conversation_kind") == "chat":
        return {
            "mode": "reply",
            "target_kind": "chat",
            "target_post_id": None,
            "target_comment_id": None,
            "parent_comment_id": None,
            "target_chat_thread_id": chat_thread_id,
            "target_message_id": chat_message_id,
            "parent_message_id": chat_message_id or context.get("parent_message_id"),
        }

    if comment_id:
        return {
            "mode": "reply",
            "target_kind": "comment",
            "target_post_id": post_id,
            "target_comment_id": comment_id,
            "parent_comment_id": comment_id,
            "target_chat_thread_id": None,
            "target_message_id": None,
            "parent_message_id": None,
        }

    return {
        "mode": "new_comment" if post_id else "reply",
        "target_kind": "post" if post_id else None,
        "target_post_id": post_id,
        "target_comment_id": None,
        "parent_comment_id": None,
        "target_chat_thread_id": None,
        "target_message_id": None,
        "parent_message_id": None,
    }
