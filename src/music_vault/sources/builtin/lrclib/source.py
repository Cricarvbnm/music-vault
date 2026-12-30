"""Built-in LRCLIB lyrics source (standalone JSON Lines protocol)."""

from __future__ import annotations

import json
import sys
from typing import Any

import requests


def _make_session(context: dict[str, Any]) -> requests.Session:
    ua = context.get("userAgent") or "music-vault (https://github.com/Cricarvbnm/music-vault)"
    session = requests.Session()
    session.headers.update({"User-Agent": ua, "Accept": "application/json"})
    proxy = (context.get("proxyUrl") or "").strip()
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session


def _search_lyrics(
    payload: dict[str, Any], settings: dict[str, Any], context: dict[str, Any]
) -> list[dict[str, Any]]:
    base = (settings.get("baseUrl") or "https://lrclib.net").rstrip("/")
    title = (payload.get("title") or "").strip()
    artist = (payload.get("artist") or "").strip()
    album = (payload.get("album") or "").strip()
    keyword = (payload.get("keyword") or "").strip()

    params: dict[str, Any] = {}
    if title:
        params["track_name"] = title
        if artist:
            params["artist_name"] = artist
        if album:
            params["album_name"] = album
    elif keyword:
        params["q"] = keyword
    else:
        return []

    with _make_session(context) as session:
        resp = session.get(f"{base}/api/search", params=params, timeout=15.0)
        if resp.status_code == 404:
            print("[lrclib] GET /api/search -> 404 (0 items)", file=sys.stderr, flush=True)
            return []
        resp.raise_for_status()
        items = resp.json() or []
    print(f"[lrclib] GET /api/search -> {resp.status_code} ({len(items)} items)", file=sys.stderr, flush=True)

    results: list[dict[str, Any]] = []
    for item in items[:15]:
        synced = str(item.get("syncedLyrics") or "")
        plain = str(item.get("plainLyrics") or "")
        if not synced and not plain:
            continue
        dur = item.get("duration")
        dur_ms = int(round(float(dur) * 1000)) if dur is not None else None
        artist_name = str(item.get("artistName") or "").strip()
        results.append(
            {
                "id": str(item.get("id") or ""),
                "title": str(item.get("trackName") or ""),
                "artists": [artist_name] if artist_name else [],
                "album": str(item.get("albumName") or ""),
                "durationMs": dur_ms,
                "hasSynced": bool(synced),
                "hasTranslation": False,
                "summary": "同步歌词" if synced else "纯文本歌词",
                "extra": {
                    "syncedLyrics": synced,
                    "plainLyrics": plain,
                },
            }
        )
    return results


def _get_lyrics(payload: dict[str, Any]) -> dict[str, Any]:
    extra = payload.get("extra") or {}
    synced = str(extra.get("syncedLyrics") or "")
    plain = str(extra.get("plainLyrics") or "")
    cid = str(payload.get("id") or "")
    origin = f"LRCLIB #{cid}" if cid else "LRCLIB"
    if synced:
        return {"format": "lrc", "lrc": synced, "lang": "", "origin": origin}
    return {"format": "plain", "plain": plain, "lang": "", "origin": origin}


def handle_request(req: dict[str, Any]) -> dict[str, Any]:
    req_id = req.get("id", "")
    action = req.get("action", "")
    payload = req.get("payload") or {}
    settings = req.get("settings") or {}
    context = req.get("context") or {}

    try:
        if action == "searchLyrics":
            result = _search_lyrics(payload, settings, context)
        elif action == "getLyrics":
            result = _get_lyrics(payload)
        else:
            return {
                "id": req_id,
                "ok": False,
                "error": {"code": "UNSUPPORTED_ACTION", "message": f"Unsupported action: {action}"},
            }
        return {"id": req_id, "ok": True, "result": result}
    except requests.HTTPError as exc:
        code = f"HTTP_{exc.response.status_code}" if exc.response is not None else "HTTP_ERROR"
        return {
            "id": req_id,
            "ok": False,
            "error": {"code": code, "message": str(exc)},
        }
    except Exception as exc:
        return {"id": req_id, "ok": False, "error": {"code": "ERROR", "message": str(exc)}}


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except Exception as exc:
            print(
                json.dumps({"id": "", "ok": False, "error": {"code": "BAD_JSON", "message": str(exc)}}),
                flush=True,
            )
            continue
        resp = handle_request(req)
        print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
