"""Offline local filename parser metadata provider."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.library import parse_filename_title_artist
from .base import MetadataCandidate, MetadataQuery


class LocalFilenameProvider:
    id = "local_filename"
    name = "Local Filename"

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        stem = Path(query.filename).stem if query.filename else query.title
        if not stem:
            return []
        title, artists = parse_filename_title_artist(stem)
        if not artists and query.artists:
            artists = list(query.artists)
        return [
            MetadataCandidate(
                provider=self.id,
                provider_id=stem,
                title=title,
                artists=artists,
                album=query.album,
                score=0.3,
            )
        ]
