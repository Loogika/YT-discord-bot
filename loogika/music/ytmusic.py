import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ytmusicapi import YTMusic


logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 900


def parse_duration_seconds(raw_seconds: Any, raw_text: Any = None) -> int | None:
    if raw_seconds is not None:
        try:
            return int(raw_seconds)
        except (TypeError, ValueError):
            pass
    if isinstance(raw_text, str) and ":" in raw_text:
        parts = raw_text.strip().split(":")
        try:
            total = 0
            for part in parts:
                total = total * 60 + int(part)
            return total
        except ValueError:
            return None
    return None


def _best_thumbnail(thumbnails: Any) -> str | None:
    if not isinstance(thumbnails, list):
        return None
    for item in reversed(thumbnails):
        if isinstance(item, dict):
            url = item.get("url")
            if isinstance(url, str) and url:
                return url
    return None


def _extract_artists(raw_artists: Any) -> tuple[str | None, str | None]:
    if not isinstance(raw_artists, list):
        return None, None
    names: list[str] = []
    first_id: str | None = None
    for entry in raw_artists:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
        if first_id is None:
            candidate_id = entry.get("id")
            if isinstance(candidate_id, str) and candidate_id:
                first_id = candidate_id
    return (", ".join(names) if names else None), first_id


def _clean_artist_query(
    artist: str | None,
    uploader: str | None,
    title: str | None,
) -> str | None:
    if artist and artist.strip():
        return artist.split(",", 1)[0].strip() or None
    if uploader and uploader.strip():
        cleaned = re.sub(r"\s*-\s*Topic$", "", uploader.strip(), flags=re.IGNORECASE)
        cleaned = re.sub(r"VEVO$", "", cleaned, flags=re.IGNORECASE).strip(" -")
        if cleaned:
            return cleaned
    if title and " - " in title:
        left = title.split(" - ", 1)[0].strip()
        if left:
            return left
    return None


