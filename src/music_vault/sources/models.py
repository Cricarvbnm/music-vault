"""Pydantic v2 models for the unified subprocess JSON Lines source protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


Capability = Literal["metadata", "cover", "lyrics"]


class SourceSettingDef(BaseModel):
    """Declarative setting schema rendered automatically in the Source Manager UI."""

    model_config = ConfigDict(populate_by_name=True)

    key: str
    label: str
    type: Literal["text", "password", "boolean", "select", "number"] = "text"
    default: Any = ""
    secret: bool = False
    options: list[str] = Field(default_factory=list)
    description: str = ""

    @property
    def is_secret(self) -> bool:
        return self.secret or self.type == "password"


class SourceManifest(BaseModel):
    """Manifest loaded from a source directory's source.json."""

    model_config = ConfigDict(populate_by_name=True)

    schema_version: int = Field(default=1, alias="schemaVersion")
    id: str
    name: str
    version: str = "1.0.0"
    author: str = ""
    homepage: str = ""
    description: str = ""
    capabilities: list[Capability] = Field(default_factory=list)
    supports_detail: bool = Field(default=False, alias="supportsDetail")
    command: list[str]
    persistent: bool = False
    timeout_sec: float = Field(default=20.0, alias="timeoutSec")
    rate_limit_ms: int = Field(default=0, alias="rateLimitMs")
    settings: list[SourceSettingDef] = Field(default_factory=list)

    @field_validator("id", "name")
    @classmethod
    def _non_empty_str(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("must not be empty")
        return s

    @field_validator("command")
    @classmethod
    def _non_empty_command(cls, v: list[str]) -> list[str]:
        if not v or not all(isinstance(part, str) and part.strip() for part in v):
            raise ValueError("command must be a non-empty list of non-empty strings")
        return v


class InstalledSource(BaseModel):
    """Discovered source with runtime metadata (built-in, imported copy, or linked dir)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    manifest: SourceManifest
    source_dir: Path
    builtin: bool
    linked: bool = False
    enabled: bool = True
    priority: int = 100


class SearchQuery(BaseModel):
    """Normalized query payload sent to searchMetadata / searchLyrics."""

    model_config = ConfigDict(populate_by_name=True)

    title: str = ""
    artist: str = ""
    artists: list[str] = Field(default_factory=list)
    album: str = ""
    duration_ms: int | None = Field(default=None, alias="durationMs")
    keyword: str = ""

    def to_protocol_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "artist": self.artist,
            "artists": list(self.artists),
            "album": self.album,
            "durationMs": self.duration_ms,
            "keyword": self.keyword,
        }


class MetadataCandidate(BaseModel):
    """Candidate metadata record returned by searchMetadata / getMetadataDetail."""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(default="", alias="sourceId")
    id: str
    title: str = ""
    artists: list[str] = Field(default_factory=list)
    composers: list[str] = Field(default_factory=list)
    album: str = ""
    album_artists: list[str] = Field(default_factory=list, alias="albumArtists")
    track_number: int | None = Field(default=None, alias="trackNumber")
    track_total: int | None = Field(default=None, alias="trackTotal")
    disc_number: int | None = Field(default=None, alias="discNumber")
    disc_total: int | None = Field(default=None, alias="discTotal")
    year: str = ""
    genres: list[str] = Field(default_factory=list)
    duration_ms: int | None = Field(default=None, alias="durationMs")
    cover_url: str | None = Field(default=None, alias="coverUrl")
    cover_headers: dict[str, str] = Field(default_factory=dict, alias="coverHeaders")
    comment: str = ""
    summary: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)
    score: float = 0.0

    @field_validator("id", mode="before")
    @classmethod
    def _coerce_id(cls, v: Any) -> str:
        return str(v)


class LyricsCandidate(BaseModel):
    """Candidate lyrics entry returned by searchLyrics."""

    model_config = ConfigDict(populate_by_name=True)

    source_id: str = Field(default="", alias="sourceId")
    id: str
    title: str = ""
    artists: list[str] = Field(default_factory=list)
    album: str = ""
    duration_ms: int | None = Field(default=None, alias="durationMs")
    has_synced: bool = Field(default=False, alias="hasSynced")
    has_translation: bool = Field(default=False, alias="hasTranslation")
    languages: list[str] = Field(default_factory=list)
    summary: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)
    score: float = 0.0

    @field_validator("id", mode="before")
    @classmethod
    def _coerce_id(cls, v: Any) -> str:
        return str(v)


class LyricsPayload(BaseModel):
    """Lyrics body returned by getLyrics in one of three supported formats."""

    model_config = ConfigDict(populate_by_name=True)

    format: Literal["lrc", "plain", "structured"] = "lrc"
    lang: str = ""
    origin: str = ""
    lrc: str = ""
    plain: str = ""
    translations: dict[str, str] = Field(default_factory=dict)
    lines: list[dict[str, Any]] = Field(default_factory=list)


class SourceExecutionTrace(BaseModel):
    """Diagnostic result of a single source subprocess action invocation."""

    source_id: str
    action: str
    ok: bool
    elapsed_ms: int = 0
    result: Any = None
    error_code: str = ""
    error_message: str = ""
    stderr_logs: list[str] = Field(default_factory=list)
