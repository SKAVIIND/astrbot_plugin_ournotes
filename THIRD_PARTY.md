# 第三方代码与数据说明

本插件的 `ournotes/data.py`、`ournotes/commands.py`、`ournotes/i18n.py`、
`ournotes/visuals.py`、`ournotes/chart_data.py` 来自：

- 项目：https://github.com/NeriWST/ournotes-qq-bot
- 作者：Bilibili @Adeliae
- 许可：MIT License

原项目版权声明适用上述代码。本插件对它们的修改：

- 移除 qq-botpy 和 aiohttp；图片渲染改为由 AstrBot 发送，依赖 Pillow；
- 移除 `/version/latest.json` 版本接口依赖，改为按 master 表内容 hash 生成版本；
- 卡图和谱面改为从 `assets.bdon.moe` 的新路径规则读取；
- 重写入口为 AstrBot 插件生命周期、指令和 LLM 工具；
- 文案中移除“查看大图”等图片相关描述。

## 数据来源

运行时从 `https://metadata.bdon.moe/master/*.json` 读取社区维护的 MasterData，
不使用游戏客户端或官方账号接口。

这不是 Bushiroad、bilibili 或 QQ 平台提供的正式公开 API。游戏内容、上游数据和
第三方素材的权利归各自权利人所有，不随本仓库分发。
