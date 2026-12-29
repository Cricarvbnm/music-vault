"""End-to-end offline tests for the AI-first JSON CLI."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from music_vault import cli
from music_vault.audio.ffmpeg_tools import resolve_ffmpeg

# Valid minimal 1x1 PNG
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _gen_mp3(ffmpeg_exe: str, out: Path, freq: int = 440) -> None:
    subprocess.run(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration=1.0",
            "-ar",
            "44100",
            str(out),
        ],
        check=True,
        capture_output=True,
    )


def _run_cli(capsys: Any, global_args: list[str], cmd_args: list[str]) -> tuple[int, Any, Any]:
    code = cli.main(global_args + cmd_args)
    captured = capsys.readouterr()
    out_obj = json.loads(captured.out) if captured.out.strip() else None
    err_obj = json.loads(captured.err) if captured.err.strip() else None
    return code, out_obj, err_obj


class _CoverHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(_TINY_PNG)))
        self.end_headers()
        self.wfile.write(_TINY_PNG)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def _write_mock_source(root: Path, cover_url: str) -> Path:
    src_dir = root / "mock_source"
    src_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schemaVersion": 1,
        "id": "mock.test",
        "name": "Mock Test Source",
        "version": "1.0.0",
        "command": ["{python}", "{source_dir}/source.py"],
        "capabilities": ["metadata", "lyrics"],
        "supportsDetail": True,
        "persistent": False,
        "timeoutSec": 10,
        "rateLimitMs": 0,
        "settings": [
            {"key": "api_key", "label": "API Key", "type": "password", "secret": True},
            {"key": "region", "label": "Region", "type": "text", "default": "jp", "secret": False},
        ],
    }
    (src_dir / "source.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    script = f"""
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    act = req.get("action")
    rid = req.get("id")
    if act == "searchMetadata":
        res = [{{
            "id": "m1",
            "title": "Scraped Title",
            "artists": ["Mock Artist"],
            "album": "Mock Album",
            "genres": ["Pop"],
            "year": "2024",
            "durationMs": 1000,
            "coverUrl": "{cover_url}",
        }}]
    elif act == "getMetadataDetail":
        res = {{
            "id": "m1",
            "title": "Scraped Title",
            "artists": ["Mock Artist"],
            "album": "Mock Album",
            "genres": ["Pop"],
            "year": "2024",
            "durationMs": 1000,
            "coverUrl": "{cover_url}",
        }}
    elif act == "searchLyrics":
        res = [{{
            "id": "l1",
            "title": "Mock Song",
            "artists": ["Mock Artist"],
            "durationMs": 1000,
            "hasSynced": True,
        }}]
    elif act == "getLyrics":
        res = {{
            "format": "lrc",
            "lang": "ja",
            "lrc": "[00:00.50]こんにちは\\n",
            "translations": {{"zh": "[00:00.50]你好\\n"}},
        }}
    else:
        res = []
    sys.stdout.write(json.dumps({{"id": rid, "ok": True, "result": res}}) + "\\n")
    sys.stdout.flush()
