"""Built-in iTunes Search source (standalone JSON Lines protocol)."""

from __future__ import annotations

import json
import sys
from typing import Any

import httpx


def _upgrade_artwork(url: str | None) -> str | None:
    if not url:
        return None
    for token in ("100x100bb", "60x60bb", "30x30bb"):
        if token in url:
            return url.replace(token, "1200x1200bb")
    return url


def _make_client(context: dict[str, Any]) -> httpx.Client:
    ua = context.get("userAgent") or "music-vault/0.3.0 (https://github.com/music-vault)"
    proxy = (context.get("proxyUrl") or "").strip() or None
    return httpx.Client(
        headers={"User-Agent": ua, "Accept": "application/json"},
        proxy=proxy,
        timeout=15.0,
        follow_redirects=True,
    )


def _search_metadata(payload: dict[str, Any], settings: dict[str, Any], context: dict[str, Any]) -> list[dict[str, Any]]:
    base = (settings.get("baseUrl") or "https://itunes.apple.com").rstrip("/")
    country = (settings.get("country") or "US").strip().upper()

    term = (payload.get("keyword") or "").strip()
    if not term:
        parts = [str(payload.get("title") or "").strip(), str(payload.get("artist") or "").strip()]
        term = " ".join(p for p in parts if p).strip()
    if not term:
        return []

    with _make_client(context) as client:
        resp = client.get(
            f"{base}/search",
            params={"term": term, "media": "music", "entity": "song", "country": country, "limit": 15},
        )
        resp.raise_for_status()
        data = resp.json()
    print(
        f"[itunes] GET /search (country={country}, term={term!r}) -> {resp.status_code} ({len(data.get('results') or [])} items)",
        file=sys.stderr,
        flush=True,
    )

    results: list[dict[str, Any]] = []
    for item in data.get("results") or []:
        tid = item.get("trackId")
        if tid is None:
            continue
        release_date = str(item.get("releaseDate") or "")
        year = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else ""
        genre = str(item.get("primaryGenreName") or "").strip()
        artist = str(item.get("artistName") or "").strip()
        album_artist = str(item.get("collectionArtistName") or "").strip()

        results.append(
            {
                "id": str(tid),
                "title": str(item.get("trackName") or ""),
                "artists": [artist] if artist else [],
                "album": str(item.get("collectionName") or ""),
                "albumArtists": [album_artist] if album_artist else [],
                "trackNumber": item.get("trackNumber"),
                "trackTotal": item.get("trackCount"),
                "discNumber": item.get("discNumber"),
                "discTotal": item.get("discCount"),
                "year": year,
                "genres": [genre] if genre else [],
                "durationMs": item.get("trackTimeMillis"),
                "coverUrl": _upgrade_artwork(item.get("artworkUrl100")),
                "summary": f"{country} · {year}" if year else country,
            }
        )
    return results


def handle_request(req: dict[str, Any]) -> dict[str, Any]:
    req_id = req.get("id", "")
    action = req.get("action", "")
    payload = req.get("payload") or {}
    settings = req.get("settings") or {}
    context = req.get("context") or {}

    try:
        if action == "searchMetadata":
            result = _search_metadata(payload, settings, context)
        else:
            return {"id": req_id, "ok": False, "error": {"code": "UNSUPPORTED_ACTION", "message": f"Unsupported action: {action}"}}
        return {"id": req_id, "ok": True, "result": result}
    except httpx.HTTPStatusError as exc:
        return {
            "id": req_id,
            "ok": False,
            "error": {"code": f"HTTP_{exc.response.status_code}", "message": str(exc)},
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
            print(json.dumps({"id": "", "ok": False, "error": {"code": "BAD_JSON", "message": str(exc)}}), flush=True)
            continue
        resp = handle_request(req)
        print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
