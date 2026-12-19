"""按 QQ 号保存经水鱼验证的成绩导入 Token。"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from threading import Lock

from cryptography.fernet import Fernet, InvalidToken

from .sync import SyncError


class TokenStore:
    def __init__(self, directory: Path = Path("data/maimai_sync")):
        self.database = directory / "tokens.db"
        self.key = directory / "tokens.key"
        self._lock = Lock()

    def _cipher(self, *, create: bool = False) -> Fernet:
        if create and not self.key.exists():
            with os.fdopen(
                os.open(self.key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as f:
                f.write(Fernet.generate_key())
        try:
            return Fernet(self.key.read_bytes())
        except (OSError, ValueError):
            raise SyncError("水鱼绑定密钥不可用，请联系管理员检查 tokens.key。") from None

    def save(self, qq: int, token: str) -> None:
        with self._lock:
            self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            cipher = self._cipher(create=not self.database.exists())
            encrypted = cipher.encrypt(f"{qq}:{token}".encode())
            self.database.touch(mode=0o600, exist_ok=True)
            with closing(sqlite3.connect(self.database)) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS tokens (qq INTEGER PRIMARY KEY, value BLOB NOT NULL)"
                )
                db.execute("INSERT OR REPLACE INTO tokens VALUES (?, ?)", (qq, encrypted))

    def get(self, qq: int) -> str | None:
        with self._lock:
            if not self.database.exists():
                return None
            with closing(sqlite3.connect(self.database)) as db:
                row = db.execute("SELECT value FROM tokens WHERE qq=?", (qq,)).fetchone()
            if not row:
                return None
            try:
                owner, token = self._cipher().decrypt(row[0]).decode().split(":", 1)
                if owner != str(qq):
                    raise InvalidToken
            except (InvalidToken, ValueError):
                raise SyncError(
                    "无法读取此 QQ 的水鱼绑定，请重新发送「绑定导入令牌 Import-Token」。"
                ) from None
            return token

    def remove(self, qq: int) -> bool:
        with self._lock:
            if not self.database.exists():
                return False
            with closing(sqlite3.connect(self.database)) as db, db:
                return bool(db.execute("DELETE FROM tokens WHERE qq=?", (qq,)).rowcount)
