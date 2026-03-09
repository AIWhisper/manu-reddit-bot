"""Pure Reddit normalization helpers for adapter ingress and polling."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RedditNormalizedEvent:
    conversation_id: str
    external_user_id: str | None
    user_message: str
    context: dict[str, Any]


_HELP_MARKERS = (
    "help",
    "advice",
    "stuck",
    "struggling",
    "what should",
    "can anyone",
    "need",
    "how do i",
)


def normalize_reddit_inbound_event(
    payload: Mapping[str, Any],
) -> RedditNormalizedEvent:
    kind = _require_text(payload, "kind")
    if kind not in {"post", "comment", "chat"}:
        raise ValueError("Reddit event kind must be one of: post, comment, chat")

    if kind in {"post", "comment"}:
        _require_text(payload, "post_id")
    if kind == "comment":
        _require_text(payload, "comment_id")
    if kind == "chat":
        _require_text(payload, "chat_thread_id")

    user_message = _require_text(payload, "text")
    external_user_id = _clean_id(payload.get("author_id")) or _clean_text(
        payload.get("author")
    )
    context = _build_context(kind=kind, payload=payload)

    return RedditNormalizedEvent(
        conversation_id=_build_conversation_id(kind=kind, payload=payload),
        external_user_id=external_user_id,
        user_message=user_message,
        context=context,
    )


def normalize_reddit_listing_item(
    *,
    source: str,
    payload: Mapping[str, Any],
) -> RedditNormalizedEvent | None:
    item_kind = payload.get("kind")
    data = payload.get("data")
    if isinstance(data, Mapping):
        item = data
    else:
        item = payload

    if source == "post":
        return normalize_reddit_inbound_event(
            {
                "kind": "post",
                "author": item.get("author"),
                "author_id": item.get("author_fullname"),
                "text": _compose_post_text(item.get("title"), item.get("selftext")),
                "subreddit": item.get("subreddit"),
                "community": item.get("subreddit"),
                "post_id": _clean_id(item.get("name") or item.get("id")),
                "post_title": _clean_text(item.get("title")),
                "thread_depth": 0,
                "permalink": _clean_text(item.get("permalink")),
            }
        )

    if source == "comment":
        return normalize_reddit_inbound_event(
            {
                "kind": "comment",
                "author": item.get("author"),
                "author_id": item.get("author_fullname"),
                "text": _require_text(item, "body"),
                "subreddit": item.get("subreddit"),
                "community": item.get("subreddit"),
                "post_id": _clean_id(item.get("link_id")),
                "post_title": _clean_text(item.get("link_title")),
                "comment_id": _clean_id(item.get("name") or item.get("id")),
                "parent_comment_id": _comment_parent_id(item.get("parent_id")),
                "thread_depth": item.get("depth", 0),
                "permalink": _clean_text(item.get("permalink") or item.get("context")),
            }
        )

    if source != "inbox":
        raise ValueError(f"Unsupported Reddit poll source: {source}")

    if item_kind == "t1":
        return normalize_reddit_listing_item(source="comment", payload=payload)

    if item_kind != "t4":
        return None

    message_name = _clean_id(item.get("name") or item.get("id"))
    thread_name = _clean_id(item.get("first_message_name")) or message_name
    return normalize_reddit_inbound_event(
        {
            "kind": "chat",
            "author": item.get("author"),
            "author_id": item.get("author_fullname"),
            "text": _require_text(item, "body"),
            "chat_thread_id": thread_name,
            "chat_message_id": message_name,
            "parent_message_id": (
                _clean_id(item.get("first_message_name"))
                if _clean_id(item.get("first_message_name")) != message_name
                else None
            ),
            "permalink": _clean_text(item.get("context")),
        }
    )


def reddit_source_id(context: Mapping[str, Any] | None) -> str | None:
    if not context:
        return None
    return (
        _clean_id(context.get("chat_message_id"))
        or _clean_id(context.get("comment_id"))
        or _clean_id(context.get("post_id"))
    )


def match_reddit_allowlist(
    *,
    normalized: RedditNormalizedEvent,
    subreddits: list[str],
    thread_ids: list[str],
    chat_thread_ids: list[str],
) -> str | None:
    return match_reddit_context_allowlist(
        conversation_id=normalized.conversation_id,
        context=normalized.context,
        subreddits=subreddits,
        thread_ids=thread_ids,
        chat_thread_ids=chat_thread_ids,
    )


def match_reddit_context_allowlist(
    *,
    conversation_id: str | None,
    context: Mapping[str, Any] | None,
    subreddits: list[str],
    thread_ids: list[str],
    chat_thread_ids: list[str],
) -> str | None:
    context = context or {}
    subreddit_allowlist = {item.strip().lower() for item in subreddits if item.strip()}
    thread_allowlist = {item.strip() for item in thread_ids if item.strip()}
    chat_allowlist = {item.strip() for item in chat_thread_ids if item.strip()}

    if context.get("conversation_kind") == "chat":
        thread_id = _clean_id(context.get("chat_thread_id"))
        if chat_allowlist and thread_id not in chat_allowlist:
            return None
        return "chat"

    post_id = _clean_id(context.get("post_id"))
    if thread_allowlist and (
        post_id in thread_allowlist or conversation_id in thread_allowlist
    ):
        return "thread"

    subreddit = (
        _clean_text(context.get("subreddit"))
        or _clean_text(context.get("community"))
        or ""
    ).lower()
    if subreddit_allowlist and subreddit in subreddit_allowlist:
        return "subreddit"

    if thread_allowlist or subreddit_allowlist:
        return None
    return "subreddit"


def assess_reddit_opportunity(normalized: RedditNormalizedEvent) -> dict[str, Any]:
    text = normalized.user_message.strip()
    lowered = text.lower()
    signals: list[str] = []

    if normalized.context.get("conversation_kind") == "chat":
        signals.append("direct_message")
    if "?" in text:
        signals.append("question")
    for marker in _HELP_MARKERS:
        if marker in lowered:
            signals.append(f"marker:{marker}")
            break
    if len(text) >= 80:
        signals.append("substantive")

    likely_fit = any(
        signal == "direct_message"
        or signal == "question"
        or signal.startswith("marker:")
        for signal in signals
    )
    return {
        "likely_fit": likely_fit,
        "signals": signals,
        "reason": signals[0] if signals else "no_fit_markers",
    }


def _build_conversation_id(*, kind: str, payload: Mapping[str, Any]) -> str:
    explicit = _clean_text(payload.get("conversation_id"))
    if explicit:
        return explicit

    if kind == "chat":
        return f"reddit:chat:{_require_text(payload, 'chat_thread_id')}"

    return f"reddit:thread:{_require_text(payload, 'post_id')}"


def _build_context(*, kind: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "conversation_kind": kind,
        "community": _clean_text(payload.get("community"))
        or _clean_text(payload.get("subreddit")),
        "subreddit": _clean_text(payload.get("subreddit")),
        "post_id": _clean_id(payload.get("post_id")),
        "post_title": _clean_text(payload.get("post_title")),
        "comment_id": _clean_id(payload.get("comment_id")),
        "parent_comment_id": _clean_id(payload.get("parent_comment_id")),
        "thread_depth": payload.get("thread_depth"),
        "chat_thread_id": _clean_id(payload.get("chat_thread_id")),
        "chat_message_id": _clean_id(payload.get("chat_message_id")),
        "parent_message_id": _clean_id(payload.get("parent_message_id")),
        "permalink": _clean_text(payload.get("permalink")),
    }


def _comment_parent_id(parent_id: Any) -> str | None:
    cleaned = _clean_text(parent_id)
    if not cleaned or not cleaned.startswith("t1_"):
        return None
    return _clean_id(cleaned)


def _compose_post_text(title: Any, body: Any) -> str:
    cleaned_title = _clean_text(title)
    cleaned_body = _clean_text(body)
    if cleaned_title and cleaned_body:
        return f"{cleaned_title}\n\n{cleaned_body}"
    return cleaned_title or cleaned_body or "[empty reddit post]"


def _require_text(payload: Mapping[str, Any], key: str) -> str:
    cleaned = _clean_id(payload.get(key)) if key.endswith("_id") else _clean_text(payload.get(key))
    if not cleaned:
        raise ValueError(f"Reddit event field '{key}' is required")
    return cleaned


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_id(value: Any) -> str | None:
    text = _clean_text(value)
    if not text:
        return None
    if text.startswith("t1_") or text.startswith("t3_") or text.startswith("t4_"):
        return text.split("_", 1)[1]
    return text