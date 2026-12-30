"""Offline tests for unified subprocess sources, registry, built-in sources, lyrics merge, and matcher."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from music_vault.audio.lyrics import merge_lrc_translations
from music_vault.domain.models import TrackMeta, TrackSourceRef
from music_vault.sources.matcher import (
    apply_batch_proposals,
    apply_metadata_fields,
    compute_metadata_diff,
    download_cover_bytes,
    fetch_lyrics_document,
    fetch_metadata_detail,
    format_traces_log,
    prepare_batch_proposals,
    search_lyrics_for_track,
    search_lyrics_multi,
    search_metadata_for_track,
    search_metadata_multi,
)
from music_vault.sources.models import SearchQuery, SourceExecutionTrace
from music_vault.sources.registry import SourceRegistry
from music_vault.sources.runner import SourceRunner
from music_vault.storage.workspace import Workspace

# 1x1 valid PNG bytes
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_source_dir(root: Path, manifest: dict, code: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "source.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "source.py").write_text(code, encoding="utf-8")
    return root


def _make_track(
    ws: Workspace,
    tid: str = "trk_001",
    title: str = "Unravel",
    artists: list[str] | None = None,
    album: str = "",
) -> TrackMeta:
    meta = TrackMeta(
        track_id=tid,
        title=title,
        artists=artists if artists is not None else ["TK"],
        album=album,
        source=TrackSourceRef(
            source_id="src_demo",
            rel_path=f"{tid}.mp3",
            format="mp3",
            size_bytes=1024,
            fast_sha256="abc123",
            duration_ms=238000,
        ),
    )
    ws.save_track_meta(meta, update_cache=False)
    return meta


def test_merge_lrc_translations_tolerance_and_plain_fallback():
    primary = "[00:10.000]Line One\n[00:15.200]Line Two\n"
    zh = "[00:10.040]第一行\n[00:15.180]第二行\n"
    en = "[00:10.000]First\n"
    doc = merge_lrc_translations(primary, {"zh": zh, "en": en}, lang="ja", origin="test", tolerance_ms=50)
    assert doc.lang == "ja"
    assert doc.origin == "test"
    assert len(doc.lines) == 2
    assert doc.lines[0].translations == {"zh": "第一行", "en": "First"}
    assert doc.lines[1].translations == {"zh": "第二行"}

    # Plain fallback
    plain_doc = merge_lrc_translations("A\nB", {"zh": "甲\n乙"}, lang="ja")
    assert plain_doc.lines[0].translations["zh"] == "甲"
    assert plain_doc.lines[1].translations["zh"] == "乙"

    # No translations passthrough
    single_doc = merge_lrc_translations(primary, {}, lang="ja", origin="single")
    assert single_doc.lang == "ja"
    assert len(single_doc.lines) == 2


def test_runner_oneshot_persistent_stderr_proxy_timeout_and_errors(tmp_path: Path):
    reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")

    oneshot_dir = _make_source_dir(
        tmp_path / "ext_oneshot",
        {
            "id": "ext.oneshot",
            "name": "OneShot",
            "capabilities": ["metadata"],
            "command": ["{python}", "source.py"],
            "persistent": False,
            "timeoutSec": 5,
        },
        """
import json, os, sys
req = json.loads(sys.stdin.readline())
print("debug from stderr", file=sys.stderr, flush=True)
if req["action"] == "bad_json":
    print("NOT-JSON", flush=True)
elif req["action"] == "err":
    print(json.dumps({"id": req["id"], "ok": False, "error": {"code": "BOOM", "message": "failed"}}), flush=True)
else:
    print(json.dumps({"id": req["id"], "ok": True, "result": {"pid": os.getpid(), "proxy": req["context"]["proxyUrl"], "env_proxy": os.environ.get("HTTP_PROXY", "")}}), flush=True)
""",
    )

    persist_dir = _make_source_dir(
        tmp_path / "ext_persist",
        {
            "id": "ext.persist",
            "name": "Persistent",
            "capabilities": ["metadata"],
            "command": ["{python}", "source.py"],
            "persistent": True,
            "timeoutSec": 5,
        },
        """
