# Our Notes 查询插件

AstrBot 插件，用于查询《BanG Dream! Our Notes》的曲目、谱面和卡牌。

> 本项目改编自 [NeriWST/ournotes-qq-bot](https://github.com/NeriWST/ournotes-qq-bot)
> （作者 Bilibili @Adeliae，MIT License）。原项目的 QQ 官方机器人接入、CLI 和菜单被移除，
> 数据缓存与检索逻辑保留并适配为 AstrBot 插件。详见 [THIRD_PARTY.md](THIRD_PARTY.md)。


- **保留**：MasterData 缓存、归一化检索、角色别名、罗马字搜索、模糊匹配、分页、文案和图片渲染；
- **移除**：qq-botpy WebSocket 框架、CLI 启动器、QQ 菜单和菜单安装。

## 数据与图片

```text
MasterData   https://metadata.bdon.moe/master/*.json
图片         https://assets.bdon.moe/{asset_language}/{key}/{name}.webp
谱面 JSON    https://assets.bdon.moe/{asset_language}/Live/MusicScore/<chart_file>/<name>.json
```

缓存：

```text
data/plugin_data/astrbot_plugin_ournotes/
├── cache.json        # 曲目/卡牌
├── asset-cache/      # 封面、卡图
├── chart-cache/      # 谱面 JSON
└── images/           # 渲染结果，默认保留 60 分钟
```

默认每 6 小时同步一次。

## 指令

```text
/查曲 [歌名或ID] [等级] [页N]        → 歌曲列表图
/查谱面 <歌名或ID> [难度]            → 谱面图（含音符分布）
/查卡 <角色名或卡牌ID> [页N]         → 卡牌列表图；输入卡牌 ID 返回卡面详情图
/查缩写 <缩写>
/数据状态
/帮助
/ournotes_sync                       # 管理员手动同步
```

示例：

```text
/查曲 迷星叫
/查曲 mayoiuta
/查曲 mygo 27
/查卡 skk
/查卡 1
/查谱面 1 EXPERT
```

英文/日文指令同样可用：`/song`、`/chart`、`/card`、`/abbrev`、`/曲`、`/譜面`、`/カード`。

图片生成失败时自动回退成文本回复。

## LLM 工具

开启后模型会从用户消息里自行决定调用哪个工具：

| 工具 | 说明 |
|---|---|
| `ournotes_search_songs` | 按歌名/乐队/ID/等级搜索曲目 |
| `ournotes_song_detail` | 单曲详情（乐队、作曲、各难度等级和 Notes） |
| `ournotes_search_cards` | 按角色/缩写/卡名/ID 搜索卡牌 |
| `ournotes_card_detail` | 单卡详情（稀有度、三维、技能） |
| `ournotes_character_lookup` | 角色缩写/别名查询（skk、tmr、mtm…） |
| `ournotes_data_status` | 本地数据版本和条数 |

例如用户说“迷星叫 Ex 多少级”“skk 有哪些卡”“帮我看看这张卡”，模型会自己选工具。

## 检索规则

- NFKC 归一化，大小写和全半角折叠；
- 片假名折叠到平假名，`-`、`·`、`?` 等标点忽略；
- 英文罗马字自动推导假名，例如 `mayoiuta` → `まよいうた`；
- 25 名角色别名表（`skk`、`tmr`、`mtm`、`umr`…）；
- 纯数字优先按 ID 匹配；
- 等级 `27` 包含显示等级 27.5，`27.5` 精确匹配；
- 模糊匹配阈值：短词 0.75，长词 0.62。

## 与上游的差异

| 原实现 | 本插件 |
|---|---|
| `/version/latest.json` 取版本 | 接口 404，改为直接拉 master 表并用内容 hash 当版本 |
| 卡图清单 `images.json` | 已失效，改用 `assets.bdon.moe` 的路径规则直接拼 URL |
| 谱面 JSON `storage.bdon.moe/...` | 已失效，改用 `assets.bdon.moe/{lang}/Live/MusicScore/...` |
| aiohttp 图片兜底下载 | 去掉，只用标准库 urllib |
| 图片字节交给 QQ 上传 | 落地成文件，交给 AstrBot `image_result` |

## 配置

| 配置 | 默认 | 说明 |
|---|---|---|
| `enabled` | true | 总开关 |
| `data_base` | `https://metadata.bdon.moe` | MasterData 数据源 |
| `asset_api` | `https://assets.bdon.moe` | 图片/谱面资源服务 |
| `asset_language` | `zh-Hans` | 图片语言：`zh-Hans`/`zh-Hant`/`ja`/`en`/`ko` |
| `enable_images` | true | 图片回复开关 |
| `image_retention_minutes` | 60 | 生成图片保留时长 |
| `cache_ttl_hours` | 6 | 数据缓存有效期 |
| `auto_sync` | true | 自动同步 |
| `sync_interval_seconds` | 21600 | 同步检查间隔 |
| `default_locale` | zh | 帮助默认语言 |
| `enable_commands` | true | 启用指令 |
| `enable_llm_tools` | true | 启用 LLM 工具 |
| `page_size` | 16 | 列表每页条数 |
| `http_timeout_seconds` | 20 | 下载超时 |

首次启动会在后台同步数据（约 20 秒），期间指令会提示“数据尚未就绪”。


## 原项目

- 仓库：[NeriWST/ournotes-qq-bot](https://github.com/NeriWST/ournotes-qq-bot)
- 作者：Bilibili @Adeliae
- 许可：MIT License

本插件保留了原项目的 `ournotes/data.py`、`commands.py`、`i18n.py`、`visuals.py`、
`chart_data.py`，并做了以下适配：

- 移除 qq-botpy WebSocket 接入、CLI 启动器、QQ 菜单安装；
- 移除已失效的 `/version/latest.json` 版本接口，改用 master 表内容 hash；
- 图片和谱面改从 `assets.bdon.moe` 的新路径规则读取；
- 增加 AstrBot 指令、LLM 工具、定时同步和图片回复。

完整说明见 [THIRD_PARTY.md](THIRD_PARTY.md)。

## 许可

保留的上游代码由 Bilibili @Adeliae 以 MIT License 授权，详见 `THIRD_PARTY.md`。
游戏内容、上游数据和第三方素材不属于该许可范围。
