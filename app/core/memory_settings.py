"""记忆功能总开关（持久化、热加载）。

仿 ``llm_settings.py`` 模式：每次读盘、RLock + 原子写，
切换后下一轮对话立即生效（无需重启进程）。

开关语义（用户确认）：
- 关闭后停用学习画像、跨会话召回与索引、AI 自动离场笔记；
- 保留原始消息与本会话摘要压缩，关闭期间的问答不补录到画像或向量库；
- 用户手动保存的笔记不受影响。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MEMORY_SETTINGS_PATH = Path(
    os.getenv(
        "INTERVIEW_TUTOR_MEMORY_SETTINGS_PATH",
        str(PROJECT_ROOT / "memory" / "memory_settings.json"),
    )
)

_settings_lock = threading.RLock()


class MemorySettings(BaseModel):
    enabled: bool = True
    updated_at: Optional[str] = None


def _default_settings() -> MemorySettings:
    return MemorySettings(enabled=True)


def load_memory_settings() -> MemorySettings:
    """新安装沿用默认；已保存的开关损坏时暂停记忆。"""
    with _settings_lock:
        if not MEMORY_SETTINGS_PATH.exists():
            return _default_settings()
        try:
            raw = json.loads(MEMORY_SETTINGS_PATH.read_text(encoding="utf-8"))
            return MemorySettings.model_validate(raw)
        except Exception as exc:
            logger.warning("记忆设置文件无效，暂时暂停记忆：%s", exc)
            return MemorySettings(enabled=False)


def save_memory_settings(enabled: bool) -> MemorySettings:
    """持久化开关并返回最新设置（临时文件 + 原子替换）。"""
    settings = MemorySettings(
        enabled=bool(enabled),
        updated_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    with _settings_lock:
        MEMORY_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = MEMORY_SETTINGS_PATH.with_name(
            f".{MEMORY_SETTINGS_PATH.name}.{os.getpid()}.tmp"
        )
        tmp_path.write_text(
            json.dumps(settings.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(MEMORY_SETTINGS_PATH)
    return settings


def is_memory_enabled() -> bool:
    """快捷判断；配置损坏时保护已有隐私选择。"""
    return load_memory_settings().enabled
