# music-vault

A clean, general-purpose desktop manager for local music libraries: **read-only directory sources → structured workspace truth → source-agnostic loudness-normalized exports**.

## Architecture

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

## Phase 1 Features

- Multiple read-only **Directory Sources** with recursive scanning, content-fingerprint relinking for renamed/moved files, and missing-file protection (metadata & lyrics are preserved).
- Refined **generic metadata**: Title, multi-value Artists, Composers, Album, Album Artists, Track/Total, Disc/Total, Year, multi-value Genres, Cover art (with drag-and-drop), Comment.
- Structured **multi-language lyrics**: Import `.lrc` (UTF-8, GB18030/GBK, Shift-JIS, UTF-16) or plain text, edit timestamps and arbitrary translation languages, live synchronized LRC preview.
- **Loudness normalization**: EBU R128 `-18 LUFS` ReplayGain 2.0 tags (non-destructive), optional 2-pass `loudnorm` baking for players without ReplayGain support, or `none`.
- **Flexible lyrics export**: `embed` (MP3 `USLT` / FLAC `LYRICS`, clearing conflicting `SYLT`), `sidecar` (`.lrc`), `both`, or `none`.
- Modern **three-pane Qt6 GUI**: sidebar navigation with live counts, track table with cover thumbnails and status badges, inspector with unsaved-change protection.

## Quick Start

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
uv run music-vault
```

## Development & Tests

```bash
uv run pytest -v
```

## Roadmap

- Phase 1 (current): General-purpose offline core & modern 3-pane desktop GUI (`mp3` / `flac`).
- Future: Additional audio formats (`m4a`, `ogg`, `opus`) via `AudioFormatHandler`, pluggable online metadata/lyrics sources, optional CLI / automation layer.
