import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx

from app.services.reddit import RedditService


class RedditServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_token_auth_fetches_identity(self) -> None:
        seen_paths: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            seen_paths.append(f"{request.method} {request.url}")
            if str(request.url) == "https://www.reddit.com/api/v1/access_token":
                self.assertTrue(request.headers["Authorization"].startswith("Basic "))
                form = parse_qs(request.content.decode())
                self.assertEqual(form["grant_type"], ["refresh_token"])
                self.assertEqual(form["refresh_token"], ["refresh-123"])
                return httpx.Response(200, json={"access_token": "token-123"})

            self.assertEqual(str(request.url), "https://oauth.reddit.com/api/v1/me")
            self.assertEqual(request.headers["Authorization"], "bearer token-123")
            self.assertEqual(request.headers["User-Agent"], "review-test-agent")
            return httpx.Response(200, json={"name": "review_bot"})

        service = RedditService(
            settings=SimpleNamespace(
                reddit_client_id="client-id",
                reddit_client_secret="client-secret",
                reddit_refresh_token="refresh-123",
                reddit_username="",
                reddit_password="",
                reddit_user_agent="review-test-agent",
                reddit_token_url="https://www.reddit.com/api/v1/access_token",
                reddit_oauth_base_url="https://oauth.reddit.com",
                reddit_poll_limit=5,
                reddit_scan_subreddit_list=["python"],
            ),
            transport=httpx.MockTransport(handler),
        )

        try:
            me = await service.get_me()
        finally:
            await service.close()

        self.assertEqual(me["name"], "review_bot")
        self.assertEqual(
            seen_paths,
            [
                "POST https://www.reddit.com/api/v1/access_token",
                "GET https://oauth.reddit.com/api/v1/me",
            ],
        )

    async def test_poll_items_reads_posts_comments_and_inbox(self) -> None:
        seen_urls: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            if str(request.url) == "https://www.reddit.com/api/v1/access_token":
                return httpx.Response(200, json={"access_token": "token-xyz"})
            if request.url.path == "/r/python/new":
                return httpx.Response(200, json={"data": {"children": [{"kind": "t3", "data": {"id": "abc"}}]}})
            if request.url.path == "/r/python/comments":
                return httpx.Response(200, json={"data": {"children": [{"kind": "t1", "data": {"id": "def"}}]}})
            if request.url.path == "/message/unread":
                return httpx.Response(200, json={"data": {"children": [{"kind": "t4", "data": {"id": "ghi"}}]}})
            raise AssertionError(f"Unexpected URL: {request.url}")

        service = RedditService(
            settings=SimpleNamespace(
                reddit_client_id="client-id",
                reddit_client_secret="client-secret",
                reddit_refresh_token="refresh-123",
                reddit_username="",
                reddit_password="",
                reddit_user_agent="review-test-agent",
                reddit_token_url="https://www.reddit.com/api/v1/access_token",
                reddit_oauth_base_url="https://oauth.reddit.com",
                reddit_poll_limit=2,
                reddit_scan_subreddit_list=["python"],
            ),
            transport=httpx.MockTransport(handler),
        )

        try:
            items = await service.poll_items()
        finally:
            await service.close()

        self.assertEqual([item["source"] for item in items], ["post", "comment", "inbox"])
        self.assertIn("https://oauth.reddit.com/r/python/new?limit=2&raw_json=1", seen_urls)
        self.assertIn("https://oauth.reddit.com/r/python/comments?limit=2&raw_json=1", seen_urls)
        self.assertIn("https://oauth.reddit.com/message/unread?limit=2&raw_json=1", seen_urls)

    async def test_dispatch_reply_targets_comment_post_and_message_fullnames(self) -> None:
        seen_thing_ids: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == "https://www.reddit.com/api/v1/access_token":
                return httpx.Response(200, json={"access_token": "token-xyz"})
            if request.url.path == "/api/comment":
                form = parse_qs(request.content.decode())
                seen_thing_ids.append(form["thing_id"][0])
                return httpx.Response(
                    200,
                    json={
                        "json": {
                            "errors": [],
                            "data": {
                                "things": [
                                    {
                                        "data": {
                                            "id": "reply-1",
                                            "name": "t1_reply-1",
                                            "kind": "t1",
                                            "permalink": "/r/python/comments/reply-1/",
                                        }
                                    }
                                ]
                            },
                        }
                    },
                )
            raise AssertionError(f"Unexpected URL: {request.url}")

        service = RedditService(
            settings=SimpleNamespace(
                reddit_client_id="client-id",
                reddit_client_secret="client-secret",
                reddit_refresh_token="refresh-123",
                reddit_username="",
                reddit_password="",
                reddit_user_agent="review-test-agent",
                reddit_token_url="https://www.reddit.com/api/v1/access_token",
                reddit_oauth_base_url="https://oauth.reddit.com",
                reddit_poll_limit=2,
                reddit_scan_subreddit_list=["python"],
            ),
            transport=httpx.MockTransport(handler),
        )

        try:
            await service.dispatch_reply(text="reply to comment", dispatch={"target_comment_id": "comment-1"})
            await service.dispatch_reply(text="reply to post", dispatch={"target_post_id": "post-1"})
            await service.dispatch_reply(text="reply to message", dispatch={"target_message_id": "msg-1"})
        finally:
            await service.close()

        self.assertEqual(seen_thing_ids, ["t1_comment-1", "t3_post-1", "t4_msg-1"])


if __name__ == "__main__":
    unittest.main()
