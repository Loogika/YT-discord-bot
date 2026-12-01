import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp.test_utils import TestClient, TestServer

from loogika.config import Settings
from loogika.music.manager import PlayerManager
from loogika.music.models import Track
from loogika.web.auth import SESSION_COOKIE_NAME, sign_token, verify_token
from loogika.web.server import WebServer


class FakeWebExtractor:
    async def search_tracks(
        self,
        query: str,
        requested_by: str,
        limit: int = 10,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[Track, ...]:
        return (
            Track(
                title=f"Result for {query}",
                webpage_url="https://www.youtube.com/watch?v=abc",
                requested_by=requested_by,
                requested_by_id=requested_by_id,
                duration=120,
            ),
        )

    async def find_track(
        self,
        query: str,
        requested_by: str,
        *,
        requested_by_id: int | None = None,
    ) -> Track:
        return Track(
            title="Direct Track",
            webpage_url=query,
            requested_by=requested_by,
            requested_by_id=requested_by_id,
            duration=180,
        )

    async def fetch_channel_tracks(
        self,
        channel_url: str,
        requested_by: str,
        limit: int = 25,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[str, tuple[Track, ...]]:
        return (
            "Test Artist",
            (
                Track(
                    title="Artist Song 1",
                    webpage_url="https://www.youtube.com/watch?v=art1",
                    requested_by=requested_by,
                    requested_by_id=requested_by_id,
                    duration=210,
                    uploader="Test Artist",
                    thumbnail_url="https://i.ytimg.com/vi/art1/hqdefault.jpg",
                    channel_url=channel_url,
                ),
            ),
        )

    async def search_soundcloud(
        self,
        query: str,
        requested_by: str = "",
        limit: int = 10,
        *,
        requested_by_id: int | None = None,
    ) -> list[Track]:
        return [
            Track(
                title=f"SC {query}",
                webpage_url="https://soundcloud.com/sc-artist/song",
                requested_by=requested_by,
                requested_by_id=requested_by_id,
                duration=195,
                uploader="SC Artist",
                artist="SC Artist",
                channel_url="https://soundcloud.com/sc-artist",
                thumbnail_url="https://i1.sndcdn.com/art.jpg",
                is_preview=True,
            )
        ]

    async def fetch_soundcloud_artist(
        self,
        channel_url: str,
        requested_by: str = "",
        limit: int = 20,
        *,
        requested_by_id: int | None = None,
    ) -> tuple[str, list[Track], list[dict[str, object]]]:
        return (
            "SC Artist",
            [
                Track(
                    title="SC Artist Track",
                    webpage_url="https://soundcloud.com/sc-artist/track-1",
                    requested_by=requested_by,
                    requested_by_id=requested_by_id,
                    duration=160,
                    uploader="SC Artist",
                    artist="SC Artist",
                    channel_url=channel_url,
                )
            ],
            [{"browse_id": "scset_aHR0cHM6Ly9zb3VuZGNsb3VkLmNvbS9zYy1hcnRpc3Qvc2V0cy9hbGI", "title": "SC Set", "year": None, "thumbnail_url": None, "type": "album"}],
        )


class WebServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.secret = "test-session-secret"
        self.public_url = "https://music.loogika.ru"
        self.settings = Settings(
            token="bot-token",
            guild_id=1,
            web_enabled=True,
            web_public_url=self.public_url,
            discord_client_id="client-id",
            discord_client_secret="client-secret",
            web_session_secret=self.secret,
        )
        self.voice_channel = SimpleNamespace(id=10, name="Music", members=[])
        self.user_voice = SimpleNamespace(channel=self.voice_channel)
        self.member = SimpleNamespace(id=42, voice=self.user_voice)
        self.voice_channel.members = [self.member]

        self.voice_client = MagicMock()
        self.voice_client.is_connected = MagicMock(return_value=True)
        self.voice_client.is_playing = MagicMock(return_value=True)
        self.voice_client.is_paused = MagicMock(return_value=False)
        self.voice_client.disconnect = AsyncMock()
        self.voice_client.channel = self.voice_channel

        self.guild = MagicMock()
        self.guild.id = 1
        self.guild.name = "Test Guild"
        self.guild.voice_client = self.voice_client
        self.guild.voice_channels = [self.voice_channel]
        self.guild.get_member = MagicMock(return_value=self.member)

        self.bot = MagicMock()
        self.bot.settings = self.settings
        self.bot.players = PlayerManager(FakeWebExtractor())  # type: ignore[arg-type]
        self.bot.get_guild = MagicMock(return_value=self.guild)
        self.bot.guilds = [self.guild]
        self.bot.get_cog = MagicMock(return_value=None)

        self.ytmusic = MagicMock()
        self.ytmusic.search_music = AsyncMock(
            return_value={
                "source": "ytmusic",
                "tracks": [
                    {
                        "title": "YTM Song",
                        "webpage_url": "https://www.youtube.com/watch?v=ytm1",
                        "video_id": "ytm1",
                        "duration": 200,
                        "artist": "YTM Artist",
                        "artist_id": "UC_YTM",
                        "uploader": "YTM Artist",
                        "channel_id": "UC_YTM",
                        "channel_url": "https://music.youtube.com/channel/UC_YTM",
                        "thumbnail_url": "https://img/ytm.jpg",
                    }
                ],
                "artists": [{"id": "UC_YTM", "name": "YTM Artist", "subscribers": "100K", "thumbnail_url": None}],
            }
        )
        self.ytmusic.resolve_artist = AsyncMock(return_value="UC_YTM")
        self.ytmusic.get_artist_page = AsyncMock(
            return_value={
                "source": "ytmusic",
                "artist": {"id": "UC_YTM", "name": "YTM Artist", "thumbnail_url": None, "subscribers": "100K"},
                "top_songs": [],
                "albums": [],
                "singles": [],
            }
        )
        self.ytmusic.get_album_tracks = AsyncMock(
            return_value={
                "browse_id": "MPREb_1",
                "title": "YTM Album",
                "year": "2024",
                "artist": "YTM Artist",
                "artist_id": "UC_YTM",
                "thumbnail_url": None,
                "tracks": [],
            }
        )

        self.web_server = WebServer(self.bot, ytmusic=self.ytmusic)
        self._unsubscribe = self.bot.players.subscribe(self.web_server._on_state_changed)
        self.client = TestClient(TestServer(self.web_server.app))
        await self.client.start_server()

    async def asyncTearDown(self) -> None:
        self._unsubscribe()
        await self.client.close()
        await self.bot.players.close()

    def _auth_cookies(self, user_id: int = 42) -> dict[str, str]:
        token = sign_token(
            {"uid": str(user_id), "username": "alice", "global_name": "Alice", "avatar": None},
            self.secret,
            ttl_seconds=3600,
        )
        return {SESSION_COOKIE_NAME: token}

    def test_hmac_token_validation(self) -> None:
        token = sign_token({"uid": "42"}, self.secret, ttl_seconds=60)
        self.assertEqual(verify_token(token, self.secret)["uid"], "42")  # type: ignore[index]

        tampered = token[:-4] + "aaaa"
        self.assertIsNone(verify_token(tampered, self.secret))

        expired = sign_token({"uid": "42"}, self.secret, ttl_seconds=-10)
        self.assertIsNone(verify_token(expired, self.secret))

    async def test_requires_auth_and_valid_origin(self) -> None:
        resp = await self.client.get("/api/state")
        self.assertEqual(resp.status, 401)

        resp_bad_origin = await self.client.post(
            "/api/player/skip",
            cookies=self._auth_cookies(),
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(resp_bad_origin.status, 403)

    async def test_denies_control_outside_voice_channel(self) -> None:
        self.member.voice = None
        self.voice_channel.members = []

        resp = await self.client.post(
            "/api/player/skip",
            cookies=self._auth_cookies(),
            headers={"Origin": self.public_url},
        )
        self.assertEqual(resp.status, 403)

    async def test_queue_crud_effect_and_skip(self) -> None:
        player = self.bot.players.get(1)
        player.bind_voice_client(self.voice_client)

        headers = {"Origin": self.public_url}
        cookies = self._auth_cookies()

        # Keep _play pending so track 1 stays current while tracks 2 and 3 remain queued
        async def hold_play(_track: Track) -> None:
            await asyncio.sleep(10)

        with patch.object(player, "_play", new=hold_play):
            resp_add1 = await self.client.post(
                "/api/queue/add",
                json={"url": "https://www.youtube.com/watch?v=1"},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_add1.status, 200)

            resp_add2 = await self.client.post(
                "/api/queue/add",
                json={"url": "https://www.youtube.com/watch?v=2"},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_add2.status, 200)
            t2_id = (await resp_add2.json())["track"]["queue_id"]

            resp_add3 = await self.client.post(
                "/api/queue/add",
                json={"url": "https://www.youtube.com/watch?v=3"},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_add3.status, 200)
            t3_id = (await resp_add3.json())["track"]["queue_id"]

            resp_reorder = await self.client.patch(
                "/api/queue/reorder",
                json={"ordered_ids": [t3_id, t2_id]},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_reorder.status, 200)
            reordered_queue = (await resp_reorder.json())["state"]["queue"]
            self.assertEqual([t["queue_id"] for t in reordered_queue], [t3_id, t2_id])

            resp_del = await self.client.delete(
                f"/api/queue/{t3_id}",
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_del.status, 200)

            resp_eff = await self.client.post(
                "/api/player/effect",
                json={"effect": "radio"},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_eff.status, 200)
            self.assertEqual((await resp_eff.json())["effect"], "radio")

            resp_skip = await self.client.post(
                "/api/player/skip",
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_skip.status, 200)

    async def test_websocket_receives_snapshot_and_updates(self) -> None:
        player = self.bot.players.get(1)
        cookies = self._auth_cookies()
        cookie_header = f"{SESSION_COOKIE_NAME}={cookies[SESSION_COOKIE_NAME]}"
        async with self.client.ws_connect("/ws", headers={"Cookie": cookie_header}) as ws:
            snapshot = await ws.receive_json()
            self.assertEqual(snapshot["type"], "state_snapshot")

            await self.client.post(
                "/api/player/effect",
                json={"effect": "phone"},
                cookies=cookies,
                headers={"Origin": self.public_url},
            )
            update = await ws.receive_json(timeout=2)
            self.assertEqual(update["type"], "state_update")
            self.assertEqual(update["state"]["effect"], "phone")
        self.assertEqual(player.audio_effect.name, "phone")

    async def test_channel_endpoint_returns_artist_tracks(self) -> None:
        cookies = self._auth_cookies()
        resp_missing = await self.client.get("/api/channel", cookies=cookies)
        self.assertEqual(resp_missing.status, 400)

        resp = await self.client.get(
            "/api/channel?url=https://www.youtube.com/@artist",
            cookies=cookies,
        )
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertEqual(data["channel_title"], "Test Artist")
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["thumbnail_url"], "https://i.ytimg.com/vi/art1/hqdefault.jpg")

    async def test_search_sources_ytmusic_and_youtube(self) -> None:
        cookies = self._auth_cookies()
        headers = {"Origin": self.public_url}

        resp_ytm = await self.client.post(
            "/api/search",
            json={"query": "test", "source": "ytmusic"},
            cookies=cookies,
            headers=headers,
        )
        self.assertEqual(resp_ytm.status, 200)
        data_ytm = await resp_ytm.json()
        self.assertEqual(data_ytm["source"], "ytmusic")
        self.assertEqual(len(data_ytm["results"]), 1)
        self.assertEqual(len(data_ytm["artists"]), 1)

        # Reset cooldown for same user in test
        self.web_server._search_timestamps.clear()
        resp_yt = await self.client.post(
            "/api/search",
            json={"query": "test", "source": "youtube"},
            cookies=cookies,
            headers=headers,
        )
        self.assertEqual(resp_yt.status, 200)
        data_yt = await resp_yt.json()
        self.assertEqual(data_yt["source"], "youtube")
        self.assertEqual(data_yt["artists"], [])

    async def test_artist_and_album_endpoints_with_fallback(self) -> None:
        cookies = self._auth_cookies()

        resp_ytm = await self.client.get("/api/artist?artist_id=UC_YTM", cookies=cookies)
        self.assertEqual(resp_ytm.status, 200)
        self.assertEqual((await resp_ytm.json())["source"], "ytmusic")

        self.ytmusic.resolve_artist.return_value = None
        resp_fb = await self.client.get(
            "/api/artist?channel_url=https://www.youtube.com/@artist&uploader=Fallback",
            cookies=cookies,
        )
        self.assertEqual(resp_fb.status, 200)
        fb_data = await resp_fb.json()
        self.assertEqual(fb_data["source"], "youtube_channel")
        self.assertEqual(len(fb_data["top_songs"]), 1)

        resp_album = await self.client.get("/api/album/MPREb_1", cookies=cookies)
        self.assertEqual(resp_album.status, 200)
        self.assertEqual((await resp_album.json())["title"], "YTM Album")

    async def test_queue_add_batch_validation_and_success(self) -> None:
        player = self.bot.players.get(1)
        player.bind_voice_client(self.voice_client)
        cookies = self._auth_cookies()
        headers = {"Origin": self.public_url}

        async def hold_play(_track: object) -> None:
            await asyncio.sleep(10)

        with patch.object(player, "_play", new=hold_play):
            resp_too_many = await self.client.post(
                "/api/queue/add-batch",
                json={"tracks": [{"title": f"T{i}", "webpage_url": f"https://example.com/{i}"} for i in range(51)]},
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_too_many.status, 400)

            resp_ok = await self.client.post(
                "/api/queue/add-batch",
                json={
                    "tracks": [
                        {"title": "T1", "webpage_url": "https://example.com/1", "artist": "A1"},
                        {"title": "T2", "webpage_url": "https://example.com/2", "artist": "A2"},
                    ]
                },
                cookies=cookies,
                headers=headers,
            )
            self.assertEqual(resp_ok.status, 200)
            self.assertEqual((await resp_ok.json())["added"], 2)

        self.member.voice = None
        self.voice_channel.members = []
        resp_no_voice = await self.client.post(
            "/api/queue/add-batch",
            json={"tracks": [{"title": "T1", "webpage_url": "https://example.com/1"}]},
            cookies=cookies,
            headers=headers,
        )
        self.assertEqual(resp_no_voice.status, 403)

    async def test_soundcloud_search_and_artist_endpoint(self) -> None:
        cookies = self._auth_cookies()
        headers = {"Origin": self.public_url}

        resp_sc = await self.client.post(
            "/api/search",
            json={"query": "lofi", "source": "soundcloud"},
            cookies=cookies,
            headers=headers,
        )
        self.assertEqual(resp_sc.status, 200)
        sc_data = await resp_sc.json()
        self.assertEqual(sc_data["source"], "soundcloud")
        self.assertEqual(sc_data["artists"], [])
        self.assertEqual(sc_data["results"][0]["title"], "SC lofi")
        self.assertTrue(sc_data["results"][0]["is_preview"])
        self.assertEqual(sc_data["results"][0]["source"], "soundcloud")

        resp_artist = await self.client.get(
            "/api/artist?channel_url=https://soundcloud.com/sc-artist",
            cookies=cookies,
        )
        self.assertEqual(resp_artist.status, 200)
        artist_data = await resp_artist.json()
        self.assertEqual(artist_data["source"], "soundcloud")
        self.assertEqual(artist_data["artist"]["name"], "SC Artist")
        self.assertEqual(len(artist_data["top_songs"]), 1)


if __name__ == "__main__":
    unittest.main()