"""
    (src_dir / "source.py").write_text(script.strip() + "\n", encoding="utf-8")
    return src_dir


def test_zero_qt_help_schema_and_error_contract(tmp_path: Path, capsys: Any) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", "import sys, music_vault.cli; assert 'PySide6' not in sys.modules; print('OK')"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.strip() == "OK"

    # No args prints help and exits 0
    assert cli.main([]) == 0
    help_cap = capsys.readouterr()
    assert "music-vault" in help_cap.out

    g = ["--workspace", str(tmp_path / "ws"), "--cache-db", str(tmp_path / "cache.sqlite3")]

    # Invalid flag -> exit 2 + JSON error on stderr, empty stdout
    code, out, err = _run_cli(capsys, g, ["track", "list", "--nope"])
    assert code == 2
    assert out is None
    assert err["ok"] is False
    assert err["error"]["code"] == "USAGE_ERROR"

    # Missing track -> exit 3 + NOT_FOUND
    code, out, err = _run_cli(capsys, g, ["track", "show", "trk_missing"])
    assert code == 3
    assert out is None
    assert err["error"]["code"] == "NOT_FOUND"

    # Schema self-discovery
    for target in ("lyrics", "track-patch", "export-profile"):
        code, out, err = _run_cli(capsys, g, ["schema", target])
        assert code == 0 and err is None
        assert out["target"] == target
        assert isinstance(out["schema"], dict)


def test_cli_full_offline_library_and_export_loop(tmp_path: Path, capsys: Any) -> None:
    ffmpeg_exe = resolve_ffmpeg()
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    _gen_mp3(ffmpeg_exe, music_dir / "Alpha Song - Artist One.mp3", freq=440)
    _gen_mp3(ffmpeg_exe, music_dir / "Beta Song - Artist Two.mp3", freq=550)

    g = ["--workspace", str(tmp_path / "ws"), "--cache-db", str(tmp_path / "cache.sqlite3")]

    code, folder, _ = _run_cli(capsys, g, ["folder", "add", str(music_dir), "--name", "Local", "--recursive"])
    assert code == 0 and folder["id"].startswith("src_")
    fid = folder["id"]

    code, flist, _ = _run_cli(capsys, g, ["folder", "list"])
    assert code == 0 and len(flist["folders"]) == 1

    code, scan, _ = _run_cli(capsys, g, ["folder", "scan", "--all"])
    assert code == 0 and scan["results"][0]["added"] == 2

    code, st, _ = _run_cli(capsys, g, ["status"])
    assert code == 0 and st["counts"]["all"] == 2

    # Pagination
    code, page1, _ = _run_cli(capsys, g, ["track", "list", "--limit", "1", "--offset", "0"])
    assert code == 0 and page1["total"] == 2 and page1["count"] == 1 and page1["has_more"] is True
    tid = page1["tracks"][0]["track_id"]

    code, shown, _ = _run_cli(capsys, g, ["track", "show", tid])
    assert code == 0 and shown["source_exists"] is True

    # Edit dry-run + diff + clear + list replace
    code, dry, _ = _run_cli(
        capsys,
        g,
        ["track", "edit", tid, "--album", "", "--artist", "A1", "--artist", "A2", "--track-number", "3", "--dry-run"],
    )
    assert code == 0 and dry["dry_run"] is True
    assert "artists" in dry["changed_fields"] and dry["diff"]["artists"]["after"] == ["A1", "A2"]
    assert dry["meta"]["track_number"] == 3

    # Patch JSON applies changes
    patch_file = tmp_path / "patch.json"
    patch_file.write_text(json.dumps({"album": "Edited Album", "track_number": 5}), encoding="utf-8")
    code, edited, _ = _run_cli(capsys, g, ["track", "edit", tid, "--patch-json", str(patch_file)])
    assert code == 0 and edited["meta"]["album"] == "Edited Album" and edited["meta"]["track_number"] == 5

    # Protected field rejected
    bad_patch = tmp_path / "bad_patch.json"
    bad_patch.write_text(json.dumps({"track_id": "hacked"}), encoding="utf-8")
    code, _, err = _run_cli(capsys, g, ["track", "edit", tid, "--patch-json", str(bad_patch)])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    # Cover set / export / clear / invalid
    png_path = tmp_path / "cover.png"
    png_path.write_bytes(_TINY_PNG)
    code, cov, _ = _run_cli(capsys, g, ["track", "cover", tid, "--set", str(png_path)])
    assert code == 0 and cov["cover_hash"]
    exp_cov = tmp_path / "out_cover.png"
    code, cov_exp, _ = _run_cli(capsys, g, ["track", "cover", tid, "--export", str(exp_cov)])
    assert code == 0 and exp_cov.read_bytes() == _TINY_PNG
    code, _, _ = _run_cli(capsys, g, ["track", "cover", tid, "--clear"])
    assert code == 0

    bad_img = tmp_path / "bad.bin"
    bad_img.write_bytes(b"not an image at all")
    code, _, err = _run_cli(capsys, g, ["track", "cover", tid, "--set", str(bad_img)])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    # Structured lyrics set (valid ruby + invalid ruby mismatch)
    valid_lyr = tmp_path / "lyr.json"
    valid_lyr.write_text(
        json.dumps(
            {
                "lang": "ja",
                "lines": [
                    {
                        "start_ms": 1000,
                        "text": "漢字の歌",
                        "ruby": "{漢字|かんじ}の{歌|うた}",
                        "translations": {"zh": "汉字之歌"},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code, lres, _ = _run_cli(capsys, g, ["track", "lyrics", "set", tid, str(valid_lyr)])
    assert code == 0 and lres["line_count"] == 1

    bad_lyr = tmp_path / "bad_lyr.json"
    bad_lyr.write_text(
        json.dumps({"lines": [{"start_ms": 0, "text": "wrong", "ruby": "{漢字|かんじ}"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    code, _, err = _run_cli(capsys, g, ["track", "lyrics", "set", tid, str(bad_lyr)])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    code, lrc_out, _ = _run_cli(capsys, g, ["track", "lyrics", "export", tid, "--ruby", "--trans-lang", "zh"])
    assert code == 0 and "漢字" in lrc_out["lrc"] and "汉字之歌" in lrc_out["lrc"]

    # Import LRC + translation
    p_lrc = tmp_path / "main.lrc"
    t_lrc = tmp_path / "zh.lrc"
    p_lrc.write_text("[00:01.00]Hello\n", encoding="utf-8")
    t_lrc.write_text("[00:01.00]你好\n", encoding="utf-8")
    code, imp, _ = _run_cli(
        capsys,
        g,
        ["track", "lyrics", "import", tid, str(p_lrc), "--translation", f"zh={t_lrc}", "--lang", "en"],
    )
    assert code == 0 and imp["lyrics"]["lines"][0]["translations"]["zh"] == "你好"

    code, _, _ = _run_cli(capsys, g, ["track", "lyrics", "clear", tid])
    assert code == 0
    code, lshow, _ = _run_cli(capsys, g, ["track", "lyrics", "show", tid])
    assert code == 0 and lshow["lines"] == []

    # Export profiles CRUD
    prof_file = tmp_path / "prof.json"
    prof_file.write_text(
        json.dumps({"id": "custom-test", "name": "Custom Test", "format": "mp3-v0", "loudness": "replaygain"}),
        encoding="utf-8",
    )
    code, profs, _ = _run_cli(capsys, g, ["export", "profiles", "--save-json", str(prof_file)])
    assert code == 0 and any(p["id"] == "custom-test" for p in profs["profiles"])
    code, profs, _ = _run_cli(capsys, g, ["export", "profiles", "--delete", "custom-test"])
    assert code == 0 and all(p["id"] != "custom-test" for p in profs["profiles"])

    # Export dry-run + real run + idempotent skip
    code, plan, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid, "--dry-run"])
    assert code == 0 and plan["dry_run"] is True and plan["count"] == 2
    assert all(a["output"].endswith(".mp3") for a in plan["actions"])

    code, exp1, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid])
    assert code == 0 and exp1["exported"] == 2
    code, exp2, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid])
    assert code == 0 and exp2["skipped"] == 2


def test_cli_sources_and_scrape_loop_with_mock(tmp_path: Path, capsys: Any) -> None:
    server = HTTPServer(("127.0.0.1", 0), _CoverHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        ffmpeg_exe = resolve_ffmpeg()
        music_dir = tmp_path / "music"
        music_dir.mkdir()
        _gen_mp3(ffmpeg_exe, music_dir / "Mock Song - Initial Artist.mp3", freq=440)

        mock_dir = _write_mock_source(tmp_path, f"http://127.0.0.1:{port}/cover.png")
        g = [
            "--workspace",
            str(tmp_path / "ws"),
            "--cache-db",
            str(tmp_path / "cache.sqlite3"),
            "--sources-dir",
            str(tmp_path / "sources"),
        ]

        code, fld, _ = _run_cli(capsys, g, ["folder", "add", str(music_dir)])
        assert code == 0
        fid = fld["id"]
        code, _, _ = _run_cli(capsys, g, ["folder", "scan", fid])
        assert code == 0
        code, tlist, _ = _run_cli(capsys, g, ["track", "list"])
        tid = tlist["tracks"][0]["track_id"]

        # Disable built-in sources so tests stay 100% offline
        for builtin_id in ("builtin.musicbrainz", "builtin.itunes", "builtin.lrclib"):
            _run_cli(capsys, g, ["source", "disable", builtin_id])

        # Add mock source + secret masking check
        code, added, _ = _run_cli(capsys, g, ["source", "add", str(mock_dir), "--link"])
        assert code == 0 and added["id"] == "mock.test"
        code, cfg, _ = _run_cli(capsys, g, ["source", "config", "mock.test", "--set", "api_key=SUPER_SECRET_123"])
        assert code == 0
        assert "SUPER_SECRET_123" not in json.dumps(cfg)
        api_setting = next(s for s in cfg["settings"] if s["key"] == "api_key")
        assert api_setting["configured"] is True

        code, slist, _ = _run_cli(capsys, g, ["source", "list"])
        assert "SUPER_SECRET_123" not in json.dumps(slist)

        code, ttrace, _ = _run_cli(capsys, g, ["source", "test", "mock.test", "--metadata", "--title", "Mock Song"])
        assert code == 0 and ttrace["ok"] is True

        # Scrape metadata preview (compact trace must NOT duplicate raw `result`)
        code, prev, _ = _run_cli(capsys, g, ["scrape", "metadata", tid, "--limit", "5"])
        assert code == 0 and prev["applied"] is False and len(prev["candidates"]) == 1
        assert "result" not in prev["traces"][0] and prev["traces"][0]["result_count"] == 1

        # Field-level granular apply: ONLY album and cover
        code, app_meta, _ = _run_cli(
            capsys,
            g,
            ["scrape", "metadata", tid, "--apply", "--pick", "1", "--fields", "album,cover"],
        )
        assert code == 0 and app_meta["applied_fields"] == ["album", "cover"]
        assert app_meta["meta"]["album"] == "Mock Album"
        assert app_meta["meta"]["cover_hash"] is not None
        assert app_meta["meta"]["title"] == "Mock Song"
        assert app_meta["meta"]["genres"] == []

        # Scrape lyrics apply + overwrite protection + merge translations
        code, lyr1, _ = _run_cli(capsys, g, ["scrape", "lyrics", tid, "--apply", "--pick", "1"])
        assert code == 0 and lyr1["line_count"] == 1
        code, _, err = _run_cli(capsys, g, ["scrape", "lyrics", tid, "--apply", "--pick", "1"])
        assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"
        code, lyr2, _ = _run_cli(capsys, g, ["scrape", "lyrics", tid, "--apply", "--pick", "1", "--merge-translations"])
        assert code == 0 and lyr2["lyrics"]["lines"][0]["translations"]["zh"] == "你好"

        # Batch scrape orthogonal filter (--folder + --view)
        code, bprev, _ = _run_cli(capsys, g, ["scrape", "batch", "--folder", fid, "--view", "all"])
        assert code == 0 and bprev["applied"] is False and bprev["track_count"] == 1
        assert "traces" not in bprev
        code, bapp, _ = _run_cli(capsys, g, ["scrape", "batch", "--folder", fid, "--view", "all", "--apply", "--min-confidence", "0.1"])
        assert code == 0 and bapp["applied"] is True and "apply_summary" in bapp

        # Enable/disable/remove
        code, dis, _ = _run_cli(capsys, g, ["source", "disable", "mock.test"])
        assert code == 0 and dis["enabled"] is False
        code, en, _ = _run_cli(capsys, g, ["source", "enable", "mock.test"])
        assert code == 0 and en["enabled"] is True
        code, rem, _ = _run_cli(capsys, g, ["source", "remove", "mock.test"])
        assert code == 0 and rem["removed"] == "mock.test"
    finally:
        server.shutdown()
        server.server_close()
