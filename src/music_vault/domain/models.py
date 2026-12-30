"""Pure Pydantic v2 domain models for music-vault Phase 1."""

from __future__ import annotations

from itertools import pairwise
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .utils import DEFAULT_RUBY_TEMPLATE, strip_ruby, utc_now_iso, validate_ruby_template

LyricsLayout = Literal["same_ts", "inline"]
LyricsRubyMode = Literal["none", "inline", "separate_line", "reading_only"]
LyricsFormat = Literal["lrc", "elrc", "ttml"]


class DirectorySource(BaseModel):
    """A read-only directory music source configured by the user."""

    id: str
    name: str
    path: str
    recursive: bool = False
    enabled: bool = True
    added_at: str = Field(default_factory=utc_now_iso)
    last_scanned_at: str | None = None


class TrackSourceRef(BaseModel):
    """Pointer to an immutable original audio file inside a DirectorySource."""

    source_id: str
    rel_path: str
    format: str
    size_bytes: int
    fast_sha256: str
    duration_ms: int | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    missing: bool = False


class LoudnessInfo(BaseModel):
    """EBU R128 loudness measurement and derived ReplayGain 2.0 values."""

    integrated_lufs: float
    true_peak_dbfs: float
    track_gain_db: float
    track_peak_linear: float
    reference_lufs: float = -18.0


class TrackMeta(BaseModel):
    """Canonical track metadata stored as plain UTF-8 JSON inside the workspace."""

    schema_version: int = 2
    track_id: str
    title: str
    artists: list[str] = Field(default_factory=list)
    composers: list[str] = Field(default_factory=list)
    album: str = ""
    album_artists: list[str] = Field(default_factory=list)
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    year: str = ""
    genres: list[str] = Field(default_factory=list)
    comment: str = ""
    cover_hash: str | None = None
    source: TrackSourceRef
    loudness: LoudnessInfo | None = None
    external_ids: dict[str, str] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=utc_now_iso)


class LyricWord(BaseModel):
    """A single timed word/syllable span inside a LyricLine."""

    start_ms: int
    end_ms: int | None = None
    text: str
    ruby: str | None = None

    @field_validator("start_ms")
    @classmethod
    def _validate_start_ms(cls, v: int) -> int:
        if v < 0:
            raise ValueError("start_ms must be >= 0")
        return v

    @model_validator(mode="after")
    def _validate_word(self) -> LyricWord:
        if self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError("end_ms must be >= start_ms")
        if self.ruby is not None and self.ruby != "":
            stripped = strip_ruby(self.ruby)
            if stripped != self.text:
                raise ValueError(
                    f"ruby annotation base text mismatch: strip_ruby({self.ruby!r}) == {stripped!r} != {self.text!r}"
                )
        return self


class LyricLine(BaseModel):
    """A single structured lyric line with optional ruby, word timings, and translations."""

    start_ms: int
    end_ms: int | None = None
    text: str
    ruby: str | None = None
    words: list[LyricWord] = Field(default_factory=list)
    translations: dict[str, str] = Field(default_factory=dict)

    @field_validator("start_ms")
    @classmethod
    def _validate_start_ms(cls, v: int) -> int:
        if v < 0:
            raise ValueError("start_ms must be >= 0")
        return v

    @model_validator(mode="after")
    def _validate_ruby(self) -> LyricLine:
        if self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError("end_ms must be >= start_ms")
        if self.ruby is not None and self.ruby != "":
            stripped = strip_ruby(self.ruby)
            if stripped != self.text:
                raise ValueError(
                    f"ruby annotation base text mismatch: strip_ruby({self.ruby!r}) == {stripped!r} != {self.text!r}"
                )
        if self.words:
            for prev, curr in pairwise(self.words):
                if curr.start_ms < prev.start_ms:
                    raise ValueError("words start_ms must be monotonically non-decreasing")
            joined = "".join(w.text for w in self.words)
            if joined != self.text:
                raise ValueError(f"words text mismatch: joined({joined!r}) != {self.text!r}")
        return self


class LyricLinePatch(BaseModel):
    """Incremental patch for a single lyric line located by index or start_ms."""

    model_config = ConfigDict(extra="forbid")

    index: int | None = None
    start_ms: int | None = None
    new_start_ms: int | None = None
    end_ms: int | None = None
    text: str | None = None
    ruby: str | None = None
    words: list[LyricWord] | None = None
    translations: dict[str, str | None] | None = None


class LyricsPatch(BaseModel):
    """Incremental patch applied to an existing LyricsDocument."""

    model_config = ConfigDict(extra="forbid")

    lang: str | None = None
    origin: str | None = None
    lines: list[LyricLinePatch] = Field(default_factory=list)


