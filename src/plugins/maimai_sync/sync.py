"""国服取分，按谱面增量写入水鱼。"""

import asyncio
from collections import Counter
from dataclasses import dataclass
from time import monotonic
from typing import Any

import httpx
from maimai_ffi import arcade
from maimai_ffi.exceptions import AimeServerError, ArcadeIdentifierError, TitleServerBlockedError

BASE_URL = "https://www.diving-fish.com/api/maimaidxprober/"
Record = dict[str, Any]
Chart = tuple[int, int]
Catalog = dict[int, tuple[str, str, int]]


class SyncError(Exception):
    """可直接发给用户的提示，不拼接远端返回或异常正文。"""


def make_catalog(songs: list[Record]) -> Catalog:
    # 水鱼按标题和类型定位歌曲。重名时无法指定 ID，跳过以免串谱。
    counts = Counter((song["title"], song["type"]) for song in songs)
    return {
        int(song["id"]): (song["title"], song["type"], len(song["level"]))
        for song in songs
        if counts[song["title"], song["type"]] == 1
    }


@dataclass(frozen=True)
class Score:
    song: int | tuple[str, str]  # 机台给曲目 ID，好友页只给标题和谱面类型
    level: int
    achievement: float
    dx: int
    fc: str = ""
    fs: str = ""

    @classmethod
    def from_arcade(cls, row: Record) -> "Score":
        return cls(
            int(row["musicId"]),
            int(row["level"]),
            int(row["achievement"]) / 10000,
            int(row["dx_score"]),
        )


FC = ("", "fc", "fcp", "ap", "app")
FS = ("", "sync", "fs", "fsp", "fsd", "fsdp")


def changes(
    scores: list[Score], records: list[Record], catalog: Catalog
) -> tuple[list[Record], int]:
    old = {(int(r["song_id"]), int(r["level_index"])): r for r in records}
    by_name = {(title, kind): i for i, (title, kind, _) in catalog.items()}
    pending: dict[Chart, Record] = {}
    skipped = 0
    for score in scores:
        song_id = score.song if isinstance(score.song, int) else by_name.get(score.song)
        if song_id is None or song_id not in catalog:
            skipped += 1
            continue
        title, kind, levels = catalog[song_id]
        level = 0 if song_id >= 100000 and levels == 1 else score.level
        if not (0 <= level < levels and 0 <= score.achievement <= 101 and score.dx >= 0):
            skipped += 1
            continue
        key = song_id, level
        previous = pending.get(key) or old.get(key)
        values = {
            "achievements": score.achievement,
            "dxScore": score.dx,
            "fc": score.fc,
            "fs": score.fs,
        }
        if previous:
            # 水鱼会覆盖整条成绩。每个字段分别取最佳，未知的历史标记不可丢弃。
            values["achievements"] = max(score.achievement, previous["achievements"])
            values["dxScore"] = max(score.dx, previous["dxScore"])
            for field, order in (("fc", FC), ("fs", FS)):
                badge = previous[field] or ""
                if badge not in order:
                    raise SyncError("水鱼返回了未知的 FC 或 FS 标记，已停止同步。")
                values[field] = max(values[field], badge, key=order.index)
            if all(previous[k] == v for k, v in values.items()):
                continue
        pending[key] = {"title": title, "type": kind, "level_index": level, **values}
    return list(pending.values()), skipped


def response_data(response: httpx.Response) -> Any:
    if response.status_code in (401, 403) or (
        response.status_code == 400 and "token" in response.text.lower()
    ):
        raise SyncError(
            "水鱼 Import-Token 无效或已失效，请重新生成后发送「绑定导入令牌 新Token」。"
        )
    if response.status_code == 429:
        raise SyncError("水鱼请求过于频繁，请稍后再试。")
    if response.status_code != 200:
        raise SyncError(f"水鱼请求失败（HTTP {response.status_code}），请稍后重试。")
    return response.json()


async def validate_token(token: str) -> None:
    """只验证导入凭据，不读取完整成绩。"""
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=15, trust_env=False) as client:
        data = response_data(await client.get("player/validate", headers={"Import-Token": token}))
    if not isinstance(data, dict) or data.get("message") != "ok" or not data.get("username"):
        raise SyncError("水鱼未确认 Import-Token 有效，未更改绑定。")


_catalog: Catalog = {}
_expires = 0.0
_catalog_lock = asyncio.Lock()


async def get_catalog(client: httpx.AsyncClient) -> Catalog:
    global _catalog, _expires
    async with _catalog_lock:
        if monotonic() >= _expires:
            songs = response_data(await client.get("music_data"))
            if not isinstance(songs, list) or not songs:
                raise SyncError("水鱼曲库暂不可用，请稍后重试。")
            _catalog = make_catalog(songs)
            _expires = monotonic() + 3600
        return _catalog


async def sync_scores(qrcode: str, token: str) -> str:
    try:
        uid = await arcade.get_uid_encrypted(qrcode)
        scores = await arcade.get_user_scores(uid)
    except (AimeServerError, ArcadeIdentifierError):
        raise SyncError("国服二维码无效或已过期，请重新获取二维码后再试。") from None
    except TitleServerBlockedError:
        raise SyncError("国服拒绝了取分请求，请联系机器人管理员检查网络。") from None
    except Exception:
        raise SyncError("国服取分失败，请稍后用新二维码重试。") from None
    return await upload([Score.from_arcade(row) for row in scores], token)


async def upload(scores: list[Score], token: str) -> str:
    if not scores:
        raise SyncError("国服没有返回可同步的游玩成绩，未写入水鱼。")

    headers = {"Import-Token": token}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=20, trust_env=False) as client:
        catalog = await get_catalog(client)
        data = response_data(await client.get("player/records", headers=headers))
        if not isinstance(data, dict) or not isinstance(data.get("records"), list):
            raise SyncError("无法读取水鱼历史成绩，已停止同步。")
        updates, skipped = changes(scores, data["records"], catalog)
        if not updates:
            if skipped == len(scores):
                raise SyncError("没有可匹配的水鱼谱面，未提交成绩。")
            result = "已匹配的谱面均无提升，无需更新。"
        else:
            reply = response_data(
                await client.post("player/update_records", headers=headers, json=updates)
            )
            if not isinstance(reply, dict) or reply.get("message") != "更新成功":
                raise SyncError("水鱼未确认更新成功，请先查分核对。")
            created, updated = reply.get("creates"), reply.get("updates")
            if not all(type(n) is int and n >= 0 for n in (created, updated)):
                raise SyncError("水鱼未返回有效的更新数量，请查分核对。")
            result = f"水鱼新增 {created} 张谱面，更新 {updated} 张。"
            if created + updated != len(updates):
                result += f"共提交 {len(updates)} 张，部分结果未确认，请查分核对。"
    if skipped:
        result += f"另有 {skipped} 条成绩无法安全匹配，已跳过。"
    return result
