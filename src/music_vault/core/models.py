"""Pydantic v2 data models for music-vault."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .utils import strip_ruby, utc_now_iso


class SourceRef(BaseModel):
    mode: Literal["managed", "external_ref"] = "managed"
    path: str
    format: Literal["mp3", "flac"]
    size_bytes: int
    fast_sha256: str
    full_sha256: str | None = None
    duration_ms: int | None = None


class LoudnessInfo(BaseModel):
    integrated_lufs: float
    true_peak_dbfs: float
    track_gain_db: float
    track_peak_linear: float
    reference_lufs: float = -18.0


class TrackMeta(BaseModel):
    schema_version: int = 1
    track_id: str
    collection: str = "default"
    title: str
    artists: list[str] = Field(default_factory=list)
    composers: list[str] = Field(default_factory=list)
    album: str = ""
    album_artists: list[str] = Field(default_factory=list)
    year: str = ""
    cover_hash: str | None = None
    is_cover: bool = False
    unindexed: bool = False
    status: Literal["raw", "auto", "verified"] = "raw"
    source_ids: dict[str, str] = Field(default_factory=dict)
    source: SourceRef
    loudness: LoudnessInfo | None = None
    notes: str = ""
    updated_at: str = Field(default_factory=utc_now_iso)


class LyricLine(BaseModel):
    start_ms: int
    end_ms: int | None = None
    text: str
    ruby: str | None = None
    translations: dict[str, str] = Field(default_factory=dict)

    @field_validator("start_ms")
    @classmethod
    def _validate_start_ms(cls, v: int) -> int:
        if v < 0:
            raise ValueError("start_ms must be >= 0")
        return v

    @model_validator(mode="after")
    def _validate_ruby(self) -> "LyricLine":
        if self.ruby is not None and self.ruby != "":
            stripped = strip_ruby(self.ruby)
            if stripped != self.text:
                raise ValueError(
                    f"ruby annotation base text mismatch: strip_ruby({self.ruby!r}) == {stripped!r} != {self.text!r}"
                )
        return self


class LyricsDocument(BaseModel):
    schema_version: int = 1
    lang: str = "ja"
    source: str = ""
    lines: list[LyricLine] = Field(default_factory=list)


class ArtistEntry(BaseModel):
    canonical: str
    aliases: list[str] = Field(default_factory=list)
    mbid: str | None = None


class ArtistRegistry(BaseModel):
    schema_version: int = 1
    artists: list[ArtistEntry] = Field(default_factory=list)

    def _alias_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for entry in self.artists:
            mapping[entry.canonical.casefold()] = entry.canonical
            for alias in entry.aliases:
                if alias.strip():
                    mapping[alias.strip().casefold()] = entry.canonical
        return mapping

    def normalize(self, name: str) -> str:
        clean = name.strip()
        if not clean:
            return clean
        return self._alias_map().get(clean.casefold(), clean)

    def normalize_list(self, names: list[str]) -> list[str]:
        amap = self._alias_map()
        result: list[str] = []
        seen: set[str] = set()
        for raw in names:
            clean = raw.strip()
            if not clean:
                continue
            canon = amap.get(clean.casefold(), clean)
            key = canon.casefold()
            if key not in seen:
                seen.add(key)
                result.append(canon)
        return result


class ExportProfile(BaseModel):
    id: str
    format: Literal["mp3-v0", "passthrough"] = "mp3-v0"
    loudness: Literal["replaygain", "bake", "none"] = "replaygain"
    target_lufs: float = -18.0
    true_peak_db: float = -1.0
    lra_target: float = 50.0
    sample_rate: int = 44100
    include_composers_in_artists: bool = True
    write_sidecar_lrc: bool = False
    lyrics_template: Literal["bilingual_same_ts", "original_only", "bilingual_inline"] = "bilingual_same_ts"
    filename_template: str = "{title} - {artists}"


class CollectionConfig(BaseModel):
    id: str
    display_name: str
    metadata_providers: list[str] | None = None
    lyrics_providers: list[str] | None = None
    allow_auto_scrape: bool = True
    source_subdir: str | None = None


class SourceRulesConfig(BaseModel):
    default_metadata_providers: list[str] = Field(
        default_factory=lambda: ["musicbrainz", "itunes", "vgmdb", "local_filename"]
    )
    default_lyrics_providers: list[str] = Field(
        default_factory=lambda: ["netease", "lrclib"]
    )
    field_priority: dict[str, list[str]] = Field(
        default_factory=lambda: {
            "title": ["musicbrainz", "vgmdb", "itunes", "local_filename"],
            "artists": ["musicbrainz", "vgmdb", "itunes", "local_filename"],
            "composers": ["musicbrainz", "vgmdb", "itunes"],
            "album": ["musicbrainz", "vgmdb", "itunes"],
            "album_artists": ["musicbrainz", "vgmdb", "itunes"],
            "year": ["musicbrainz", "vgmdb", "itunes"],
            "cover_url": ["itunes", "musicbrainz", "vgmdb"],
        }
    )
    strip_title_patterns: list[str] = Field(
        default_factory=lambda: [
            r"\s*\(Explicit\)\s*$",
            r"\s*\[Explicit\]\s*$",
        ]
    )
    provider_settings: dict[str, dict[str, Any]] = Field(default_factory=dict)


def _default_collections() -> dict[str, CollectionConfig]:
    return {
        "default": CollectionConfig(
            id="default",
            display_name="Default",
            allow_auto_scrape=True,
        ),
    }


def _default_profiles() -> dict[str, ExportProfile]:
    return {
        "default": ExportProfile(
            id="default",
            format="mp3-v0",
            loudness="replaygain",
            target_lufs=-18.0,
            true_peak_db=-1.0,
            lra_target=50.0,
            sample_rate=44100,
            include_composers_in_artists=True,
            write_sidecar_lrc=False,
            lyrics_template="bilingual_same_ts",
            filename_template="{title} - {artists}",
        ),
        "lossless-rg": ExportProfile(
            id="lossless-rg",
            format="passthrough",
            loudness="replaygain",
            target_lufs=-18.0,
            true_peak_db=-1.0,
            lra_target=50.0,
            sample_rate=44100,
            include_composers_in_artists=True,
            write_sidecar_lrc=False,
            lyrics_template="bilingual_same_ts",
            filename_template="{title} - {artists}",
        ),
    }


class LibraryConfig(BaseModel):
    schema_version: int = 1
    name: str = "Music Vault"
    ffmpeg_path: str | None = None
    collections: dict[str, CollectionConfig] = Field(default_factory=_default_collections)
    profiles: dict[str, ExportProfile] = Field(default_factory=_default_profiles)
    source_rules: SourceRulesConfig = Field(default_factory=SourceRulesConfig)


class BuildRecord(BaseModel):
    profile_id: str
    track_id: str
    output_rel_path: str
    audio_hash: str
    tag_hash: str
    built_at: str = Field(default_factory=utc_now_iso)


class BuildState(BaseModel):
    schema_version: int = 1
    records: dict[str, BuildRecord] = Field(default_factory=dict)

    @staticmethod
    def key(profile_id: str, track_id: str) -> str:
        return f"{profile_id}:{track_id}"
