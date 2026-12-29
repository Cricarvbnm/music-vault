"""VGMdb metadata provider (Game / Anime / Doujin OST)."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from .base import MetadataCandidate, MetadataQuery


class VGMdbProvider:
    id = "vgmdb"
    name = "VGMdb"

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        cfg = settings or {}
        base_url = str(cfg.get("base_url", "https://vgmdb.info")).rstrip("/")
        timeout = float(cfg.get("timeout", 10.0))
        limit = int(cfg.get("limit", 6))

        term = (query.album or query.title or query.combined_query).strip()
        if not term:
            return []

        url = f"{base_url}/search/albums/{quote(term)}?format=json"
        headers = {"User-Agent": "music-vault/0.1.0", "Accept": "application/json"}

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()

        albums = ((data.get("results") or {}).get("albums")) or []
        candidates: list[MetadataCandidate] = []
        for idx, alb in enumerate(albums[:limit]):
            titles = alb.get("titles") or {}
            album_name = (titles.get("ja") or titles.get("ja-latn") or titles.get("en") or "").strip()
            release_date = str(alb.get("release_date") or "")
            year = release_date[:4] if len(release_date) >= 4 else ""
            link = str(alb.get("link") or "")
            candidates.append(
                MetadataCandidate(
                    provider=self.id,
                    provider_id=link.split("/")[-1] if link else album_name,
                    title=query.title,
                    artists=list(query.artists),
                    composers=[],
                    album=album_name,
                    album_artists=[],
                    year=year,
                    cover_url=alb.get("picture_full") or alb.get("picture_small"),
                    score=max(0.1, 0.85 - idx * 0.1),
                    raw={"catalog": alb.get("catalog"), "link": link},
                )
            )
        return candidates