class YTMusicService:
    def __init__(self, client: Any = None) -> None:
        self._client = client
        self._search_cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}
        self._artist_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._album_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._resolve_cache: dict[tuple[str, ...], tuple[float, str | None]] = {}

    def _get_client(self) -> "YTMusic":
        if self._client is None:
            from ytmusicapi import YTMusic

            self._client = YTMusic()
        return self._client

    @staticmethod
    def _normalize_track(
        item: dict[str, Any],
        *,
        fallback_artist: str | None = None,
        fallback_artist_id: str | None = None,
        fallback_thumbnail: str | None = None,
    ) -> dict[str, Any] | None:
        video_id = item.get("videoId")
        if not isinstance(video_id, str) or not video_id:
            return None

        artist_name, artist_id = _extract_artists(item.get("artists"))
        artist_name = artist_name or fallback_artist
        artist_id = artist_id or fallback_artist_id
        thumbnail_url = _best_thumbnail(item.get("thumbnails")) or fallback_thumbnail
        duration = parse_duration_seconds(item.get("duration_seconds"), item.get("duration"))
        channel_url = (
            f"https://music.youtube.com/channel/{artist_id}"
            if artist_id and artist_id.startswith("UC")
            else None
        )

        return {
            "title": str(item.get("title") or "Untitled"),
            "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
            "video_id": video_id,
            "duration": duration,
            "artist": artist_name,
            "artist_id": artist_id,
            "uploader": artist_name,
            "channel_id": artist_id,
            "channel_url": channel_url,
            "thumbnail_url": thumbnail_url,
            "source": "ytmusic",
        }

    @staticmethod
    def _normalize_artist_chip(item: dict[str, Any]) -> dict[str, Any] | None:
        browse_id = item.get("browseId")
        if not isinstance(browse_id, str) or not browse_id:
            return None
        name = item.get("artist") or item.get("name") or "Artist"
        return {
            "id": browse_id,
            "name": str(name),
            "subscribers": item.get("subscribers"),
            "thumbnail_url": _best_thumbnail(item.get("thumbnails")),
        }

    @staticmethod
    def _normalize_release(item: dict[str, Any], release_type: str) -> dict[str, Any] | None:
        browse_id = item.get("browseId")
        if not isinstance(browse_id, str) or not browse_id:
            return None
        return {
            "browse_id": browse_id,
            "title": str(item.get("title") or "Untitled"),
            "year": item.get("year"),
            "thumbnail_url": _best_thumbnail(item.get("thumbnails")),
            "type": release_type,
        }

    @staticmethod
    def _sort_releases_by_year(releases: list[dict[str, Any]]) -> list[dict[str, Any]]:
        def _year_key(rel: dict[str, Any]) -> tuple[int, int]:
            raw = rel.get("year")
            if raw is not None:
                match = re.search(r"\d{4}", str(raw))
                if match:
                    return (0, -int(match.group(0)))
            return (1, 0)

        return sorted(releases, key=_year_key)

    async def search_music(self, query: str, limit: int = 10) -> dict[str, Any]:
        cache_key = (query.strip().lower(), limit)
        now = time.monotonic()
        cached = self._search_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return cached[1]

        client = self._get_client()

        async def _search_artists() -> list[dict[str, Any]]:
            try:
                raw = await asyncio.to_thread(client.search, query, filter="artists", limit=3)
                return list(raw or [])
            except Exception:
                logger.warning("YTMusic artist search failed", exc_info=True)
                return []

        raw_songs, raw_artists = await asyncio.gather(
            asyncio.to_thread(client.search, query, filter="songs", limit=limit),
            _search_artists(),
        )

        tracks = [
            normalized
            for item in (raw_songs or [])
            if isinstance(item, dict)
            and (normalized := self._normalize_track(item)) is not None
        ]
        artists = [
            chip
            for item in raw_artists
            if isinstance(item, dict)
            and (chip := self._normalize_artist_chip(item)) is not None
        ]

        result = {"source": "ytmusic", "tracks": tracks, "artists": artists}
        self._search_cache[cache_key] = (now + CACHE_TTL_SECONDS, result)
        return result

    async def resolve_artist(
        self,
        *,
        artist_id: str | None = None,
        video_id: str | None = None,
        channel_id: str | None = None,
        artist: str | None = None,
        uploader: str | None = None,
        title: str | None = None,
    ) -> str | None:
        if artist_id and artist_id.startswith("UC"):
            return artist_id

        cache_key = tuple(
            v or "" for v in (artist_id, video_id, channel_id, artist, uploader, title)
        )
        now = time.monotonic()
        cached = self._resolve_cache.get(cache_key)
        if cached is not None and cached[0] > now:
            return cached[1]

        client = self._get_client()
        resolved: str | None = None

        if video_id:
            try:
                watch = await asyncio.to_thread(
                    client.get_watch_playlist,
                    videoId=video_id,
                    limit=1,
                )
                tracks = (watch or {}).get("tracks") or []
                if tracks and isinstance(tracks[0], dict):
                    _, first_id = _extract_artists(tracks[0].get("artists"))
                    if first_id and first_id.startswith("UC"):
                        resolved = first_id
            except Exception:
                logger.debug("YTMusic watch playlist lookup failed", exc_info=True)

        if resolved is None and channel_id and channel_id.startswith("UC"):
            try:
                data = await asyncio.to_thread(client.get_artist, channel_id)
                if isinstance(data, dict) and any(
                    data.get(section) for section in ("songs", "albums", "singles")
                ):
                    resolved = channel_id
            except Exception:
                logger.debug("YTMusic channel_id lookup failed", exc_info=True)

        if resolved is None:
            name = _clean_artist_query(artist, uploader, title)
            if name:
                try:
                    hits = await asyncio.to_thread(client.search, name, filter="artists", limit=3)
                    for hit in hits or []:
                        if isinstance(hit, dict):
                            bid = hit.get("browseId")
                            if isinstance(bid, str) and bid.startswith("UC"):
                                resolved = bid
                                break
                except Exception:
                    logger.debug("YTMusic artist name search failed", exc_info=True)

        self._resolve_cache[cache_key] = (now + CACHE_TTL_SECONDS, resolved)
        return resolved

    async def get_artist_page(self, browse_id: str) -> dict[str, Any]:
        now = time.monotonic()
        cached = self._artist_cache.get(browse_id)
        if cached is not None and cached[0] > now:
            return cached[1]

        client = self._get_client()
        data = await asyncio.to_thread(client.get_artist, browse_id)
        if not isinstance(data, dict):
            raise RuntimeError("Invalid artist response.")

        artist_name = str(data.get("name") or "Artist")
        artist_thumb = _best_thumbnail(data.get("thumbnails"))

        songs_section = data.get("songs") or {}
        songs_browse_id = songs_section.get("browseId")
        if isinstance(songs_browse_id, str) and songs_browse_id:
            playlist = await asyncio.to_thread(client.get_playlist, songs_browse_id, limit=25)
            raw_songs = (playlist or {}).get("tracks") or []
        else:
            raw_songs = songs_section.get("results") or []

        top_songs = [
            normalized
            for item in raw_songs
            if isinstance(item, dict)
            and (
                normalized := self._normalize_track(
                    item,
                    fallback_artist=artist_name,
                    fallback_artist_id=browse_id,
                )
            )
            is not None
        ][:25]

        albums = self._sort_releases_by_year(
            [
                rel
                for item in ((data.get("albums") or {}).get("results") or [])
                if isinstance(item, dict)
                and (rel := self._normalize_release(item, "album")) is not None
            ]
        )
        singles = self._sort_releases_by_year(
            [
                rel
                for item in ((data.get("singles") or {}).get("results") or [])
                if isinstance(item, dict)
                and (rel := self._normalize_release(item, "single")) is not None
            ]
        )

        result = {
            "source": "ytmusic",
            "artist": {
                "id": browse_id,
                "name": artist_name,
                "thumbnail_url": artist_thumb,
                "subscribers": data.get("subscribers"),
            },
            "top_songs": top_songs,
            "albums": albums,
            "singles": singles,
        }
        self._artist_cache[browse_id] = (now + CACHE_TTL_SECONDS, result)
        return result

    async def get_album_tracks(self, album_browse_id: str) -> dict[str, Any]:
        now = time.monotonic()
        cached = self._album_cache.get(album_browse_id)
        if cached is not None and cached[0] > now:
            return cached[1]

        client = self._get_client()
        data = await asyncio.to_thread(client.get_album, album_browse_id)
        if not isinstance(data, dict):
            raise RuntimeError("Invalid album response.")

        album_title = str(data.get("title") or "Album")
        album_thumb = _best_thumbnail(data.get("thumbnails"))
        artist_name, artist_id = _extract_artists(data.get("artists"))

        tracks = [
            normalized
            for item in (data.get("tracks") or [])
            if isinstance(item, dict)
            and (
                normalized := self._normalize_track(
                    item,
                    fallback_artist=artist_name,
                    fallback_artist_id=artist_id,
                    fallback_thumbnail=album_thumb,
                )
            )
            is not None
        ]

        result = {
            "browse_id": album_browse_id,
            "title": album_title,
            "year": data.get("year"),
            "artist": artist_name,
            "artist_id": artist_id,
            "thumbnail_url": album_thumb,
            "tracks": tracks,
        }
        self._album_cache[album_browse_id] = (now + CACHE_TTL_SECONDS, result)
        return result
