"""只在机器人的国服 NET 会话内确认好友申请、读取对战页。"""

import asyncio
import re
from http.cookies import SimpleCookie
from pathlib import PurePosixPath

import aiohttp
from lxml import html
from yarl import URL

from .sync import FC, FS, Score, SyncError

BASE = URL("https://maimai.wahlap.com/maimai-mobile/friend/")
DIFFICULTIES = ("basic", "advanced", "expert", "master", "remaster")
BADGE_NAMES = {"fdx": "fsd", "fdxp": "fsdp"}
SESSION_ERROR = "国服 NET 会话无效，请管理员更新机器人的 Cookie 后重试。"
PAGE_ERROR = "好友成绩页不完整或格式已变化，未上传，请稍后重试。"


def relation(page: str, code: str) -> str:
    doc = html.fromstring(page)
    for icon in doc.xpath('//img[contains(@src, "/icon_each.png")]'):
        state = icon.getparent().text_content().strip()
        if state == "好友":
            return "friend"
        if state == "收到的好友申请":
            return "received"
        if state == "申请中的好友":
            return "sent"
    if doc.xpath(
        '//form[.//button[@name="invite"]]//input[@name="idx" and @value=$code]', code=code
    ):
        return "none"
    raise SyncError("未找到此好友码或无法检查好友关系，请核对国服好友码和 NET 会话。")


def parse_page(
    page: str, code: str, level: int, mode: int
) -> dict[tuple[str, str], tuple[float, str, str]]:
    """读取右侧玩家栏。scoreType 2 为达成率，1 为 DX 分。"""
    if "</html>" not in page.lower():
        raise SyncError(PAGE_ERROR)
    doc = html.fromstring(page)
    ids = doc.xpath('//input[@name="idx"]/@value')
    selected = doc.xpath('//select[@name="scoreType"]/option[@selected]/@value')
    if set(ids) != {code} or selected != [str(mode)]:
        raise SyncError(PAGE_ERROR)

    diff = DIFFICULTIES[level]
    rows = doc.find_class(f"music_{diff}_score_back")
    if not rows:
        raise SyncError(PAGE_ERROR)
    values = {}
    for row in rows:
        cells = row.find_class(f"{diff}_score_label")
        if len(cells) != 2:
            raise SyncError(PAGE_ERROR)
        raw = "".join(cells[1].text_content().split()).replace(",", "")
        if raw.rstrip("%") in {"―", "—", "-"}:
            continue
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?%" if mode == 2 else r"[0-9]+", raw):
            raise SyncError(PAGE_ERROR)
        titles = row.find_class("music_name_block")
        icons = row.find_class("music_kind_icon")
        if len(titles) != 1 or len(icons) != 1:
            raise SyncError(PAGE_ERROR)
        filename = PurePosixPath(icons[0].get("src", "").split("?")[0]).name
        kind = {"music_standard.png": "SD", "music_dx.png": "DX"}.get(filename)
        if not kind:
            raise SyncError(PAGE_ERROR)
        key = titles[0].text_content().strip(), kind
        badges = row.xpath('.//td[contains(concat(" ", @class, " "), " t_r ")]//img/@src')
        marks = {
            PurePosixPath(src.split("?")[0]).stem.removeprefix("music_icon_") for src in badges
        }
        fc = next((item for item in reversed(FC) if item in marks), "")
        marks = {BADGE_NAMES.get(mark, mark) for mark in marks}
        fs = next((item for item in reversed(FS) if item in marks), "")
        values[key] = float(raw.rstrip("%")), fc, fs
    return values


class NetClient:
    def __init__(self, cookie: str):
        jar = aiohttp.CookieJar(quote_cookie=False)
        jar.update_cookies(SimpleCookie(cookie), response_url=BASE.origin())
        self.session = aiohttp.ClientSession(
            cookie_jar=jar,
            timeout=aiohttp.ClientTimeout(total=90),
        )

    async def page(self, path: str, **params: str | int) -> str:
        async with self.session.get(BASE / path, params=params, allow_redirects=False) as response:
            if response.status == 429:
                raise SyncError("NET 请求过于频繁，请稍后再试。")
            if response.status != 200:
                raise SyncError(SESSION_ERROR if response.status < 500 else "国服 NET 暂不可用。")
            page = await response.text(encoding="utf-8")
            if "连接时间已过期" in page or "错误码：100001" in page:
                raise SyncError(SESSION_ERROR)
            return page

    async def status(self, code: str) -> str:
        return relation(await self.page("search/searchUser/", friendCode=code), code)

    async def accept(self, code: str) -> None:
        token = self.session.cookie_jar.filter_cookies(BASE).get("_t")
        if not token:
            raise SyncError(SESSION_ERROR)
        async with self.session.post(
            BASE / "accept/allow/",
            data={"idx": code, "allow": "", "token": token.value},
            allow_redirects=False,
        ) as response:
            if response.status not in (200, 302, 303):
                raise SyncError("NET 未接受好友申请，请检查好友名额与会话。")
        if await self.status(code) != "friend":
            raise SyncError("未能确认好友关系，请检查申请状态和好友名额。")

    async def scores(self, code: str) -> list[Score]:
        if await self.status(code) != "friend":
            raise SyncError("已不是机器人的 NET 好友，请先「解绑舞萌」再重新绑定。")
        scores = []
        for level in range(len(DIFFICULTIES)):
            pages = {}
            for mode in (2, 1):
                page = await self.page(
                    "friendGenreVs/battleStart/",
                    scoreType=mode,
                    genre=99,
                    diff=level,
                    idx=code,
                )
                pages[mode] = await asyncio.to_thread(parse_page, page, code, level, mode)
            achievements, dx = pages[2], pages[1]
            if achievements.keys() != dx.keys():
                raise SyncError(PAGE_ERROR)
            for key, (value, fc, fs) in achievements.items():
                scores.append(Score(key, level, value, int(dx[key][0]), fc, fs))
        return scores
