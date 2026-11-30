import os
from dataclasses import dataclass

from dotenv import load_dotenv


YTDL_BASE_OPTIONS = {
    "noplaylist": True,
    "quiet": True,
    "source_address": "0.0.0.0",
    "socket_timeout": 20,
    "retries": 3,
    "fragment_retries": 3,
}

YTDL_SEARCH_OPTIONS = {
    **YTDL_BASE_OPTIONS,
    "extract_flat": "in_playlist",
    "skip_download": True,
}

YTDL_STREAM_OPUS_OPTIONS = {
    **YTDL_BASE_OPTIONS,
    "format": "bestaudio[acodec=opus][protocol^=http]/bestaudio[protocol^=http][vcodec=none]/bestaudio/best",
    "skip_download": True,
}

YTDL_STREAM_M4A_OPTIONS = {
    **YTDL_BASE_OPTIONS,
    "format": "bestaudio[vcodec=none]/bestaudio/best",
    "extractor_args": {"youtube": {"player_client": ["web_safari", "android"]}},
    "skip_download": True,
}

YTDL_SOUNDCLOUD_SEARCH_OPTIONS = {
    **YTDL_BASE_OPTIONS,
    "extract_flat": "in_playlist",
    "skip_download": True,
    "no_warnings": True,
}

YTDL_SOUNDCLOUD_STREAM_OPTIONS = {
    **YTDL_BASE_OPTIONS,
    "format": "bestaudio[protocol^=http]/bestaudio/best",
    "skip_download": True,
}

YTDL_STREAM_OPTIONS = YTDL_STREAM_OPUS_OPTIONS

FFMPEG_BEFORE_OPTIONS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTIONS = "-vn"


def _normalize_public_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.endswith("/auth/callback"):
        url = url[: -len("/auth/callback")]
    return url or "http://127.0.0.1:8080"


@dataclass(frozen=True)
class Settings:
    token: str
    guild_id: int | None
    log_level: str = "INFO"
    clear_stale_commands: bool = True
    web_enabled: bool = False
    web_host: str = "0.0.0.0"
    web_port: int = 8080
    web_public_url: str = "http://127.0.0.1:8080"
    discord_client_id: str | None = None
    discord_client_secret: str | None = None
    web_session_secret: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()

        token = os.getenv("DISCORD_TOKEN")
        if not token:
            raise RuntimeError("DISCORD_TOKEN is not set. Create .env from .env.example.")

        guild_id = os.getenv("DISCORD_GUILD_ID")
        clear_stale = os.getenv("DISCORD_CLEAR_STALE_COMMANDS", "true").strip().lower()
        client_id = os.getenv("DISCORD_CLIENT_ID") or None
        client_secret = os.getenv("DISCORD_CLIENT_SECRET") or None
        session_secret = os.getenv("WEB_SESSION_SECRET") or None
        raw_web_enabled = os.getenv("WEB_ENABLED", "").strip().lower()
        if raw_web_enabled:
            web_enabled = raw_web_enabled not in {"0", "false", "no", "off"}
        else:
            web_enabled = bool(client_id and client_secret and session_secret)

        return cls(
            token=token,
            guild_id=int(guild_id) if guild_id else None,
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            clear_stale_commands=clear_stale not in {"0", "false", "no", "off"},
            web_enabled=web_enabled,
            web_host=os.getenv("WEB_HOST", "0.0.0.0"),
            web_port=int(os.getenv("WEB_PORT", "8080")),
            web_public_url=_normalize_public_url(
                os.getenv("WEB_PUBLIC_URL", "http://127.0.0.1:8080")
            ),
            discord_client_id=client_id,
            discord_client_secret=client_secret,
            web_session_secret=session_secret,
        )
