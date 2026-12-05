import asyncio
import json
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import discord
from aiohttp import WSMsgType, web

from loogika.music.effects import AUDIO_EFFECTS, get_audio_effect
from loogika.music.extractor import is_soundcloud_url
from loogika.music.models import Track, infer_track_source
from loogika.music.ytmusic import YTMusicService
from loogika.web.auth import (
    DiscordOAuthHandlers,
    GuildAccessService,
    SessionUser,
    session_from_request,
)

if TYPE_CHECKING:
    from loogika.bot import LoogikaBot
    from loogika.cogs.music import MusicCog


logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
SEARCH_COOLDOWN_SECONDS = 2.0


def error_response(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status)


def _origin_matches(origin: str | None, public_url: str) -> bool:
    if not origin:
        return False
    parsed_origin = urlparse(origin.strip())
    parsed_public = urlparse(public_url.strip())
    return (
        bool(parsed_origin.scheme)
        and bool(parsed_origin.netloc)
        and parsed_origin.scheme.lower() == parsed_public.scheme.lower()
        and parsed_origin.netloc.lower() == parsed_public.netloc.lower()
    )


class WebServer:
    def __init__(
        self,
        bot: "LoogikaBot",
        *,
        ytmusic: YTMusicService | None = None,
    ) -> None:
        self.bot = bot
        self.access = GuildAccessService(bot)
        self.oauth = DiscordOAuthHandlers(bot)
        self.ytmusic = ytmusic or YTMusicService()
        self._ws_clients: set[web.WebSocketResponse] = set()
        self._search_timestamps: dict[int, float] = {}
        self._unsubscribe: Any = None
        self._runner: web.AppRunner | None = None
        self.app = self._build_app()

    def _build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._csrf_middleware])
        app.router.add_get("/", self.handle_index)
        app.router.add_static("/static", STATIC_DIR, show_index=False)

        app.router.add_get("/auth/login", self.oauth.login)
        app.router.add_get("/auth/callback", self.oauth.callback)
        app.router.add_post("/auth/logout", self.oauth.logout)

        app.router.add_get("/api/me", self.handle_me)
        app.router.add_get("/api/state", self.handle_state)
        app.router.add_get("/api/channel", self.handle_channel)
        app.router.add_get("/api/artist", self.handle_artist)
        app.router.add_get("/api/album/{browse_id}", self.handle_album)
        app.router.add_post("/api/search", self.handle_search)
        app.router.add_post("/api/queue/add", self.handle_queue_add)
        app.router.add_post("/api/queue/add-batch", self.handle_queue_add_batch)
        app.router.add_delete("/api/queue/{queue_id}", self.handle_queue_remove)
        app.router.add_patch("/api/queue/reorder", self.handle_queue_reorder)
        app.router.add_delete("/api/queue", self.handle_queue_clear)
        app.router.add_post("/api/player/effect", self.handle_effect)
        app.router.add_post("/api/player/{action}", self.handle_player_action)
        app.router.add_get("/ws", self.handle_ws)
        return app

    @web.middleware
    async def _csrf_middleware(
        self,
        request: web.Request,
        handler: Any,
    ) -> web.StreamResponse:
        if request.method in {"POST", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if not _origin_matches(origin, self.bot.settings.web_public_url):
                return error_response(403, "invalid_origin", "Invalid or missing Origin header.")
        return await handler(request)

    async def start(self) -> None:
        self._unsubscribe = self.bot.players.subscribe(self._on_state_changed)
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(
            self._runner,
            host=self.bot.settings.web_host,
            port=self.bot.settings.web_port,
        )
        await site.start()
        logger.info(
            "Web UI server started",
            extra={
                "event": "web.server.started",
                "host": self.bot.settings.web_host,
                "port": self.bot.settings.web_port,
                "public_url": self.bot.settings.web_public_url,
            },
        )

    async def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        for ws in tuple(self._ws_clients):
            await ws.close()
        self._ws_clients.clear()
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        logger.info("Web UI server stopped", extra={"event": "web.server.stopped"})

    def _require_session(self, request: web.Request) -> SessionUser:
        secret = self.bot.settings.web_session_secret
        if not secret:
            raise web.HTTPInternalServerError(
                text=json.dumps({"error": "misconfigured", "message": "Session secret is not set."}),
                content_type="application/json",
            )
        user = session_from_request(request, secret)
        if user is None:
            raise web.HTTPUnauthorized(
                text=json.dumps({"error": "unauthorized", "message": "Authentication required."}),
                content_type="application/json",
            )
        return user

    async def _require_member(
        self,
        request: web.Request,
    ) -> tuple[
        SessionUser,
        discord.Guild,
        discord.VoiceChannel | discord.StageChannel | None,
        discord.VoiceChannel | discord.StageChannel | None,
    ]:
        user = self._require_session(request)
        guild, is_member, user_vc, bot_vc = await self.access.get_access_context(user.user_id)
        if guild is None:
            raise web.HTTPServiceUnavailable(
                text=json.dumps({"error": "guild_unavailable", "message": "Bot is not connected to a guild."}),
                content_type="application/json",
            )
        if not is_member:
            raise web.HTTPForbidden(
                text=json.dumps({"error": "not_a_member", "message": "You must be a member of the Discord server."}),
                content_type="application/json",
            )
        return user, guild, user_vc, bot_vc

    async def _require_voice_control(
        self,
        request: web.Request,
        *,
        allow_any_voice_if_bot_idle: bool = False,
    ) -> tuple[
        SessionUser,
        discord.Guild,
        discord.VoiceChannel | discord.StageChannel,
    ]:
        user, guild, user_vc, bot_vc = await self._require_member(request)
        if user_vc is None:
            raise web.HTTPForbidden(
                text=json.dumps({"error": "not_in_voice", "message": "Join a voice channel first."}),
                content_type="application/json",
            )
        if bot_vc is not None:
            if user_vc.id != bot_vc.id:
                raise web.HTTPForbidden(
                    text=json.dumps({"error": "wrong_voice_channel", "message": "Join the bot's voice channel to control playback."}),
                    content_type="application/json",
                )
        elif not allow_any_voice_if_bot_idle:
            raise web.HTTPForbidden(
                text=json.dumps({"error": "bot_not_in_voice", "message": "Bot is not connected to a voice channel."}),
                content_type="application/json",
            )
        return user, guild, user_vc

    def _music_cog(self) -> "MusicCog | None":
        cog = self.bot.get_cog("MusicCog")
        return cog  # type: ignore[return-value]

    @staticmethod
    def _effects_payload() -> list[dict[str, str]]:
        return [
            {"name": effect.name, "description": effect.description}
            for effect in AUDIO_EFFECTS.values()
        ]

    async def handle_index(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(
            STATIC_DIR / "index.html",
            headers={"Cache-Control": "no-cache"},
        )

    async def handle_me(self, request: web.Request) -> web.Response:
        user = self._require_session(request)
        guild, is_member, user_vc, bot_vc = await self.access.get_access_context(user.user_id)
        can_control = bool(
            is_member
            and user_vc is not None
            and bot_vc is not None
            and user_vc.id == bot_vc.id
        )
        can_queue = bool(
            is_member
            and user_vc is not None
            and (bot_vc is None or user_vc.id == bot_vc.id)
        )
        return web.json_response(
            {
                "user": user.to_dict(),
                "guild": {"id": str(guild.id), "name": guild.name} if guild else None,
                "is_member": is_member,
                "user_voice_channel": (
                    {"id": str(user_vc.id), "name": user_vc.name} if user_vc else None
                ),
                "bot_voice_channel": (
                    {"id": str(bot_vc.id), "name": bot_vc.name} if bot_vc else None
                ),
                "can_control": can_control,
                "can_queue": can_queue,
            }
        )

    async def handle_state(self, request: web.Request) -> web.Response:
        _user, guild, _user_vc, _bot_vc = await self._require_member(request)
        return web.json_response(
            {
                "state": self.bot.players.get_state(guild.id),
                "effects": self._effects_payload(),
            }
        )

    async def handle_search(self, request: web.Request) -> web.Response:
        user, _guild, _user_vc, _bot_vc = await self._require_member(request)

        now = time.monotonic()
        last_search = self._search_timestamps.get(user.user_id, 0.0)
        if now - last_search < SEARCH_COOLDOWN_SECONDS:
            return error_response(
                429,
                "rate_limited",
                "Please wait a moment before searching again.",
            )
        self._search_timestamps[user.user_id] = now

        try:
            body = await request.json()
        except Exception:
            return error_response(400, "invalid_json", "Invalid JSON body.")

        query = str(body.get("query", "")).strip()
        if not query:
            return error_response(400, "missing_query", "Search query is required.")

        source = str(body.get("source") or "youtube").strip().lower()
        if source not in {"youtube", "ytmusic", "soundcloud"}:
            return error_response(
                400,
                "invalid_source",
                "Search source must be 'youtube', 'ytmusic', or 'soundcloud'.",
            )

        try:
            if source == "ytmusic":
                data = await self.ytmusic.search_music(query=query)
                self._log_search_completed(user.user_id, source, len(data["tracks"]))
                return web.json_response(
                    {
                        "source": "ytmusic",
                        "results": data["tracks"],
                        "artists": data["artists"],
                    }
                )
            if source == "soundcloud":
                tracks = await self.bot.players.extractor.search_soundcloud(
                    query=query,
                    requested_by=user.display_name,
                    requested_by_id=user.user_id,
                )
                self._log_search_completed(user.user_id, source, len(tracks))
                return web.json_response(
                    {
                        "source": "soundcloud",
                        "results": [track.to_dict() for track in tracks],
                        "artists": [],
                    }
                )
            tracks = await self.bot.players.extractor.search_tracks(
                query=query,
                requested_by=user.display_name,
                requested_by_id=user.user_id,
            )
        except Exception as exc:
            logger.warning(
                "Web search failed",
                extra={"event": "web.search.failed", "user_id": user.user_id, "source": source, "error": str(exc)},
            )
            return error_response(400, "search_failed", f"Could not search tracks: {exc}")

        self._log_search_completed(user.user_id, source, len(tracks))
        return web.json_response(
            {
                "source": "youtube",
                "results": [track.to_dict() for track in tracks],
                "artists": [],
            }
        )

    @staticmethod
    def _log_search_completed(user_id: str, source: str, result_count: int) -> None:
        logger.info(
            "Web search completed",
            extra={
                "event": "web.search.completed",
                "user_id": user_id,
                "source": source,
                "results": result_count,
            },
        )

    async def handle_channel(self, request: web.Request) -> web.Response:
        user, _guild, _user_vc, _bot_vc = await self._require_member(request)
        channel_url = request.query.get("url", "").strip()
        if not channel_url:
            return error_response(400, "missing_channel_url", "Channel URL is required.")

        try:
            channel_title, tracks = await self.bot.players.extractor.fetch_channel_tracks(
                channel_url=channel_url,
                requested_by=user.display_name,
                requested_by_id=user.user_id,
            )
        except Exception as exc:
            logger.warning(
                "Web channel fetch failed",
                extra={"event": "web.channel.failed", "user_id": user.user_id, "error": str(exc)},
            )
            return error_response(400, "channel_fetch_failed", f"Could not load channel: {exc}")

        return web.json_response(
            {
                "channel_title": channel_title,
                "channel_url": channel_url,
                "results": [track.to_dict() for track in tracks],
            }
        )

    async def handle_artist(self, request: web.Request) -> web.Response:
        user, _guild, _user_vc, _bot_vc = await self._require_member(request)
        q = request.query
        artist_id = (q.get("artist_id") or q.get("id") or "").strip() or None
        video_id = q.get("video_id", "").strip() or None
        channel_id = q.get("channel_id", "").strip() or None
        artist = q.get("artist", "").strip() or None
        uploader = q.get("uploader", "").strip() or None
        title = q.get("title", "").strip() or None
        channel_url = q.get("channel_url", "").strip() or None
        source_hint = q.get("source", "").strip().lower()

        if channel_url and (is_soundcloud_url(channel_url) or source_hint == "soundcloud"):
            try:
                artist_name, tracks, albums = await self.bot.players.extractor.fetch_soundcloud_artist(
                    channel_url=channel_url,
                    requested_by=user.display_name,
                    requested_by_id=user.user_id,
                )
                return web.json_response(
                    {
                        "source": "soundcloud",
                        "artist": {"name": artist or uploader or artist_name},
                        "top_songs": [track.to_dict() for track in tracks],
                        "albums": albums,
                        "singles": [],
                    }
                )
            except Exception as exc:
                logger.warning(
                    "SoundCloud artist lookup failed",
                    extra={"event": "web.artist.soundcloud_failed", "user_id": user.user_id, "error": str(exc)},
                )
                return error_response(400, "artist_fetch_failed", f"Could not load SoundCloud artist: {exc}")

        try:
            browse_id = await self.ytmusic.resolve_artist(
                artist_id=artist_id,
                video_id=video_id,
                channel_id=channel_id,
                artist=artist,
                uploader=uploader,
                title=title,
            )
            if browse_id:
                page = await self.ytmusic.get_artist_page(browse_id)
                return web.json_response(page)
        except Exception as exc:
            logger.warning(
                "YTMusic artist lookup failed",
                extra={"event": "web.artist.ytmusic_failed", "user_id": user.user_id, "error": str(exc)},
            )

        if channel_url:
            try:
                channel_title, tracks = await self.bot.players.extractor.fetch_channel_tracks(
                    channel_url=channel_url,
                    requested_by=user.display_name,
                    requested_by_id=user.user_id,
                )
                return web.json_response(
                    {
                        "source": "youtube_channel",
                        "artist": {"name": uploader or channel_title},
                        "top_songs": [track.to_dict() for track in tracks],
                        "albums": [],
                        "singles": [],
                    }
                )
            except Exception as exc:
                logger.warning(
                    "Fallback channel lookup failed",
                    extra={"event": "web.artist.channel_failed", "user_id": user.user_id, "error": str(exc)},
                )

        return error_response(404, "artist_not_found", "Artist could not be found.")

    async def handle_album(self, request: web.Request) -> web.Response:
        user, _guild, _user_vc, _bot_vc = await self._require_member(request)
        browse_id = request.match_info["browse_id"].strip()
        if not browse_id:
            return error_response(400, "missing_album_id", "Album ID is required.")
        try:
            if browse_id.startswith("scset_"):
                import base64

                encoded = browse_id[len("scset_") :]
                padding = "=" * (-len(encoded) % 4)
                album_url = base64.urlsafe_b64decode((encoded + padding).encode("ascii")).decode("utf-8")
                album = await self.bot.players.extractor.fetch_soundcloud_album(
                    album_url,
                    requested_by=user.display_name,
                    requested_by_id=user.user_id,
                )
                return web.json_response(album)
            album = await self.ytmusic.get_album_tracks(browse_id)
            return web.json_response(album)
        except Exception as exc:
            logger.warning(
                "Web album fetch failed",
                extra={"event": "web.album.failed", "user_id": user.user_id, "browse_id": browse_id, "error": str(exc)},
            )
            return error_response(400, "album_fetch_failed", f"Could not load album: {exc}")

    @staticmethod
    def _track_from_payload(raw_track: dict[str, Any], user: SessionUser) -> Track:
        webpage_url = str(raw_track["webpage_url"])
        raw_source = str(raw_track.get("source") or "").strip().lower()
        source = (
            raw_source
            if raw_source in {"ytmusic", "youtube", "soundcloud"}
            else infer_track_source(webpage_url)
        )
        return Track(
            title=str(raw_track.get("title") or "Untitled"),
            webpage_url=webpage_url,
            requested_by=user.display_name,
            requested_by_id=user.user_id,
            duration=(
                int(raw_track["duration"])
                if raw_track.get("duration") is not None
                else None
            ),
            uploader=(
                str(raw_track["uploader"])
                if raw_track.get("uploader") is not None
                else None
            ),
            thumbnail_url=(
                str(raw_track["thumbnail_url"])
                if raw_track.get("thumbnail_url") is not None
                else None
            ),
            channel_url=(
                str(raw_track["channel_url"])
                if raw_track.get("channel_url") is not None
                else None
            ),
            video_id=(
                str(raw_track["video_id"])
                if raw_track.get("video_id") is not None
                else None
            ),
            channel_id=(
                str(raw_track["channel_id"])
                if raw_track.get("channel_id") is not None
                else None
            ),
            artist=(
                str(raw_track["artist"])
                if raw_track.get("artist") is not None
                else None
            ),
            artist_id=(
                str(raw_track["artist_id"])
                if raw_track.get("artist_id") is not None
                else None
            ),
            is_preview=bool(raw_track.get("is_preview", False)),
            source=source,
        )

    async def handle_queue_add(self, request: web.Request) -> web.Response:
        user, guild, user_vc = await self._require_voice_control(
            request,
            allow_any_voice_if_bot_idle=True,
        )
        try:
            body = await request.json()
        except Exception:
            return error_response(400, "invalid_json", "Invalid JSON body.")

        raw_track = body.get("track")
        url_or_query = str(body.get("url") or body.get("query") or "").strip()

        music_cog = self._music_cog()
        if music_cog is not None:
            player = await music_cog.ensure_voice_channel(guild, user_vc)
        else:
            player = self.bot.players.get(guild.id)

        try:
            if isinstance(raw_track, dict) and raw_track.get("webpage_url"):
                track = self._track_from_payload(raw_track, user)
                queued_track, tracks_ahead = player.enqueue_track(track)
            elif url_or_query:
                queued_track, tracks_ahead = await player.enqueue(
                    url_or_query,
                    user.display_name,
                    requested_by_id=user.user_id,
                )
            else:
                return error_response(400, "missing_track", "Provide a track or URL.")
        except Exception as exc:
            return error_response(400, "enqueue_failed", f"Could not add track: {exc}")

        logger.info(
            "Track added via Web UI",
            extra={
                "event": "web.queue.added",
                "guild_id": guild.id,
                "user_id": user.user_id,
                "track_title": queued_track.title,
                "tracks_ahead": tracks_ahead,
            },
        )
        return web.json_response(
            {
                "track": queued_track.to_dict(),
                "tracks_ahead": tracks_ahead,
                "state": player.get_state(),
            }
        )

    async def handle_queue_add_batch(self, request: web.Request) -> web.Response:
        user, guild, user_vc = await self._require_voice_control(
            request,
            allow_any_voice_if_bot_idle=True,
        )
        try:
            body = await request.json()
        except Exception:
            return error_response(400, "invalid_json", "Invalid JSON body.")

        raw_tracks = body.get("tracks")
        if not isinstance(raw_tracks, list) or not raw_tracks:
            return error_response(400, "invalid_tracks", "Provide a non-empty tracks list.")
        if len(raw_tracks) > 50:
            return error_response(400, "too_many_tracks", "Cannot add more than 50 tracks at once.")

        tracks: list[Track] = []
        for item in raw_tracks:
            if isinstance(item, dict) and item.get("webpage_url"):
                tracks.append(self._track_from_payload(item, user))
        if not tracks:
            return error_response(400, "missing_track", "No valid tracks provided.")

        music_cog = self._music_cog()
        if music_cog is not None:
            player = await music_cog.ensure_voice_channel(guild, user_vc)
        else:
            player = self.bot.players.get(guild.id)

        added = player.enqueue_tracks(tracks)
        logger.info(
            "Batch tracks added via Web UI",
            extra={
                "event": "web.queue.added_batch",
                "guild_id": guild.id,
                "user_id": user.user_id,
                "added": added,
            },
        )
        return web.json_response({"added": added, "state": player.get_state()})

    async def handle_queue_remove(self, request: web.Request) -> web.Response:
        user, guild, _user_vc = await self._require_voice_control(request)
        queue_id = request.match_info["queue_id"]
        player = self.bot.players.find(guild.id)
        if player is None:
            return error_response(404, "not_found", "Track not found in queue.")
        removed = player.remove_track(queue_id)
        if removed is None:
            return error_response(404, "not_found", "Track not found in queue.")
        logger.info(
            "Track removed from queue via Web UI",
            extra={"event": "web.queue.removed", "guild_id": guild.id, "user_id": user.user_id, "queue_id": queue_id},
        )
        return web.json_response({"removed": removed.to_dict(), "state": player.get_state()})

    async def handle_queue_reorder(self, request: web.Request) -> web.Response:
        user, guild, _user_vc = await self._require_voice_control(request)
        player = self.bot.players.find(guild.id)
        if player is None:
            return error_response(404, "not_found", "Player is not active.")
        try:
            body = await request.json()
        except Exception:
            return error_response(400, "invalid_json", "Invalid JSON body.")

        if "ordered_ids" in body:
            ordered_ids = body["ordered_ids"]
            if not isinstance(ordered_ids, list) or not all(isinstance(i, str) for i in ordered_ids):
                return error_response(400, "invalid_payload", "ordered_ids must be a list of strings.")
            ok = player.reorder_queue(ordered_ids)
        elif "queue_id" in body and "to_index" in body:
            queue_id = str(body["queue_id"])
            try:
                to_index = int(body["to_index"])
            except (TypeError, ValueError):
                return error_response(400, "invalid_payload", "to_index must be an integer.")
            ok = player.move_track(queue_id, to_index)
        else:
            return error_response(400, "invalid_payload", "Provide ordered_ids or queue_id + to_index.")

        if not ok:
            return error_response(400, "reorder_failed", "Could not reorder queue.")
        logger.info(
            "Queue reordered via Web UI",
            extra={"event": "web.queue.reordered", "guild_id": guild.id, "user_id": user.user_id},
        )
        return web.json_response({"ok": True, "state": player.get_state()})

    async def handle_queue_clear(self, request: web.Request) -> web.Response:
        user, guild, _user_vc = await self._require_voice_control(request)
        player = self.bot.players.find(guild.id)
        if player is None:
            return web.json_response({"cleared": 0, "state": self.bot.players.get_state(guild.id)})
        cleared = player.clear_queue()
        logger.info(
            "Queue cleared via Web UI",
            extra={"event": "web.queue.cleared", "guild_id": guild.id, "user_id": user.user_id, "cleared": cleared},
        )
        return web.json_response({"cleared": cleared, "state": player.get_state()})

    async def handle_player_action(self, request: web.Request) -> web.Response:
        user, guild, _user_vc = await self._require_voice_control(request)
        action = request.match_info["action"]
        player = self.bot.players.find(guild.id)

        if action == "leave":
            music_cog = self._music_cog()
            if music_cog is not None:
                await music_cog._disconnect_and_cleanup(guild.id)
            else:
                await self.bot.players.remove(guild.id)
            logger.info(
                "Bot disconnected via Web UI",
                extra={"event": "web.player.leave", "guild_id": guild.id, "user_id": user.user_id},
            )
            return web.json_response({"ok": True, "action": action, "state": self.bot.players.get_state(guild.id)})

        if player is None:
            return error_response(400, "not_playing", "Nothing is playing.")

        if action == "pause":
            ok = player.pause()
        elif action == "resume":
            ok = player.resume()
        elif action == "skip":
            ok = player.skip()
            if ok and (cog := self._music_cog()) is not None:
                await cog._disable_now_playing_view(guild.id)
        elif action == "stop":
            ok = player.stop()
            if ok and (cog := self._music_cog()) is not None:
                await cog._disable_now_playing_view(guild.id)
                cog._schedule_idle_disconnect(guild.id)
        else:
            return error_response(404, "unknown_action", f"Unknown player action: {action}")

        if not ok:
            return error_response(400, "action_failed", f"Cannot perform '{action}' right now.")

        logger.info(
            "Player action executed via Web UI",
            extra={"event": f"web.player.{action}", "guild_id": guild.id, "user_id": user.user_id},
        )
        return web.json_response({"ok": True, "action": action, "state": player.get_state()})

    async def handle_effect(self, request: web.Request) -> web.Response:
        user, guild, _user_vc = await self._require_voice_control(request)
        try:
            body = await request.json()
        except Exception:
            return error_response(400, "invalid_json", "Invalid JSON body.")

        effect_name = str(body.get("effect", "")).strip()
        try:
            effect = get_audio_effect(effect_name)
        except ValueError as exc:
            return error_response(400, "invalid_effect", str(exc))

        player = self.bot.players.get(guild.id)
        player.set_audio_effect(effect)
        logger.info(
            "Audio effect changed via Web UI",
            extra={
                "event": "web.player.effect",
                "guild_id": guild.id,
                "user_id": user.user_id,
                "effect": effect.name,
            },
        )
        return web.json_response({"ok": True, "effect": effect.name, "state": player.get_state()})

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        _user, guild, _user_vc, _bot_vc = await self._require_member(request)
        ws = web.WebSocketResponse(heartbeat=30.0)
        await ws.prepare(request)
        self._ws_clients.add(ws)
        try:
            await ws.send_json(
                {
                    "type": "state_snapshot",
                    "state": self.bot.players.get_state(guild.id),
                    "effects": self._effects_payload(),
                }
            )
            async for msg in ws:
                if msg.type == WSMsgType.TEXT and msg.data == "ping":
                    await ws.send_json({"type": "pong"})
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self._ws_clients.discard(ws)
        return ws

    async def _on_state_changed(self, guild_id: int) -> None:
        if not self._ws_clients:
            return
        payload = {
            "type": "state_update",
            "state": self.bot.players.get_state(guild_id),
        }
        stale: list[web.WebSocketResponse] = []
        for ws in tuple(self._ws_clients):
            if ws.closed:
                stale.append(ws)
                continue
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._ws_clients.discard(ws)
