"""Reddit OAuth and polling client for the bot-runtime adapter."""

from typing import Any

import httpx

from app.config import Settings, get_settings


class RedditServiceError(RuntimeError):
    """Base error for Reddit adapter service failures."""


class RedditConfigError(RedditServiceError):
    """Raised when Reddit credentials are not configured."""


class RedditAuthError(RedditServiceError):
    """Raised when Reddit rejects authentication."""


class RedditService:
    """Minimal Reddit API client for auth probing and polling."""

    def __init__(
        self,
        *,
        settings: Settings | Any | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @property
    def auth_mode(self) -> str:
        if (
            self.settings.reddit_client_id
            and self.settings.reddit_refresh_token
            and self.settings.reddit_user_agent
        ):
            return "refresh_token"
        if (
            self.settings.reddit_client_id
            and self.settings.reddit_username
            and self.settings.reddit_password
            and self.settings.reddit_user_agent
        ):
            return "password"
        return "unconfigured"

    @property
    def configured(self) -> bool:
        return self.auth_mode != "unconfigured"

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    async def get_me(self) -> dict[str, Any]:
        response = await self._oauth_get("/api/v1/me")
        return response.json()

    async def poll_items(
        self,
        *,
        subreddits: list[str] | None = None,
        limit: int | None = None,
        include_posts: bool = True,
        include_comments: bool = True,
        include_inbox: bool = True,
    ) -> list[dict[str, Any]]:
        headers = await self._oauth_headers()
        effective_limit = limit or self.settings.reddit_poll_limit
        effective_subreddits = subreddits or list(self.settings.reddit_scan_subreddit_list)
        items: list[dict[str, Any]] = []

        for subreddit in effective_subreddits:
            if include_posts:
                items.extend(
                    {"source": "post", "payload": child}
                    for child in await self._get_listing(
                        f"/r/{subreddit}/new",
                        headers=headers,
                        limit=effective_limit,
                    )
                )
            if include_comments:
                items.extend(
                    {"source": "comment", "payload": child}
                    for child in await self._get_listing(
                        f"/r/{subreddit}/comments",
                        headers=headers,
                        limit=effective_limit,
                    )
                )

        if include_inbox:
            items.extend(
                {"source": "inbox", "payload": child}
                for child in await self._get_listing(
                    "/message/unread",
                    headers=headers,
                    limit=effective_limit,
                )
            )

        return items

    async def dispatch_reply(
        self,
        *,
        text: str,
        dispatch: dict[str, Any],
    ) -> dict[str, Any]:
        thing_id = _reply_parent_fullname(dispatch)
        response = await self._oauth_post(
            "/api/comment",
            data={
                "api_type": "json",
                "text": text,
                "thing_id": thing_id,
            },
        )
        body = response.json()
        json_body = body.get("json", {}) if isinstance(body, dict) else {}
        errors = json_body.get("errors", []) if isinstance(json_body, dict) else []
        if errors:
            raise RedditServiceError(f"Reddit comment API returned errors: {errors}")

        data = json_body.get("data", {}) if isinstance(json_body, dict) else {}
        things = data.get("things", []) if isinstance(data, dict) else []
        thing_data: dict[str, Any] = {}
        if things and isinstance(things[0], dict):
            payload = things[0].get("data")
            if isinstance(payload, dict):
                thing_data = payload

        return {
            "target_fullname": thing_id,
            "posted_fullname": thing_data.get("name"),
            "posted_id": thing_data.get("id"),
            "posted_kind": thing_data.get("kind"),
            "permalink": thing_data.get("permalink"),
        }

    async def _oauth_headers(self) -> dict[str, str]:
        token = await self._get_access_token()
        return {
            "Authorization": f"bearer {token}",
            "User-Agent": self.settings.reddit_user_agent,
        }

    async def _get_access_token(self) -> str:
        if not self.configured:
            raise RedditConfigError("Reddit credentials are not configured")

        payload: dict[str, str]
        if self.auth_mode == "refresh_token":
            payload = {
                "grant_type": "refresh_token",
                "refresh_token": self.settings.reddit_refresh_token,
            }
        else:
            payload = {
                "grant_type": "password",
                "username": self.settings.reddit_username,
                "password": self.settings.reddit_password,
            }

        client = await self._get_client()
        response = await client.post(
            self.settings.reddit_token_url,
            data=payload,
            headers={"User-Agent": self.settings.reddit_user_agent},
            auth=(
                self.settings.reddit_client_id,
                self.settings.reddit_client_secret,
            ),
        )
        if response.status_code >= 400:
            raise RedditAuthError(
                f"Reddit token request failed ({response.status_code}): {response.text}"
            )

        token = response.json().get("access_token")
        if not token:
            raise RedditAuthError("Reddit token response did not include an access_token")
        return str(token)

    async def _oauth_get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        client = await self._get_client()
        response = await client.get(
            path,
            params=params,
            headers=headers or await self._oauth_headers(),
        )
        if response.status_code >= 400:
            raise RedditServiceError(
                f"Reddit API request failed ({response.status_code}): {response.text}"
            )
        return response

    async def _oauth_post(
        self,
        path: str,
        *,
        data: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        client = await self._get_client()
        response = await client.post(
            path,
            data=data,
            headers=headers or await self._oauth_headers(),
        )
        if response.status_code >= 400:
            raise RedditServiceError(
                f"Reddit API request failed ({response.status_code}): {response.text}"
            )
        return response

    async def _get_listing(
        self,
        path: str,
        *,
        headers: dict[str, str],
        limit: int,
    ) -> list[dict[str, Any]]:
        response = await self._oauth_get(
            path,
            headers=headers,
            params={"limit": limit, "raw_json": 1},
        )
        body = response.json()
        data = body.get("data", {}) if isinstance(body, dict) else {}
        children = data.get("children", []) if isinstance(data, dict) else []
        return [child for child in children if isinstance(child, dict)]

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.settings.reddit_oauth_base_url.rstrip("/"),
                transport=self._transport,
                timeout=httpx.Timeout(30.0, connect=10.0),
            )
        return self._client


def _reply_parent_fullname(dispatch: dict[str, Any]) -> str:
    chat_message_id = dispatch.get("target_message_id") or dispatch.get("parent_message_id")
    if chat_message_id:
        return f"t4_{chat_message_id}"

    comment_id = dispatch.get("target_comment_id") or dispatch.get("parent_comment_id")
    if comment_id:
        return f"t1_{comment_id}"

    post_id = dispatch.get("target_post_id")
    if post_id:
        return f"t3_{post_id}"

    raise RedditServiceError("Reddit dispatch target did not include a post, comment, or message ID")