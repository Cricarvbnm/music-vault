"""Provider orchestration engine with concurrent lookup and field-priority merging."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx

from ..core.library import MusicLibrary
from ..core.models import ArtistRegistry, SourceRulesConfig
from .base import LyricsCandidate, LyricsQuery, MetadataCandidate, MetadataQuery
from .custom import load_custom_providers
from .itunes import ITunesProvider
from .local_filename import LocalFilenameProvider
from .lyrics_lrclib import LRCLIBProvider
from .lyrics_netease import NetEaseLyricsProvider
from .musicbrainz import MusicBrainzProvider
from .vgmdb import VGMdbProvider


class ProviderEngine:
    """Manages built-in and user-defined metadata/lyrics providers."""

    def __init__(self, library: MusicLibrary) -> None:
        self.library = library
        self.metadata_providers: dict[str, Any] = {}
        self.lyrics_providers: dict[str, Any] = {}
        self.load_errors: list[dict[str, Any]] = []
        self.reload()

    def reload(self) -> None:
        self.metadata_providers = {
            "musicbrainz": MusicBrainzProvider(),
            "itunes": ITunesProvider(),
            "vgmdb": VGMdbProvider(),
            "local_filename": LocalFilenameProvider(),
        }
        self.lyrics_providers = {
            "netease": NetEaseLyricsProvider(),
            "lrclib": LRCLIBProvider(),
        }
        custom_meta, custom_lyrics, errors = load_custom_providers(self.library.providers_dir)
        self.metadata_providers.update(custom_meta)
        self.lyrics_providers.update(custom_lyrics)
        self.load_errors = errors

    def _effective_metadata_providers(self, collection: str, override: list[str] | None = None) -> list[str]:
        if override is not None:
            return [p for p in override if p in self.metadata_providers]
        cfg = self.library.load_config()
        col = cfg.collections.get(collection)
        if col and col.metadata_providers is not None:
            return [p for p in col.metadata_providers if p in self.metadata_providers]
        return [p for p in cfg.source_rules.default_metadata_providers if p in self.metadata_providers]

    def _effective_lyrics_providers(self, collection: str, override: list[str] | None = None) -> list[str]:
        if override is not None:
            return [p for p in override if p in self.lyrics_providers]
        cfg = self.library.load_config()
        col = cfg.collections.get(collection)
        if col and col.lyrics_providers is not None:
            return [p for p in col.lyrics_providers if p in self.lyrics_providers]
        return [p for p in cfg.source_rules.default_lyrics_providers if p in self.lyrics_providers]

    def search_metadata(
        self,
        query: MetadataQuery,
        collection: str = "default",
        provider_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        cfg = self.library.load_config()
        pids = self._effective_metadata_providers(collection, override=provider_ids)
        candidates: list[MetadataCandidate] = []
        by_provider: dict[str, list[MetadataCandidate]] = {}
        errors: dict[str, str] = {}

        if not pids:
            return {"candidates": [], "by_provider": {}, "errors": {}, "providers_used": []}

        def _call(pid: str) -> tuple[str, list[MetadataCandidate]]:
            prov = self.metadata_providers[pid]
            settings = cfg.source_rules.provider_settings.get(pid)
            return pid, prov.search(query, settings=settings)

        with ThreadPoolExecutor(max_workers=min(4, len(pids))) as pool:
            futs = {pool.submit(_call, pid): pid for pid in pids}
            for fut in as_completed(futs):
                pid = futs[fut]
                try:
                    _, found = fut.result()
                    by_provider[pid] = found
                    candidates.extend(found)
                except Exception as exc:
                    errors[pid] = str(exc)

        # Preserve provider order preference for display
        order = {pid: idx for idx, pid in enumerate(pids)}
        candidates.sort(key=lambda c: (order.get(c.provider, 99), -c.score))
        return {
            "candidates": candidates,
            "by_provider": by_provider,
            "errors": errors,
            "providers_used": pids,
        }

    def search_lyrics(
        self,
        query: LyricsQuery,
        collection: str = "default",
        provider_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        cfg = self.library.load_config()
        pids = self._effective_lyrics_providers(collection, override=provider_ids)
        candidates: list[LyricsCandidate] = []
        errors: dict[str, str] = {}

        if not pids:
            return {"candidates": [], "errors": {}, "providers_used": []}

        def _call(pid: str) -> tuple[str, list[LyricsCandidate]]:
            prov = self.lyrics_providers[pid]
            settings = cfg.source_rules.provider_settings.get(pid)
            return pid, prov.search(query, settings=settings)

        with ThreadPoolExecutor(max_workers=min(4, len(pids))) as pool:
            futs = {pool.submit(_call, pid): pid for pid in pids}
            for fut in as_completed(futs):
                pid = futs[fut]
                try:
                    _, found = fut.result()
                    candidates.extend(found)
                except Exception as exc:
                    errors[pid] = str(exc)

        candidates.sort(key=lambda c: (1 if c.has_translation else 0, 1 if c.synced_lrc else 0, c.score), reverse=True)
        return {
            "candidates": candidates,
            "errors": errors,
            "providers_used": pids,
        }

    @staticmethod
    def smart_merge(
        by_provider: dict[str, list[MetadataCandidate]],
        rules: SourceRulesConfig,
        artist_registry: ArtistRegistry | None = None,
    ) -> dict[str, Any]:
        """Merge top candidate from each provider using configurable field_priority rules."""
        merged: dict[str, Any] = {
            "title": "",
            "artists": [],
            "composers": [],
            "album": "",
            "album_artists": [],
            "year": "",
            "cover_url": None,
            "source_ids": {},
        }
        for pid, cands in by_provider.items():
            if cands and cands[0].provider_id:
                merged["source_ids"][pid] = cands[0].provider_id

        for field_name, priority in rules.field_priority.items():
            if field_name not in merged:
                continue
            for pid in priority:
                cands = by_provider.get(pid)
                if not cands:
                    continue
                val = getattr(cands[0], field_name, None)
                if val:
                    merged[field_name] = list(val) if isinstance(val, list) else val
                    break

        # Apply title strip patterns
        if merged["title"] and rules.strip_title_patterns:
            t = str(merged["title"])
            for pat in rules.strip_title_patterns:
                try:
                    t = re.sub(pat, "", t, flags=re.IGNORECASE).strip()
                except re.error:
                    continue
            merged["title"] = t

        if artist_registry is not None:
            merged["artists"] = artist_registry.normalize_list(merged["artists"])
            merged["composers"] = artist_registry.normalize_list(merged["composers"])
            merged["album_artists"] = artist_registry.normalize_list(merged["album_artists"])

        return merged

    @staticmethod
    def download_cover(url: str, timeout: float = 15.0) -> bytes:
        headers = {"User-Agent": "music-vault/0.1.0"}
        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.content
        if not data or len(data) < 64:
            raise ValueError("Downloaded cover image is empty or invalid")
        return data
