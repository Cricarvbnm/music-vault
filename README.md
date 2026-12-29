# music-vault

声明式音乐仓库管理器、多源元数据/歌词工作台与导出编译器。

## 特性

- **不可变原件 + 纯文本真源**：仅处理 `mp3`/`flac`，结构化 JSON 存放在音乐库目录（SMB/跨平台安全），本地 SQLite 缓存存放在本机用户缓存目录。
- **自定义多分组隔离**：内置通用 `default` 分组，可在设置中自由新增/配置任意分组（Collections）；各分组的原件与导出产物物理分开，共享全局作者规范表与导出标准。
- **通用导入方式**：支持拖放导入、单/多文件导入，以及任意文件夹扫描导入（可选复制到库内 `managed` 或只读引用原路径 `external_ref`，支持递归子目录）。
- **正交导出策略**：`format`（`mp3-v0` / `passthrough`）与 `loudness`（`replaygain` / `bake` / `none`，基准统一 `-18 LUFS`）完全解耦；改标签/歌词/封面绝不重编码音频。
- **多源元数据与自定义规则**：内置 MusicBrainz、iTunes Search、VGMdb、本地文件名源，以及声明式 `http_json` / `command` 自定义源规则（`<library>/providers/*.json`）和按字段合并优先级。
- **结构化双语歌词与内嵌**：统一以 JSON 保存原文与翻译（预留 `{汉字|假名}` 标音校验），自动编译为内嵌同步 `USLT` / `LYRICS`（SPL/LRC 同时间戳双行），清空冲突 `SYLT`。
- **原生桌面 GUI + 确定性 CLI**：`PySide6`（Qt6）原生界面与 `Typer` CLI 共享同一套 `core/` 引擎。

## 快速开始

```bash
# 安装依赖（使用 Python 3.12 + uv 隔离环境）
uv sync

# 启动原生桌面 GUI
uv run music-vault-gui

# CLI 初始化与管理
uv run music-vault init ./my-vault
uv run music-vault import-dir ./my-vault ./music-folder --collection default --mode managed --recursive
uv run music-vault audit ./my-vault --json
uv run music-vault build ./my-vault --profile default
```

## 自定义元数据 / 歌词源规则

在 `<library>/providers/` 下放置 `.json` 文件（非 `.example` 后缀）即可被自动加载。支持两种模式：

1. `kind: "http_json"`：声明式 HTTP GET 请求模板 + dot-path 字段映射 + 简单变换（`split`、`regex_replace`、`prefix`、`suffix`）。
2. `kind: "command"`：外部脚本/CLI，通过 stdin 接收查询 JSON，向 stdout 输出候选列表 JSON。

初始化后的 `<library>/providers/example_custom_http.json.example` 提供了完整示例。

## 测试

```bash
uv run pytest -v
```