import json, os, sys, time
for line in sys.stdin:
    req = json.loads(line)
    if req["action"] == "sleep":
        time.sleep(5)
    print(f"call:{req['action']}", file=sys.stderr, flush=True)
    print(json.dumps({"id": req["id"], "ok": True, "result": {"pid": os.getpid()}}), flush=True)
""",
    )

    s_one = reg.import_source_dir(oneshot_dir, link_only=True)
    s_per = reg.import_source_dir(persist_dir, link_only=False)

    with SourceRunner(proxy_url="http://127.0.0.1:7890") as runner:
        t1 = runner.invoke(s_one, "ping", {})
        assert t1.ok
        assert t1.result["proxy"] == "http://127.0.0.1:7890"
        assert t1.result["env_proxy"] == "http://127.0.0.1:7890"
        assert "debug from stderr" in t1.stderr_logs

        t_bad = runner.invoke(s_one, "bad_json", {})
        assert not t_bad.ok
        assert t_bad.error_code == "INVALID_JSON"

        t_err = runner.invoke(s_one, "err", {})
        assert not t_err.ok
        assert t_err.error_code == "BOOM"
        assert t_err.error_message == "failed"

        # Persistent process reuses same PID
        p1 = runner.invoke(s_per, "ping1", {})
        p2 = runner.invoke(s_per, "ping2", {})
        assert p1.ok and p2.ok
        assert p1.result["pid"] == p2.result["pid"]
        assert "call:ping1" in p1.stderr_logs
        assert "call:ping2" in p2.stderr_logs

        # Hard timeout kills hanging subprocess promptly
        start = time.monotonic()
        t_to = runner.invoke(s_per, "sleep", {}, timeout_sec=0.4)
        elapsed = time.monotonic() - start
        assert not t_to.ok
        assert t_to.error_code == "TIMEOUT"
        assert elapsed < 2.0


def test_registry_builtins_secrets_priority_and_delete_guard(tmp_path: Path):
    sources_dir = tmp_path / "sources"
    secrets_path = tmp_path / "secrets.json"
    reg = SourceRegistry(sources_dir=sources_dir, secrets_path=secrets_path)

    builtin_ids = {s.manifest.id for s in reg.list_sources()}
    assert {"builtin.musicbrainz", "builtin.itunes", "builtin.lrclib"}.issubset(builtin_ids)

    ext_dir = _make_source_dir(
        tmp_path / "ext_secret",
        {
            "id": "ext.secret",
            "name": "Secret Source",
            "capabilities": ["lyrics"],
            "command": ["{python}", "source.py"],
            "settings": [
                {"key": "baseUrl", "label": "URL", "type": "text", "default": "https://example.com"},
                {"key": "token", "label": "Token", "type": "password", "default": "", "secret": True},
            ],
        },
        "import sys; sys.stdin.readline()",
    )
    reg.import_source_dir(ext_dir, link_only=True)
    reg.save_source_settings("ext.secret", {"baseUrl": "https://mirror.local", "token": "super-secret-xyz"})

    # Secret must ONLY live in secrets.json, NEVER in state.json
    state_text = (sources_dir / "state.json").read_text(encoding="utf-8")
    secrets_text = secrets_path.read_text(encoding="utf-8")
    assert "mirror.local" in state_text
    assert "super-secret-xyz" not in state_text
    assert "super-secret-xyz" in secrets_text

    eff = reg.get_effective_settings("ext.secret")
    assert eff == {"baseUrl": "https://mirror.local", "token": "super-secret-xyz"}

    # Priority reorder
    before = [s.manifest.id for s in reg.list_sources()]
    reg.move_priority("ext.secret", -1)
    after = [s.manifest.id for s in reg.list_sources()]
    assert after.index("ext.secret") == before.index("ext.secret") - 1

    # Built-in deletion guard
    try:
        reg.remove_source("builtin.lrclib")
        assert False, "Expected ValueError for deleting built-in source"
    except ValueError:
        pass


class _MockAPIHandler(BaseHTTPRequestHandler):
    flaky_hits = 0

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/ws-flaky/2/recording":
            type(self).flaky_hits += 1
            body = json.dumps({"error": "Your requests are exceeding the allowable rate limit."}).encode(
                "utf-8"
            )
            self._send(503, "application/json", body)
            return
        elif parsed.path == "/ws/2/recording":
            body = json.dumps(
                {
                    "recordings": [
                        {
                            "id": "mb-rec-1",
                            "title": "Unravel",
                            "length": 238000,
                            "artist-credit": [{"name": "TK from Ling tosite sigure"}],
                            "first-release-date": "2014-07-23",
                            "releases": [
                                {
                                    "id": "mb-rel-1",
                                    "title": "Fantastic Magic",
                                    "status": "Official",
                                    "date": "2014-08-27",
                                    "country": "JP",
                                }
                            ],
                        }
                    ]
                }
            ).encode("utf-8")
            self._send(200, "application/json", body)
        elif parsed.path == "/ws/2/recording/mb-rec-1":
            body = json.dumps(
                {
                    "id": "mb-rec-1",
                    "title": "Unravel",
                    "length": 238000,
                    "artist-credit": [{"name": "TK from Ling tosite sigure"}],
                    "genres": [{"name": "J-Rock"}],
                    "relations": [{"type": "composer", "artist": {"name": "Toru Kitajima"}}],
                    "releases": [
                        {
                            "id": "mb-rel-1",
                            "title": "Fantastic Magic",
                            "date": "2014-08-27",
                            "media": [{"position": 1, "track-count": 11, "tracks": [{"number": "1"}]}],
                        }
                    ],
                }
            ).encode("utf-8")
            self._send(200, "application/json", body)
        elif parsed.path == "/caa/release/mb-rel-1/front-500":
            self._send(200, "image/png", _TINY_PNG)
        elif parsed.path == "/img/1200x1200bb.jpg":
            self._send(200, "image/png", _TINY_PNG)
        elif parsed.path == "/itunes/search":
            assert qs.get("country") == ["JP"]
            port = self.server.server_address[1]
            body = json.dumps(
                {
                    "results": [
                        {
                            "trackId": 999,
                            "trackName": "Unravel",
                            "artistName": "TK",
                            "collectionName": "Fantastic Magic",
                            "trackNumber": 1,
                            "trackCount": 11,
                            "discNumber": 1,
                            "discCount": 1,
                            "releaseDate": "2014-08-27T00:00:00Z",
                            "primaryGenreName": "Rock",
                            "trackTimeMillis": 238000,
                            "artworkUrl100": f"http://127.0.0.1:{port}/img/100x100bb.jpg",
                        }
                    ]
                }
            ).encode("utf-8")
            self._send(200, "application/json", body)
        elif parsed.path == "/api/search":
            body = json.dumps(
                [
                    {
                        "id": 42,
                        "trackName": "Unravel",
                        "artistName": "TK",
                        "albumName": "Fantastic Magic",
                        "duration": 238.0,
                        "syncedLyrics": "[00:01.00]Oshiete\n[00:04.00]Kono sekai",
                        "plainLyrics": "Oshiete\nKono sekai",
                    }
                ]
            ).encode("utf-8")
            self._send(200, "application/json", body)
        else:
            self._send(404, "text/plain", b"not found")

    def _send(self, code: int, content_type: str, data: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_builtin_sources_end_to_end_and_safe_fill_empty_batch(tmp_path: Path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAPIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
        reg.save_source_settings(
            "builtin.musicbrainz", {"baseUrl": f"{base}/ws/2", "coverArtBaseUrl": f"{base}/caa"}
        )
        reg.save_source_settings("builtin.itunes", {"country": "JP", "baseUrl": f"{base}/itunes"})
        reg.save_source_settings("builtin.lrclib", {"baseUrl": base})

        ws = Workspace(tmp_path / "ws")
        # Track already has a custom album -> must NEVER be overwritten in batch fill-empty mode
        meta = _make_track(ws, "trk_1", title="Unravel", artists=["TK"], album="My Custom Album")

        with SourceRunner() as runner:
            q = SearchQuery(
                title="Unravel", artist="TK", artists=["TK"], duration_ms=238000, keyword="Unravel TK"
            )

            # MusicBrainz + iTunes metadata
            mcands, mtraces = search_metadata_multi(reg, runner, q)
            assert all(t.ok for t in mtraces)
            mb = [c for c in mcands if c.source_id == "builtin.musicbrainz"][0]
            it = [c for c in mcands if c.source_id == "builtin.itunes"][0]
            assert it.cover_url and "1200x1200bb" in it.cover_url

            mb_det, dt = fetch_metadata_detail(reg, runner, mb)
            assert dt is not None and dt.ok
            assert mb_det.composers == ["Toru Kitajima"]
            assert mb_det.track_number == 1 and mb_det.track_total == 11
            assert mb_det.cover_url == f"{base}/caa/release/mb-rel-1/front-500"

            # Diff must NOT pre-check non-empty album/title/artists
            diffs = {d.field: d for d in compute_metadata_diff(meta, mb_det)}
            assert diffs["album"].default_checked is False
            assert diffs["title"].default_checked is False
            assert diffs["year"].default_checked is True
            assert diffs["composers"].default_checked is True

            # Lyrics via LRCLIB
            lcands, ltraces = search_lyrics_multi(reg, runner, q)
            assert all(t.ok for t in ltraces)
            assert lcands[0].has_synced is True
            doc, lt = fetch_lyrics_document(reg, runner, lcands[0])
            assert lt.ok and len(doc.lines) == 2

            # Safe batch proposal & apply (fill-empty only)
            proposals = prepare_batch_proposals(ws, reg, runner, ["trk_1"], min_confidence=0.5)
            assert len(proposals) == 1
            p = proposals[0]
            assert p.checked is True
            assert "album" not in p.meta_fields_to_fill
            assert p.fill_cover is True
            assert p.lyrics_doc is not None

            summary = apply_batch_proposals(ws, proposals)
            assert summary["updated"] == 1
            assert summary["lyrics"] == 1
            assert summary["covers"] == 1

            reloaded = ws.load_track_meta("trk_1")
            assert reloaded.album == "My Custom Album"  # Preserved!
            assert reloaded.year == "2014"
            assert reloaded.cover_hash is not None
            assert len(ws.load_lyrics("trk_1").lines) == 2
            assert reloaded.external_ids

            # apply_metadata_fields updates only selected fields
            apply_metadata_fields(ws, reloaded, it, {"genres"})
            reloaded2 = ws.load_track_meta("trk_1")
            assert reloaded2.album == "My Custom Album"
            assert reloaded2.genres == ["Rock"]
    finally:
        server.shutdown()
        server.server_close()


def test_format_traces_log_and_musicbrainz_503_fail_fast_with_body(tmp_path: Path):
    formatted = format_traces_log(
        [
            SourceExecutionTrace(
                source_id="builtin.itunes",
                action="searchMetadata",
                ok=True,
                elapsed_ms=120,
                result=[{"id": "1"}, {"id": "2"}],
                stderr_logs=["[itunes] 200 OK"],
            ),
            SourceExecutionTrace(
                source_id="builtin.musicbrainz",
                action="searchMetadata",
                ok=False,
                elapsed_ms=500,
                error_code="HTTP_503",
                error_message="Service Temporarily Unavailable",
                stderr_logs=["[musicbrainz] retrying"],
            ),
        ],
        extra_notes=["cover download warning"],
    )
    assert "[成功] builtin.itunes · searchMetadata · 120 ms · 2 条" in formatted
    assert "[失败] builtin.musicbrainz · searchMetadata · 500 ms · HTTP_503" in formatted
    assert "Service Temporarily Unavailable" in formatted
    assert "stderr: [musicbrainz] retrying" in formatted
    assert "cover download warning" in formatted

    _MockAPIHandler.flaky_hits = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAPIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
        reg.save_source_settings(
            "builtin.musicbrainz",
            {
                "baseUrl": f"http://127.0.0.1:{port}/ws-flaky/2",
                "coverArtBaseUrl": f"http://127.0.0.1:{port}/caa",
            },
        )
        with SourceRunner() as runner:
            mb = reg.get_source("builtin.musicbrainz")
            assert mb is not None
            trace = runner.invoke(
                mb,
                "searchMetadata",
                {"title": "RetrySong", "artist": "", "artists": [], "album": "", "keyword": "RetrySong"},
                settings=reg.get_effective_settings("builtin.musicbrainz"),
            )
            assert not trace.ok
            assert trace.error_code == "HTTP_503"
            assert _MockAPIHandler.flaky_hits == 1
            assert "exceeding the allowable rate limit" in trace.error_message
            assert "exceeding the allowable rate limit" in "\n".join(trace.stderr_logs)
    finally:
        server.shutdown()
        server.server_close()


def test_ipv6_cidr_no_proxy_works_without_env_tampering(tmp_path: Path, monkeypatch):
    no_proxy_val = "localhost,127.0.0.1,::1,fd7a:115c:a1e0::/48"
    monkeypatch.setenv("NO_PROXY", no_proxy_val)
    monkeypatch.setenv("no_proxy", no_proxy_val)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockAPIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
        reg.save_source_settings(
            "builtin.itunes", {"country": "JP", "baseUrl": f"http://127.0.0.1:{port}/itunes"}
        )
        with SourceRunner() as runner:
            assert runner._build_env()["NO_PROXY"] == no_proxy_val
            it = reg.get_source("builtin.itunes")
            assert it is not None
            trace = runner.invoke(
                it,
                "searchMetadata",
                {"title": "Unravel", "artist": "TK", "artists": ["TK"], "album": "", "keyword": "Unravel TK"},
                settings=reg.get_effective_settings("builtin.itunes"),
            )
            assert trace.ok
            assert len(trace.result) == 1

        img = download_cover_bytes(f"http://127.0.0.1:{port}/img/1200x1200bb.jpg")
        assert img.startswith(b"\x89PNG")
    finally:
        server.shutdown()
        server.server_close()


def test_search_for_track_artist_first_and_fast_source_fallback(tmp_path: Path):
    log_paths = [tmp_path / f"{tag}.jsonl" for tag in ("fast", "slow")]
    reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
    for builtin_id in ("builtin.musicbrainz", "builtin.itunes", "builtin.lrclib"):
        reg.set_enabled(builtin_id, False)

    script = f"""
