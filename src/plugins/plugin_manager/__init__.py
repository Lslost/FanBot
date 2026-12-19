"""插件管理：查看机器人已安装的插件列表和详情。"""

from __future__ import annotations

from nonebot import on_command
from nonebot.adapters import Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata

from .registry import PluginInfo, collect_plugins, find_plugins
from .render import (
    render_plugin_detail,
    render_plugin_detail_text,
    render_plugin_list,
    render_plugin_text,
)
from .sender import finish_with_image

__plugin_meta__ = PluginMetadata(
    name="插件管理",
    description="以图片形式列出机器人已安装的全部插件，查看单个插件详情",
    usage=(
        "插件管理\n"
        "  插件列表 [页码|文本]   查看已安装的插件（图片）\n"
        "  插件信息 [名称]        查看单个插件的详情（图片）\n"
        "  插件帮助               查看本帮助"
    ),
    type="管理",
    supported_adapters=None,
)

HELP_TEXT = """📦 插件管理
/插件列表 [页码|文本]  列出机器人已安装的全部插件（图片）
/插件信息 [名称]  查看某个插件的详细信息，不带名称时等同于 /插件列表（图片）
/插件帮助  显示这条帮助

说明：列表里会同时列出已加载的插件、本地插件目录下尚未加载的插件，
以及 pip 安装的第三方插件，插件是否加载由启动配置决定。"""

list_matcher = on_command(
    "插件列表", aliases={"插件管理", "plugin_list", "plist"}, priority=5, block=True
)
info_matcher = on_command("插件信息", aliases={"plugin_info"}, priority=5, block=True)
help_matcher = on_command("插件帮助", aliases={"plugin_help"}, priority=5, block=True)


def _parse_page(raw: str) -> int | None:
    """解析页码参数，空字符串视为第一页。"""

    if not raw:
        return 1
    if raw.isdigit():
        return max(1, int(raw))
    return None


async def _resolve_plugin(
    matcher: Matcher, keyword: str, plugins: list[PluginInfo]
) -> PluginInfo | None:
    """把用户输入解析成唯一的插件，失败时直接结束会话。"""

    if not keyword:
        await matcher.finish("请提供插件名称，例如：/插件信息 plugin_manager")

    matches = find_plugins(plugins, keyword)
    if not matches:
        await matcher.finish(f"没有找到匹配「{keyword}」的插件，可发送 /插件列表 查看全部插件。")
    if len(matches) > 1:
        names = "、".join(match.id for match in matches[:8])
        await matcher.finish(f"「{keyword}」匹配到多个插件：{names}\n请使用更完整的名称。")

    return matches[0]


@list_matcher.handle()
async def _handle_list(matcher: Matcher, args: Message = CommandArg()) -> None:
    raw = args.extract_plain_text().strip()
    plugins = collect_plugins()

    if raw.lower() in {"文本", "text", "txt", "-t", "--text"}:
        await matcher.finish(render_plugin_text(plugins))

    page = _parse_page(raw)
    if page is None:
        await matcher.finish(f"页码「{raw}」无效，用法：/插件列表 [页码|文本]")

    await finish_with_image(
        matcher,
        render_plugin_list(plugins, page=page),
        render_plugin_text(plugins, page=page),
    )


@info_matcher.handle()
async def _handle_info(matcher: Matcher, args: Message = CommandArg()) -> None:
    keyword = args.extract_plain_text().strip()
    plugins = collect_plugins()

    if not keyword:
        await finish_with_image(
            matcher, render_plugin_list(plugins), render_plugin_text(plugins)
        )
        return

    info = await _resolve_plugin(matcher, keyword, plugins)
    if info is None:
        return

    await finish_with_image(
        matcher,
        render_plugin_detail(info),
        render_plugin_detail_text(info),
    )


@help_matcher.handle()
async def _handle_help(matcher: Matcher) -> None:
    await matcher.finish(HELP_TEXT)
