import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.bot_runtime import get_bot_runtime_service
from app.api.routes.reddit import get_reddit_service, router
from app.core.reddit_adapter import (
    assess_reddit_opportunity,
    match_reddit_allowlist,
    normalize_reddit_inbound_event,
    normalize_reddit_listing_item,
)


class RedditNormalizationTests(unittest.TestCase):
    def test_comment_events_map_to_post_thread_conversation(self) -> None:
        normalized = normalize_reddit_inbound_event(
            {
                "kind": "comment",
                "text": "You could try this.",
                "author": "helper_bot",
                "subreddit": "python",
                "post_id": "post-123",
                "comment_id": "comment-456",
                "parent_comment_id": "comment-100",
                "thread_depth": 3,
            }
        )

        self.assertEqual(normalized.conversation_id, "reddit:thread:post-123")
        self.assertEqual(normalized.context["conversation_kind"], "comment")
        self.assertEqual(normalized.context["parent_comment_id"], "comment-100")

    def test_inbox_message_maps_to_chat_contract(self) -> None:
        normalized = normalize_reddit_listing_item(
            source="inbox",
            payload={
                "kind": "t4",
                "data": {
                    "name": "t4_msg-2",
                    "first_message_name": "t4_msg-1",
                    "body": "hey there",
                    "author": "redditor",
                },
            },
        )

        assert normalized is not None
        self.assertEqual(normalized.conversation_id, "reddit:chat:msg-1")
        self.assertEqual(normalized.context["chat_message_id"], "msg-2")
        self.assertEqual(normalized.context["parent_message_id"], "msg-1")

    def test_discovery_assessment_and_allowlist_match_post_targets(self) -> None:
        normalized = normalize_reddit_inbound_event(
            {
                "kind": "post",
                "text": "Need help figuring this out",
                "subreddit": "relationships",
                "post_id": "post-1",
            }
        )
        assessment = assess_reddit_opportunity(normalized)
        matched_target = match_reddit_allowlist(
            normalized=normalized,
            subreddits=["relationships"],
            thread_ids=[],
            chat_thread_ids=[],
        )

        self.assertTrue(assessment["likely_fit"])
        self.assertIn("marker:help", assessment["signals"])
        self.assertEqual(matched_target, "subreddit")


class _FakeRedditService:
    configured = True
    auth_mode = "refresh_token"

    async def get_me(self) -> dict[str, str]:
        return {"name": "review_bot"}

    async def poll_items(self, **kwargs):
        del kwargs
        return []

    async def dispatch_reply(self, *, text: str, dispatch: dict) -> dict[str, str]:
        del text, dispatch
        return {
            "target_fullname": "posted:comment-1",
            "posted_fullname": "t1_reply-1",
            "posted_id": "reply-1",
            "posted_kind": "t1",
            "permalink": "/r/test/comments/reply-1/",
        }

    async def close(self) -> None:
        return None


class _FakeBotRuntimeService:
    async def handle_inbound_event(self, **kwargs):
        return SimpleNamespace(
            channel="reddit",
            conversation_id=kwargs["conversation_id"],
            session_id=uuid.UUID("00000000-0000-0000-0000-000000000123"),
            character_slug=kwargs["character_slug"],
            current_phase="review_mode",
            session_created=True,
            mapping_created=True,
            reply_text="Draft reply",
            conversation_context=kwargs["conversation_context"],
            dispatch={
                "mode": "reply",
                "target_kind": "comment",
                "target_post_id": kwargs["conversation_context"].get("post_id"),
                "target_comment_id": kwargs["conversation_context"].get("comment_id"),
                "parent_comment_id": kwargs["conversation_context"].get("comment_id"),
                "target_chat_thread_id": None,
                "target_message_id": None,
                "parent_message_id": None,
            },
        )

    async def get_external_context(self, *, channel: str, conversation_id: str):
        del channel, conversation_id
        return None

    async def append_dispatch_audit(self, **kwargs):
        del kwargs
        return {"_bot_runtime_dispatch_history": []}


class RedditRouteTests(unittest.TestCase):
    def test_ingest_route_normalizes_reddit_event(self) -> None:
        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.dependency_overrides[get_reddit_service] = lambda: _FakeRedditService()
        app.dependency_overrides[get_bot_runtime_service] = lambda: _FakeBotRuntimeService()
        client = TestClient(app)

        payload = {
            "character_slug": "review-bot",
            "event": {
                "kind": "comment",
                "text": "Can anyone help?",
                "subreddit": "relationships",
                "post_id": "post-1",
                "comment_id": "comment-1",
            },
        }

        with patch(
            "app.api.routes.bot_runtime.get_settings",
            return_value=SimpleNamespace(bot_runtime_shared_secret="expected"),
        ):
            response = client.post(
                "/api/bot-runtime/reddit/ingest",
                json=payload,
                headers={"x-bot-runtime-secret": "expected"},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["conversation_id"], "reddit:thread:post-1")
        self.assertEqual(body["dispatch"]["target_comment_id"], "comment-1")
        self.assertEqual(body["reply"]["messages"][0]["text"], "Draft reply")


if __name__ == "__main__":
    unittest.main()
