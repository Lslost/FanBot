"""机器人进程工具。"""

import os
import signal
from pathlib import Path

from nonebot import logger

__all__ = ["PROJECT_ROOT", "shutdown"]


def _project_root() -> Path:
    """项目根目录（`pyproject.toml` 所在目录），拿不准时退回当前工作目录。"""

    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pyproject.toml").is_file():
        return candidate
    return Path.cwd()


PROJECT_ROOT = _project_root()


def shutdown() -> None:
    """给当前进程发 SIGINT，交给 systemd / nb-cli 之类的进程管理器重启。"""

    logger.info("正在退出当前进程...")
    os.kill(os.getpid(), signal.SIGINT)
