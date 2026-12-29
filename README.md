# music-vault

[English](#english) | [简体中文](#简体中文)

---

## English

A clean, general-purpose desktop manager for local music libraries: **read-only directory sources → structured workspace truth → source-agnostic loudness-normalized exports**.

### Architecture

```mermaid
flowchart LR
    S["Directory Sources (Read-Only)"] -->|"Manual scan + fingerprint relink"| W["Workspace (Plain-Text JSON + Covers)"]
    W -->|"Local SQLite cache"| UI["Three-Pane Desktop GUI (PySide6)"]
    W -->|"User selection + Export Profile"| E["Exported Library (MP3 / FLAC / Passthrough)"]
```

- **Read-only sources**: Your original `.mp3` and `.flac` files are never modified, moved, or deleted.
- **Plain-text workspace truth**: Metadata, multi-language lyrics, and deduplicated covers live cleanly in your workspace directory (default: OS user-data directory; customizable in Settings).
- **Local SQLite index**: Stored strictly in the OS local cache directory for instant filtering and search, safe even when the workspace or sources live on a network share (SMB/NFS).
- **Decoupled export profiles**: Export rules (`path_template`, `format`, `loudness`, `lyrics_mode`) are independent of any specific source. Choose any tracks (single, multi-select, current view, or entire source) and export incrementally—tag/lyrics/cover-only edits re-tag in place without re-encoding audio.

### Phase 1 Features

- Multiple read-only **Directory Sources** with recursive scanning, content-fingerprint relinking for renamed/moved files, and missing-file protection (metadata & lyrics are preserved).
- Refined **generic metadata**: Title, multi-value Artists, Composers, Album, Album Artists, Track/Total, Disc/Total, Year, multi-value Genres, Cover art (with drag-and-drop), Comment.
- Structured **multi-language lyrics**: Import `.lrc` (UTF-8, GB18030/GBK, Shift-JIS, UTF-16) or plain text, edit timestamps and arbitrary translation languages, live synchronized LRC preview, and embedded compilation (MP3 `USLT` / FLAC `LYRICS`, clearing conflicting `SYLT`).
- **Loudness normalization**: EBU R128 `-18 LUFS` ReplayGain 2.0 tags (non-destructive), optional 2-pass `loudnorm` baking for players without ReplayGain support, or `none`.
- **Flexible lyrics export**: `embed`, `sidecar` (`.lrc`), `both`, or `none`, with `bilingual_same_ts`, `bilingual_inline`, or `original_only` templates.
- Modern **three-pane Qt6 GUI**: sidebar navigation with live counts, track table with cover thumbnails and status badges, inspector with unsaved-change protection.

### Quick Start

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run music-vault
```

### Development & Tests

```bash
uv run pytest -v
```

### Roadmap

- Phase 1 (current): General-purpose offline core & modern 3-pane desktop GUI (`mp3` / `flac`).
- Future: Additional audio formats (`m4a`, `ogg`, `opus`) via `AudioFormatHandler`, pluggable online metadata/lyrics sources, optional CLI / automation layer.

---

## 简体中文

简洁、通用的本地音乐库桌面管理器：**只读目录歌曲源 → 结构化工作区真源 → 与源解耦的响度标准化导出**。

### 架构概览

```mermaid
flowchart LR
    S["目录歌曲源（只读）"] -->|"手动扫描 + 指纹重连"| W["工作区真源（纯文本 JSON + 封面）"]
    W -->|"本地 SQLite 缓存"| UI["现代三栏桌面界面（PySide6）"]
    W -->|"自由选曲 + 导出配置"| E["导出曲库（MP3 / FLAC / 直通）"]
```

- **只读歌曲源**：永远不会修改、移动或删除你的原始 `.mp3` / `.flac` 文件。
- **纯文本工作区真源**：元数据、多语种歌词与按哈希去重的封面集中存放在工作区目录（默认使用系统应用数据目录，可在设置中切换）。
- **本地 SQLite 索引**：始终保存在本机缓存目录以支持即时搜索与筛选，即使工作区或歌曲源位于网络共享（SMB/NFS）也安全可靠。
- **解耦的导出配置**：导出规则（`path_template`、`format`、`loudness`、`lyrics_mode`）不绑定任何特定歌曲源。可按单曲、多选、当前视图或整个歌曲源自由增量导出；仅修改元数据、歌词或封面时原地重打标签，不重编码音频。

### Phase 1 功能

- **多目录歌曲源**：支持递归扫描、按内容指纹自动认回外部改名/移动的文件，原文件缺失时仅标记状态而不删除已编辑的元数据与歌词。
- **精炼通用元数据**：标题、多值艺术家、作曲、专辑、专辑艺术家、曲目号/总数、碟号/总数、年份、多值流派、封面（支持拖放更换）与备注。
- **结构化多语歌词**：支持导入 `.lrc`（自动兼容 UTF-8 / GB18030 / Shift-JIS / UTF-16）与纯文本，编辑时间轴与任意语种译文，提供实时同步 LRC 预览，并编译内嵌至音频（MP3 `USLT` / FLAC `LYRICS`，主动清除冲突 `SYLT`）。
- **响度标准化**：支持 EBU R128 `-18 LUFS` ReplayGain 2.0 无损标签、可选两遍 `loudnorm` 烘焙（兼容不支持 ReplayGain 的播放器）或关闭（`none`）。
- **灵活歌词导出模式**：支持 `embed`（内嵌）、`sidecar`（外置 `.lrc`）、`both`（两者兼有）或 `none`（不导出），排版支持同时间戳双行（`bilingual_same_ts`）、单行拼接（`bilingual_inline`）或仅原文（`original_only`）。
- **现代三栏 Qt6 界面**：左侧导航与实时计数、中间带封面缩略图与状态徽标的曲目列表、右侧带未保存变更保护的检视器。

### 快速开始

需要 Python 3.12+ 与 [`uv`](https://docs.astral.sh/uv/)。

```bash
uv sync
uv run music-vault
```

### 开发与测试

```bash
uv run pytest -v
```

### 路线图

- Phase 1（当前）：通用离线核心与现代三栏桌面端界面（支持 `mp3` / `flac`）。
- 后续计划：通过 `AudioFormatHandler` 扩展更多音频格式（`m4a`、`ogg`、`opus`）、可插拔在线元数据/歌词源、可选 CLI / 自动化层。
