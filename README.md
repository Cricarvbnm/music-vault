# Music Vault

[![Python](https://img.shields.io/badge/Python-3.12%20%7C%203.13-3776ab)](pyproject.toml)
[![License](https://img.shields.io/badge/license-AGPL--3.0--only-blue)](LICENSE)

English · [简体中文](README.zh-CN.md) · [CLI Guide](docs/cli.md) · [Source Protocol](docs/source-protocol.md)

Organize local MP3 and FLAC libraries, edit tags, cover art, and synced multi-language lyrics in an isolated workspace, and export loudness-normalized playback copies while keeping your original files strictly read-only.

![Music Vault desktop interface](docs/desktop.png)

## Features

- **Read-only originals & safe workspace**: Original `.mp3` and `.flac` files are never modified, moved, or deleted. Renamed or moved tracks reconnect automatically by content fingerprint, while tags, lyrics, and deduplicated covers live as plain JSON and image files in a separate workspace.
- **Tags, covers & multi-language lyrics**: Edit standard metadata and drag-and-drop cover art; import `.lrc` (UTF-8, GB18030/GBK, Shift-JIS, UTF-16) or plain text, edit timestamps, translations, and ruby/furigana annotations (`{base|reading}`), and export embedded or sidecar LRC / ELRC / TTML with configurable rendering templates and multi-layer layouts.
- **Online lookup & extensible sources**: Built-in MusicBrainz (+ Cover Art Archive), iTunes Search, and LRCLIB sources with per-field diff picking and safe batch fill-empty scraping. Extend with any language via the JSON Lines [Source Protocol](docs/source-protocol.md).
- **Loudness-normalized incremental export**: Export to original format, MP3, or FLAC with ReplayGain 2.0 tags (`-18 LUFS`), rendered gain, or no loudness change. Tag, cover, or lyrics-only edits re-tag incrementally without re-encoding audio.
- **JSON CLI**: Zero-Qt command-line interface (`music-vault`) with structured JSON output and schema self-discovery for scripting and AI agents. See the [CLI Guide](docs/cli.md).

## Quick Start

Requires Git, [`uv`](https://docs.astral.sh/uv/), and Python 3.12 or 3.13. The desktop interface supports English and Simplified Chinese (follows system language by default; switchable in **Settings**).

```bash
git clone https://github.com/Cricarvbnm/music-vault.git
cd music-vault
uv sync --locked --no-dev
uv run --no-dev music-vault gui
```

1. Click **+** next to **Local Folders** to add a music folder and scan it.
2. Select a track to edit metadata, cover art, or timed lyrics, or query online sources (batch scraping only fills empty fields).
3. Open **Export Profiles**, choose an output folder separate from your originals, and configure format, loudness, and lyrics options.
4. Export a single track to verify playback, then batch export.

## Optional FFmpeg

FFmpeg is not bundled. Scanning, editing, and original-format copies with loudness disabled work without it. For transcoding, resampling, or loudness processing, [install FFmpeg](https://ffmpeg.org/download.html) separately and either add it to `PATH` or select the executable in Settings.

## Build Windows Packages Locally

On Windows x64 with `uv`:

```powershell
uv run --locked python scripts/build_windows.py                     # portable ZIP + NSIS installer
uv run --locked python scripts/build_windows.py --target portable   # portable ZIP only
uv run --locked python scripts/build_windows.py --target installer  # NSIS installer only
```

Outputs are written to `dist/`. This script is intended for local self-builds; if you redistribute the generated binaries, you must comply with `AGPL-3.0-only` and the licenses of bundled third-party components (Qt/PySide6, mutagen, CPython, NSIS, etc.).

## CLI Examples

```bash
uv run --no-dev music-vault status
uv run --no-dev music-vault track list --view missing_lyrics --fields track_id,title
uv run --no-dev music-vault schema track-patch
```

## Backups & Security

- Back up both your original music library and your workspace directory (`uv run --no-dev music-vault status` prints active paths).
- Online lookup sends track metadata (such as title and artist) to the providers you enable.
- External sources run local commands with your user permissions. Only enable sources you trust.

## License

[GNU AGPL version 3 only](LICENSE) (`AGPL-3.0-only`). Third-party dependencies retain their own licenses. This license does not grant rights to any music, lyrics, or cover artwork.
