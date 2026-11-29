import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from loogika.cogs.music import MusicCog
from loogika.music.models import Track


class MusicCogTests(unittest.IsolatedAsyncioTestCase):
    def _make_cog(self) -> tuple[MusicCog, MagicMock, MagicMock]:
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()

        bot = MagicMock()
        bot.user = SimpleNamespace(id=999)
        bot.players = MagicMock()
        bot.players.remove = AsyncMock(return_value=True)
        bot.players.find = MagicMock(return_value=None)
        bot.get_channel = MagicMock(return_value=channel)

        cog = MusicCog(bot)
        return cog, bot, channel

    async def test_on_voice_state_update_cleans_up_without_disconnect_when_kicked(self) -> None:
        cog, bot, _channel = self._make_cog()
        cog._guild_channels[1] = 100

        member = SimpleNamespace(id=999, bot=True, guild=SimpleNamespace(id=1, voice_client=None))
        before = SimpleNamespace(channel=SimpleNamespace(id=10))
        after = SimpleNamespace(channel=None)

        await cog.on_voice_state_update(member, before, after)  # type: ignore[arg-type]

        bot.players.remove.assert_awaited_once_with(1, disconnect_voice=False)
        self.assertNotIn(1, cog._guild_channels)

    async def test_auto_disconnects_when_voice_channel_becomes_empty(self) -> None:
        cog, bot, channel = self._make_cog()
        cog._guild_channels[1] = 100

        bot_member = SimpleNamespace(id=999, bot=True)
        voice_channel = SimpleNamespace(id=10, members=[bot_member])
        voice_client = SimpleNamespace(channel=voice_channel)
        guild = SimpleNamespace(id=1, voice_client=voice_client)
        bot.get_guild = MagicMock(return_value=guild)

        human_member = SimpleNamespace(id=42, bot=False, guild=guild)
        before = SimpleNamespace(channel=voice_channel)
        after = SimpleNamespace(channel=None)

        with patch("loogika.cogs.music.EMPTY_CHANNEL_TIMEOUT_SECONDS", 0.02):
            await cog.on_voice_state_update(human_member, before, after)  # type: ignore[arg-type]
            await asyncio.sleep(0.06)

        bot.players.remove.assert_awaited_once_with(1, disconnect_voice=True)
        channel.send.assert_awaited_once_with("Left the voice channel because everyone left.")

    async def test_empty_channel_timer_is_cancelled_when_user_rejoins(self) -> None:
        cog, bot, _channel = self._make_cog()
        cog._guild_channels[1] = 100

        bot_member = SimpleNamespace(id=999, bot=True)
        human_member = SimpleNamespace(id=42, bot=False)
        voice_channel = SimpleNamespace(id=10, members=[bot_member])
        voice_client = SimpleNamespace(channel=voice_channel)
        guild = SimpleNamespace(id=1, voice_client=voice_client)
        human_member.guild = guild  # type: ignore[attr-defined]
        bot.get_guild = MagicMock(return_value=guild)

        with patch("loogika.cogs.music.EMPTY_CHANNEL_TIMEOUT_SECONDS", 0.05):
            await cog.on_voice_state_update(
                human_member,  # type: ignore[arg-type]
                SimpleNamespace(channel=voice_channel),  # type: ignore[arg-type]
                SimpleNamespace(channel=None),  # type: ignore[arg-type]
            )
            voice_channel.members.append(human_member)
            await cog.on_voice_state_update(
                human_member,  # type: ignore[arg-type]
                SimpleNamespace(channel=None),  # type: ignore[arg-type]
                SimpleNamespace(channel=voice_channel),  # type: ignore[arg-type]
            )
            await asyncio.sleep(0.08)

        bot.players.remove.assert_not_awaited()

    async def test_auto_disconnects_when_idle_after_track_finishes(self) -> None:
        cog, bot, channel = self._make_cog()
        cog._guild_channels[1] = 100
        idle_player = SimpleNamespace(
            current_track=None,
            queue_snapshot=lambda: (),
            is_paused=lambda: False,
        )
        bot.players.find = MagicMock(return_value=idle_player)
        track = Track(title="Song", webpage_url="https://example.com", requested_by="Alice")

        with patch("loogika.cogs.music.IDLE_TIMEOUT_SECONDS", 0.02):
            await cog._on_track_finished(1, track, False)
            await asyncio.sleep(0.06)

        bot.players.remove.assert_awaited_once_with(1, disconnect_voice=True)
        channel.send.assert_awaited_once_with("Left the voice channel due to inactivity.")


if __name__ == "__main__":
    unittest.main()
