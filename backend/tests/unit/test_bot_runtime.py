import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.bot_runtime import get_bot_runtime_service, router
from app.core.bot_runtime import BotRuntimeService, TurnExecutionResult


class _FakeBotRuntimeService:
    async def handle_inbound_event(self, **kwargs):
        del kwargs
        return SimpleNamespace(
            channel="reddit",
            conversation_id="conv-123",
            session_id="00000000-0000-0000-0000-000000000001",
            character_slug="review-bot",
            current_phase="review_mode",
            session_created=True,
            mapping_created=True,
            conversation_context={
                "subreddit": "python",
                "post_id": "post-1",
                "comment_id": "comment-1",
            },
            dispatch={
                "mode": "reply",
                "target_kind": "comment",
                "target_post_id": "post-1",
                "target_comment_id": "comment-1",
                "parent_comment_id": "comment-1",
                "target_chat_thread_id": None,
                "target_message_id": None,
                "parent_message_id": None,
            },
            reply_text="Hello from the public review responder",
        )


class BotRuntimeRouteTests(unittest.TestCase):
    def _make_client(self) -> TestClient:
        app = FastAPI()
        app.include_router(router, prefix="/api")
        app.dependency_overrides[get_bot_runtime_service] = lambda: _FakeBotRuntimeService()
        return TestClient(app)

    def test_rejects_request_when_shared_secret_is_unset(self) -> None:
        client = self._make_client()
        payload = {
            "channel": "reddit",
            "character_slug": "review-bot",
            "conversation_id": "conv-123",
            "message": {"text": "hello"},
        }

        with patch(
            "app.api.routes.bot_runtime.get_settings",
            return_value=SimpleNamespace(bot_runtime_shared_secret=""),
        ):
            response = client.post("/api/bot-runtime/inbound", json=payload)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "Bot runtime secret is not configured")

    def test_returns_normalized_reply_payload(self) -> None:
        client = self._make_client()
        payload = {
            "channel": "reddit",
            "character_slug": "review-bot",
            "conversation_id": "conv-123",
            "message": {"text": "hello"},
            "context": {
                "subreddit": "python",
                "post_id": "post-1",
                "comment_id": "comment-1",
            },
        }

        with patch(
            "app.api.routes.bot_runtime.get_settings",
            return_value=SimpleNamespace(bot_runtime_shared_secret="expected"),
        ):
            response = client.post(
                "/api/bot-runtime/inbound",
                json=payload,
                headers={"x-bot-runtime-secret": "expected"},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["dispatch"]["target_comment_id"], "comment-1")
        self.assertEqual(body["reply"]["messages"][0]["text"], "Hello from the public review responder")


class BotRuntimeServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_reuses_conversation_mapping_and_records_audit(self) -> None:
        async def fake_turn(record, character_slug, user_message):
            del record, character_slug
            return TurnExecutionResult(
                reply_text=f"draft:{user_message}",
                current_phase="review_mode",
            )

        service = BotRuntimeService(turn_executor=fake_turn)
        first = await service.handle_inbound_event(
            channel="reddit",
            conversation_id="reddit:thread:post-1",
            character_slug="review-bot",
            external_user_id="user-1",
            user_message="hello",
            conversation_context={
                "subreddit": "python",
                "post_id": "post-1",
                "comment_id": "comment-1",
            },
        )
        second = await service.handle_inbound_event(
            channel="reddit",
            conversation_id="reddit:thread:post-1",
            character_slug="review-bot",
            external_user_id="user-1",
            user_message="again",
            conversation_context={"subreddit": "python", "post_id": "post-1", "comment_id": "comment-1"},
        )
        context = await service.append_dispatch_audit(
            channel="reddit",
            conversation_id="reddit:thread:post-1",
            audit_entry={"decision": "draft"},
            handled_source_id="comment-1",
        )

        self.assertTrue(first.session_created)
        self.assertTrue(first.mapping_created)
        self.assertFalse(second.session_created)
        self.assertFalse(second.mapping_created)
        self.assertEqual(first.session_id, second.session_id)
        self.assertEqual(second.reply_text, "draft:again")
        self.assertEqual(second.dispatch["target_kind"], "comment")
        assert context is not None
        self.assertEqual(context["_reddit_handled_source_ids"], ["comment-1"])
        self.assertEqual(context["_bot_runtime_last_dispatch"]["decision"], "draft")


if __name__ == "__main__":
    unittest.main()
