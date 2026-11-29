import asyncio
import shlex
import unittest
from unittest.mock import patch

from loogika.music.manager import PlayerManager
from loogika.music.models import Stream, Track
from loogika.music.player import (
    GuildPlayer,
    StartupTrackingSource,
    build_ffmpeg_before_options,
)


class FakeExtractor:
    def __init__(self) -> None:
        self.resolve_started = asyncio.Event()
        self.allow_resolve = asyncio.Event()
        self.strategies: list[str] = []

    async def find_track(
        self,
        query: str,
        requested_by: str,
        *,
        requested_by_id: int | None = None,
    ) -> Track:
        return Track(
            title=query,
            webpage_url=query,
            requested_by=requested_by,
            requested_by_id=requested_by_id,
        )

    async def resolve_stream(self, track: Track, strategy: str = "opus") -> Stream:
        self.strategies.append(strategy)
        self.resolve_started.set()
        await self.allow_resolve.wait()
        return Stream(
            url="stream-url",
            strategy=strategy,
            format_id="251" if strategy == "opus" else "140",
            protocol="https",
            audio_codec="opus" if strategy == "opus" else "mp4a.40.2",
            host="example.googlevideo.com",
        )


class FakeVoiceClient:
    def __init__(self) -> None:
        self.play_calls = 0
        self.play_started = asyncio.Event()
        self.playing = False
        self.disconnect_calls = 0

    def is_connected(self) -> bool:
        return True

    def is_playing(self) -> bool:
        return self.playing

    def is_paused(self) -> bool:
        return False

    def stop(self) -> None:
        self.playing = False

    def play(self, source: object, **kwargs: object) -> None:
        self.play_calls += 1
        self.playing = True
        self.play_started.set()

    async def disconnect(self, *, force: bool = False) -> None:
        self.disconnect_calls += 1


class FakeSource:
    def __init__(self, frame: bytes = b"") -> None:
        self.cleaned_up = False
        self.cleanup_calls = 0
        self.frame = frame

    def read(self) -> bytes:
        return self.frame

    def is_opus(self) -> bool:
        return False

    def cleanup(self) -> None:
        self.cleaned_up = True
        self.cleanup_calls += 1


class GuildPlayerTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_during_resolution_prevents_playback(self) -> None:
        extractor = FakeExtractor()
        voice_client = FakeVoiceClient()
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        await player.enqueue("track", "user")
        await extractor.resolve_started.wait()

        self.assertTrue(player.stop())
        extractor.allow_resolve.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)

        self.assertEqual(voice_client.play_calls, 0)
        self.assertIsNone(player.current_track)
        await player.close()

    async def test_skip_cleans_up_blocked_ffmpeg_source(self) -> None:
        extractor = FakeExtractor()
        extractor.allow_resolve.set()
        voice_client = FakeVoiceClient()
        source = FakeSource()
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        with patch("loogika.music.player.discord.FFmpegPCMAudio", return_value=source):
            await player.enqueue("track", "user")
            await voice_client.play_started.wait()

            self.assertEqual(player.playback_state, "playing")
            self.assertTrue(player.skip())
            await asyncio.sleep(0.2)

        self.assertTrue(source.cleaned_up)
        self.assertFalse(voice_client.playing)
        self.assertIsNone(player.current_track)
        self.assertEqual(player.playback_state, "idle")
        await player.close()

    async def test_retries_when_ffmpeg_produces_no_audio_frames(self) -> None:
        extractor = FakeExtractor()
        extractor.allow_resolve.set()
        voice_client = FakeVoiceClient()
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        with (
            patch(
                "loogika.music.player.discord.FFmpegPCMAudio",
                side_effect=(FakeSource(), FakeSource()),
            ),
            patch("loogika.music.player.PLAYBACK_STARTUP_TIMEOUT_SECONDS", 0.01),
        ):
            await player.enqueue("track", "user")
            await asyncio.sleep(0.25)

        self.assertEqual(voice_client.play_calls, 2)
        self.assertEqual(extractor.strategies, ["opus", "m4a"])
        self.assertIsNone(player.current_track)
        self.assertEqual(player.playback_state, "idle")
        await player.close()

    async def test_manager_returns_one_player_per_guild(self) -> None:
        manager = PlayerManager(FakeExtractor())  # type: ignore[arg-type]

        self.assertIs(manager.get(1), manager.get(1))
        self.assertIsNot(manager.get(1), manager.get(2))

        await manager.close()

    async def test_startup_tracking_source_cleanup_is_idempotent(self) -> None:
        inner = FakeSource()
        wrapped = StartupTrackingSource(inner)  # type: ignore[arg-type]

        wrapped.cleanup()
        wrapped.cleanup()

        self.assertEqual(inner.cleanup_calls, 1)

    async def test_track_callbacks_fire_on_playback_start_and_skip(self) -> None:
        extractor = FakeExtractor()
        extractor.allow_resolve.set()
        voice_client = FakeVoiceClient()
        source = FakeSource(frame=b"pcm-data")
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        started_tracks: list[str] = []
        finished_events: list[tuple[str, bool]] = []

        async def on_started(track: Track, _effect: object) -> None:
            started_tracks.append(track.title)

        async def on_finished(track: Track, was_skipped: bool) -> None:
            finished_events.append((track.title, was_skipped))

        player.set_callbacks(on_track_started=on_started, on_track_finished=on_finished)

        with patch("loogika.music.player.discord.FFmpegPCMAudio", return_value=source):
            await player.enqueue("track-1", "alice", requested_by_id=42)
            await voice_client.play_started.wait()
            # Simulate audio frame read so startup completes and on_started fires.
            assert player._active_source is not None
            player._active_source.read()
            await asyncio.sleep(0.15)

            self.assertEqual(started_tracks, ["track-1"])
            self.assertTrue(player.skip())
            await asyncio.sleep(0.05)

        self.assertEqual(finished_events, [("track-1", True)])
        await player.close()

    def test_build_ffmpeg_before_options_includes_http_headers(self) -> None:
        result = build_ffmpeg_before_options(
            "-reconnect 1",
            (("User-Agent", "Mozilla/5.0"), ("Accept", "*/*")),
            seek_seconds=42.7,
        )
        tokens = shlex.split(result)

        self.assertEqual(
            tokens,
            [
                "-reconnect",
                "1",
                "-ss",
                "42",
                "-user_agent",
                "Mozilla/5.0",
                "-headers",
                "Accept: */*\r\n",
            ],
        )

    async def test_midstream_error_recovers_with_fresh_stream_and_seek(self) -> None:
        extractor = FakeExtractor()
        extractor.allow_resolve.set()
        voice_client = FakeVoiceClient()
        source1 = FakeSource(frame=b"pcm-data")
        source2 = FakeSource(frame=b"pcm-data")
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        started_count = 0

        async def on_started(_track: Track, _effect: object) -> None:
            nonlocal started_count
            started_count += 1

        player.set_callbacks(on_track_started=on_started)
        after_callbacks: list[object] = []

        def capture_play(source: object, **kwargs: object) -> None:
            voice_client.play_calls += 1
            voice_client.playing = True
            after_callbacks.append(kwargs["after"])
            voice_client.play_started.set()

        voice_client.play = capture_play  # type: ignore[method-assign]

        with patch(
            "loogika.music.player.discord.FFmpegPCMAudio",
            side_effect=(source1, source2),
        ) as ffmpeg_mock:
            await player.enqueue("track-1", "alice")
            await voice_client.play_started.wait()
            assert player._active_source is not None
            for _ in range(100):  # 2.0s of audio
                player._active_source.read()
            await asyncio.sleep(0.15)
            voice_client.play_started.clear()

            # Simulate z4 mid-stream failure on attempt 1
            after_callbacks[0](RuntimeError("403 Forbidden"))  # type: ignore[operator]
            await voice_client.play_started.wait()
            assert player._active_source is not None
            player._active_source.read()
            await asyncio.sleep(0.15)

            # Normal completion on recovery attempt
            after_callbacks[1](None)  # type: ignore[operator]
            await asyncio.sleep(0.05)

        self.assertEqual(voice_client.play_calls, 2)
        self.assertEqual(started_count, 1)
        second_before = ffmpeg_mock.call_args_list[1].kwargs["before_options"]
        self.assertIn("-ss 2", second_before)
        await player.close()

    async def test_close_skips_voice_disconnect_when_disabled(self) -> None:
        extractor = FakeExtractor()
        voice_client = FakeVoiceClient()
        player = GuildPlayer(1, extractor)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        connected = await player.close(disconnect_voice=False)

        self.assertTrue(connected)
        self.assertEqual(voice_client.disconnect_calls, 0)

    async def test_queue_edit_methods_and_state_callback(self) -> None:
        extractor = FakeExtractor()
        extractor.allow_resolve.set()
        voice_client = FakeVoiceClient()
        state_events: list[int] = []

        async def on_state(guild_id: int) -> None:
            state_events.append(guild_id)

        player = GuildPlayer(1, extractor, on_state_changed=on_state)  # type: ignore[arg-type]
        player.bind_voice_client(voice_client)  # type: ignore[arg-type]

        t1 = Track(title="First", webpage_url="https://example.com/1", requested_by="alice")
        t2 = Track(title="Second", webpage_url="https://example.com/2", requested_by="alice")
        t3 = Track(title="Third", webpage_url="https://example.com/3", requested_by="alice")

        # Keep first track resolving so t2, t3 stay in queue.
        extractor.allow_resolve.clear()
        with patch("loogika.music.player.discord.FFmpegPCMAudio", return_value=FakeSource()):
            player.enqueue_track(t1)
            await extractor.resolve_started.wait()
            player.enqueue_track(t2)
            player.enqueue_track(t3)

            # move_track
            self.assertTrue(player.move_track(t3.queue_id, 0))
            self.assertEqual([t.queue_id for t in player.queue_snapshot()], [t3.queue_id, t2.queue_id])
            self.assertFalse(player.move_track("missing", 0))
            self.assertFalse(player.move_track(t3.queue_id, 99))

            # reorder_queue ignores stale IDs and preserves newly added tracks
            t4 = Track(title="Fourth", webpage_url="https://example.com/4", requested_by="alice")
            player.enqueue_track(t4)
            self.assertTrue(player.reorder_queue(["stale-id", t2.queue_id, t3.queue_id]))
            self.assertEqual(
                [t.queue_id for t in player.queue_snapshot()],
                [t2.queue_id, t3.queue_id, t4.queue_id],
            )

            # remove_track
            self.assertIsNone(player.remove_track("missing"))
            removed = player.remove_track(t3.queue_id)
            self.assertIsNotNone(removed)
            self.assertEqual(removed.queue_id, t3.queue_id)  # type: ignore[union-attr]

            # clear_queue keeps current_track intact
            cleared = player.clear_queue()
            self.assertEqual(cleared, 2)
            self.assertEqual(player.queue_snapshot(), ())
            self.assertIsNotNone(player.current_track)

            await asyncio.sleep(0)
            self.assertGreater(len(state_events), 0)

            state = player.get_state()
            self.assertEqual(state["status"], "loading")
            self.assertEqual(state["current_track"]["queue_id"], t1.queue_id)

        extractor.allow_resolve.set()
        await player.close()


if __name__ == "__main__":
    unittest.main()
