"""NetEase Cloud Music bilingual lyrics provider (graceful fallback on errors)."""

from __future__ import annotations

from typing import Any

import httpx

from .base import LyricsCandidate, LyricsQuery


class NetEaseLyricsProvider:
    id = "netease"
    name = "NetEase Cloud Music (Lyrics)"

    def search(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        cfg = settings or {}
        base_url = str(cfg.get("base_url", "https://music.163.com")).rstrip("/")
        timeout = float(cfg.get("timeout", 10.0))
        limit = int(cfg.get("limit", 5))

        keyword = f"{query.title} {query.artists[0] if query.artists else ''}".strip()
        if not keyword:
            return []

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://music.163.com/",
        }

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            search_resp = client.get(
                f"{base_url}/api/search/get/web",
                params={"csrf_token": "", "s": keyword, "type": 1, "offset": 0, "limit": limit},
            )
            search_resp.raise_for_status()
            search_data = search_resp.json()
            songs = ((search_data.get("result") or {}).get("songs")) or []

            results: list[LyricsCandidate] = []
            for idx, song in enumerate(songs[:limit]):
                song_id = song.get("id")
                if not song_id:
                    continue
                lyr_resp = client.get(
                    f"{base_url}/api/song/lyric",
                    params={"id": song_id, "lv": -1, "tv": -1, "kv": -1},
                )
                if lyr_resp.status_code != 200:
                    continue
                lyr_data = lyr_resp.json()
                orig = ((lyr_data.get("lrc") or {}).get("lyric") or "").strip()
                trans = ((lyr_data.get("tlyric") or {}).get("lyric") or "").strip()
                if not orig:
                    continue
                artists = ", ".join(a.get("name", "") for a in (song.get("artists") or []) if a.get("name"))
                results.append(
                    LyricsCandidate(
                        provider=self.id,
                        provider_id=str(song_id),
                        title=str(song.get("name") or query.title),
                        artist=artists,
                        synced_lrc=orig,
                        translation_lrc=trans,
                        has_translation=bool(trans),
                        score=(1.0 if trans else 0.8) - idx * 0.06,
                    )
                )
            return results
