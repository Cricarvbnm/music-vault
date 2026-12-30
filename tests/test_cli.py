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
        [
            sys.executable,
            "-c",
            "import sys, music_vault.cli; assert 'PySide6' not in sys.modules; print('OK')",
        ],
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
    for target in ("lyrics", "lyrics-patch", "track-patch", "export-profile"):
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
        [
            "track",
            "edit",
            tid,
            "--album",
            "",
            "--artist",
            "A1",
            "--artist",
            "A2",
            "--track-number",
            "3",
            "--dry-run",
        ],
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
        json.dumps(
            {"lines": [{"start_ms": 0, "text": "wrong", "ruby": "{漢字|かんじ}"}]}, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    code, _, err = _run_cli(capsys, g, ["track", "lyrics", "set", tid, str(bad_lyr)])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    code, lrc_out, _ = _run_cli(
        capsys, g, ["track", "lyrics", "export", tid, "--ruby-mode", "inline", "--trans-lang", "zh"]
    )
    assert code == 0 and "漢字(かんじ)の歌(うた)" in lrc_out["lrc"] and "汉字之歌" in lrc_out["lrc"]

    code, lrc_orth, _ = _run_cli(
        capsys,
        g,
        [
            "track",
            "lyrics",
            "export",
            tid,
            "--layout",
            "inline",
            "--ruby-template",
            "{base}[{reading}]",
            "--trans-lang",
            "zh",
        ],
    )
    assert code == 0 and "漢字[かんじ]の歌[うた] / 汉字之歌" in lrc_orth["lrc"]

    code, lrc_sep, _ = _run_cli(
        capsys,
        g,
        ["track", "lyrics", "export", tid, "--ruby-mode", "separate_line", "--no-translation"],
    )
    assert code == 0 and lrc_sep["lrc"].splitlines() == ["[00:01.000]漢字の歌", "[00:01.000]かんじのうた"]

    # Export TTML & ELRC via CLI
    code, ttml_out, _ = _run_cli(
        capsys,
        g,
        ["track", "lyrics", "export", tid, "--format", "ttml", "--ruby-mode", "inline", "--trans-lang", "zh"],
    )
    assert code == 0 and ttml_out["format"] == "ttml"
    assert 'tts:ruby="text">かんじ</span>' in ttml_out["content"]
    assert ttml_out["lrc"] == ttml_out["content"]

    code, elrc_out, _ = _run_cli(
        capsys,
        g,
        ["track", "lyrics", "export", tid, "--format", "elrc", "--ruby-mode", "inline", "--trans-lang", "zh"],
    )
    assert code == 0 and elrc_out["format"] == "elrc" and "漢字(かんじ)の歌(うた)" in elrc_out["content"]

    # track list has_ruby & --missing-field ruby
    code, has_ruby_list, _ = _run_cli(capsys, g, ["track", "list", "--fields", "track_id,title,has_ruby"])
    assert code == 0
    row_with_ruby = next(r for r in has_ruby_list["tracks"] if r["track_id"] == tid)
    assert row_with_ruby["has_ruby"] is True
    code, missing_ruby_list, _ = _run_cli(
        capsys, g, ["track", "list", "--missing-field", "ruby", "--fields", "track_id,has_ruby"]
    )
    assert code == 0 and missing_ruby_list["count"] == 1
    assert all(r["track_id"] != tid for r in missing_ruby_list["tracks"])

    # track lyrics patch: incremental update preserves untouched fields & supports clear
    patch_path = tmp_path / "lyr_patch.json"
    patch_path.write_text(
        json.dumps(
            {
                "lines": [
                    {
                        "start_ms": 1000,
                        "translations": {"en": "Song of Kanji", "zh": None},
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code, patched, _ = _run_cli(capsys, g, ["track", "lyrics", "patch", tid, str(patch_path), "--lang", "ja"])
    assert code == 0 and patched["patched_lines"] == 1
    p_line = patched["lyrics"]["lines"][0]
    assert p_line["ruby"] == "{漢字|かんじ}の{歌|うた}"
    assert p_line["translations"] == {"en": "Song of Kanji"}

    # Patch clearing ruby updates has_ruby in cache immediately
    clear_ruby_patch = tmp_path / "clear_ruby.json"
    clear_ruby_patch.write_text(json.dumps({"lines": [{"index": 0, "ruby": None}]}), encoding="utf-8")
    code, cleared, _ = _run_cli(capsys, g, ["track", "lyrics", "patch", tid, str(clear_ruby_patch)])
    assert code == 0 and cleared["lyrics"]["lines"][0]["ruby"] is None
    code, missing_after, _ = _run_cli(
        capsys, g, ["track", "list", "--missing-field", "ruby", "--fields", "track_id,has_ruby"]
    )
    assert code == 0 and missing_after["count"] == 2

    # Patch error boundaries
    code, _, err = _run_cli(capsys, g, ["track", "lyrics", "patch", tid])
    assert code == 2 and err["error"]["code"] == "USAGE_ERROR"
    bad_idx = tmp_path / "bad_idx.json"
    bad_idx.write_text(json.dumps({"lines": [{"index": 99, "ruby": None}]}), encoding="utf-8")
    code, _, err = _run_cli(capsys, g, ["track", "lyrics", "patch", tid, str(bad_idx)])
    assert code == 3 and err["error"]["code"] == "NOT_FOUND"
    bad_no_sel = tmp_path / "bad_no_sel.json"
    bad_no_sel.write_text(json.dumps({"lines": [{"ruby": None}]}), encoding="utf-8")
    code, _, err = _run_cli(capsys, g, ["track", "lyrics", "patch", tid, str(bad_no_sel)])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    # UTF-8 Japanese JSON via stdin subprocess + UTF-8 BOM JSON file
    bom_lyr = tmp_path / "bom_lyr.json"
    bom_lyr.write_text(valid_lyr.read_text(encoding="utf-8"), encoding="utf-8-sig")
    code, bres, _ = _run_cli(capsys, g, ["track", "lyrics", "set", tid, str(bom_lyr), "--dry-run"])
    assert code == 0 and bres["line_count"] == 1

    stdin_proc = subprocess.run(
        [sys.executable, "-m", "music_vault", *g, "track", "lyrics", "set", tid, "-", "--dry-run"],
        input=valid_lyr.read_bytes(),
        capture_output=True,
        check=False,
    )
    assert stdin_proc.returncode == 0, stdin_proc.stderr.decode("utf-8", errors="replace")
    stdin_payload = json.loads(stdin_proc.stdout.decode("utf-8"))
    assert stdin_payload["lyrics"]["lines"][0]["ruby"] == "{漢字|かんじ}の{歌|うた}"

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
        json.dumps(
            {"id": "custom-test", "name": "Custom Test", "format": "mp3-v0", "loudness": "replaygain"}
        ),
        encoding="utf-8",
    )
    code, profs, _ = _run_cli(capsys, g, ["export", "profiles", "--save-json", str(prof_file)])
    assert code == 0 and any(p["id"] == "custom-test" for p in profs["profiles"])
    code, profs, _ = _run_cli(capsys, g, ["export", "profiles", "--delete", "custom-test"])
    assert code == 0 and all(p["id"] != "custom-test" for p in profs["profiles"])

    # Export dry-run + real run + idempotent skip
    code, plan, _ = _run_cli(
        capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid, "--dry-run"]
    )
    assert code == 0 and plan["dry_run"] is True and plan["count"] == 2
    assert all(a["output"].endswith(".mp3") for a in plan["actions"])

    code, exp1, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid])
    assert code == 0 and exp1["exported"] == 2
    assert len(exp1["items"]) == 2
    assert all(it["status"] == "exported" and it["output"].endswith(".mp3") for it in exp1["items"])
    code, exp2, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid])
    assert code == 0 and exp2["skipped"] == 2
    assert len(exp2["items"]) == 2
    assert all(it["status"] == "skipped" for it in exp2["items"])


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
        code, cfg, _ = _run_cli(
            capsys, g, ["source", "config", "mock.test", "--set", "api_key=SUPER_SECRET_123"]
        )
        assert code == 0
        assert "SUPER_SECRET_123" not in json.dumps(cfg)
        api_setting = next(s for s in cfg["settings"] if s["key"] == "api_key")
        assert api_setting["configured"] is True

        code, slist, _ = _run_cli(capsys, g, ["source", "list"])
        assert "SUPER_SECRET_123" not in json.dumps(slist)

        code, ttrace, _ = _run_cli(
            capsys, g, ["source", "test", "mock.test", "--metadata", "--title", "Mock Song"]
        )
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
        code, lyr2, _ = _run_cli(
            capsys, g, ["scrape", "lyrics", tid, "--apply", "--pick", "1", "--merge-translations"]
        )
        assert code == 0 and lyr2["lyrics"]["lines"][0]["translations"]["zh"] == "你好"

        # Batch scrape orthogonal filter (--folder + --view)
        code, bprev, _ = _run_cli(capsys, g, ["scrape", "batch", "--folder", fid, "--view", "all"])
        assert code == 0 and bprev["applied"] is False and bprev["track_count"] == 1
        assert "traces" not in bprev
        code, bapp, _ = _run_cli(
            capsys,
            g,
            ["scrape", "batch", "--folder", fid, "--view", "all", "--apply", "--min-confidence", "0.1"],
        )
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


