"""舞萌 DX 国服成绩同步到水鱼。"""

import asyncio
import re

import aiohttp
import httpx
from nonebot import get_driver, get_plugin_config, on_message
from nonebot.adapters.onebot.v11 import Message, MessageEvent, PrivateMessageEvent
from nonebot.log import logger
from nonebot.plugin import PluginMetadata
from pydantic import SecretStr

from src.adapters.onebot import Adapter

from .friends import CODE, Config, Friends
from .sync import SyncError, sync_scores, upload, validate_token
from .tokens import TokenStore

BIND_HINT = (
    "请先私聊发送「绑定导入令牌 Import-Token」，将成绩导入 Token 绑定到当前 QQ。"
    "可在水鱼「编辑个人资料」中生成。\n"
    "只想使用一次，可发送「同步水鱼 二维码字符串 Import-Token」。请勿发到群聊。"
)
USAGE = (
    "私聊「绑定导入令牌 Import-Token」保存默认导入凭据，「解绑导入令牌」删除。\n"
    "「同步水鱼」按提示发送二维码，或「同步水鱼 二维码字符串 [Import-Token]」。\n"
    "「绑定舞萌 你的15位好友码」验证后可用「同步水鱼 好友 [Import-Token]」。"
)
__plugin_meta__ = PluginMetadata(
    name="舞萌国服同步",
    description="用国服二维码字符串或已验证的 NET 好友码将个人成绩增量同步到水鱼。",
    usage=USAGE,
    config=Config,
    type="application",
    supported_adapters={"~onebot.v11"},
)

_friends = Friends(get_plugin_config(Config))
_tokens = TokenStore()
get_driver().on_shutdown(_friends.close)
_BIND = {"绑定舞萌", "确认舞萌绑定", "解绑舞萌"}
_COMMANDS = {
    prefix + command: command
    for prefix in get_driver().config.command_start
    for command in _BIND
    | {"同步水鱼", "水鱼同步", "舞萌同步", "maiu", "绑定导入令牌", "解绑导入令牌"}
}
_QR = re.compile(r"SGWCMAID[0-9]{12}[0-9a-fA-F]{64}")
_TOKEN = re.compile(r"[A-Za-z0-9_.+/=-]{32,256}")
_active_users: set[int] = set()
_active_tokens: set[SecretStr] = set()
_waiting: dict[int, tuple[int, asyncio.TimerHandle]] = {}


def cancel_prompt(qq: int) -> None:
    if prompt := _waiting.pop(qq, None):
        prompt[1].cancel()


def protect_message(event: MessageEvent) -> None:
    """在 NoneBot 输出事件日志和分发给其他插件前移除凭据。"""
    text = event.get_plaintext().strip()
    parts = text.split(maxsplit=1)
    command = _COMMANDS.get(parts[0]) if parts else None
    if not command and not re.search(r"SGWCMAID[0-9a-zA-Z]{12,}", text, re.I):
        return

    args = ""
    if isinstance(event, PrivateMessageEvent):
        if command and len(parts) == 2:
            args = parts[1]
        elif not command and _QR.fullmatch(text):
            command, args = "二维码回复", text
    # 私有属性不参与事件序列化，其他匹配器只看到无参同步指令。
    event._mai_sync_args = SecretStr(args)
    event._mai_sync_command = command or "同步帮助"
    event.message = Message("同步水鱼")
    event.original_message = Message("同步水鱼")
    event.raw_message = "同步水鱼"


Adapter.message_filters.append(protect_message)


async def is_sync(event: MessageEvent) -> bool:
    return isinstance(getattr(event, "_mai_sync_args", None), SecretStr)


matcher = on_message(rule=is_sync, priority=1, block=True)


def check_token(token: str) -> None:
    if not _TOKEN.fullmatch(token) or token.startswith("SGWCMAID"):
        raise SyncError("请检查水鱼 Import-Token，直接粘贴完整的成绩导入 Token。")


