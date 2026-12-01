import asyncio
import logging
import time
from typing import Any
from urllib.parse import urlparse

import yt_dlp

from loogika.config import (
    YTDL_SEARCH_OPTIONS,
    YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
    YTDL_SOUNDCLOUD_STREAM_OPTIONS,
    YTDL_STREAM_M4A_OPTIONS,
    YTDL_STREAM_OPTIONS,
    YTDL_STREAM_OPUS_OPTIONS,
)
from loogika.music.models import Stream, Track, infer_track_source


logger = logging.getLogger(__name__)

SOUNDCLOUD_DOMAINS = frozenset(
    {"soundcloud.com", "m.soundcloud.com", "on.soundcloud.com", "snd.sc"}
)


def is_soundcloud_url(url: str | None) -> bool:
    if not url:
        return False
    host = (urlparse(url.strip()).hostname or "").lower()
    if not host:
        return False
    return host in SOUNDCLOUD_DOMAINS or host.endswith(".soundcloud.com")


def _is_soundcloud_preview(data: dict[str, Any]) -> bool:
    formats = data.get("formats")
    if isinstance(formats, list) and formats:
        has_preview = False
        for fmt in formats:
            if not isinstance(fmt, dict):
                continue
            fmt_id = str(fmt.get("format_id") or "").lower()
            fmt_url = str(fmt.get("url") or "").lower()
            if "preview" in fmt_id or "/preview/" in fmt_url:
                has_preview = True
            else:
                return False
        if has_preview:
            return True
    fmt_id = str(data.get("format_id") or "").lower()
    stream_url = str(data.get("url") or "").lower()
    return "preview" in fmt_id or "/preview/" in stream_url


def classify_extraction_error(error: Exception) -> str:
    message = str(error).lower()
    if any(marker in message for marker in ("winerror 10054", "timed out", "ssl", "transporterror")):
        return "z1"
    if "javascript runtime" in message or "ejs" in message:
        return "z2"
    if any(
        marker in message
        for marker in ("unsupported url", "no tracks found", "channel", "expected a video")
    ):
        return "z3"
    return "extraction_error"


class YtdlpLogger:
    def debug(self, message: str) -> None:
        logger.debug(message, extra={"event": "yt_dlp.debug"})

    def info(self, message: str) -> None:
        logger.info(message, extra={"event": "yt_dlp.info"})

    def warning(self, message: str) -> None:
        logger.warning(message, extra={"event": "yt_dlp.warning"})

    def error(self, message: str) -> None:
        logger.error(message, extra={"event": "yt_dlp.error"})


