"""Connect a Milky account to the registered OneBot v11 adapter."""

import asyncio
import json
from typing import Any

import httpx
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.adapters.onebot.v11.utils import handle_api_result
from nonebot.drivers import Request
from nonebot.exception import WebSocketClosed
from nonebot.log import logger
from nonebot.utils import DataclassEncoder

from src.adapters.onebot import Adapter, MilkyBot

from ._protocol.action_types import Json
from ._protocol.converters import ACTION_MAP, transform_action_response, transform_event_async
from ._protocol.extended_actions import MilkyAPIError, call_data, private_file_params
from ._protocol.state import ProtocolState, protocol_state
from .config import MilkyClientConfig


class MilkyClient:
    def __init__(
        self, adapter: Adapter, http: httpx.AsyncClient, config: MilkyClientConfig
    ) -> None:
        self.adapter = adapter
        self.http = http
        self.endpoint = httpx.URL(
            scheme="https" if config.secure else "http", host=config.host, port=config.port
        )
        token = config.access_token.get_secret_value() if config.access_token else ""
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.event_url = self.endpoint.copy_with(
            scheme="wss" if config.secure else "ws",
            path="/event",
            params={"access_token": token} if token else None,
        )
        self.self_id: str | None = None
        self.state = ProtocolState()

    async def run(self) -> None:
        while True:
            try:
                await self.listen()
            except WebSocketClosed:
                logger.info("Milky 事件连接已断开 ({})", self.endpoint)
            except Exception as exc:
                # The WebSocket URL may contain the access token.
                logger.warning("Milky 连接失败 ({}, {})", self.endpoint, type(exc).__name__)
            await asyncio.sleep(5)

    async def listen(self) -> None:
        async with self.adapter.websocket(Request("GET", str(self.event_url), timeout=10.0)) as ws:
            account = await call_data(self.call_milky, "get_login_info", {})
            self_id = str(int(account["uin"]))
            if self.self_id != self_id:
                self.self_id = self_id
                self.state = ProtocolState()

            bot = MilkyBot(self.adapter, self_id, self.call_onebot)
            self.adapter.bot_connect(bot)
            logger.info("Milky 已接入 OneBot v11 ({})", self.endpoint)
            try:
                while True:
                    await self.receive(bot, await ws.receive())
            finally:
                self.adapter.bot_disconnect(bot)

    async def receive(self, bot: MilkyBot, frame: str | bytes) -> None:
        context = protocol_state.set(self.state)
        try:
            raw = json.loads(frame)
            if not isinstance(raw, dict) or str(raw.get("self_id")) != bot.self_id:
                logger.warning("Milky 事件的账号与当前连接不符 ({})", self.endpoint)
                return
            data = await transform_event_async(raw, file_url_resolver=self.resolve_file_url)
            if data is None:
                return
            event = self.adapter.json_to_event(data)
        except Exception as exc:
            logger.warning("Milky 事件转换失败 ({}, {})", self.endpoint, type(exc).__name__)
            return
        finally:
            protocol_state.reset(context)

        if event is not None:
            task = asyncio.create_task(bot.handle_event(event))
            self.adapter.tasks.add(task)
            task.add_done_callback(self.adapter.tasks.discard)

    async def call_milky(self, action: str, params: Json) -> Json:
        try:
            response = await self.http.post(
                self.endpoint.copy_with(path=f"/api/{action}"),
                json=params,
                headers=self.headers,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise NetworkError(f"Milky API {action} request failed: {type(exc).__name__}") from exc

        try:
            result = response.json()
        except ValueError as exc:
            raise NetworkError(f"Milky API {action} returned invalid JSON") from exc
        if not isinstance(result, dict) or "status" not in result or "retcode" not in result:
            raise NetworkError(f"Milky API {action} returned an invalid response")
        return result

    async def call_onebot(self, action: str, params: Json) -> Any:
        for suffix in ("_async", "_rate_limited"):
            if action.endswith(suffix):
                action = action[: -len(suffix)]
                break

        mapping = ACTION_MAP.get(action)
        if mapping is None:
            raise ActionFailed(retcode=-404, message=f"Unsupported OneBot API: {action}")

        context = protocol_state.set(self.state)
        try:
            # OneBot normally applies this encoder when sending over its transport.
            params = json.loads(json.dumps(params, cls=DataclassEncoder))
            if mapping.local_response is not None:
                return mapping.local_response(params)
            if mapping.handler is not None:
                return await mapping.handler(params, self.call_milky)
            payload = mapping.params(params)
            result = await self.call_milky(mapping.resolve_action(params), payload)
            converted = await transform_action_response(
                result, mapping, params, file_url_resolver=self.resolve_file_url
            )
            return handle_api_result(converted)
        except MilkyAPIError as exc:
            raise ActionFailed(**exc.response) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise ActionFailed(retcode=-400, message=f"Invalid parameters or response for {action}") from exc
        finally:
            protocol_state.reset(context)

    async def resolve_file_url(self, scene: str, peer_id: int, data: Json) -> str | None:
        try:
            if scene == "group":
                result = await call_data(
                    self.call_milky,
                    "get_group_file_download_url",
                    {"group_id": peer_id, "file_id": data["file_id"]},
                )
            else:
                params = private_file_params({**data, "user_id": peer_id})
                result = await call_data(self.call_milky, "get_private_file_download_url", params)
            return result.get("download_url")
        except (KeyError, MilkyAPIError, NetworkError, ValueError):
            return None