def test_cli_ai_ergonomics_features(tmp_path: Path, capsys: Any) -> None:
    ffmpeg_exe = resolve_ffmpeg()
    music_dir = tmp_path / "music"
    music_dir.mkdir()
    alpha_mp3 = music_dir / "Alpha Song - Artist One.mp3"
    beta_mp3 = music_dir / "Beta Song - Artist Two.mp3"
    _gen_mp3(ffmpeg_exe, alpha_mp3, freq=440)
    _gen_mp3(ffmpeg_exe, beta_mp3, freq=550)

    ws_dir = tmp_path / "ws"
    cache_db = tmp_path / "cache.sqlite3"
    sources_dir = tmp_path / "sources"
    g = ["--workspace", str(ws_dir), "--cache-db", str(cache_db), "--sources-dir", str(sources_dir)]

    # 1. Global override flags placed AFTER subcommand
    code, st_after, _ = _run_cli(
        capsys,
        [],
        [
            "status",
            "--workspace",
            str(ws_dir),
            "--cache-db",
            str(cache_db),
            "--sources-dir",
            str(sources_dir),
        ],
    )
    assert code == 0 and st_after["counts"]["all"] == 0

    # 2. config set guard refuses global mutation when --workspace override is active
    code, _, err = _run_cli(capsys, g, ["config", "set", "--proxy", "http://127.0.0.1:9999"])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"
    code, cfg_ok, _ = _run_cli(capsys, g, ["config", "set", "--ffmpeg", ffmpeg_exe])
    assert code == 0 and cfg_ok["ffmpeg_path"] == ffmpeg_exe

    # Scan tracks
    code, fld, _ = _run_cli(capsys, g, ["folder", "add", str(music_dir)])
    assert code == 0
    fid = fld["id"]
    code, _, _ = _run_cli(capsys, g, ["folder", "scan", fid])
    assert code == 0

    # 3. track list filtering, sorting, and field projection
    code, full_list, _ = _run_cli(capsys, g, ["track", "list"])
    t_alpha = next(t for t in full_list["tracks"] if "Alpha" in t["title"])
    t_beta = next(t for t in full_list["tracks"] if "Beta" in t["title"])
    _run_cli(capsys, g, ["track", "edit", t_alpha["track_id"], "--year", "2020", "--album", "Z Album"])
    _run_cli(capsys, g, ["track", "edit", t_beta["track_id"], "--album", "A Album"])

    code, flt, _ = _run_cli(
        capsys,
        g,
        [
            "track",
            "list",
            "--format",
            "mp3",
            "--missing-field",
            "year,genres",
            "--sort",
            "album",
            "--desc",
            "--fields",
            "track_id,title",
        ],
    )
    assert code == 0 and flt["count"] == 1
    assert set(flt["tracks"][0].keys()) == {"track_id", "title"}
    assert flt["tracks"][0]["track_id"] == t_beta["track_id"]

    code, _, err = _run_cli(capsys, g, ["track", "list", "--fields", "nonexistent"])
    assert code == 2 and err["error"]["code"] == "VALIDATION_ERROR"

    # 4. track loudness measurement, cache hit, retargeting, and dry-run
    code, l_dry, _ = _run_cli(capsys, g, ["track", "loudness", t_alpha["track_id"], "--dry-run"])
    assert code == 0 and l_dry["cached"] is False and l_dry["dry_run"] is True
    code, l1, _ = _run_cli(capsys, g, ["track", "loudness", t_alpha["track_id"]])
    assert code == 0 and l1["cached"] is False and l1["loudness"]["reference_lufs"] == -18.0
    code, l2, _ = _run_cli(capsys, g, ["track", "loudness", t_alpha["track_id"], "--target-lufs", "-14.0"])
    assert code == 0 and l2["cached"] is True and l2["target_lufs"] == -14.0
    assert l2["loudness"]["reference_lufs"] == -14.0

    # 5. Scrape compact preview, --verbose, --search-id drift-free apply, and source test --duration-ms/--compact
    log_file = tmp_path / "scrape_calls.log"
    src_dir = tmp_path / "counting_mock"
    src_dir.mkdir()
    manifest = {
        "schemaVersion": 1,
        "id": "mock.counting",
        "name": "Counting Mock",
        "version": "1.0.0",
        "command": ["{python}", "{source_dir}/source.py"],
        "capabilities": ["metadata", "lyrics"],
        "supportsDetail": False,
        "persistent": False,
        "timeoutSec": 10,
        "rateLimitMs": 0,
    }
    (src_dir / "source.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    script = f"""
import json, sys
from pathlib import Path
log = Path({str(log_file)!r})
for line in sys.stdin:
    req = json.loads(line)
    act = req.get("action")
    rid = req.get("id")
    payload = req.get("payload") or {{}}
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{{act}}|{{payload.get('durationMs')}}\\n")
    if act == "searchMetadata":
        res = [{{
            "id": "cm1",
            "title": "Alpha Song",
            "artists": ["Artist One"],
            "album": "Scraped Album",
            "durationMs": 1000,
            "extra": {{"big": "x" * 200}},
        }}]
    elif act == "searchLyrics":
        res = [{{
            "id": "cl1",
            "title": "Alpha Song",
            "artists": ["Artist One"],
            "durationMs": 1000,
            "hasSynced": True,
            "extra": {{
                "syncedLyrics": "[00:00.10]Line 1\\n[00:01.00]Line 2\\n[00:02.00]Line 3\\n[00:03.00]Line 4\\n",
                "plainLyrics": "Line 1\\nLine 2\\nLine 3\\nLine 4\\n",
            }},
        }}]
    elif act == "getLyrics":
        res = {{"format": "lrc", "lang": "en", "lrc": (payload.get("extra") or {{}}).get("syncedLyrics", "")}}
    else:
        res = []
    sys.stdout.write(json.dumps({{"id": rid, "ok": True, "result": res}}) + "\\n")
    sys.stdout.flush()
"""
    (src_dir / "source.py").write_text(script.strip() + "\n", encoding="utf-8")
    for builtin_id in ("builtin.musicbrainz", "builtin.itunes", "builtin.lrclib"):
        _run_cli(capsys, g, ["source", "disable", builtin_id])
    _run_cli(capsys, g, ["source", "add", str(src_dir), "--link"])

    # source test --duration-ms --compact
    code, stest, _ = _run_cli(
        capsys,
        g,
        [
            "source",
            "test",
            "mock.counting",
            "--lyrics",
            "--title",
            "Alpha Song",
            "--duration-ms",
            "1234",
            "--compact",
        ],
    )
    assert code == 0 and stest["ok"] is True
    assert "extra" not in stest["result"][0]
    assert "searchLyrics|1234" in log_file.read_text(encoding="utf-8")

    # Compact metadata preview omits extra & unchanged diffs; --verbose keeps them
    code, mprev, _ = _run_cli(capsys, g, ["scrape", "metadata", t_alpha["track_id"], "--limit", "5"])
    assert code == 0 and mprev["search_id"].startswith("srch_")
    assert "extra" not in mprev["candidates"][0]
    assert all(d["is_different"] for d in mprev["candidates"][0]["diff"])

    code, mverb, _ = _run_cli(
        capsys, g, ["scrape", "metadata", t_alpha["track_id"], "--limit", "5", "--verbose"]
    )
    assert code == 0 and "extra" in mverb["candidates"][0]
    assert any(not d["is_different"] for d in mverb["candidates"][0]["diff"])

    # Compact lyrics preview omits extra & includes lyrics_preview
    code, lprev, _ = _run_cli(capsys, g, ["scrape", "lyrics", t_alpha["track_id"], "--limit", "5"])
    assert code == 0 and lprev["search_id"].startswith("srch_")
    assert "extra" not in lprev["candidates"][0]
    assert "Line 1" in lprev["candidates"][0]["lyrics_preview"]
    assert "Line 4" not in lprev["candidates"][0]["lyrics_preview"]

    # Drift-free --apply --search-id MUST NOT call searchLyrics / searchMetadata again
    before_lines = log_file.read_text(encoding="utf-8").splitlines()
    code, mapp, _ = _run_cli(
        capsys,
        g,
        [
            "scrape",
            "metadata",
            t_alpha["track_id"],
            "--apply",
            "--search-id",
            mprev["search_id"],
            "--pick",
            "1",
            "--fields",
            "album",
            "--overwrite",
        ],
    )
    assert code == 0 and mapp["applied"] is True and mapp["search_id"] == mprev["search_id"]
    assert mapp["meta"]["album"] == "Scraped Album"
    after_meta_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(after_meta_lines) == len(before_lines)

    code, lapp, _ = _run_cli(
        capsys,
        g,
        [
            "scrape",
            "lyrics",
            t_alpha["track_id"],
            "--apply",
            "--search-id",
            lprev["search_id"],
            "--pick",
            "1",
        ],
    )
    assert code == 0 and lapp["applied"] is True and lapp["line_count"] == 4
    after_lyr_lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(after_lyr_lines) == len(before_lines) + 1
    assert after_lyr_lines[-1].startswith("getLyrics|")

    # Wrong track_id with search_id -> exit 3 NOT_FOUND
    code, _, err = _run_cli(
        capsys,
        g,
        ["scrape", "lyrics", t_beta["track_id"], "--apply", "--search-id", lprev["search_id"], "--pick", "1"],
    )
    assert code == 3 and err["error"]["code"] == "NOT_FOUND"

    # 6. Export record then test track delete (explicit + --orphaned) cleans export state, never touches source files
    code, exp_res, _ = _run_cli(capsys, g, ["export", "run", "--profile", "portable-mp3", "--folder", fid])
    assert code == 0 and exp_res["exported"] == 2
    assert len(exp_res["items"]) == 2

    code, del_dry, _ = _run_cli(capsys, g, ["track", "delete", t_alpha["track_id"], "--dry-run"])
    assert code == 0 and del_dry["dry_run"] is True and del_dry["count"] == 1
    code, del_one, _ = _run_cli(capsys, g, ["track", "delete", t_alpha["track_id"]])
    assert code == 0 and del_one["deleted"] == [t_alpha["track_id"]]
    assert alpha_mp3.is_file()

    # Remove folder -> remaining track becomes orphaned -> delete --orphaned
    code, _, _ = _run_cli(capsys, g, ["folder", "remove", fid])
    assert code == 0
    code, del_orph, _ = _run_cli(capsys, g, ["track", "delete", "--orphaned"])
    assert code == 0 and del_orph["deleted"] == [t_beta["track_id"]]
    assert beta_mp3.is_file()

    export_state = json.loads((ws_dir / "export-state.json").read_text(encoding="utf-8"))
    assert export_state["records"] == {}


def test_cache_db_migrates_legacy_schema_without_has_ruby(tmp_path: Path) -> None:
    import sqlite3

    from music_vault.domain.models import LyricLine, LyricsDocument
    from music_vault.storage.cache_db import LocalCacheDB
    from music_vault.storage.workspace import Workspace

    db_path = tmp_path / "legacy_cache.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE tracks (
                workspace_key TEXT NOT NULL,
                track_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                title TEXT NOT NULL,
                artists_json TEXT NOT NULL,
                composers_json TEXT NOT NULL,
                album TEXT NOT NULL,
                genres_json TEXT NOT NULL,
                year TEXT NOT NULL,
                source_format TEXT NOT NULL,
                duration_ms INTEGER,
                cover_hash TEXT,
                has_cover INTEGER NOT NULL,
                has_lyrics INTEGER NOT NULL,
                is_missing INTEGER NOT NULL,
                comment TEXT NOT NULL,
                meta_mtime REAL NOT NULL,
                PRIMARY KEY (workspace_key, track_id)
            )
            """
        )

    ws = Workspace(tmp_path / "ws")
    from music_vault.domain.models import TrackMeta, TrackSourceRef

    meta = TrackMeta(
        track_id="trk_legacy",
        title="Legacy Song",
        source=TrackSourceRef(
            source_id="src_1",
            rel_path="legacy.mp3",
            format="mp3",
            size_bytes=123,
            fast_sha256="a" * 64,
        ),
    )
    ws.save_track_meta(meta)
    ws.save_lyrics(
        "trk_legacy",
        LyricsDocument(lines=[LyricLine(start_ms=1000, text="春", ruby="{春|はる}")]),
    )

    migrated_db = LocalCacheDB(db_path)
    migrated_db.sync_workspace(ws)
    rows = migrated_db.query_tracks(ws.workspace_key)
    assert len(rows) == 1 and rows[0]["has_ruby"] is True
