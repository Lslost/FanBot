"""将渲染结果作为 OneBot v11 图片消息发送。"""

from __future__ import annotations

from nonebot.adapters.onebot.v11 import MessageSegment
from nonebot.log import logger
from nonebot.matcher import Matcher

__all__ = ["finish_with_image"]


async def finish_with_image(matcher: Matcher, image: bytes, fallback: str) -> None:
    """构造图片消息失败时发送文本。"""
    try:
        segment: MessageSegment | str = MessageSegment.image(image)
    except Exception as error:
        logger.opt(exception=error).warning(
            "plugin_manager: 构造图片消息失败，本次改用文本发送"
        )
        segment = fallback
    await matcher.finish(segment)
