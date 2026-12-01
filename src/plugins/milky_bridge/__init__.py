"""Load configured Milky clients alongside native OneBot v11 connections."""

import asyncio

import httpx
from nonebot import get_adapter, get_driver, get_plugin_config
from nonebot.drivers import WebSocketClientMixin
from nonebot.plugin import PluginMetadata

from src.adapters.onebot import Adapter

from .client import MilkyClient
from .config import Config

__plugin_meta__ = PluginMetadata(
    name="Milky 协议转换",
    description="在进程内将 Milky 事件和 API 接入 OneBot v11",
    usage="通过 MILKY_CLIENTS 配置 Milky 协议端",
    config=Config,
    supported_adapters={"~onebot.v11"},
)

config = get_plugin_config(Config)

if config.milky_clients:
    adapter = get_adapter(Adapter)
    if not isinstance(adapter.driver, WebSocketClientMixin):
        raise RuntimeError("MILKY_CLIENTS 需要支持 WebSocket 客户端的 NoneBot 驱动")

    async def run_clients() -> None:
        async with httpx.AsyncClient(timeout=adapter.config.api_timeout) as http:
            await asyncio.gather(
                *(MilkyClient(adapter, http, endpoint).run() for endpoint in config.milky_clients)
            )

    task: asyncio.Task[None] | None = None

    @adapter.on_ready
    async def start_clients() -> None:
        global task
        task = asyncio.create_task(run_clients())

    @get_driver().on_shutdown
    async def stop_clients() -> None:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
