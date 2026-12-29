"""Provider protocols and normalized candidate dataclasses."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


@dataclass
class MetadataQuery:
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration_ms: int | None = None
    filename: str = ""

    @property
    def combined_query(self) -> str:
        parts = [self.title.strip()]
        if self.artists:
            parts.append(" ".join(self.artists[:2]))
        return " ".join(p for p in parts if p).strip()


@dataclass
class MetadataCandidate:
    provider: str
    provider_id: str
    title: str = ""
    artists: list[str] = field(default_factory=list)
    composers: list[str] = field(default_factory=list)
    album: str = ""
    album_artists: list[str] = field(default_factory=list)
    year: str = ""
    cover_url: str | None = None
    score: float = 0.0
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LyricsQuery:
    title: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    duration_ms: int | None = None


@dataclass
class LyricsCandidate:
    provider: str
    provider_id: str
    title: str
    artist: str
    synced_lrc: str = ""
    translation_lrc: str = ""
    plain_lyrics: str = ""
    has_translation: bool = False
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MetadataProvider(Protocol):
    id: str
    name: str

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        ...


class LyricsProvider(Protocol):
    id: str
    name: str

    def search(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        ...