class TrackExtractor:
    CHANNEL_CACHE_TTL_SECONDS = 300

    def __init__(self) -> None:
        self._channel_cache: dict[str, tuple[float, str, tuple[Track, ...]]] = {}
        self._soundcloud_albums_cache: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def _normalize_channel_url(channel_url: str) -> str:
        cleaned = channel_url.strip().rstrip("/")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Invalid channel URL.")
        path = parsed.path.rstrip("/")
        if any(path.endswith(suffix) for suffix in ("/videos", "/streams", "/releases", "/playlists")):
            return cleaned
        return f"{cleaned}/videos"

    async def fetch_channel_tracks(
        self,
        channel_url: str,
        requested_by: str,
        limit: int = 25,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[str, tuple[Track, ...]]:
        target_url = self._normalize_channel_url(channel_url)
        now = time.monotonic()
        cached = self._channel_cache.get(target_url)
        if cached is not None and cached[0] > now:
            _, cached_title, cached_tracks = cached
            rebound = tuple(
                Track(
                    title=t.title,
                    webpage_url=t.webpage_url,
                    requested_by=requested_by,
                    requested_by_id=requested_by_id,
                    duration=t.duration,
                    uploader=t.uploader,
                    thumbnail_url=t.thumbnail_url,
                    channel_url=t.channel_url,
                    video_id=t.video_id,
                    channel_id=t.channel_id,
                    artist=t.artist,
                    artist_id=t.artist_id,
                    is_preview=t.is_preview,
                    source=t.source,
                )
                for t in cached_tracks
            )
            return cached_title, rebound

        options = {**YTDL_SEARCH_OPTIONS, "playlistend": limit}
        data = await asyncio.to_thread(self._extract_collection, target_url, options)
        channel_title = str(
            data.get("channel") or data.get("uploader") or data.get("title") or "Channel"
        )
        fallback_channel = data.get("channel_url") or data.get("uploader_url") or channel_url
        tracks = tuple(
            self._track_from_data(
                entry,
                requested_by,
                requested_by_id=requested_by_id,
                fallback_channel_url=fallback_channel,
                fallback_uploader=channel_title,
            )
            for entry in data.get("entries", ())
            if entry and self._is_video_candidate(entry)
        )
        if not tracks:
            raise RuntimeError("No playable tracks found on this channel.")

        self._channel_cache[target_url] = (
            now + self.CHANNEL_CACHE_TTL_SECONDS,
            channel_title,
            tracks,
        )
        return channel_title, tracks

    @staticmethod
    def _normalize_soundcloud_artist_url(channel_url: str) -> str:
        parsed = urlparse(channel_url.strip())
        if parsed.scheme not in {"http", "https"} or not is_soundcloud_url(channel_url):
            raise ValueError("Invalid SoundCloud artist URL.")
        path = parsed.path.rstrip("/")
        if not any(path.endswith(suffix) for suffix in ("/tracks", "/popular-tracks")):
            path = f"{path}/tracks"
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    async def search_soundcloud(
        self,
        query: str,
        requested_by: str = "",
        limit: int = 10,
        *,
        requested_by_id: int | None = None,
    ) -> list[Track]:
        started_at = time.perf_counter()
        logger.info(
            "SoundCloud search started",
            extra={
                "event": "track.soundcloud.search.started",
                "query_length": len(query),
                "candidate_limit": limit,
            },
        )
        try:
            data = await asyncio.to_thread(
                self._extract_collection,
                f"scsearch{limit}:{query}",
                YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
            )
        except Exception as exc:
            logger.exception(
                "SoundCloud search failed",
                extra={
                    "event": "track.soundcloud.search.failed",
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                    "error_code": classify_extraction_error(exc),
                },
            )
            raise

        tracks: list[Track] = []
        for entry in data.get("entries", ()):
            if not entry or not self._is_video_candidate(entry):
                continue
            track = self._track_from_data(
                entry,
                requested_by,
                requested_by_id=requested_by_id,
                is_soundcloud=True,
            )
            tracks.append(track)

        if not tracks:
            raise RuntimeError("No playable SoundCloud results found.")

        logger.info(
            "SoundCloud search completed",
            extra={
                "event": "track.soundcloud.search.completed",
                "duration_ms": round((time.perf_counter() - started_at) * 1000),
                "candidate_count": len(tracks),
            },
        )
        return tracks

    async def fetch_soundcloud_artist(
        self,
        channel_url: str,
        requested_by: str = "",
        limit: int = 20,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[str, list[Track], list[dict[str, Any]]]:
        target_url = self._normalize_soundcloud_artist_url(channel_url)
        now = time.monotonic()
        cached = self._channel_cache.get(target_url)
        if cached is not None and cached[0] > now:
            _, cached_title, cached_tracks = cached
            rebound = [
                Track(
                    title=t.title,
                    webpage_url=t.webpage_url,
                    requested_by=requested_by,
                    requested_by_id=requested_by_id,
                    duration=t.duration,
                    uploader=t.uploader,
                    thumbnail_url=t.thumbnail_url,
                    channel_url=t.channel_url,
                    video_id=t.video_id,
                    channel_id=t.channel_id,
                    artist=t.artist,
                    artist_id=t.artist_id,
                    is_preview=t.is_preview,
                    source=t.source,
                )
                for t in cached_tracks
            ]
            cached_albums = self._soundcloud_albums_cache.get(target_url, [])
            return cached_title, rebound, cached_albums

        full_options = {
            **YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
            "extract_flat": False,
            "ignoreerrors": True,
            "playlistend": limit,
        }
        data = await asyncio.to_thread(self._extract_collection, target_url, full_options)
        entries = [e for e in (data.get("entries") or []) if e and self._is_video_candidate(e)]

        # Fallback to flat extraction if all tracks were skipped (e.g. DRM-only tracks)
        if not entries:
            flat_options = {
                **YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
                "ignoreerrors": True,
                "playlistend": limit,
            }
            data = await asyncio.to_thread(self._extract_collection, target_url, flat_options)
            entries = [e for e in (data.get("entries") or []) if e and self._is_video_candidate(e)]

        artist_name = str(
            data.get("uploader") or data.get("channel") or data.get("title") or "SoundCloud Artist"
        )
        fallback_channel = data.get("uploader_url") or data.get("channel_url") or channel_url
        tracks: list[Track] = [
            self._track_from_data(
                entry,
                requested_by,
                requested_by_id=requested_by_id,
                fallback_channel_url=fallback_channel,
                fallback_uploader=artist_name,
                is_soundcloud=True,
            )
            for entry in entries
        ]

        albums = await self._fetch_soundcloud_albums(channel_url)
        if not tracks and not albums:
            raise RuntimeError("No playable tracks found for this SoundCloud artist.")

        self._channel_cache[target_url] = (
            now + self.CHANNEL_CACHE_TTL_SECONDS,
            artist_name,
            tuple(tracks),
        )
        self._soundcloud_albums_cache[target_url] = albums
        return artist_name, tracks, albums

    async def _fetch_soundcloud_album_thumbnail(self, set_url: str) -> str | None:
        options = {
            **YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
            "extract_flat": False,
            "ignoreerrors": True,
            "playlistend": 1,
        }
        try:
            data = await asyncio.to_thread(self._extract_collection, set_url, options)
        except Exception:
            return None
        thumb = self._extract_thumbnail_url(data, set_url)
        if thumb:
            return thumb
        for entry in data.get("entries") or []:
            if isinstance(entry, dict):
                thumb = self._extract_thumbnail_url(entry, entry.get("webpage_url") or set_url)
                if thumb:
                    return thumb
        return None

    async def _fetch_soundcloud_albums(self, channel_url: str, limit: int = 20) -> list[dict[str, Any]]:
        parsed = urlparse(channel_url.strip())
        base_path = parsed.path.rstrip("/")
        for suffix in ("/tracks", "/popular-tracks", "/albums", "/sets"):
            if base_path.endswith(suffix):
                base_path = base_path[: -len(suffix)]
                break
        albums_url = f"{parsed.scheme}://{parsed.netloc}{base_path}/albums"
        options = {**YTDL_SOUNDCLOUD_SEARCH_OPTIONS, "ignoreerrors": True, "playlistend": limit}
        try:
            data = await asyncio.to_thread(self._extract_collection, albums_url, options)
        except Exception:
            return []

        import base64

        albums: list[dict[str, Any]] = []
        missing_thumb_indices: list[tuple[int, str]] = []
        for entry in data.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            set_url = entry.get("webpage_url") or entry.get("url")
            if not isinstance(set_url, str) or not set_url:
                continue
            encoded = base64.urlsafe_b64encode(set_url.encode("utf-8")).decode("ascii").rstrip("=")
            thumb = self._extract_thumbnail_url(entry, set_url)
            if thumb is None:
                missing_thumb_indices.append((len(albums), set_url))
            albums.append(
                {
                    "browse_id": f"scset_{encoded}",
                    "title": str(entry.get("title") or "Album"),
                    "year": None,
                    "thumbnail_url": thumb,
                    "type": "album",
                }
            )

        if missing_thumb_indices:
            sem = asyncio.Semaphore(4)

            async def _fill_thumb(idx: int, url: str) -> None:
                async with sem:
                    thumb = await self._fetch_soundcloud_album_thumbnail(url)
                    if thumb:
                        albums[idx]["thumbnail_url"] = thumb

            await asyncio.gather(*(_fill_thumb(idx, url) for idx, url in missing_thumb_indices))

        return albums

    async def fetch_soundcloud_album(
        self,
        album_url: str,
        requested_by: str = "",
        limit: int = 50,
        *,
        requested_by_id: int | None = None,
    ) -> dict[str, Any]:
        options = {
            **YTDL_SOUNDCLOUD_SEARCH_OPTIONS,
            "extract_flat": False,
            "ignoreerrors": True,
            "playlistend": limit,
        }
        data = await asyncio.to_thread(self._extract_collection, album_url, options)
        album_title = str(data.get("title") or "SoundCloud Album")
        artist_name = data.get("uploader") or data.get("channel")
        album_thumb = self._extract_thumbnail_url(data, album_url)
        tracks = [
            self._track_from_data(
                entry,
                requested_by,
                requested_by_id=requested_by_id,
                fallback_uploader=artist_name,
                is_soundcloud=True,
            ).to_dict()
            for entry in (data.get("entries") or [])
            if entry and self._is_video_candidate(entry)
        ]
        if not tracks:
            raise RuntimeError("No playable tracks in this SoundCloud album (may be DRM protected).")
        if not album_thumb:
            album_thumb = next((t["thumbnail_url"] for t in tracks if t.get("thumbnail_url")), None)
        return {
            "browse_id": album_url,
            "title": album_title,
            "year": None,
            "artist": artist_name,
            "artist_id": None,
            "thumbnail_url": album_thumb,
            "tracks": tracks,
        }

    async def search_tracks(
        self,
        query: str,
        requested_by: str,
        limit: int = 10,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[Track, ...]:
        started_at = time.perf_counter()
        logger.info(
            "Track candidate search started",
            extra={
                "event": "track.candidates.search.started",
                "query_length": len(query),
                "candidate_limit": limit,
            },
        )
        try:
            data = await asyncio.to_thread(
                self._extract_collection,
                f"ytsearch{limit}:{query}",
                YTDL_SEARCH_OPTIONS,
            )
        except Exception as exc:
            logger.exception(
                "Track candidate search failed",
                extra={
                    "event": "track.candidates.search.failed",
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                    "error_code": classify_extraction_error(exc),
                },
            )
            raise

        tracks = tuple(
            self._track_from_data(entry, requested_by, requested_by_id=requested_by_id)
            for entry in data.get("entries", ())
            if entry and self._is_video_candidate(entry)
        )
        if not tracks:
            raise RuntimeError("No playable video results found.")

        logger.info(
            "Track candidate search completed",
            extra={
                "event": "track.candidates.search.completed",
                "duration_ms": round((time.perf_counter() - started_at) * 1000),
                "candidate_count": len(tracks),
            },
        )
        return tracks

    async def find_track(
        self,
        query: str,
        requested_by: str,
        *,
        requested_by_id: int | None = None,
    ) -> Track:
        started_at = time.perf_counter()
        logger.info(
            "Track search started",
            extra={
                "event": "track.search.started",
                "query_type": "url" if query.startswith(("http://", "https://")) else "text",
                "query_length": len(query),
            },
        )
        options = YTDL_SOUNDCLOUD_STREAM_OPTIONS if is_soundcloud_url(query) else YTDL_STREAM_OPTIONS
        try:
            data = await asyncio.to_thread(self._extract_one, query, options)
        except Exception as exc:
            logger.exception(
                "Track search failed",
                extra={
                    "event": "track.search.failed",
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                    "error_code": classify_extraction_error(exc),
                },
            )
            raise
        track = self._track_from_data(
            data,
            requested_by,
            requested_by_id=requested_by_id,
            fallback_url=query,
            is_soundcloud=is_soundcloud_url(query),
        )
        logger.info(
            "Track search completed",
            extra={
                "event": "track.search.completed",
                "duration_ms": round((time.perf_counter() - started_at) * 1000),
                "track_title": track.title,
                "extractor": data.get("extractor"),
                "result_type": data.get("_type", "video"),
                "source_id": data.get("id"),
            },
        )
        return track

    async def resolve_stream(self, track: Track, strategy: str = "opus") -> Stream:
        started_at = time.perf_counter()
        if is_soundcloud_url(track.webpage_url):
            strategy = "soundcloud"
            stream_options = YTDL_SOUNDCLOUD_STREAM_OPTIONS
        else:
            stream_options = {
                "opus": YTDL_STREAM_OPUS_OPTIONS,
                "m4a": YTDL_STREAM_M4A_OPTIONS,
            }.get(strategy)
            if stream_options is None:
                raise ValueError(f"Unknown stream strategy: {strategy}")
        logger.info(
            "Stream resolution started",
            extra={
                "event": "track.stream.resolve.started",
                "track_title": track.title,
                "stream_strategy": strategy,
            },
        )
        try:
            data = await asyncio.to_thread(
                self._extract_one,
                track.webpage_url,
                stream_options,
            )
        except Exception as exc:
            logger.exception(
                "Stream resolution failed",
                extra={
                    "event": "track.stream.resolve.failed",
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                    "track_title": track.title,
                    "error_code": classify_extraction_error(exc),
                    "stream_strategy": strategy,
                },
            )
            raise
        stream_url = data.get("url")
        if not stream_url:
            raise RuntimeError("The audio stream URL is missing.")
        raw_headers = data.get("http_headers") or {}
        http_headers = tuple((str(key), str(value)) for key, value in raw_headers.items())
        stream = Stream(
            url=stream_url,
            strategy=strategy,
            format_id=data.get("format_id"),
            protocol=data.get("protocol"),
            audio_codec=data.get("acodec"),
            host=urlparse(stream_url).hostname,
            http_headers=http_headers,
        )
        logger.info(
            "Stream resolution completed",
            extra={
                "event": "track.stream.resolve.completed",
                "duration_ms": round((time.perf_counter() - started_at) * 1000),
                "track_title": track.title,
                "stream_strategy": stream.strategy,
                "format_id": stream.format_id,
                "protocol": stream.protocol,
                "audio_codec": stream.audio_codec,
                "stream_host": stream.host,
            },
        )
        return stream

    @staticmethod
    def _extract_collection(query: str, base_options: dict[str, Any]) -> dict[str, Any]:
        options = {**base_options, "logger": YtdlpLogger()}
        with yt_dlp.YoutubeDL(options) as ytdl:
            data = ytdl.extract_info(query, download=False)

        if data is None:
            raise RuntimeError("No tracks found.")
        return data

    @classmethod
    def _extract_one(cls, query: str, base_options: dict[str, Any]) -> dict[str, Any]:
        data = cls._extract_collection(query, base_options)

        if "entries" in data:
            logger.info(
                "Direct extraction returned a non-video collection",
                extra={
                    "event": "track.extract.entries",
                    "result_type": data.get("_type"),
                    "extractor": data.get("extractor"),
                    "query_type": "url" if query.startswith(("http://", "https://")) else "text",
                },
            )
            raise RuntimeError(
                f"Expected a video but received {data.get('_type') or 'a collection'}."
            )

        return data

    @staticmethod
    def _is_video_candidate(data: dict[str, Any]) -> bool:
        result_type = data.get("_type")
        return result_type in {None, "url", "video"} and bool(
            data.get("webpage_url") or data.get("url")
        )

    @staticmethod
    def _extract_thumbnail_url(data: dict[str, Any], webpage_url: str) -> str | None:
        direct = data.get("thumbnail")
        if isinstance(direct, str) and direct:
            return direct
        thumbnails = data.get("thumbnails")
        if isinstance(thumbnails, list):
            for item in reversed(thumbnails):
                if isinstance(item, dict):
                    url = item.get("url")
                    if isinstance(url, str) and url:
                        return url
        video_id = data.get("id")
        if isinstance(video_id, str) and video_id and ("youtube.com" in webpage_url or "youtu.be" in webpage_url):
            return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        return None

    @classmethod
    def _track_from_data(
        cls,
        data: dict[str, Any],
        requested_by: str,
        *,
        requested_by_id: int | None = None,
        fallback_url: str | None = None,
        fallback_channel_url: str | None = None,
        fallback_uploader: str | None = None,
        is_soundcloud: bool = False,
    ) -> Track:
        webpage_url = data.get("webpage_url") or data.get("url") or fallback_url
        if not webpage_url:
            raise RuntimeError("The track URL is missing.")
        uploader = data.get("uploader") or data.get("channel") or fallback_uploader
        artist = data.get("artist") or data.get("creator") or (uploader if is_soundcloud else None)
        return Track(
            title=data.get("title") or "Untitled",
            webpage_url=webpage_url,
            requested_by=requested_by,
            requested_by_id=requested_by_id,
            duration=int(data["duration"]) if data.get("duration") is not None else None,
            uploader=uploader,
            thumbnail_url=cls._extract_thumbnail_url(data, webpage_url),
            channel_url=data.get("channel_url") or data.get("uploader_url") or fallback_channel_url,
            video_id=data.get("id"),
            channel_id=data.get("channel_id"),
            artist=artist,
            is_preview=_is_soundcloud_preview(data) if is_soundcloud else False,
            source="soundcloud" if is_soundcloud else infer_track_source(webpage_url),
        )
