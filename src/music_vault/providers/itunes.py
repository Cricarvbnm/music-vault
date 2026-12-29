"""Apple iTunes Search API metadata provider (high-res cover art & J-Pop/Vocaloid coverage)."""

from __future__ import annotations

import re
from typing import Any

import httpx

from ..core.utils import split_artist_string
from .base import MetadataCandidate, MetadataQuery

_FEAT_RE = re.compile(r"\s*[\(\[]feat\.?\s+([^\)\]]+)[\)\]]", re.IGNORECASE)


class ITunesProvider:
    id = "itunes"
    name = "iTunes / Apple Music"

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        cfg = settings or {}
        country = str(cfg.get("country", "jp"))
        timeout = float(cfg.get("timeout", 10.0))
        limit = int(cfg.get("limit", 8))

        term = query.combined_query
        if not term:
            return []

        url = "https://itunes.apple.com/search"
        params = {
            "term": term,
            "media": "music",
            "entity": "song",
            "country": country,
            "limit": limit,
        }
        headers = {"User-Agent": "music-vault/0.1.0"}

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        candidates: list[MetadataCandidate] = []
        for idx, item in enumerate(data.get("results", [])):
            raw_title = (item.get("trackName") or "").strip()
            artists = split_artist_string(item.get("artistName") or "")

            feat_match = _FEAT_RE.search(raw_title)
            if feat_match:
                for fa in split_artist_string(feat_match.group(1)):
                    if fa not in artists:
                        artists.append(fa)

            album = (item.get("collectionName") or "").strip()
            year = str(item.get("releaseDate") or "")[:4]
            art_url = item.get("artworkUrl100") or item.get("artworkUrl60")
            if art_url:
                art_url = re.sub(r"\d+x\d+bb\.(jpg|png)$", "1200x1200bb.jpg", art_url)

            candidates.append(
                MetadataCandidate(
                    provider=self.id,
                    provider_id=str(item.get("trackId", "")),
                    title=raw_title,
                    artists=artists,
                    composers=[],
                    album=album,
                    album_artists=split_artist_string(item.get("artistName") or ""),
                    year=year,
                    cover_url=art_url,
                    score=max(0.1, 1.0 - idx * 0.08),
                )
            )
        return candidates
