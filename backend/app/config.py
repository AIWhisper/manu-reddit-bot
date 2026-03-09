from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


def _split_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    debug: bool = True
    log_level: str = "INFO"
    bot_runtime_shared_secret: str = ""
    public_app_url: str = "https://github.com/AIWhisper/manu-reddit-bot"
    public_app_title: str = "manu-reddit-bot"

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_timeout: int = 30
    openrouter_model: str = "openai/gpt-4.1-mini"
    reply_temperature: float = 0.4
    reply_max_tokens: int = 400

    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_refresh_token: str = ""
    reddit_username: str = ""
    reddit_password: str = ""
    reddit_user_agent: str = ""
    reddit_token_url: str = "https://www.reddit.com/api/v1/access_token"
    reddit_oauth_base_url: str = "https://oauth.reddit.com"
    reddit_poll_limit: int = 10
    reddit_scan_subreddits: str = ""
    reddit_scan_thread_ids: str = ""
    reddit_scan_chat_thread_ids: str = ""
    reddit_allowlist_subreddits: str = ""
    reddit_allowlist_thread_ids: str = ""
    reddit_allowlist_chat_thread_ids: str = ""
    reddit_autonomous_enabled: bool = False
    reddit_default_require_approval: bool = True
    reddit_kill_switch_enabled: bool = False
    reddit_dispatch_cooldown_seconds: int = 0
    reddit_dispatch_window_seconds: int = 3600
    reddit_max_dispatches_per_conversation_window: int = 0

    @property
    def reddit_scan_subreddit_list(self) -> list[str]:
        return _split_csv(self.reddit_scan_subreddits)

    @property
    def reddit_scan_thread_id_list(self) -> list[str]:
        return _split_csv(self.reddit_scan_thread_ids)

    @property
    def reddit_scan_chat_thread_id_list(self) -> list[str]:
        return _split_csv(self.reddit_scan_chat_thread_ids)

    @property
    def reddit_allowlist_subreddit_list(self) -> list[str]:
        return _split_csv(self.reddit_allowlist_subreddits) or self.reddit_scan_subreddit_list

    @property
    def reddit_allowlist_thread_id_list(self) -> list[str]:
        return _split_csv(self.reddit_allowlist_thread_ids) or self.reddit_scan_thread_id_list

    @property
    def reddit_allowlist_chat_thread_id_list(self) -> list[str]:
        return _split_csv(self.reddit_allowlist_chat_thread_ids) or self.reddit_scan_chat_thread_id_list


@lru_cache
def get_settings() -> Settings:
    return Settings()
