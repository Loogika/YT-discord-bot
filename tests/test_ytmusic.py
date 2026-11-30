import unittest
from unittest.mock import MagicMock

from loogika.music.ytmusic import YTMusicService


class YTMusicServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_music_filters_missing_video_id_and_parses_duration(self) -> None:
        client = MagicMock()
        client.search.side_effect = [
            [
                {
                    "videoId": "vid123",
                    "title": "Track One",
                    "duration": "3:45",
                    "artists": [{"name": "Artist A", "id": "UC111"}, {"name": "Artist B", "id": "UC222"}],
                    "thumbnails": [{"url": "https://img/small.jpg"}, {"url": "https://img/high.jpg"}],
                },
                {
                    "title": "No Video ID",
                    "duration_seconds": 120,
                },
            ],
            [
                {
                    "browseId": "UC111",
                    "artist": "Artist A",
                    "subscribers": "1.2M",
                    "thumbnails": [{"url": "https://img/artist.jpg"}],
                }
            ],
        ]
        service = YTMusicService(client=client)

        result = await service.search_music("test query")

        self.assertEqual(result["source"], "ytmusic")
        self.assertEqual(len(result["tracks"]), 1)
        track = result["tracks"][0]
        self.assertEqual(track["video_id"], "vid123")
        self.assertEqual(track["duration"], 225)
        self.assertEqual(track["artist"], "Artist A, Artist B")
        self.assertEqual(track["artist_id"], "UC111")
        self.assertEqual(track["thumbnail_url"], "https://img/high.jpg")
        self.assertEqual(len(result["artists"]), 1)
        self.assertEqual(result["artists"][0]["id"], "UC111")

    async def test_resolve_artist_branches(self) -> None:
        client = MagicMock()
        service = YTMusicService(client=client)

        # 1. Direct artist_id
        self.assertEqual(await service.resolve_artist(artist_id="UC_DIRECT"), "UC_DIRECT")

        # 2. Via video_id -> get_watch_playlist
        client.get_watch_playlist.return_value = {
            "tracks": [{"artists": [{"name": "Band", "id": "UC_WATCH"}]}]
        }
        self.assertEqual(await service.resolve_artist(video_id="vid1"), "UC_WATCH")

        # 3. Via channel_id -> get_artist
        client.get_artist.return_value = {"songs": {"results": [{"videoId": "v"}]}}
        self.assertEqual(await service.resolve_artist(channel_id="UC_CHAN"), "UC_CHAN")

        # 4. Via cleaned uploader (" - Topic") -> search
        client.search.return_value = [{"browseId": "UC_TOPIC"}]
        resolved = await service.resolve_artist(uploader="Grazhdanskaya Oborona - Topic")
        self.assertEqual(resolved, "UC_TOPIC")
        client.search.assert_called_with("Grazhdanskaya Oborona", filter="artists", limit=3)

        # 5. Not found
        client.search.return_value = []
        self.assertIsNone(await service.resolve_artist(title="Unknown Song"))

    async def test_get_artist_page_uses_playlist_and_caches(self) -> None:
        client = MagicMock()
        client.get_artist.return_value = {
            "name": "Artist Name",
            "subscribers": "500K",
            "thumbnails": [{"url": "https://img/a.jpg"}],
            "songs": {"browseId": "VL_SONGS"},
            "albums": {
                "results": [
                    {"browseId": "MPREb_old", "title": "Old Album", "year": "2010", "thumbnails": [{"url": "https://img/old.jpg"}]},
                    {"browseId": "MPREb_none", "title": "No Year Album", "year": None, "thumbnails": []},
                    {"browseId": "MPREb_new", "title": "New Album", "year": "2024", "thumbnails": [{"url": "https://img/new.jpg"}]},
                ]
            },
            "singles": {
                "results": [
                    {"browseId": "MPREb_s1", "title": "Single 2018", "year": "2018", "thumbnails": []},
                    {"browseId": "MPREb_s2", "title": "Single 2023", "year": "2023", "thumbnails": [{"url": "https://img/sng.jpg"}]},
                ]
            },
        }
        client.get_playlist.return_value = {
            "tracks": [
                {
                    "videoId": f"v{i}",
                    "title": f"Song {i}",
                    "duration_seconds": 180,
                    "artists": [{"name": "Artist Name", "id": "UC_ART"}],
                }
                for i in range(30)
            ]
        }
        service = YTMusicService(client=client)

        page1 = await service.get_artist_page("UC_ART")
        page2 = await service.get_artist_page("UC_ART")

        self.assertEqual(client.get_artist.call_count, 1)
        self.assertEqual(client.get_playlist.call_count, 1)
        self.assertEqual(len(page1["top_songs"]), 25)
        self.assertEqual([a["title"] for a in page1["albums"]], ["New Album", "Old Album", "No Year Album"])
        self.assertEqual(page1["albums"][0]["type"], "album")
        self.assertEqual([s["title"] for s in page1["singles"]], ["Single 2023", "Single 2018"])
        self.assertEqual(page1["singles"][0]["type"], "single")
        self.assertEqual(page1, page2)

    async def test_get_album_tracks_fills_album_fallbacks(self) -> None:
        client = MagicMock()
        client.get_album.return_value = {
            "title": "Best Album",
            "year": "1989",
            "artists": [{"name": "Artist Name", "id": "UC_ART"}],
            "thumbnails": [{"url": "https://img/album.jpg"}],
            "tracks": [
                {"videoId": "v1", "title": "Track 1", "duration": "2:30"},
                {"title": "Unavailable Track"},
            ],
        }
        service = YTMusicService(client=client)

        album = await service.get_album_tracks("MPREb_1")

        self.assertEqual(album["title"], "Best Album")
        self.assertEqual(len(album["tracks"]), 1)
        self.assertEqual(album["tracks"][0]["thumbnail_url"], "https://img/album.jpg")
        self.assertEqual(album["tracks"][0]["artist"], "Artist Name")
        self.assertEqual(album["tracks"][0]["duration"], 150)


if __name__ == "__main__":
    unittest.main()
