import unittest
from unittest.mock import patch

from loogika.cogs.music_search import build_search_embed, format_duration
from loogika.config import (
    YTDL_SOUNDCLOUD_STREAM_OPTIONS,
    YTDL_STREAM_M4A_OPTIONS,
    YTDL_STREAM_OPUS_OPTIONS,
)
from loogika.music.extractor import TrackExtractor, is_soundcloud_url
from loogika.music.models import Track


class TrackSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_filters_non_video_entries(self) -> None:
        extractor = TrackExtractor()
        result = {
            "entries": [
                {
                    "_type": "url",
                    "title": "Playable",
                    "url": "https://www.youtube.com/watch?v=abc",
                    "duration": 125,
                },
                {
                    "_type": "playlist",
                    "title": "Channel",
                    "url": "https://www.youtube.com/channel/example",
                },
            ]
        }

        with patch.object(TrackExtractor, "_extract_collection", return_value=result):
            tracks = await extractor.search_tracks("query", "user")

        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].title, "Playable")
        self.assertEqual(tracks[0].duration, 125)

    def test_direct_collection_is_rejected(self) -> None:
        result = {"_type": "playlist", "entries": [{"title": "Video"}]}

        with patch.object(TrackExtractor, "_extract_collection", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "Expected a video"):
                TrackExtractor._extract_one("https://example.com/channel", {})

    def test_search_embed_contains_one_field_per_track(self) -> None:
        tracks = tuple(
            Track(
                title=f"Track {index}",
                webpage_url=f"https://example.com/{index}",
                requested_by="user",
                duration=125,
            )
            for index in range(10)
        )

        embed = build_search_embed("query", tracks)

        self.assertEqual(len(embed.fields), 10)
        self.assertEqual(format_duration(125), "2:05")

    async def test_stream_strategy_selects_matching_format_options(self) -> None:
        extractor = TrackExtractor()
        track = Track(
            title="Track",
            webpage_url="https://www.youtube.com/watch?v=abc",
            requested_by="user",
        )
        result = {
            "url": "https://example.googlevideo.com/audio",
            "format_id": "140",
            "protocol": "https",
            "acodec": "mp4a.40.2",
        }

        with patch.object(TrackExtractor, "_extract_one", return_value=result) as extract:
            stream = await extractor.resolve_stream(track, "m4a")

        self.assertEqual(stream.strategy, "m4a")
        self.assertEqual(stream.format_id, "140")
        self.assertIs(extract.call_args.args[1], YTDL_STREAM_M4A_OPTIONS)
        self.assertIsNot(YTDL_STREAM_M4A_OPTIONS, YTDL_STREAM_OPUS_OPTIONS)

    async def test_thumbnail_fallback_and_channel_url_extraction(self) -> None:
        extractor = TrackExtractor()
        result = {
            "entries": [
                {
                    "_type": "url",
                    "id": "dQw4w9WgXcQ",
                    "title": "With Thumbnails List",
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "channel_url": "https://www.youtube.com/@artist",
                    "thumbnails": [{"url": "https://img.example/small.jpg"}, {"url": "https://img.example/large.jpg"}],
                },
                {
                    "_type": "url",
                    "id": "abc123xyz",
                    "title": "With YT ID Fallback",
                    "url": "https://www.youtube.com/watch?v=abc123xyz",
                },
            ]
        }

        with patch.object(TrackExtractor, "_extract_collection", return_value=result):
            tracks = await extractor.search_tracks("query", "user")

        self.assertEqual(tracks[0].thumbnail_url, "https://img.example/large.jpg")
        self.assertEqual(tracks[0].channel_url, "https://www.youtube.com/@artist")
        self.assertEqual(tracks[1].thumbnail_url, "https://i.ytimg.com/vi/abc123xyz/hqdefault.jpg")

    async def test_fetch_channel_tracks_normalizes_and_caches(self) -> None:
        extractor = TrackExtractor()
        result = {
            "channel": "Artist Name",
            "channel_url": "https://www.youtube.com/@artist",
            "entries": [
                {
                    "_type": "url",
                    "id": "vid1",
                    "title": "Song 1",
                    "url": "https://www.youtube.com/watch?v=vid1",
                    "duration": 200,
                }
            ],
        }

        with patch.object(TrackExtractor, "_extract_collection", return_value=result) as extract:
            title1, tracks1 = await extractor.fetch_channel_tracks("https://www.youtube.com/@artist", "alice")
            title2, tracks2 = await extractor.fetch_channel_tracks("https://www.youtube.com/@artist", "bob")

        self.assertEqual(extract.call_count, 1)
        self.assertEqual(extract.call_args.args[0], "https://www.youtube.com/@artist/videos")
        self.assertEqual(title1, "Artist Name")
        self.assertEqual(title2, "Artist Name")
        self.assertEqual(tracks1[0].requested_by, "alice")
        self.assertEqual(tracks2[0].requested_by, "bob")

    def test_is_soundcloud_url_variants(self) -> None:
        self.assertTrue(is_soundcloud_url("https://soundcloud.com/artist/track"))
        self.assertTrue(is_soundcloud_url("https://m.soundcloud.com/artist/track"))
        self.assertTrue(is_soundcloud_url("https://on.soundcloud.com/abc123"))
        self.assertTrue(is_soundcloud_url("https://snd.sc/xyz"))
        self.assertFalse(is_soundcloud_url("https://www.youtube.com/watch?v=123"))
        self.assertFalse(is_soundcloud_url("https://evil-soundcloud.com/a"))
        self.assertFalse(is_soundcloud_url(None))

    async def test_search_soundcloud_extracts_fields_and_preview_flag(self) -> None:
        extractor = TrackExtractor()
        result = {
            "entries": [
                {
                    "_type": "url",
                    "id": "111",
                    "title": "Full SC Track",
                    "url": "https://api.soundcloud.com/tracks/111",
                    "webpage_url": "https://soundcloud.com/artist/full",
                    "uploader": "SC Artist",
                    "uploader_url": "https://soundcloud.com/artist",
                    "duration": 180.5,
                    "thumbnails": [{"url": "https://i1.sndcdn.com/small.jpg"}, {"url": "https://i1.sndcdn.com/orig.jpg"}],
                },
                {
                    "_type": "url",
                    "id": "222",
                    "title": "Go+ Preview Track",
                    "webpage_url": "https://soundcloud.com/artist/go-plus",
                    "uploader": "SC Artist",
                    "uploader_url": "https://soundcloud.com/artist",
                    "duration": 30,
                    "formats": [{"format_id": "hls_aac_96k_preview", "url": "https://cf-hls/preview/1"}],
                },
            ]
        }

        with patch.object(TrackExtractor, "_extract_collection", return_value=result):
            tracks = await extractor.search_soundcloud("test", "alice")

        self.assertEqual(len(tracks), 2)
        self.assertEqual(tracks[0].webpage_url, "https://soundcloud.com/artist/full")
        self.assertEqual(tracks[0].artist, "SC Artist")
        self.assertEqual(tracks[0].channel_url, "https://soundcloud.com/artist")
        self.assertEqual(tracks[0].thumbnail_url, "https://i1.sndcdn.com/orig.jpg")
        self.assertFalse(tracks[0].is_preview)
        self.assertTrue(tracks[1].is_preview)

    async def test_resolve_stream_selects_soundcloud_options(self) -> None:
        extractor = TrackExtractor()
        track = Track(
            title="SC Track",
            webpage_url="https://soundcloud.com/artist/track",
            requested_by="alice",
        )
        result = {
            "url": "https://cf-hls-media.sndcdn.com/playlist.m3u8",
            "format_id": "hls_aac_160k",
            "protocol": "m3u8_native",
            "acodec": "mp4a.40.2",
        }

        with patch.object(TrackExtractor, "_extract_one", return_value=result) as extract:
            stream = await extractor.resolve_stream(track, "opus")

        self.assertEqual(stream.strategy, "soundcloud")
        self.assertIs(extract.call_args.args[1], YTDL_SOUNDCLOUD_STREAM_OPTIONS)

    async def test_fetch_soundcloud_artist_normalizes_and_caches(self) -> None:
        extractor = TrackExtractor()
        tracks_result = {
            "uploader": "SC Artist",
            "uploader_url": "https://soundcloud.com/artist",
            "entries": [
                {
                    "_type": "url",
                    "id": "111",
                    "title": "SC Song",
                    "webpage_url": "https://soundcloud.com/artist/song",
                    "duration": 150,
                }
            ],
        }
        albums_result = {
            "entries": [
                {
                    "id": "999",
                    "title": "SC Album",
                    "url": "https://soundcloud.com/artist/sets/sc-album",
                    "thumbnail": "https://i1.sndcdn.com/album.jpg",
                }
            ]
        }

        with patch.object(
            TrackExtractor,
            "_extract_collection",
            side_effect=[tracks_result, albums_result],
        ) as extract:
            name1, tracks1, albums1 = await extractor.fetch_soundcloud_artist(
                "https://soundcloud.com/artist?ref=share",
                "alice",
            )
            name2, tracks2, albums2 = await extractor.fetch_soundcloud_artist(
                "https://soundcloud.com/artist",
                "bob",
            )

        self.assertEqual(extract.call_count, 2)
        self.assertEqual(extract.call_args_list[0].args[0], "https://soundcloud.com/artist/tracks")
        self.assertEqual(extract.call_args_list[1].args[0], "https://soundcloud.com/artist/albums")
        self.assertEqual(name1, "SC Artist")
        self.assertEqual(name2, "SC Artist")
        self.assertEqual(tracks1[0].duration, 150)
        self.assertEqual(tracks1[0].requested_by, "alice")
        self.assertEqual(tracks2[0].requested_by, "bob")
        self.assertEqual(len(albums1), 1)
        self.assertTrue(albums1[0]["browse_id"].startswith("scset_"))
        self.assertEqual(albums1[0]["thumbnail_url"], "https://i1.sndcdn.com/album.jpg")
        self.assertEqual(albums1, albums2)

    async def test_fetch_soundcloud_artist_fetches_missing_album_thumbnails(self) -> None:
        extractor = TrackExtractor()
        tracks_result = {
            "uploader": "SC Artist",
            "uploader_url": "https://soundcloud.com/artist",
            "entries": [
                {
                    "_type": "url",
                    "id": "111",
                    "title": "SC Song",
                    "webpage_url": "https://soundcloud.com/artist/song",
                    "duration": 150,
                }
            ],
        }
        albums_result = {
            "entries": [
                {
                    "id": "999",
                    "title": "SC Album",
                    "url": "https://soundcloud.com/artist/sets/sc-album",
                }
            ]
        }
        album_preview_result = {
            "entries": [
                {
                    "id": "111",
                    "title": "Track 1",
                    "webpage_url": "https://soundcloud.com/artist/track-1",
                    "thumbnails": [{"url": "https://i1.sndcdn.com/set-cover.jpg"}],
                }
            ]
        }

        with patch.object(
            TrackExtractor,
            "_extract_collection",
            side_effect=[tracks_result, albums_result, album_preview_result],
        ) as extract:
            _name, _tracks, albums = await extractor.fetch_soundcloud_artist(
                "https://soundcloud.com/artist",
                "alice",
            )

        self.assertEqual(extract.call_count, 3)
        self.assertEqual(extract.call_args_list[2].args[0], "https://soundcloud.com/artist/sets/sc-album")
        self.assertEqual(albums[0]["thumbnail_url"], "https://i1.sndcdn.com/set-cover.jpg")

    async def test_fetch_soundcloud_album_falls_back_to_first_track_thumbnail(self) -> None:
        extractor = TrackExtractor()
        album_data = {
            "title": "SC Album",
            "uploader": "SC Artist",
            "entries": [
                {
                    "_type": "url",
                    "id": "111",
                    "title": "Track 1",
                    "webpage_url": "https://soundcloud.com/artist/track-1",
                    "thumbnail": "https://i1.sndcdn.com/track-cover.jpg",
                }
            ],
        }
        with patch.object(TrackExtractor, "_extract_collection", return_value=album_data):
            album = await extractor.fetch_soundcloud_album(
                "https://soundcloud.com/artist/sets/sc-album",
                "alice",
            )

        self.assertEqual(album["thumbnail_url"], "https://i1.sndcdn.com/track-cover.jpg")
        self.assertEqual(album["tracks"][0]["source"], "soundcloud")

    def test_track_source_inferred_in_to_dict(self) -> None:
        sc = Track(title="SC", webpage_url="https://soundcloud.com/a/b", requested_by="u")
        yt = Track(title="YT", webpage_url="https://www.youtube.com/watch?v=1", requested_by="u")
        ytm = Track(
            title="YTM",
            webpage_url="https://www.youtube.com/watch?v=1",
            requested_by="u",
            source="ytmusic",
        )
        self.assertEqual(sc.to_dict()["source"], "soundcloud")
        self.assertEqual(yt.to_dict()["source"], "youtube")
        self.assertEqual(ytm.to_dict()["source"], "ytmusic")


if __name__ == "__main__":
    unittest.main()