class LyricsDocument(BaseModel):
    """Structured lyrics document independent of any player-specific format."""

    schema_version: int = 2
    lang: str = ""
    origin: str = ""
    lines: list[LyricLine] = Field(default_factory=list)


class ExportProfile(BaseModel):
    """Reusable, source-agnostic export rule preset."""

    id: str
    name: str
    output_dir: str = ""
    path_template: str = "{source}/{title} - {artists}"
    format: Literal["original", "mp3-v0", "flac"] = "mp3-v0"
    loudness: Literal["replaygain", "bake", "none"] = "replaygain"
    bake_mode: Literal["linear", "loudnorm"] = "linear"
    target_lufs: float = -18.0
    true_peak_db: float = -1.5
    lra_target: float = 50.0
    sample_rate: int | None = None
    include_composers_in_artists: bool = False
    lyrics_mode: Literal["embed", "sidecar", "both", "none"] = "embed"
    lyrics_format: LyricsFormat = "lrc"
    lyrics_layout: LyricsLayout = "same_ts"
    lyrics_include_translation: bool = True
    lyrics_translation_lang: str = ""
    lyrics_ruby_mode: LyricsRubyMode = "none"
    lyrics_ruby_template: str = DEFAULT_RUBY_TEMPLATE

    @field_validator("lyrics_ruby_template")
    @classmethod
    def _validate_lyrics_ruby_template(cls, v: str) -> str:
        return validate_ruby_template(v)

    @field_validator("format", mode="before")
    @classmethod
    def _migrate_format(cls, v: object) -> object:
        if v == "passthrough":
            return "original"
        return v

    @field_validator("sample_rate", mode="before")
    @classmethod
    def _normalize_sample_rate(cls, v: object) -> object:
        if v in (None, "", 0, "0"):
            return None
        return v


def default_export_profiles() -> list[ExportProfile]:
    return [
        ExportProfile(
            id="portable-mp3",
            name="Portable MP3 · ReplayGain -18 LUFS",
            output_dir="",
            path_template="{source}/{title} - {artists}",
            format="mp3-v0",
            loudness="replaygain",
            bake_mode="linear",
            target_lufs=-18.0,
            true_peak_db=-1.5,
            lra_target=50.0,
            sample_rate=None,
            include_composers_in_artists=False,
            lyrics_mode="embed",
            lyrics_translation_lang="",
        ),
        ExportProfile(
            id="lossless-rg",
            name="Original Format · ReplayGain -18 LUFS",
            output_dir="",
            path_template="{source}/{title} - {artists}",
            format="original",
            loudness="replaygain",
            bake_mode="linear",
            target_lufs=-18.0,
            true_peak_db=-1.5,
            lra_target=50.0,
            sample_rate=None,
            include_composers_in_artists=False,
            lyrics_mode="embed",
            lyrics_translation_lang="",
        ),
        ExportProfile(
            id="baked-mp3",
            name="Universal MP3 · Baked -14 LUFS",
            output_dir="",
            path_template="{source}/{title} - {artists}",
            format="mp3-v0",
            loudness="bake",
            bake_mode="linear",
            target_lufs=-14.0,
            true_peak_db=-1.5,
            lra_target=50.0,
            sample_rate=None,
            include_composers_in_artists=False,
            lyrics_mode="embed",
            lyrics_translation_lang="",
        ),
        ExportProfile(
            id="original-copy",
            name="原格式副本 · 无需 FFmpeg",
            format="original",
            loudness="none",
        ),
    ]


class WorkspaceConfig(BaseModel):
    """Top-level workspace configuration."""

    schema_version: int = 2
    name: str = "Music Vault"
    ffmpeg_path: str | None = None
    sources: list[DirectorySource] = Field(default_factory=list)
    export_profiles: list[ExportProfile] = Field(default_factory=default_export_profiles)


class ExportRecord(BaseModel):
    profile_id: str
    track_id: str
    output_path: str
    audio_hash: str
    tag_hash: str
    exported_at: str = Field(default_factory=utc_now_iso)


class ExportState(BaseModel):
    schema_version: int = 2
    records: dict[str, ExportRecord] = Field(default_factory=dict)

    @staticmethod
    def key(profile_id: str, track_id: str) -> str:
        return f"{profile_id}:{track_id}"


class ScanResult(BaseModel):
    """Summary returned after scanning a single directory source."""

    source_id: str
    source_name: str
    added: int = 0
    relinked: int = 0
    missing: int = 0
    unchanged: int = 0
    lyrics_imported: int = 0
    errors: list[dict[str, str]] = Field(default_factory=list)