import json, sys
from pathlib import Path
log = Path({str(tmp_path)!r}) / (sys.argv[1] + ".jsonl")
req = json.loads(sys.stdin.readline())
sid = req["action"]
p = req.get("payload") or {{}}
artist = (p.get("artist") or "").strip()
title = (p.get("title") or "").strip()
src_tag = sys.argv[1]
with log.open("a", encoding="utf-8") as f:
    f.write(json.dumps({{"src": src_tag, "action": sid, "title": title, "artist": artist}}, ensure_ascii=False) + "\\n")

res = []
if src_tag == "fast":
    if artist == "ExactArtist":
        res = [{{"id": "exact_1", "title": title, "artists": ["ExactArtist"], "durationMs": 238000, "hasSynced": True}}]
    elif artist == "" and title == "LocalizedSong":
        res = [{{"id": "fb_1", "title": title, "artists": ["OriginalJPName"], "durationMs": 238000, "hasSynced": True}}]
print(json.dumps({{"id": req["id"], "ok": True, "result": res}}, ensure_ascii=False), flush=True)
"""

    fast_dir = _make_source_dir(
        tmp_path / "fast_src",
        {
            "id": "ext.fast",
            "name": "Fast Source",
            "capabilities": ["metadata", "lyrics"],
            "command": ["{python}", "source.py", "fast"],
            "rateLimitMs": 0,
        },
        script,
    )
    slow_dir = _make_source_dir(
        tmp_path / "slow_src",
        {
            "id": "ext.slow",
            "name": "Slow Source",
            "capabilities": ["metadata", "lyrics"],
            "command": ["{python}", "source.py", "slow"],
            "rateLimitMs": 100,
        },
        script,
    )
    reg.import_source_dir(fast_dir, link_only=True)
    reg.import_source_dir(slow_dir, link_only=True)

    ws = Workspace(tmp_path / "ws")
    meta_exact = _make_track(ws, "trk_exact", title="HitSong", artists=["ExactArtist"])
    meta_loc = _make_track(ws, "trk_loc", title="LocalizedSong", artists=["中文译名"])

    def _read_calls() -> list[dict]:
        # Concurrent writers need separate files on Windows.
        calls = []
        for path in log_paths:
            if path.is_file():
                calls.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines())
                path.unlink()
        return calls

    with SourceRunner() as runner:
        # 1. Strong hit on primary title+artist -> NO fallback call
        mc, _ = search_metadata_for_track(reg, runner, meta_exact)
        assert len(mc) == 1 and mc[0].id == "exact_1"
        calls = _read_calls()
        assert all(c["artist"] == "ExactArtist" for c in calls)

        # 2. Localized artist returns 0 hits -> fallback runs ONLY on fast source (rateLimitMs == 0)
        mc2, _ = search_metadata_for_track(reg, runner, meta_loc)
        assert len(mc2) == 1 and mc2[0].id == "fb_1"
        calls = _read_calls()
        fb_calls = [c for c in calls if c["artist"] == ""]
        assert len(fb_calls) == 1 and fb_calls[0]["src"] == "fast"

        lc2, _ = search_lyrics_for_track(reg, runner, meta_loc)
        assert len(lc2) == 1 and lc2[0].id == "fb_1"
        calls = _read_calls()
        fb_calls = [c for c in calls if c["artist"] == ""]
        assert len(fb_calls) == 1 and fb_calls[0]["src"] == "fast"

        # 3. Explicit artist="" performs title-only directly (no second call)
        mc3, _ = search_metadata_for_track(reg, runner, meta_loc, artist="")
        assert len(mc3) == 1 and mc3[0].id == "fb_1"
        calls = _read_calls()
        assert len(calls) == 2  # 1 call to fast + 1 call to slow, no fallback
        assert all(c["artist"] == "" for c in calls)


class _MBQueryCaptureHandler(BaseHTTPRequestHandler):
    queries: list[str] = []

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        q = (qs.get("query") or [""])[0]
        type(self).queries.append(q)
        body = json.dumps(
            {
                "recordings": [
                    {
                        "id": "mb-r1",
                        "title": "Aoi",
                        "length": 256000,
                        "artist-credit": [{"name": "サカナクション"}],
                        "releases": [
                            {
                                "id": "rel-other",
                                "title": "Best Album",
                                "status": "Official",
                                "date": "2018-01-01",
                            },
                            {
                                "id": "rel-match",
                                "title": "sakanaction",
                                "status": "Official",
                                "date": "2013-03-13",
                            },
                        ],
                    }
                ]
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_musicbrainz_omits_hard_release_clause_and_prefers_matching_album(tmp_path: Path):
    _MBQueryCaptureHandler.queries = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MBQueryCaptureHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
        reg.save_source_settings(
            "builtin.musicbrainz",
            {"baseUrl": f"http://127.0.0.1:{port}/ws/2", "coverArtBaseUrl": f"http://127.0.0.1:{port}/caa"},
        )
        with SourceRunner() as runner:
            mb = reg.get_source("builtin.musicbrainz")
            assert mb is not None
            trace = runner.invoke(
                mb,
                "searchMetadata",
                {
                    "title": "Aoi",
                    "artist": "サカナクション",
                    "artists": ["サカナクション"],
                    "album": "sakanaction",
                    "keyword": "Aoi サカナクション",
                },
                settings=reg.get_effective_settings("builtin.musicbrainz"),
            )
            assert trace.ok
            assert len(_MBQueryCaptureHandler.queries) == 1
            sent_q = _MBQueryCaptureHandler.queries[0]
            assert 'recording:"Aoi"' in sent_q
            assert 'artist:"サカナクション"' in sent_q
            assert "release:" not in sent_q
            assert trace.result[0]["album"] == "sakanaction"
            assert trace.result[0]["extra"]["releaseId"] == "rel-match"
    finally:
        server.shutdown()
        server.server_close()
