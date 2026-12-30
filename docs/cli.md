# music-vault CLI Guide

[English](#english) | [简体中文](#简体中文)

---

## English

`music-vault` provides a lean, zero-extra-dependency, **AI-first JSON CLI** that covers the complete workflow without importing PySide6/Qt. Use `music-vault gui` (or `music-vault-gui`) to launch the desktop GUI.

### Global Contract

- **Output**: UTF-8 JSON printed to `stdout` (`indent=2`). No ANSI tables or interactive prompts.
- **Errors**: `{"ok": false, "error": {"code": "...", "message": "..."}}` printed to `stderr` with empty `stdout`.
- **Exit codes**: `0` success, `1` runtime error, `2` usage/validation error, `3` not found.
- **Global options** (`--workspace`, `--cache-db`, `--sources-dir` are accepted before or after the subcommand; `--proxy` goes before the subcommand):
  `music-vault [--workspace DIR] [--cache-db PATH] [--sources-dir DIR] [--proxy URL] <command> ...`
- **Global config safety**: `config set --workspace-dir` / `--proxy` refuses to run while `--workspace` override is active unless `--global` is explicitly passed.

### Schema Self-Discovery

Inspect exact JSON Schemas before constructing payloads:

```bash
music-vault schema lyrics
music-vault schema lyrics-patch
music-vault schema track-patch
music-vault schema export-profile
```

### Command Reference

```bash
# Status & configuration
music-vault status
music-vault config show
music-vault config set --proxy http://127.0.0.1:7890

# Local read-only directory sources (folders)
music-vault folder add "D:/Music/Library" --name "Library" --recursive
music-vault folder list
music-vault folder scan --all

# Query, measure, edit & delete tracks
music-vault track list --view missing_lyrics --format flac --missing-field year,genres --sort duration --desc --fields track_id,title,duration_ms
music-vault track list --missing-field ruby --fields track_id,title,has_ruby
music-vault track show <track_id>
music-vault track loudness <track_id> --target-lufs -14.0
music-vault track edit <track_id> --album "" --artist "Artist A" --artist "Artist B" --dry-run
music-vault track edit <track_id> --patch-json patch.json
music-vault track cover <track_id> --set cover.png
music-vault track cover <track_id> --export out.png
music-vault track cover <track_id> --clear
music-vault track delete --orphaned --dry-run

# Structured multi-language lyrics (supports ruby syntax: {漢字|かんじ} and word timings)
music-vault track lyrics show <track_id>
music-vault track lyrics set <track_id> lyrics.json
music-vault track lyrics patch <track_id> patch.json --dry-run
music-vault track lyrics patch <track_id> --lang ja
music-vault track lyrics import <track_id> song.lrc --translation zh=song.zh.lrc --lang ja
music-vault track lyrics export <track_id> --layout same_ts --trans-lang zh --ruby-mode inline --ruby-template "{base}({reading})"
music-vault track lyrics export <track_id> --format elrc --ruby-mode inline --trans-lang zh
music-vault track lyrics export <track_id> --format ttml --ruby-mode inline --trans-lang zh
music-vault track lyrics export <track_id> --layout inline --no-translation --ruby-mode separate_line
music-vault track lyrics clear <track_id>

# Online scraper plugins (source.json; secrets are always masked)
music-vault source list --enabled-only
music-vault source add ./my-source --link
music-vault source config <source_id> --set api_key=YOUR_KEY
music-vault source test <source_id> --metadata --title "Track Title" --duration-ms 210000 --compact
music-vault source enable <source_id>
music-vault source disable <source_id>
music-vault source remove <source_id>

# Online scraping (compact read-only preview by default; returns search_id for drift-free --apply)
music-vault scrape metadata <track_id> --limit 5
music-vault scrape metadata <track_id> --limit 5 --verbose
music-vault scrape metadata <track_id> --apply --search-id <search_id> --pick 2 --fields album,cover
music-vault scrape lyrics <track_id> --apply --search-id <search_id> --pick 1 --merge-translations
music-vault scrape batch --folder <folder_id> --view missing_lyrics
music-vault scrape batch --folder <folder_id> --view missing_lyrics --apply

# Export profiles & incremental loudness-normalized exports (returns summary + per-track items)
music-vault export profiles
music-vault export profiles --save-json profile.json
music-vault export run --profile portable-mp3 --folder <folder_id> --dry-run
music-vault export run --profile portable-mp3 --folder <folder_id>

# Desktop GUI
music-vault gui
```

---

## 简体中文

`music-vault` 提供精简、零额外依赖、**面向 AI 的纯 JSON CLI**，在不加载 PySide6/Qt 的前提下覆盖完整工作流。使用 `music-vault gui`（或 `music-vault-gui`）启动桌面界面。

### 全局契约

- **输出**：默认向 `stdout` 输出 UTF-8 JSON（`indent=2`），无彩色表格，无交互提示。
- **错误**：向 `stderr` 输出 `{"ok": false, "error": {"code": "...", "message": "..."}}`，`stdout` 保持为空。
- **退出码**：`0` 成功、`1` 运行错误、`2` 参数/校验错误、`3` 资源不存在。
- **全局选项**（`--workspace`、`--cache-db`、`--sources-dir` 可置于子命令前后；`--proxy` 需置于子命令前）：
  `music-vault [--workspace DIR] [--cache-db PATH] [--sources-dir DIR] [--proxy URL] <command> ...`
- **全局配置保护**：使用 `--workspace` 覆盖时，`config set --workspace-dir` / `--proxy` 默认拒绝修改宿主机全局设置，需显式加 `--global` 确认。

### Schema 自省

构造复杂 JSON 输入前可直接查询准确结构（含 `ruby` 注音与清空语义说明）：

```bash
music-vault schema lyrics
music-vault schema lyrics-patch
music-vault schema track-patch
music-vault schema export-profile
```

### 常用命令速查

```bash
# 状态与配置
music-vault status
music-vault config show
music-vault config set --proxy http://127.0.0.1:7890

# 本地只读目录歌曲源（folder）
music-vault folder add "D:/Music/Library" --name "Library" --recursive
music-vault folder list
music-vault folder scan --all

# 曲目查询、响度测量、编辑与清理
music-vault track list --view missing_lyrics --format flac --missing-field year,genres --sort duration --desc --fields track_id,title,duration_ms
music-vault track list --missing-field ruby --fields track_id,title,has_ruby
music-vault track show <track_id>
music-vault track loudness <track_id> --target-lufs -14.0
music-vault track edit <track_id> --album "" --artist "Artist A" --artist "Artist B" --dry-run
music-vault track edit <track_id> --patch-json patch.json
music-vault track cover <track_id> --set cover.png
music-vault track cover <track_id> --export out.png
music-vault track cover <track_id> --clear
music-vault track delete --orphaned --dry-run

# 结构化多语歌词（支持 ruby 注音：{漢字|かんじ} 与逐字时间轴）
music-vault track lyrics show <track_id>
music-vault track lyrics set <track_id> lyrics.json
music-vault track lyrics patch <track_id> patch.json --dry-run
music-vault track lyrics patch <track_id> --lang ja
music-vault track lyrics import <track_id> song.lrc --translation zh=song.zh.lrc --lang ja
music-vault track lyrics export <track_id> --layout same_ts --trans-lang zh --ruby-mode inline --ruby-template "{base}({reading})"
music-vault track lyrics export <track_id> --format elrc --ruby-mode inline --trans-lang zh
music-vault track lyrics export <track_id> --format ttml --ruby-mode inline --trans-lang zh
music-vault track lyrics export <track_id> --layout inline --no-translation --ruby-mode separate_line
music-vault track lyrics clear <track_id>

# 在线刮削源（source.json；敏感项永远脱敏）
music-vault source list --enabled-only
music-vault source add ./my-source --link
music-vault source config <source_id> --set api_key=YOUR_KEY
music-vault source test <source_id> --metadata --title "Track Title" --duration-ms 210000 --compact
music-vault source enable <source_id>
music-vault source disable <source_id>
music-vault source remove <source_id>

# 在线刮削（默认输出精简只读预览并返回 search_id，用于无漂移 --apply）
music-vault scrape metadata <track_id> --limit 5
music-vault scrape metadata <track_id> --limit 5 --verbose
music-vault scrape metadata <track_id> --apply --search-id <search_id> --pick 2 --fields album,cover
music-vault scrape lyrics <track_id> --apply --search-id <search_id> --pick 1 --merge-translations
music-vault scrape batch --folder <folder_id> --view missing_lyrics
music-vault scrape batch --folder <folder_id> --view missing_lyrics --apply

# 导出配置与增量响度标准化导出（返回汇总统计与单曲 items 明细）
music-vault export profiles
music-vault export profiles --save-json profile.json
music-vault export run --profile portable-mp3 --folder <folder_id> --dry-run
music-vault export run --profile portable-mp3 --folder <folder_id>

# 启动桌面界面
music-vault gui
```
