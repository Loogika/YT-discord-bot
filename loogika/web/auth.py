import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import aiohttp
import discord
from aiohttp import web

if TYPE_CHECKING:
    from loogika.bot import LoogikaBot


logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "loogika_session"
OAUTH_STATE_COOKIE_NAME = "loogika_oauth_state"
SESSION_TTL_SECONDS = 7 * 24 * 3600
STATE_TTL_SECONDS = 300
MEMBER_CACHE_TTL_SECONDS = 60

DISCORD_AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
DISCORD_TOKEN_URL = "https://discord.com/api/oauth2/token"
DISCORD_USER_URL = "https://discord.com/api/users/@me"


@dataclass(frozen=True)
class SessionUser:
    user_id: int
    username: str
    global_name: str | None
    avatar: str | None

    @property
    def display_name(self) -> str:
        return self.global_name or self.username

    @property
    def avatar_url(self) -> str | None:
        if not self.avatar:
            return None
        ext = "gif" if self.avatar.startswith("a_") else "png"
        return f"https://cdn.discordapp.com/avatars/{self.user_id}/{self.avatar}.{ext}?size=128"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.user_id),
            "username": self.username,
            "global_name": self.global_name,
            "display_name": self.display_name,
            "avatar": self.avatar,
            "avatar_url": self.avatar_url,
        }


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def sign_token(payload: dict[str, Any], secret: str, *, ttl_seconds: int) -> str:
    data = {**payload, "exp": int(time.time()) + ttl_seconds}
    encoded = _b64_encode(json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64_encode(sig)}"


def verify_token(token: str, secret: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    try:
        encoded, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            secret.encode("utf-8"),
            encoded.encode("ascii"),
            hashlib.sha256,
        ).digest()
        provided_sig = _b64_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        data = json.loads(_b64_decode(encoded).decode("utf-8"))
        if not isinstance(data, dict):
            return None
        exp = data.get("exp")
        if not isinstance(exp, int) or exp <= int(time.time()):
            return None
        return data
    except Exception:
        return None


def session_from_request(request: web.Request, secret: str) -> SessionUser | None:
    raw = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw:
        return None
    data = verify_token(raw, secret)
    if data is None:
        return None
    try:
        return SessionUser(
            user_id=int(data["uid"]),
            username=str(data["username"]),
            global_name=data.get("global_name"),
            avatar=data.get("avatar"),
        )
    except (KeyError, TypeError, ValueError):
        return None


class GuildAccessService:
    def __init__(self, bot: "LoogikaBot") -> None:
        self.bot = bot
        self._member_cache: dict[tuple[int, int], tuple[float, bool]] = {}

    def resolve_guild(self) -> discord.Guild | None:
        guild_id = self.bot.settings.guild_id
        if guild_id is not None:
            return self.bot.get_guild(guild_id)
        return self.bot.guilds[0] if self.bot.guilds else None

    async def is_guild_member(self, guild: discord.Guild, user_id: int) -> bool:
        member = guild.get_member(user_id)
        if member is not None:
            return True

        now = time.monotonic()
        cache_key = (guild.id, user_id)
        cached = self._member_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return cached[1]

        try:
            await guild.fetch_member(user_id)
            self._member_cache[cache_key] = (now + MEMBER_CACHE_TTL_SECONDS, True)
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            self._member_cache[cache_key] = (now + MEMBER_CACHE_TTL_SECONDS, False)
            return False

    @staticmethod
    def find_user_voice_channel(
        guild: discord.Guild,
        user_id: int,
    ) -> discord.VoiceChannel | discord.StageChannel | None:
        member = guild.get_member(user_id)
        if member is not None and member.voice is not None and member.voice.channel is not None:
            return member.voice.channel
        for channel in guild.voice_channels:
            if any(m.id == user_id for m in channel.members):
                return channel
        return None

    async def get_access_context(
        self,
        user_id: int,
    ) -> tuple[discord.Guild | None, bool, discord.VoiceChannel | discord.StageChannel | None, discord.VoiceChannel | discord.StageChannel | None]:
        guild = self.resolve_guild()
        if guild is None:
            return None, False, None, None
        is_member = await self.is_guild_member(guild, user_id)
        if not is_member:
            return guild, False, None, None
        user_vc = self.find_user_voice_channel(guild, user_id)
        bot_vc = getattr(guild.voice_client, "channel", None) if guild.voice_client else None
        return guild, True, user_vc, bot_vc


