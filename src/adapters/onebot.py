"""OneBot v11 with an in-process API transport for Milky-backed bots."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from nonebot.adapters.onebot.v11 import Adapter as OneBotAdapter
from nonebot.adapters.onebot.v11 import Bot
from nonebot.adapters.onebot.v11.exception import NetworkError


class MilkyBot(Bot):
    def __init__(
        self,
        adapter: "Adapter",
        self_id: str,
        dispatch_api: Callable[[str, dict[str, Any]], Awaitable[Any]],
    ) -> None:
        super().__init__(adapter, self_id)
        self.dispatch_api = dispatch_api


class Adapter(OneBotAdapter):
    async def _call_api(self, bot: Bot, api: str, **data: Any) -> Any:
        if not isinstance(bot, MilkyBot):
            return await super()._call_api(bot, api, **data)
        if self.bots.get(bot.self_id) is not bot:
            raise NetworkError("Milky connection is closed")

        timeout = data.pop("_timeout", self.config.api_timeout)
        try:
            return await asyncio.wait_for(bot.dispatch_api(api, data), timeout)
        except asyncio.TimeoutError as exc:
            raise NetworkError(f"Milky API call {api} timed out") from exc
