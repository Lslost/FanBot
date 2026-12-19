"""管理 NET 好友关系与本机 QQ 绑定。"""

import asyncio
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic

from pydantic import BaseModel, SecretStr

from .net import NetClient
from .sync import Score, SyncError

CODE = re.compile(r"[0-9]{15}")


class Config(BaseModel):
    maimai_sync_friend_code: str | int | None = None
    maimai_sync_net_cookie: SecretStr | None = None


class Friends:
    def __init__(self, config: Config, path: Path = Path("data/maimai_sync/friends.db")):
        self.config = config
        self.path = path
        self.pending: dict[int, tuple[str, float]] = {}
        self.lock = asyncio.Lock()
        self.net: NetClient | None = None

    def client(self) -> NetClient:
        cookie = self.config.maimai_sync_net_cookie
        if not cookie or not CODE.fullmatch(str(self.config.maimai_sync_friend_code)):
            raise SyncError("管理员尚未配置国服 NET 好友同步，请使用二维码方式。")
        if not self.net:
            self.net = NetClient(cookie.get_secret_value())
        return self.net

    async def close(self) -> None:
        if self.net:
            await self.net.session.close()
            self.net = None

    def _db(self, qq: int, action: str = "lookup", code: str = "") -> str | None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS friends (qq INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL)"
            )
            if action == "remove":
                db.execute("DELETE FROM friends WHERE qq=?", (qq,))
            elif action == "save":
                db.execute("INSERT INTO friends VALUES (?, ?)", (qq, code))
            row = db.execute("SELECT code FROM friends WHERE qq=? OR code=?", (qq, code)).fetchone()
            return row[0] if row else None

    async def bind(self, qq: int, command: str, args: list[str]) -> str:
        if self.lock.locked():
            raise SyncError("机器人正在访问 NET，请稍后重试。")
        async with self.lock:
            if command == "解绑舞萌":
                self.pending.pop(qq, None)
                await asyncio.to_thread(self._db, qq, "remove")
                return "已清除本地好友码绑定。需要重新绑定时，请先在 NET 删除机器人好友。"

            net = self.client()
            self.pending = {q: pair for q, pair in self.pending.items() if pair[1] > monotonic()}
            if command == "绑定舞萌":
                if len(args) != 1 or not CODE.fullmatch(args[0]):
                    raise SyncError("请私聊发送「绑定舞萌 你的15位国服好友码」。")
                code = args[0]
                if any(q != qq and pair[0] == code for q, pair in self.pending.items()):
                    raise SyncError("此好友码正在验证中，请稍后重试。")
                if await asyncio.to_thread(self._db, qq, "lookup", code):
                    raise SyncError("此 QQ 或好友码已有绑定，请先在原 QQ 解绑。")
                if await net.status(code) != "none":
                    raise SyncError(
                        "需要通过新申请验证。请先取消已有申请或删除机器人好友，再重新绑定。"
                    )
                self.pending[qq] = code, monotonic() + 300
                return (
                    f"请在 5 分钟内用该账号向机器人发送 NET 好友申请，机器人好友码为 "
                    f"{self.config.maimai_sync_friend_code}。然后私聊「确认舞萌绑定」。"
                )

            if qq not in self.pending:
                raise SyncError("没有待确认的申请或已超时，请重新发送「绑定舞萌 你的好友码」。")
            code, _ = self.pending[qq]
            status = await net.status(code)
            if status == "received":
                await net.accept(code)
            elif status != "friend":
                raise SyncError("尚未收到申请，请在 NET 发送好友申请后再确认。")
            await asyncio.to_thread(self._db, qq, "save", code)
            del self.pending[qq]
            return "好友码绑定成功。私聊「同步水鱼 好友」即可使用此 QQ 绑定的水鱼导入 Token。"

    async def scores(self, qq: int, source: str) -> list[Score]:
        if self.lock.locked():
            raise SyncError("机器人正在访问 NET，请稍后重试。")
        async with self.lock:
            net = self.client()
            code = await asyncio.to_thread(self._db, qq)
            if not code or source not in ("好友", code):
                raise SyncError("请先用本 QQ 私聊「绑定舞萌 你的15位国服好友码」完成验证。")
            return await net.scores(code)