class DiscordOAuthHandlers:
    def __init__(self, bot: "LoogikaBot") -> None:
        self.bot = bot

    @property
    def _cookie_secure(self) -> bool:
        return self.bot.settings.web_public_url.startswith("https://")

    @property
    def _redirect_uri(self) -> str:
        return f"{self.bot.settings.web_public_url}/auth/callback"

    async def login(self, request: web.Request) -> web.Response:
        settings = self.bot.settings
        if not settings.discord_client_id or not settings.web_session_secret:
            raise web.HTTPInternalServerError(text="OAuth2 is not configured.")

        state = secrets.token_urlsafe(24)
        state_token = sign_token({"state": state}, settings.web_session_secret, ttl_seconds=STATE_TTL_SECONDS)
        params = urlencode(
            {
                "client_id": settings.discord_client_id,
                "response_type": "code",
                "redirect_uri": self._redirect_uri,
                "scope": "identify",
                "state": state,
            }
        )
        response = web.HTTPFound(location=f"{DISCORD_AUTHORIZE_URL}?{params}")
        response.set_cookie(
            OAUTH_STATE_COOKIE_NAME,
            state_token,
            max_age=STATE_TTL_SECONDS,
            httponly=True,
            secure=self._cookie_secure,
            samesite="Lax",
            path="/",
        )
        return response

    async def callback(self, request: web.Request) -> web.Response:
        settings = self.bot.settings
        if (
            not settings.discord_client_id
            or not settings.discord_client_secret
            or not settings.web_session_secret
        ):
            raise web.HTTPInternalServerError(text="OAuth2 is not configured.")

        code = request.query.get("code")
        state = request.query.get("state")
        state_cookie = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
        verified_state = verify_token(state_cookie or "", settings.web_session_secret)

        if not code or not state or not verified_state or verified_state.get("state") != state:
            logger.warning("OAuth callback failed state validation", extra={"event": "web.auth.invalid_state"})
            return web.HTTPFound(location="/?auth_error=invalid_state")

        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            token_resp = await http.post(
                DISCORD_TOKEN_URL,
                data={
                    "client_id": settings.discord_client_id,
                    "client_secret": settings.discord_client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if token_resp.status != 200:
                logger.warning(
                    "OAuth token exchange failed",
                    extra={"event": "web.auth.token_failed", "status": token_resp.status},
                )
                return web.HTTPFound(location="/?auth_error=token_exchange")
            token_data = await token_resp.json()
            access_token = token_data.get("access_token")
            if not access_token:
                return web.HTTPFound(location="/?auth_error=missing_token")

            user_resp = await http.get(
                DISCORD_USER_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if user_resp.status != 200:
                logger.warning(
                    "OAuth user fetch failed",
                    extra={"event": "web.auth.user_failed", "status": user_resp.status},
                )
                return web.HTTPFound(location="/?auth_error=user_fetch")
            user_data = await user_resp.json()

        session_payload = {
            "uid": str(user_data["id"]),
            "username": str(user_data["username"]),
            "global_name": user_data.get("global_name"),
            "avatar": user_data.get("avatar"),
        }
        session_cookie = sign_token(
            session_payload,
            settings.web_session_secret,
            ttl_seconds=SESSION_TTL_SECONDS,
        )
        logger.info(
            "User authenticated via Discord OAuth2",
            extra={
                "event": "web.auth.login",
                "user_id": session_payload["uid"],
                "username": session_payload["username"],
            },
        )
        response = web.HTTPFound(location="/")
        response.del_cookie(OAUTH_STATE_COOKIE_NAME, path="/")
        response.set_cookie(
            SESSION_COOKIE_NAME,
            session_cookie,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            secure=self._cookie_secure,
            samesite="Lax",
            path="/",
        )
        return response

    async def logout(self, request: web.Request) -> web.Response:
        response = web.json_response({"ok": True})
        response.del_cookie(SESSION_COOKIE_NAME, path="/")
        return response
