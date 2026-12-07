"""统一的插件数据目录。

所有缓存、图片都固定在 AstrBot 的 plugin_data 下，不写入插件目录。
"""
from __future__ import annotations

from pathlib import Path

PLUGIN_NAME = "astrbot_plugin_ournotes"


def plugin_data_dir() -> Path:
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_data_path

        base = Path(get_astrbot_data_path())
    except Exception:
        base = Path.home() / ".astrbot" / "data"
    path = base / "plugin_data" / PLUGIN_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()
