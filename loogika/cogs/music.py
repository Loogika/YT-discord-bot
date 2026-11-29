import asyncio
import logging
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from loogika.cogs.music_search import TrackSearchView, build_search_embed
from loogika.cogs.music_ui import (
    NowPlayingView,
    build_now_playing_embed,
    format_requester,
)
from loogika.music.effects import AUDIO_EFFECTS, AudioEffect, get_audio_effect
from loogika.music.models import Track
from loogika.music.player import GuildPlayer

if TYPE_CHECKING:
    from loogika.bot import LoogikaBot


logger = logging.getLogger(__name__)

EMPTY_CHANNEL_TIMEOUT_SECONDS = 30
IDLE_TIMEOUT_SECONDS = 180

EFFECT_CHOICES = [
    app_commands.Choice(name=key.capitalize() if key != "crushed" else "Crushed MP3", value=key)
    for key in AUDIO_EFFECTS
]


class MusicCog(commands.Cog):
    def __init__(self, bot: "LoogikaBot") -> None:
        self.bot = bot
        self._guild_channels: dict[int, int] = {}
        self._now_playing_views: dict[int, NowPlayingView] = {}
        self._idle_tasks: dict[int, asyncio.Task[None]] = {}
        self._empty_channel_tasks: dict[int, asyncio.Task[None]] = {}

    async def cog_unload(self) -> None:
        for task in (*self._idle_tasks.values(), *self._empty_channel_tasks.values()):
            task.cancel()
        self._idle_tasks.clear()
        self._empty_channel_tasks.clear()

    @staticmethod
    def _cancel_timer(tasks: dict[int, asyncio.Task[None]], guild_id: int) -> None:
        task = tasks.pop(guild_id, None)
        if task is not None and not task.done():
            task.cancel()

    def _schedule_idle_disconnect(self, guild_id: int) -> None:
        self._cancel_timer(self._idle_tasks, guild_id)

        async def _wait_and_leave() -> None:
            try:
                await asyncio.sleep(IDLE_TIMEOUT_SECONDS)
                player = self.bot.players.find(guild_id)
                if (
                    player is None
                    or player.current_track is not None
                    or player.queue_snapshot()
                    or player.is_paused()
                ):
                    return
                logger.info(
                    "Auto-disconnecting due to inactivity",
                    extra={"event": "voice.auto_leave.idle", "guild_id": guild_id},
                )
                await self._disconnect_and_cleanup(
                    guild_id,
                    notify_message="Left the voice channel due to inactivity.",
                )
            except asyncio.CancelledError:
                return
            finally:
                if self._idle_tasks.get(guild_id) is asyncio.current_task():
                    self._idle_tasks.pop(guild_id, None)

        self._idle_tasks[guild_id] = asyncio.create_task(
            _wait_and_leave(),
            name=f"music-idle-leave-{guild_id}",
        )

    def _schedule_empty_channel_disconnect(self, guild_id: int) -> None:
        if guild_id in self._empty_channel_tasks and not self._empty_channel_tasks[guild_id].done():
            return

        async def _wait_and_leave() -> None:
            try:
                await asyncio.sleep(EMPTY_CHANNEL_TIMEOUT_SECONDS)
                guild = self.bot.get_guild(guild_id)
                voice_client = guild.voice_client if guild else None
                channel = getattr(voice_client, "channel", None)
                if channel is not None and any(not m.bot for m in channel.members):
                    return
                logger.info(
                    "Auto-disconnecting because voice channel is empty",
                    extra={"event": "voice.auto_leave.empty", "guild_id": guild_id},
                )
                await self._disconnect_and_cleanup(
                    guild_id,
                    notify_message="Left the voice channel because everyone left.",
                )
            except asyncio.CancelledError:
                return
            finally:
                if self._empty_channel_tasks.get(guild_id) is asyncio.current_task():
                    self._empty_channel_tasks.pop(guild_id, None)

        self._empty_channel_tasks[guild_id] = asyncio.create_task(
            _wait_and_leave(),
            name=f"music-empty-leave-{guild_id}",
        )

    async def _disconnect_and_cleanup(
        self,
        guild_id: int,
        *,
        disconnect_voice: bool = True,
        notify_message: str | None = None,
    ) -> bool:
        self._cancel_timer(self._idle_tasks, guild_id)
        self._cancel_timer(self._empty_channel_tasks, guild_id)
        await self._disable_now_playing_view(guild_id)
        channel_id = self._guild_channels.pop(guild_id, None)
        disconnected = await self.bot.players.remove(
            guild_id,
            disconnect_voice=disconnect_voice,
        )
        if disconnected and notify_message and channel_id is not None:
            channel = self.bot.get_channel(channel_id)
            if isinstance(channel, discord.abc.Messageable):
                try:
                    await channel.send(notify_message)
                except discord.HTTPException:
                    pass
        return disconnected

    def _get_player(self, interaction: discord.Interaction) -> GuildPlayer | None:
        if interaction.guild is None:
            return None
        return self.bot.players.find(interaction.guild.id)

    async def _disable_now_playing_view(self, guild_id: int) -> None:
        view = self._now_playing_views.pop(guild_id, None)
        if view is not None:
            await view.disable_message()

    async def _send_now_playing(
        self,
        guild_id: int,
        track: Track,
        effect: AudioEffect,
    ) -> None:
        self._cancel_timer(self._idle_tasks, guild_id)
        await self._disable_now_playing_view(guild_id)

        channel_id = self._guild_channels.get(guild_id)
        if channel_id is None:
            return

        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            return

        async def handle_skip(interaction: discord.Interaction) -> bool:
            player = self.bot.players.find(guild_id)
            if player is None:
                return False
            skipped = player.skip()
            if skipped:
                logger.info(
                    "Track skipped via button",
                    extra={
                        "event": "playback.skipped.button",
                        "guild_id": guild_id,
                        "user_id": interaction.user.id,
                        "track_title": track.title,
                    },
                )
            return skipped

        async def handle_pause_resume(interaction: discord.Interaction) -> bool | None:
            player = self.bot.players.find(guild_id)
            if player is None or player.current_track is None:
                return None
            if player.is_paused():
                player.resume()
            else:
                player.pause()
            return player.is_paused()

        async def handle_stop(interaction: discord.Interaction) -> bool:
            player = self.bot.players.find(guild_id)
            if player is None:
                return False
            stopped = player.stop()
            if stopped:
                self._schedule_idle_disconnect(guild_id)
                logger.info(
                    "Playback stopped via button",
                    extra={
                        "event": "playback.stopped.button",
                        "guild_id": guild_id,
                        "user_id": interaction.user.id,
                    },
                )
            return stopped

        view = NowPlayingView(
            on_skip=handle_skip,
            on_pause_resume=handle_pause_resume,
            on_stop=handle_stop,
        )
        embed = build_now_playing_embed(track, effect.name)
        try:
            message = await channel.send(
                embed=embed,
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            view.message = message
            self._now_playing_views[guild_id] = view
        except discord.HTTPException:
            logger.warning(
                "Failed to send now playing message",
                extra={
                    "event": "playback.now_playing.send_failed",
                    "guild_id": guild_id,
                    "channel_id": channel_id,
                },
            )

    async def _on_track_finished(self, guild_id: int, _track: Track, _was_skipped: bool) -> None:
        await self._disable_now_playing_view(guild_id)
        player = self.bot.players.find(guild_id)
        if player is not None and player.current_track is None and not player.queue_snapshot():
            self._schedule_idle_disconnect(guild_id)

    async def _on_track_failed(self, guild_id: int, track: Track, _error: Exception) -> None:
        await self._disable_now_playing_view(guild_id)
        player = self.bot.players.find(guild_id)
        if player is not None and player.current_track is None and not player.queue_snapshot():
            self._schedule_idle_disconnect(guild_id)
        channel_id = self._guild_channels.get(guild_id)
        if channel_id is None:
            return
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            return
        try:
            await channel.send(
                f"Could not play [{track.title}]({track.webpage_url}).",
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            pass

    async def ensure_voice_channel(
        self,
        guild: discord.Guild,
        target_channel: discord.VoiceChannel | discord.StageChannel,
        *,
        text_channel_id: int | None = None,
    ) -> GuildPlayer:
        if text_channel_id is not None:
            self._guild_channels[guild.id] = text_channel_id

        voice_client = guild.voice_client
        if voice_client is None:
            started_at = time.perf_counter()
            logger.info(
                "Voice connection started",
                extra={
                    "event": "voice.connect.started",
                    "guild_id": guild.id,
                    "voice_channel_id": target_channel.id,
                },
            )
            voice_client = await target_channel.connect()
            logger.info(
                "Voice connection completed",
                extra={
                    "event": "voice.connect.completed",
                    "guild_id": guild.id,
                    "voice_channel_id": target_channel.id,
                    "duration_ms": round((time.perf_counter() - started_at) * 1000),
                },
            )
        elif voice_client.channel != target_channel:
            await voice_client.move_to(target_channel)

        guild_id = guild.id
        self._cancel_timer(self._idle_tasks, guild_id)
        self._cancel_timer(self._empty_channel_tasks, guild_id)
        player = self.bot.players.get(guild_id)
        player.set_callbacks(
            on_track_started=lambda track, effect, gid=guild_id: self._send_now_playing(
                gid, track, effect
            ),
            on_track_finished=lambda track, skipped, gid=guild_id: self._on_track_finished(
                gid, track, skipped
            ),
            on_track_failed=lambda track, exc, gid=guild_id: self._on_track_failed(
                gid, track, exc
            ),
        )
        player.bind_voice_client(voice_client)
        return player

    async def ensure_voice_for_member(
        self,
        guild: discord.Guild,
        member: discord.abc.User,
        *,
        text_channel_id: int | None = None,
    ) -> GuildPlayer:
        user_voice = getattr(member, "voice", None)
        if user_voice is None or user_voice.channel is None:
            raise RuntimeError("Join a voice channel first.")
        return await self.ensure_voice_channel(
            guild,
            user_voice.channel,
            text_channel_id=text_channel_id,
        )

    async def _connect_player(
        self,
        interaction: discord.Interaction,
    ) -> GuildPlayer | None:
        if interaction.guild is None:
            await interaction.followup.send(
                "Music commands can only be used in a server.",
                ephemeral=True,
            )
            return None

        try:
            return await self.ensure_voice_for_member(
                interaction.guild,
                interaction.user,
                text_channel_id=interaction.channel_id,
            )
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return None

    async def _enqueue_selected_track(
        self,
        interaction: discord.Interaction,
        track: Track,
    ) -> None:
        try:
            player = await self._connect_player(interaction)
            if player is None:
                return
            queued_track, tracks_ahead = player.enqueue_track(track)
        except Exception as exc:
            logger.exception(
                "Selected track enqueue failed",
                extra={
                    "event": "track.candidates.enqueue.failed",
                    "interaction_id": interaction.id,
                    "guild_id": interaction.guild_id,
                    "track_title": track.title,
                },
            )
            await interaction.followup.send(
                f"Could not queue track: {exc}",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            self._queued_track_message(queued_track, tracks_ahead),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @staticmethod
    def _queued_track_message(track: Track, tracks_ahead: int) -> str:
        requester = format_requester(track)
        if tracks_ahead:
            return f"Queued #{tracks_ahead}: [{track.title}]({track.webpage_url}) (requested by {requester})"
        return f"Starting: [{track.title}]({track.webpage_url}) (requested by {requester})"

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        guild_id = member.guild.id
        if self.bot.user is not None and member.id == self.bot.user.id:
            if before.channel is not None and after.channel is None:
                await self._disconnect_and_cleanup(guild_id, disconnect_voice=False)
            elif after.channel is not None:
                if any(not m.bot for m in after.channel.members):
                    self._cancel_timer(self._empty_channel_tasks, guild_id)
                else:
                    self._schedule_empty_channel_disconnect(guild_id)
            return

        if member.bot:
            return

        voice_client = member.guild.voice_client
        bot_channel = getattr(voice_client, "channel", None)
        if bot_channel is None:
            return

        if after.channel == bot_channel:
            self._cancel_timer(self._empty_channel_tasks, guild_id)
        elif before.channel == bot_channel:
            if not any(not m.bot for m in bot_channel.members):
                self._schedule_empty_channel_disconnect(guild_id)

    @app_commands.command(
        name="play",
        description="Play audio from a YouTube URL or search query",
    )
    @app_commands.describe(query="YouTube link or search text")
    @app_commands.guild_only()
    async def play(self, interaction: discord.Interaction, query: str) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Music commands can only be used in a server.",
                ephemeral=True,
            )
            return

        user_voice = getattr(interaction.user, "voice", None)
        if user_voice is None or user_voice.channel is None:
            await interaction.response.send_message(
                "Join a voice channel first.",
                ephemeral=True,
            )
            return

        await interaction.response.defer()
        logger.info(
            "Play command received",
            extra={
                "event": "command.play.received",
                "interaction_id": interaction.id,
                "guild_id": interaction.guild_id,
                "user_id": interaction.user.id,
                "query_type": "url" if query.startswith(("http://", "https://")) else "text",
            },
        )

        try:
            if not query.startswith(("http://", "https://")):
                tracks = await self.bot.players.extractor.search_tracks(
                    query=query,
                    requested_by=interaction.user.display_name,
                    requested_by_id=interaction.user.id,
                )
                view = TrackSearchView(
                    requester_id=interaction.user.id,
                    tracks=tracks,
                    on_select=self._enqueue_selected_track,
                )
                message = await interaction.followup.send(
                    embed=build_search_embed(query, tracks),
                    view=view,
                    wait=True,
                )
                view.message = message
                return

            player = await self._connect_player(interaction)
            if player is None:
                return
            track, tracks_ahead = await player.enqueue(
                query=query,
                requested_by=interaction.user.display_name,
                requested_by_id=interaction.user.id,
            )
        except Exception as exc:
            logger.exception(
                "Play command failed",
                extra={
                    "event": "command.play.failed",
                    "interaction_id": interaction.id,
                    "guild_id": interaction.guild_id,
                },
            )
            await interaction.followup.send(
                f"Could not load track: {exc}",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            self._queued_track_message(track, tracks_ahead),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="skip", description="Skip the current track")
    @app_commands.guild_only()
    async def skip(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        if player is None or not player.skip():
            await interaction.response.send_message(
                "Nothing is playing.",
                ephemeral=True,
            )
            return
        if interaction.guild_id is not None:
            await self._disable_now_playing_view(interaction.guild_id)
        await interaction.response.send_message("Skipped.")

    @app_commands.command(name="pause", description="Pause the current track")
    @app_commands.guild_only()
    async def pause(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        if player is None or not player.pause():
            await interaction.response.send_message(
                "Nothing is playing.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message("Paused.")

    @app_commands.command(name="resume", description="Resume the paused track")
    @app_commands.guild_only()
    async def resume(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        if player is None or not player.resume():
            await interaction.response.send_message(
                "Nothing is paused.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message("Resumed.")

    @app_commands.command(name="stop", description="Stop playback and clear the queue")
    @app_commands.guild_only()
    async def stop(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        if player is None or not player.stop():
            await interaction.response.send_message(
                "Nothing is playing or queued.",
                ephemeral=True,
            )
            return
        if interaction.guild_id is not None:
            await self._disable_now_playing_view(interaction.guild_id)
            self._schedule_idle_disconnect(interaction.guild_id)
        await interaction.response.send_message("Playback stopped and queue cleared.")

    @app_commands.command(name="effect", description="Set the audio effect for upcoming tracks")
    @app_commands.describe(preset="Audio effect preset")
    @app_commands.choices(preset=EFFECT_CHOICES)
    @app_commands.guild_only()
    async def effect(
        self,
        interaction: discord.Interaction,
        preset: app_commands.Choice[str],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Music commands can only be used in a server.",
                ephemeral=True,
            )
            return

        effect = get_audio_effect(preset.value)
        player = self.bot.players.get(interaction.guild.id)
        player.set_audio_effect(effect)
        await interaction.response.send_message(
            f"Audio effect set to **{preset.name}**. "
            "It will apply when the next track starts."
        )

    @app_commands.command(name="queue", description="Show the current music queue")
    @app_commands.guild_only()
    async def queue(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        if player is None:
            await interaction.response.send_message("The queue is empty.", ephemeral=True)
            return

        current = player.current_track
        queued = player.queue_snapshot()
        if current is None and not queued:
            await interaction.response.send_message("The queue is empty.", ephemeral=True)
            return

        lines: list[str] = []
        if current:
            lines.append(
                f"Now: [{current.title}]({current.webpage_url}) — {format_requester(current)}"
            )
        lines.extend(
            f"{index}. [{track.title}]({track.webpage_url}) — {format_requester(track)}"
            for index, track in enumerate(queued[:10], start=1)
        )
        if len(queued) > 10:
            lines.append(f"...and {len(queued) - 10} more.")

        await interaction.response.send_message(
            "\n".join(lines),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="now-playing", description="Show the current track")
    @app_commands.guild_only()
    async def now_playing(self, interaction: discord.Interaction) -> None:
        player = self._get_player(interaction)
        track = player.current_track if player else None
        if player is None or track is None:
            await interaction.response.send_message(
                "Nothing is playing.",
                ephemeral=True,
            )
            return

        if player.is_paused():
            status = "Paused"
        else:
            status = {
                "resolving": "Loading",
                "playing": "Playing",
                "idle": "Idle",
            }.get(player.playback_state, "Finishing")

        await interaction.response.send_message(
            embed=build_now_playing_embed(track, player.audio_effect.name, status=status),
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="leave", description="Leave the voice channel")
    @app_commands.guild_only()
    async def leave(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Music commands can only be used in a server.",
                ephemeral=True,
            )
            return

        disconnected = await self._disconnect_and_cleanup(interaction.guild.id)
        if not disconnected:
            await interaction.response.send_message(
                "I am not connected to a voice channel.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message("Disconnected.")


async def setup(bot: "LoogikaBot") -> None:
    await bot.add_cog(MusicCog(bot))
