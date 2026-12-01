from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4


_SOUNDCLOUD_HOSTS = frozenset(
    {"soundcloud.com", "m.soundcloud.com", "on.soundcloud.com", "snd.sc"}
)
_YOUTUBE_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
)


def infer_track_source(url: str | None) -> str | None:
    if not url:
        return None
    host = (urlparse(url.strip()).hostname or "").lower()
    if not host:
        return None
    if host in _SOUNDCLOUD_HOSTS or host.endswith(".soundcloud.com"):
        return "soundcloud"
    if host == "music.youtube.com":
        return "ytmusic"
    if host in _YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        return "youtube"
    return None


@dataclass(frozen=True)
class Track:
    title: str
    webpage_url: str
    requested_by: str
    requested_by_id: int | None = None
    duration: int | None = None
    uploader: str | None = None
    thumbnail_url: str | None = None
    channel_url: str | None = None
    video_id: str | None = None
    channel_id: str | None = None
    artist: str | None = None
    artist_id: str | None = None
    is_preview: bool = False
    source: str | None = None
    queue_id: str = field(default_factory=lambda: uuid4().hex)

    def to_dict(self) -> dict[str, Any]:
        return {
            "queue_id": self.queue_id,
            "title": self.title,
            "webpage_url": self.webpage_url,
            "requested_by": self.requested_by,
            "requested_by_id": str(self.requested_by_id) if self.requested_by_id is not None else None,
            "duration": self.duration,
            "uploader": self.uploader,
            "thumbnail_url": self.thumbnail_url,
            "channel_url": self.channel_url,
            "video_id": self.video_id,
            "channel_id": self.channel_id,
            "artist": self.artist,
            "artist_id": self.artist_id,
            "is_preview": self.is_preview,
            "source": self.source or infer_track_source(self.webpage_url),
        }


@dataclass(frozen=True)
class Stream:
    url: str
    strategy: str
    format_id: str | None
    protocol: str | None
    audio_codec: str | None
    host: str | None
    http_headers: tuple[tuple[str, str], ...] = ()
