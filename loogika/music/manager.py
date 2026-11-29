import logging
from collections.abc import Awaitable, Callable
from typing import Any

from loogika.music.effects import DEFAULT_AUDIO_EFFECT
from loogika.music.extractor import TrackExtractor
from loogika.music.player import GuildPlayer


logger = logging.getLogger(__name__)

StateSubscriber = Callable[[int], Awaitable[None]]


class PlayerManager:
    def __init__(self, extractor: TrackExtractor) -> None:
        self._extractor = extractor
        self._players: dict[int, GuildPlayer] = {}
        self._subscribers: list[StateSubscriber] = []

    @property
    def extractor(self) -> TrackExtractor:
        return self._extractor

    def subscribe(self, callback: StateSubscriber) -> Callable[[], None]:
        self._subscribers.append(callback)

        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

        return unsubscribe

    async def notify_state_changed(self, guild_id: int) -> None:
        for subscriber in tuple(self._subscribers):
            try:
                await subscriber(guild_id)
            except Exception:
                logger.exception(
                    "Player state subscriber failed",
                    extra={"event": "player.subscriber.failed", "guild_id": guild_id},
                )

    def get(self, guild_id: int) -> GuildPlayer:
        player = self._players.get(guild_id)
        if player is None:
            player = GuildPlayer(
                guild_id,
                self._extractor,
                on_state_changed=self.notify_state_changed,
            )
            self._players[guild_id] = player
            logger.info(
                "Guild player created",
                extra={
                    "event": "player.created",
                    "guild_id": guild_id,
                    "player_count": len(self._players),
                },
            )
        return player

    def find(self, guild_id: int) -> GuildPlayer | None:
        return self._players.get(guild_id)

    def get_state(self, guild_id: int) -> dict[str, Any]:
        player = self._players.get(guild_id)
        if player is not None:
            return player.get_state()
        return {
            "guild_id": str(guild_id),
            "status": "idle",
            "current_track": None,
            "queue": [],
            "effect": DEFAULT_AUDIO_EFFECT.name,
            "voice_channel": None,
        }

    async def remove(self, guild_id: int, *, disconnect_voice: bool = True) -> bool:
        player = self._players.pop(guild_id, None)
        if player is None:
            return False
        disconnected = await player.close(disconnect_voice=disconnect_voice)
        logger.info(
            "Guild player removed",
            extra={
                "event": "player.removed",
                "guild_id": guild_id,
                "player_count": len(self._players),
            },
        )
        await self.notify_state_changed(guild_id)
        return disconnected

    async def close(self) -> None:
        players = tuple(self._players.values())
        self._players.clear()
        for player in players:
            await player.close()
