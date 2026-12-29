"""MusicBrainz WS/2 metadata provider."""

from __future__ import annotations

from typing import Any

import httpx

from .base import MetadataCandidate, MetadataQuery

USER_AGENT = "music-vault/0.1.0 (https://github.com/local/music-vault)"


class MusicBrainzProvider:
    id = "musicbrainz"
    name = "MusicBrainz"

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        cfg = settings or {}
        base_url = cfg.get("base_url", "https://musicbrainz.org/ws/2").rstrip("/")
        timeout = float(cfg.get("timeout", 10.0))
        limit = int(cfg.get("limit", 8))

        terms = [f'recording:"{query.title}"'] if query.title else []
        if query.artists:
            terms.append(f'artist:"{query.artists[0]}"')
        mb_query = " AND ".join(terms) if terms else query.combined_query
        if not mb_query:
            return []

        url = f"{base_url}/recording"
        params = {"query": mb_query, "fmt": "json", "limit": limit}
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        candidates: list[MetadataCandidate] = []
        for rec in data.get("recordings", []):
            artists: list[str] = []
            for ac in rec.get("artist-credit", []):
                if isinstance(ac, dict):
                    name = (ac.get("name") or (ac.get("artist") or {}).get("name") or "").strip()
                    if name:
                        artists.append(name)

            releases = rec.get("releases") or []
            album = ""
            year = ""
            cover_url: str | None = None
            album_artists: list[str] = []
            if releases:
                rel = releases[0]
                album = (rel.get("title") or "").strip()
                date = (rel.get("date") or "").strip()
                year = date[:4] if len(date) >= 4 else ""
                rel_id = rel.get("id")
                if rel_id:
                    cover_url = f"https://coverartarchive.org/release/{rel_id}/front-500"
                for ac in rel.get("artist-credit", []):
                    if isinstance(ac, dict):
                        aname = (ac.get("name") or (ac.get("artist") or {}).get("name") or "").strip()
                        if aname:
                            album_artists.append(aname)

            composers: list[str] = []
            for rel_obj in rec.get("relations", []) or []:
                rel_type = (rel_obj.get("type") or "").lower()
                if rel_type in ("composer", "lyricist", "arranger", "writer"):
                    artist_obj = rel_obj.get("artist") or {}
                    cname = (artist_obj.get("name") or "").strip()
                    if cname and cname not in composers:
                        composers.append(cname)

            candidates.append(
                MetadataCandidate(
                    provider=self.id,
                    provider_id=str(rec.get("id", "")),
                    title=(rec.get("title") or "").strip(),
                    artists=artists,
                    composers=composers,
                    album=album,
                    album_artists=album_artists,
                    year=year,
                    cover_url=cover_url,
                    score=float(rec.get("score", 0)) / 100.0,
                )
            )
        return candidates