async def run_command(qq: int, bot_id: int, command: str, args: list[str]) -> str:
    if command == "同步帮助":
        return USAGE
    if command in _BIND:
        if command != "绑定舞萌" and args:
            return f"请单独发送「{command}」，无需附带参数。"
        return await asyncio.wait_for(_friends.bind(qq, command, args), timeout=45)
    if command == "二维码回复":
        pending = _waiting.get(qq)
        if not pending or pending[0] != bot_id:
            return "当前没有等待二维码的同步请求，请先私聊发送「同步水鱼」。"
    cancel_prompt(qq)
    if command == "解绑导入令牌":
        if args:
            return "请单独发送「解绑导入令牌」，无需附带参数。"
        if await asyncio.to_thread(_tokens.remove, qq):
            return "已删除此 QQ 保存的水鱼 Import-Token。原有 OAuth 授权和好友码绑定不变。"
        return "此 QQ 尚未绑定水鱼成绩导入令牌。"
    if command == "绑定导入令牌":
        if len(args) != 1:
            return BIND_HINT
        check_token(args[0])
        await validate_token(args[0])
        await asyncio.to_thread(_tokens.save, qq, args[0])
        return "已将水鱼 Import-Token 绑定到此 QQ。发送「同步水鱼」开始，发送「解绑导入令牌」删除绑定。"
    if len(args) > 2:
        return USAGE

    token = args[1] if len(args) == 2 else await asyncio.to_thread(_tokens.get, qq)
    if not token:
        return BIND_HINT
    check_token(token)
    if not args:
        timer = asyncio.get_running_loop().call_later(120, cancel_prompt, qq)
        _waiting[qq] = bot_id, timer
        return (
            "请在 2 分钟内直接回复刚获取的国服二维码字符串（SGWCMAID 开头的 84 位原文）。"
            "已绑定好友码也可以发送「同步水鱼 好友」。"
        )
    source = args[0]
    friend = source == "好友" or CODE.fullmatch(source) is not None
    if not friend and not _QR.fullmatch(source):
        return "请输入以 SGWCMAID 开头的 84 位国服二维码原文，或使用已绑定的好友码。"

    key = SecretStr(token)
    if key in _active_tokens:
        return "已有同步任务进行中，请等待结果。"
    if len(_active_tokens) >= 3:
        return "当前同步任务较多，请稍后重试。"

    _active_tokens.add(key)
    try:
        if friend:
            await matcher.send("正在读取 NET 好友成绩，可能需要几分钟。")
            scores = await asyncio.wait_for(_friends.scores(qq, source), timeout=600)
            return await asyncio.wait_for(upload(scores, token), timeout=90)
        await matcher.send("正在读取国服成绩并同步到水鱼，请稍候。")
        return await asyncio.wait_for(sync_scores(source, token), timeout=90)
    finally:
        _active_tokens.remove(key)


@matcher.handle()
async def handle_sync(event: MessageEvent) -> None:
    if not isinstance(event, PrivateMessageEvent):
        await matcher.finish(
            "请私聊发送「同步水鱼」查看用法。若已发出凭据，请撤回并重置水鱼导入 Token。"
        )
    qq = event.user_id
    if qq in _active_users:
        await matcher.finish("已有同步任务进行中，请等待结果。")
    args = event._mai_sync_args.get_secret_value().split()
    del event._mai_sync_args
    _active_users.add(qq)
    try:
        result = await run_command(qq, event.self_id, event._mai_sync_command, args)
    except SyncError as exc:
        result = str(exc)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        result = "请求超时，请先核对结果再重试。二维码方式请使用新码。"
    except aiohttp.ClientError:
        result = "国服 NET 请求失败，请稍后重试。"
    except httpx.HTTPError:
        result = "水鱼网络请求失败，请稍后查分核对。"
    except Exception as exc:
        logger.warning("舞萌成绩同步失败，异常类型为 {}", type(exc).__name__)
        result = "操作失败，未能确认结果，请联系管理员。"
    finally:
        _active_users.remove(qq)
    await matcher.finish(result)
