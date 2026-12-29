"""LRCLIB synced lyrics provider."""

from __future__ import annotations

from typing import Any

import httpx

from .base import LyricsCandidate, LyricsQuery


class LRCLIBProvider:
    id = "lrclib"
    name = "LRCLIB"

    def search(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        cfg = settings or {}
        base_url = str(cfg.get("base_url", "https://lrclib.net/api")).rstrip("/")
        timeout = float(cfg.get("timeout", 10.0))

        params: dict[str, str] = {"track_name": query.title}
        if query.artists:
            params["artist_name"] = query.artists[0]
        headers = {"User-Agent": "music-vault/0.1.0"}

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            resp = client.get(f"{base_url}/search", params=params)
            resp.raise_for_status()
            items = resp.json()

        if not isinstance(items, list):
            return []

        results: list[LyricsCandidate] = []
        for idx, item in enumerate(items[:8]):
            synced = (item.get("syncedLyrics") or "").strip()
            plain = (item.get("plainLyrics") or "").strip()
            if not synced and not plain:
                continue
            results.append(
                LyricsCandidate(
                    provider=self.id,
                    provider_id=str(item.get("id", idx)),
                    title=str(item.get("trackName") or query.title),
                    artist=str(item.get("artistName") or ""),
                    synced_lrc=synced,
                    translation_lrc="",
                    plain_lyrics=plain,
                    has_translation=False,
                    score=0.9 - idx * 0.05 if synced else 0.4 - idx * 0.05,
                )
            )
        return results
