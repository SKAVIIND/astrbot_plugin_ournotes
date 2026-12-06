"""AstrBot 插件：BanG Dream! Our Notes 曲目 / 卡牌检索。

改编自 https://github.com/NeriWST/ournotes-qq-bot （MIT），
去掉了 qq-botpy WebSocket 框架和图片渲染，只保留数据缓存与检索。

功能：
- 后台从 metadata.bdon.moe 同步 MasterData，本地 JSON 缓存；
- 保留原有的归一化、角色别名、罗马字、模糊匹配检索；
- 提供 /查曲 /查卡 /查谱面 等指令；
- 注册 LLM 工具，支持自然语言提问。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

from .ournotes import chart_data as notes_chart_data
from .ournotes import commands as notes_commands
from .ournotes import visuals as notes_visuals
from .ournotes.data import (
    CHARACTER_ALIASES,
    DataError,
    SongRepository,
    localized_text,
    resolve_character_alias,
)

PLUGIN_NAME = "astrbot_plugin_ournotes"
PLUGIN_VERSION = "0.2.0"


@register(
    PLUGIN_NAME,
    "SKAVIIND",
    "《BanG Dream! Our Notes》曲目/卡牌检索（数据来自 metadata.bdon.moe）",
    PLUGIN_VERSION,
)
class OurNotesPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.config = dict(config or {})
        self.repo: Optional[SongRepository] = None
        self._ready = False
        self._last_error = ""
        self._sync_lock = asyncio.Lock()
        self._loop_task: Optional[asyncio.Task[Any]] = None
        self._cache_file: Optional[Path] = None
        self._image_dir: Optional[Path] = None

    # ------------------------------------------------------------------ 生命周期

    async def initialize(self) -> None:
        try:
            data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        except Exception:
            logger.warning("[ournotes] 获取数据目录失败，降级到插件目录", exc_info=True)
            from pathlib import Path

            data_dir = Path(__file__).resolve().parent / "data"
            data_dir.mkdir(parents=True, exist_ok=True)

        if not self._cfg_bool("enabled", True):
            logger.info("[ournotes] 插件已加载，但 enabled=false")
            return

        self._cache_file = data_dir / "cache.json"
        asset_language = str(self._cfg("asset_language", "zh-Hans") or "zh-Hans")
        self.repo = SongRepository(
            data_base=str(self._cfg("data_base", "https://metadata.bdon.moe")).rstrip("/"),
            cache_file=self._cache_file,
            cache_ttl_hours=float(self._cfg("cache_ttl_hours", 6) or 6),
            asset_api=str(self._cfg("asset_api", "https://assets.bdon.moe")).rstrip("/"),
            asset_language=asset_language,
        )
        notes_visuals.ASSET_CACHE_DIR = data_dir
        notes_chart_data.CHART_CACHE_DIR = data_dir / "chart-cache"
        notes_chart_data.ASSET_LANGUAGE = asset_language
        self._image_dir = data_dir / "images"
        self._image_dir.mkdir(parents=True, exist_ok=True)
        self._cleanup_images()
        try:
            notes_commands.PAGE_SIZE = max(1, int(self._cfg("page_size", 16) or 16))
            from .ournotes import data as notes_data

            notes_data.HTTP_TIMEOUT = max(5, int(self._cfg("http_timeout_seconds", 20) or 20))
        except Exception:
            logger.debug("[ournotes] 应用页面/超时配置失败", exc_info=True)

        logger.info(
            "[ournotes] 已加载 | cache=%s | auto_sync=%s | interval=%ss | images=%s",
            self._cache_file,
            bool(self._cfg("auto_sync", True)),
            int(self._cfg("sync_interval_seconds", 21600) or 21600),
            bool(self._cfg("enable_images", True)),
        )
        # 首次加载/同步放到后台，避免拖慢 AstrBot 启动。
        asyncio.create_task(self._bootstrap())
        if bool(self._cfg("auto_sync", True)):
            self._loop_task = asyncio.create_task(self._auto_loop())

    async def terminate(self) -> None:
        task = self._loop_task
        self._loop_task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.warning("[ournotes] 停止后台同步失败", exc_info=True)

    async def _bootstrap(self) -> None:
        try:
            await self._ensure_ready(allow_refresh=True)
        except Exception:
            logger.exception("[ournotes] 初始化数据失败")
        try:
            interval = max(300, int(self._cfg("sync_interval_seconds", 21600) or 21600))
            if self.repo is not None and self._cache_expired(interval):
                await self._run_sync("startup")
        except Exception:
            logger.exception("[ournotes] 启动同步失败")

    async def _auto_loop(self) -> None:
        interval = max(300, int(self._cfg("sync_interval_seconds", 21600) or 21600))
        while True:
            try:
                await asyncio.sleep(interval)
                if bool(self._cfg("auto_sync", True)):
                    if self._cache_expired(interval):
                        await self._run_sync("schedule")
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("[ournotes] 定时同步失败")

    def _cache_expired(self, interval: int) -> bool:
        if self._cache_file is None or not self._cache_file.exists():
            return True
        try:
            return (time.time() - self._cache_file.stat().st_mtime) > interval * 0.9
        except OSError:
            return True

    # ------------------------------------------------------------------ 图片

    def _cleanup_images(self) -> None:
        if self._image_dir is None:
            return
        try:
            minutes = max(10, int(self._cfg("image_retention_minutes", 60) or 60))
            cutoff = time.time() - minutes * 60
            for item in self._image_dir.iterdir():
                if item.is_file() and item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
        except Exception:
            logger.debug("[ournotes] 清理旧图片失败", exc_info=True)

    def _build_image(self, text: str) -> Optional[Path]:
        """按指令生成图片；失败或不需要图片时返回 None。"""
        if self.repo is None or self._image_dir is None:
            return None
        parsed = notes_commands.parse_query(text)
        if not parsed:
            return None
        kind, query, extra = parsed
        locale = notes_commands.locale_for(text)
        payload: Optional[bytes] = None

        if kind == "songs":
            songs = notes_commands.song_matches(self.repo, query)
            page = int(extra)
            visible = notes_commands.page_slice(songs, page)
            if not visible:
                return None
            footer = notes_commands.page_notice(kind, query, page, len(songs), locale)
            payload = notes_visuals.render_song_list(visible, query, locale, footer)
        elif kind == "chart":
            songs = self.repo.search(query, limit=1)
            if not songs:
                return None
            song = songs[0]
            charts = tuple(
                chart for chart in song.charts
                if extra is None or chart.difficulty == extra
            )
            preview = next(
                (chart for chart in charts if chart.difficulty == "EXPERT"),
                charts[-1] if charts else None,
            )
            score = None
            if preview is not None:
                try:
                    score = notes_chart_data.load_chart_score(
                        preview,
                        language=str(self._cfg("asset_language", "zh-Hans") or "zh-Hans"),
                    )
                except Exception:
                    logger.warning("[ournotes] 谱面数据暂不可用: %s", preview.chart_file)
            payload = notes_visuals.render_chart(
                song, charts, locale, score, preview.difficulty if preview else None
            )
        elif kind == "cards":
            cards = self.repo.search_cards(query, limit=len(self.repo.cards))
            if not cards:
                return None
            if query.isdigit() and cards[0].id == int(query):
                payload = notes_visuals.render_card(cards[0], locale)
            else:
                page = int(extra)
                visible = notes_commands.page_slice(cards, page)
                if not visible:
                    return None
                footer = notes_commands.page_notice(kind, query, page, len(cards), locale)
                payload = notes_visuals.render_card_list(visible, query, locale, footer)

        if not payload:
            return None
        path = self._image_dir / f"{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.jpg"
        path.write_bytes(payload)
        return path

    # ------------------------------------------------------------------ 配置

    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            value = self.config.get(key, default)
        except Exception:
            return default
        return default if value is None else value

    def _cfg_bool(self, key: str, default: bool) -> bool:
        value = self._cfg(key, default)
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on", "是", "开")
        return bool(value)

    # ------------------------------------------------------------------ 数据装载

    async def _ensure_ready(self, allow_refresh: bool = True) -> bool:
        if self.repo is None:
            return False
        if self._ready:
            return True
        try:
            if allow_refresh:
                await asyncio.to_thread(self.repo.load)
            self._ready = bool(self.repo.songs or self.repo.cards)
            self._last_error = "" if self._ready else "数据为空"
        except DataError as exc:
            self._last_error = str(exc)
            self._ready = False
            logger.warning("[ournotes] 数据加载失败：%s", exc)
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            self._ready = False
            logger.warning("[ournotes] 数据加载异常", exc_info=True)
        return self._ready

    async def _run_sync(self, trigger: str = "manual") -> Dict[str, Any]:
        if self.repo is None:
            return {"ok": False, "error": "插件未初始化"}
        if self._sync_lock.locked():
            return {"ok": False, "error": "已有同步任务在运行"}
        async with self._sync_lock:
            started = time.time()
            try:
                await asyncio.to_thread(self.repo.refresh)
                self._ready = True
                self._last_error = ""
                meta = self.repo.metadata or {}
                logger.info(
                    "[ournotes] 同步完成 | trigger=%s 曲目=%s 卡牌=%s 版本=%s 用时=%.2fs",
                    trigger,
                    meta.get("song_count", 0),
                    meta.get("card_count", 0),
                    meta.get("data_version", "?"),
                    time.time() - started,
                )
                return {"ok": True, "metadata": meta, "duration": round(time.time() - started, 2)}
            except DataError as exc:
                self._last_error = str(exc)
                logger.warning("[ournotes] 同步失败：%s", exc)
                return {"ok": False, "error": str(exc)}
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("[ournotes] 同步异常")
                return {"ok": False, "error": self._last_error}

    # ------------------------------------------------------------------ 指令

    async def _handle_text(self, event: AstrMessageEvent, text: str, kind: str):
        if not self._cfg_bool("enabled", True) or not self._cfg_bool("enable_commands", True):
            return
        ok = await self._ensure_ready()
        if not ok:
            reason = self._last_error or "正在同步数据"
            yield event.plain_result(f"Our Notes 数据尚未就绪：{reason}\n稍后再试，或让管理员发送 /ournotes_sync。")
            return
        if self._cfg_bool("enable_images", True):
            try:
                image_path = await asyncio.to_thread(self._build_image, text)
            except Exception:
                logger.warning("[ournotes] 生成图片失败", exc_info=True)
                image_path = None
            if image_path is not None:
                self._cleanup_images()
                yield event.image_result(str(image_path))
                return

        try:
            reply = await asyncio.to_thread(notes_commands.handle_command, text, self.repo)
        except Exception:
            logger.exception("[ournotes] 处理指令失败: %s", text)
            yield event.plain_result("检索出错，详情见 AstrBot 日志。")
            return
        if reply is None:
            reply = notes_commands.HELP_TEXTS[notes_commands.locale_for(text)]
        yield event.plain_result(reply)

    @filter.command("查曲", alias={"song", "songs", "曲", "楽曲"})
    async def cmd_songs(self, event: AstrMessageEvent):
        async for result in self._handle_text(event, event.message_str, "songs"):
            yield result

    @filter.command("查谱面", alias={"查谱", "chart", "charts", "谱面", "譜面"})
    async def cmd_chart(self, event: AstrMessageEvent):
        async for result in self._handle_text(event, event.message_str, "chart"):
            yield result

    @filter.command("查卡", alias={"查卡面", "card", "cards", "卡", "カード"})
    async def cmd_cards(self, event: AstrMessageEvent):
        async for result in self._handle_text(event, event.message_str, "cards"):
            yield result

    @filter.command("查缩写", alias={"abbrev", "缩写", "略称"})
    async def cmd_abbrev(self, event: AstrMessageEvent):
        async for result in self._handle_text(event, event.message_str, "abbrev"):
            yield result

    @filter.command("数据状态", alias={"status", "状態", "状态"})
    async def cmd_status(self, event: AstrMessageEvent):
        async for result in self._handle_text(event, event.message_str, "status"):
            yield result

    @filter.command("帮助", alias={"ournotes_help", "指令"})
    async def cmd_help(self, event: AstrMessageEvent):
        locale = str(self._cfg("default_locale", "zh") or "zh").lower()
        yield event.plain_result(notes_commands.HELP_TEXTS.get(locale, notes_commands.HELP_TEXTS["zh"]))

    @filter.command("ournotes_sync")
    async def cmd_sync(self, event: AstrMessageEvent):
        if not self._is_admin(event):
            yield event.plain_result("只有管理员可以触发数据同步。")
            return
        yield event.plain_result("开始同步 Our Notes 数据…")
        result = await self._run_sync("command")
        if not result.get("ok"):
            yield event.plain_result(f"同步失败：{result.get('error')}")
            return
        meta = result.get("metadata") or {}
        yield event.plain_result(
            "同步完成\n"
            f"曲目：{meta.get('song_count', 0)}\n"
            f"卡牌：{meta.get('card_count', 0)}\n"
            f"版本：{meta.get('data_version', '?')}"
        )

    @staticmethod
    def _is_admin(event: AstrMessageEvent) -> bool:
        try:
            return bool(event.is_admin())
        except Exception:
            return False

    # ------------------------------------------------------------------ LLM 工具

    async def _tool_ready(self) -> Optional[str]:
        ok = await self._ensure_ready()
        if ok:
            return None
        return f"数据尚未就绪：{self._last_error or '正在同步'}，请稍后重试。"

    @filter.llm_tool(name="ournotes_search_songs")
    async def tool_search_songs(
        self,
        event: AstrMessageEvent,
        query: str = "",
        level: str = "",
        limit: int = 10,
    ) -> str:
        """搜索《BanG Dream! Our Notes》曲目。

        Args:
            query(string): 歌名、乐队名或曲目 ID，可留空表示全部
            level(string): 可选等级过滤，例如 "27"、"lv27"、"27.5"
            limit(number): 返回条数上限，默认 10
        """
        if not self._cfg_bool("enable_llm_tools", True):
            return "Our Notes 工具已关闭。"
        err = await self._tool_ready()
        if err:
            return err
        try:
            text = (query or "").strip()
            if level:
                text = f"{text} {level}".strip()
            songs = notes_commands.song_matches(self.repo, text) if text else list(self.repo.songs)
            songs = songs[: max(1, min(int(limit or 10), 30))]
            if not songs:
                return f"没有找到匹配“{query or level}”的曲目。"
            lines = []
            for song in songs:
                levels = " / ".join(f"{c.difficulty} {c.display_level:g}" for c in song.charts) or "无谱面"
                lines.append(
                    f"{song.id} | {localized_text(song, 'title', 'zh')} | {localized_text(song, 'band', 'zh')} | {levels}"
                )
            return "曲目搜索结果：\n" + "\n".join(lines)
        except Exception as exc:
            logger.warning("[ournotes] 搜索曲目失败", exc_info=True)
            return f"搜索曲目失败：{exc}"

    @filter.llm_tool(name="ournotes_song_detail")
    async def tool_song_detail(self, event: AstrMessageEvent, query: str) -> str:
        """查询单首曲目的详细信息（乐队、作曲、各难度等级与 Notes 数）。

        Args:
            query(string): 歌名或曲目 ID
        """
        err = await self._tool_ready()
        if err:
            return err
        try:
            text = str(query or "").strip()
            # 和 /查谱面 保持一致：100000 系列曲目允许只写后 5 位。
            if text.isdecimal() and 1 <= int(text) < 100000:
                text = str(100000 + int(text))
            song, _hint = notes_commands._choose(self.repo, text, "zh")
            if not song:
                return f"没有找到曲目“{query}”。"
            lines = [
                f"{localized_text(song, 'title', 'zh')}（ID {song.id}）",
                f"乐队：{localized_text(song, 'band', 'zh')}",
                f"作曲：{localized_text(song, 'composer', 'zh')} / 作词：{localized_text(song, 'lyricist', 'zh')} / 编曲：{localized_text(song, 'arranger', 'zh')}",
                "谱面：",
            ]
            for chart in song.charts:
                lines.append(f"- {chart.difficulty} Lv.{chart.display_level:g} · {chart.notes} Notes")
            if not song.charts:
                lines.append("- 暂无谱面数据")
            return "\n".join(lines)
        except Exception as exc:
            logger.warning("[ournotes] 曲目详情失败", exc_info=True)
            return f"查询曲目详情失败：{exc}"

    @filter.llm_tool(name="ournotes_search_cards")
    async def tool_search_cards(
        self,
        event: AstrMessageEvent,
        query: str = "",
        limit: int = 10,
    ) -> str:
        """搜索《BanG Dream! Our Notes》卡牌。

        Args:
            query(string): 角色名、角色缩写、卡牌名或卡牌 ID
            limit(number): 返回条数上限，默认 10
        """
        if not self._cfg_bool("enable_llm_tools", True):
            return "Our Notes 工具已关闭。"
        err = await self._tool_ready()
        if err:
            return err
        try:
            cards = self.repo.search_cards(query, limit=max(1, min(int(limit or 10), 30))) if query else self.repo.cards[:10]
            if not cards:
                return f"没有找到匹配“{query}”的卡牌。"
            lines = []
            for card in cards:
                lines.append(
                    f"{card.id} | {'★' * card.rarity} | {localized_text(card, 'character', 'zh')} | "
                    f"{localized_text(card, 'title', 'zh')} | 技能：{localized_text(card, 'skill_name', 'zh')}"
                )
            return "卡牌搜索结果：\n" + "\n".join(lines)
        except Exception as exc:
            logger.warning("[ournotes] 搜索卡牌失败", exc_info=True)
            return f"搜索卡牌失败：{exc}"

    @filter.llm_tool(name="ournotes_card_detail")
    async def tool_card_detail(self, event: AstrMessageEvent, query: str) -> str:
        """查询单张卡牌的详细信息（角色、稀有度、三维、技能）。

        Args:
            query(string): 卡牌 ID 或卡牌名/角色名
        """
        err = await self._tool_ready()
        if err:
            return err
        try:
            text = str(query or "").strip()
            card = None
            if text.isdigit():
                card = next((item for item in self.repo.cards if item.id == int(text)), None)
            if card is None:
                matches = self.repo.search_cards(text, limit=1)
                card = matches[0] if matches else None
            if card is None:
                return f"没有找到卡牌“{query}”。"
            return "\n".join([
                f"{card.id} {'★' * card.rarity} {localized_text(card, 'character', 'zh')} · {localized_text(card, 'title', 'zh')}",
                f"乐队：{localized_text(card, 'band', 'zh')}",
                f"综合力：{card.performance + card.technic + card.visual}（表演 {card.performance} / 技巧 {card.technic} / 视觉 {card.visual}）",
                f"技能：{localized_text(card, 'skill_name', 'zh')}",
            ])
        except Exception as exc:
            logger.warning("[ournotes] 卡牌详情失败", exc_info=True)
            return f"查询卡牌详情失败：{exc}"

    @filter.llm_tool(name="ournotes_character_lookup")
    async def tool_character_lookup(self, event: AstrMessageEvent, query: str) -> str:
        """查询角色缩写或别名对应的角色。用户用 skk、tmr、mtm 这类缩写时先调用它。

        Args:
            query(string): 角色缩写、英文名或中文名，例如 skk、tomori、祥子
        """
        err = await self._tool_ready()
        if err:
            return err
        try:
            alias = resolve_character_alias(query)
            if alias is None:
                known = "、".join(sorted(key for key in CHARACTER_ALIASES if key.isascii()))
                return f"没有找到缩写“{query}”。已收录：{known}"
            return f"{query} → {alias.display}\n可用检索词：{'、'.join(alias.search_terms)}"
        except Exception as exc:
            logger.warning("[ournotes] 角色别名查询失败", exc_info=True)
            return f"查询角色失败：{exc}"

    @filter.llm_tool(name="ournotes_data_status")
    async def tool_status(self, event: AstrMessageEvent) -> str:
        """查询 Our Notes 本地数据版本、曲目数与卡牌数。"""
        err = await self._tool_ready()
        if err:
            return err
        meta = self.repo.metadata or {}
        return (
            f"数据版本：{meta.get('data_version', 'unknown')}\n"
            f"曲目数：{meta.get('song_count', len(self.repo.songs))}\n"
            f"卡牌数：{meta.get('card_count', len(self.repo.cards))}\n"
            f"同步时间：{meta.get('cached_at', 'unknown')}"
        )
