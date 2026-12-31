# Music Vault

[![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-3776ab)](pyproject.toml)
[![License](https://img.shields.io/badge/license-AGPL--3.0--only-blue)](LICENSE)

[English](README.md) · 简体中文 · [命令行指南](docs/cli.md#简体中文) · [数据源协议](docs/source-protocol.md#简体中文)

整理本地 MP3 和 FLAC 曲库，在独立工作区编辑标签、封面和多语歌词，并按不同播放器需求导出响度标准化副本；原始音频文件始终保持只读。

![Music Vault 桌面界面示例](docs/desktop.zh-CN.png)

## 核心特性

- **原曲只读与独立工作区**：绝不修改、移动或删除原始 `.mp3` / `.flac` 文件；文件改名或移动后可通过内容指纹重新关联，标签、歌词与去重封面以纯文本 JSON 和图片保存在独立工作区。
- **元数据、封面与多语歌词**：支持常规标签与拖拽换封面；支持导入 `.lrc`（自动兼容 UTF-8 / GB18030 / Shift-JIS / UTF-16）与纯文本，编辑时间轴、多语译文与假名/注音（`{base|reading}`），并按自定义模板与多层排版内嵌或另存 LRC / ELRC / TTML。
- **在线刮削与可扩展数据源**：内置 MusicBrainz（含 Cover Art Archive）、iTunes Search 与 LRCLIB，支持单曲逐字段对比勾选和安全批量补空；可通过语言无关的 JSON Lines [数据源协议](docs/source-protocol.md#简体中文) 扩展外部源。
- **响度标准化与增量导出**：支持保持原格式或导出为 MP3 / FLAC，可选 ReplayGain 2.0 标签（`-18 LUFS`）、直接烘焙响度或关闭；仅修改标签、歌词或封面时原地重打标签，不重复转码。
- **JSON 命令行入口**：不依赖 Qt 的 `music-vault` CLI，统一输出结构化 JSON 并内置 Schema 自省，便于脚本和 AI 工具调用，详见 [命令行指南](docs/cli.md#简体中文)。

## 快速开始

需要 Git、[`uv`](https://docs.astral.sh/uv/) 以及 Python 3.12 或 3.13。桌面界面支持简体中文与英文（默认跟随系统语言，可在 **设置** 中切换）。

```bash
git clone https://github.com/Cricarvbnm/music-vault.git
cd music-vault
uv sync --locked --no-dev
uv run --no-dev music-vault gui
```

1. 在左侧 **本地目录** 旁点击 **+**，添加音乐目录并扫描。
2. 选中曲目编辑元数据、封面或时间轴歌词，也可从内置源刮削（批量刮削只补空缺，不覆盖已有内容）。
3. 打开 **导出配置**，选择与原曲库分开的输出目录，按需设置格式、响度与歌词导出方式。
4. 先导出一首试听确认效果，再批量导出。

## 可选的 FFmpeg

本软件不捆绑 FFmpeg。扫描、编辑以及「保持原格式」且关闭响度处理的导出均可离线直接使用。转码、重采样、测量响度或调整音量时，请自行安装 [FFmpeg](https://ffmpeg.org/download.html)，加入系统 `PATH` 或在「设置」中指定可执行文件路径。

## 本地构建 Windows 安装包

在 Windows x64 环境安装 `uv` 后运行：

```powershell
uv run --locked python scripts/build_windows.py                     # 同时生成便携 ZIP 与 NSIS 安装程序
uv run --locked python scripts/build_windows.py --target portable   # 仅生成便携 ZIP
uv run --locked python scripts/build_windows.py --target installer  # 仅生成 NSIS 安装程序
```

产物输出到 `dist/`。脚本仅供本地自建自用；若将生成的 ZIP/EXE 再分发给他人，需自行履行 `AGPL-3.0-only` 及所含第三方组件（Qt/PySide6、mutagen、CPython、NSIS 等）的许可与源码义务。

## 命令行示例

```bash
uv run --no-dev music-vault status
uv run --no-dev music-vault track list --view missing_lyrics --fields track_id,title
uv run --no-dev music-vault schema track-patch
```

## 备份与安全

- 请同时备份原始音乐目录和工作区目录（运行 `uv run --no-dev music-vault status` 可查看当前路径）。
- 在线刮削会向已启用的服务发送曲名、艺人等信息。
- 外部数据源会以当前用户权限运行本地程序，仅启用你信任的来源。

## 许可证

本项目代码仅采用 [GNU AGPL 第 3 版](LICENSE)（`AGPL-3.0-only`）。第三方依赖保留各自许可；项目许可不授予任何音乐、歌词或封面的使用权。
