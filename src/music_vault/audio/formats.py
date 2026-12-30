"""Extensible audio format handler registry (MP3 ID3v2.4 & FLAC Vorbis Comments)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from mutagen.flac import FLAC, Picture, VCFLACDict
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    TALB,
    TCOM,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    TXXX,
    USLT,
    ID3NoHeaderError,
)
from mutagen.mp3 import MP3

from ..domain.models import ExportProfile, LoudnessInfo, TrackMeta
from ..domain.utils import dedupe_strings, split_multi_value


@dataclass
class RawAudioMetadata:
    title: str = ""
    artists: list[str] = field(default_factory=list)
    composers: list[str] = field(default_factory=list)
    album: str = ""
    album_artists: list[str] = field(default_factory=list)
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    year: str = ""
    genres: list[str] = field(default_factory=list)
    comment: str = ""
    duration_ms: int | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    cover_bytes: bytes | None = None
    embedded_lyrics: str = ""


class AudioFormatHandler(Protocol):
    format_name: str
    extensions: tuple[str, ...]

    def read_metadata(self, path: Path) -> RawAudioMetadata: ...

    def write_metadata(
        self,
        path: Path,
        meta: TrackMeta,
        lyrics_text: str | None,
        cover_bytes: bytes | None,
        loudness: LoudnessInfo | None,
        profile: ExportProfile,
        lyrics_lang: str = "",
    ) -> None: ...


_ISO639_2_MAP = {
    "ja": "jpn",
    "zh": "zho",
    "en": "eng",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "es": "spa",
    "it": "ita",
    "pt": "por",
    "ru": "rus",
    "vi": "vie",
    "th": "tha",
}


def _iso639_2_lang(lang: str) -> str:
    norm = (lang or "").strip().lower().split("-", 1)[0].split("_", 1)[0]
    if norm in _ISO639_2_MAP:
        return _ISO639_2_MAP[norm]
    if len(norm) == 3 and norm.isascii() and norm.isalpha():
        return norm
    return "und"


def _detect_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _parse_int_pair(raw: str) -> tuple[int | None, int | None]:
    parts = raw.strip().split("/", 1)
    first: int | None = None
    second: int | None = None
    try:
        if parts[0].strip():
            first = int(parts[0].strip())
    except ValueError:
        pass
    if len(parts) == 2:
        try:
            if parts[1].strip():
                second = int(parts[1].strip())
        except ValueError:
            pass
    return first, second


def _parse_optional_int(raw: str) -> int | None:
    try:
        val = int(raw.strip())
        return val if val >= 0 else None
    except ValueError:
        return None


def _format_int_pair(num: int | None, total: int | None) -> str:
    if num is None:
        return ""
    return f"{num}/{total}" if total else str(num)


def _effective_artists(meta: TrackMeta, profile: ExportProfile) -> list[str]:
    if profile.include_composers_in_artists and meta.composers:
        return dedupe_strings(meta.artists + meta.composers)
    return dedupe_strings(meta.artists)


def _populate_audio_info(raw: RawAudioMetadata, info: object | None) -> None:
    if not info:
        return
    length = getattr(info, "length", None)
    if length:
        raw.duration_ms = int(length * 1000)
    raw.bitrate = int(val) if (val := getattr(info, "bitrate", None)) else None
    raw.sample_rate = int(val) if (val := getattr(info, "sample_rate", None)) else None


def _id3_first_text(tags: ID3, key: str) -> str:
    frame = tags.get(key)
    if frame is None or not getattr(frame, "text", None):
        return ""
    return str(frame.text[0]).strip()


def _id3_multi_text(tags: ID3, *keys: str) -> list[str]:
    for key in keys:
        frame = tags.get(key)
        if frame is not None and getattr(frame, "text", None):
            values: list[str] = []
            for val in frame.text:
                values.extend(split_multi_value(str(val)))
            return dedupe_strings(values)
    return []


def _id3_first_frame_by_prefix(
    tags: ID3,
    prefix: str,
    predicate: Callable[[Any], bool] | None = None,
) -> Any:
    for key in tags:
        if not key.startswith(prefix):
            continue
        frame = tags[key]
        if predicate is None or predicate(frame):
            return frame
    return None


def _clear_id3_tags(tags: ID3) -> None:
    for prefix in (
        "TIT2",
        "TPE1",
        "TPE2",
        "TCOM",
        "TALB",
        "TRCK",
        "TPOS",
        "TDRC",
        "TCON",
        "COMM",
        "USLT",
        "SYLT",
        "APIC",
    ):
        tags.delall(prefix)
    for desc in (
        "ARTISTS",
        "ALBUMARTISTS",
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_REFERENCE_LOUDNESS",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
    ):
        tags.delall(f"TXXX:{desc}")


def _write_id3_replaygain(tags: ID3, loudness: LoudnessInfo) -> None:
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=[f"{loudness.track_gain_db:+.2f} dB"]))
    tags.add(TXXX(encoding=3, desc="REPLAYGAIN_TRACK_PEAK", text=[f"{loudness.track_peak_linear:.6f}"]))
    tags.add(
        TXXX(
            encoding=3,
            desc="REPLAYGAIN_REFERENCE_LOUDNESS",
            text=[f"{loudness.reference_lufs:.2f} LUFS"],
        )
    )


def _vc_first_text(vc: VCFLACDict, *keys: str) -> str:
    for key in keys:
        vals = vc.get(key)
        if vals:
            return str(vals[0]).strip()
    return ""


def _vc_multi_text(vc: VCFLACDict, *keys: str) -> list[str]:
    for key in keys:
        vals = vc.get(key)
        if vals:
            items: list[str] = []
            for val in vals:
                items.extend(split_multi_value(str(val)))
            return dedupe_strings(items)
    return []


def _clear_flac_tags(vc: VCFLACDict) -> None:
    for key in (
        "title",
        "artist",
        "artists",
        "albumartist",
        "albumartists",
        "composer",
        "album",
        "tracknumber",
        "tracktotal",
        "discnumber",
        "disctotal",
        "date",
        "genre",
        "comment",
        "lyrics",
        "unsyncedlyrics",
        "replaygain_track_gain",
        "replaygain_track_peak",
        "replaygain_reference_loudness",
        "replaygain_album_gain",
        "replaygain_album_peak",
    ):
        if key in vc:
            del vc[key]


def _write_flac_replaygain(vc: VCFLACDict, loudness: LoudnessInfo) -> None:
    vc["replaygain_track_gain"] = [f"{loudness.track_gain_db:+.2f} dB"]
    vc["replaygain_track_peak"] = [f"{loudness.track_peak_linear:.6f}"]
    vc["replaygain_reference_loudness"] = [f"{loudness.reference_lufs:.2f} LUFS"]


def _set_flac_cover(audio: FLAC, cover_bytes: bytes | None) -> None:
    audio.clear_pictures()
    if not cover_bytes:
        return
    pic = Picture()
    pic.type = 3
    pic.mime = _detect_mime(cover_bytes)
    pic.desc = "Cover"
    pic.data = cover_bytes
    audio.add_picture(pic)


def _resolved_tag_fields(meta: TrackMeta, profile: ExportProfile) -> tuple[list[str], str, list[str]]:
    artists_eff = _effective_artists(meta, profile)
    album_val = meta.album.strip() or meta.title
    album_artists = dedupe_strings(meta.album_artists) or (artists_eff[:1] if artists_eff else [])
    return artists_eff, album_val, album_artists


def _write_id3_core_tags(tags: ID3, meta: TrackMeta, profile: ExportProfile) -> None:
    artists_eff, album_val, album_artists = _resolved_tag_fields(meta, profile)
    tags.add(TIT2(encoding=3, text=[meta.title]))
    tags.add(TALB(encoding=3, text=[album_val]))
    if artists_eff:
        tags.add(TPE1(encoding=3, text=artists_eff))
        tags.add(TXXX(encoding=3, desc="ARTISTS", text=artists_eff))
    if album_artists:
        tags.add(TPE2(encoding=3, text=album_artists))
        tags.add(TXXX(encoding=3, desc="ALBUMARTISTS", text=album_artists))
    if meta.composers:
        tags.add(TCOM(encoding=3, text=dedupe_strings(meta.composers)))
    if trck := _format_int_pair(meta.track_number, meta.track_total):
        tags.add(TRCK(encoding=3, text=[trck]))
    if tpos := _format_int_pair(meta.disc_number, meta.disc_total):
        tags.add(TPOS(encoding=3, text=[tpos]))
    if meta.year:
        tags.add(TDRC(encoding=3, text=[meta.year]))
    if meta.genres:
        tags.add(TCON(encoding=3, text=dedupe_strings(meta.genres)))
    if comment := meta.comment.strip():
        tags.add(COMM(encoding=3, lang="eng", desc="", text=[comment]))


def _write_flac_core_tags(vc: VCFLACDict, meta: TrackMeta, profile: ExportProfile) -> None:
    artists_eff, album_val, album_artists = _resolved_tag_fields(meta, profile)
    vc["title"] = [meta.title]
    vc["album"] = [album_val]
    if artists_eff:
        vc["artist"] = artists_eff
        vc["artists"] = artists_eff
    if album_artists:
        vc["albumartist"] = album_artists
        vc["albumartists"] = album_artists
    if meta.composers:
        vc["composer"] = dedupe_strings(meta.composers)
    for key, num in (
        ("tracknumber", meta.track_number),
        ("tracktotal", meta.track_total),
        ("discnumber", meta.disc_number),
        ("disctotal", meta.disc_total),
    ):
        if num is not None:
            vc[key] = [str(num)]
    if meta.year:
        vc["date"] = [meta.year]
    if meta.genres:
        vc["genre"] = dedupe_strings(meta.genres)
    if comment := meta.comment.strip():
        vc["comment"] = [comment]


class MP3FormatHandler:
    format_name = "mp3"
    extensions: tuple[str, ...] = (".mp3",)

    def read_metadata(self, path: Path) -> RawAudioMetadata:
        audio = MP3(str(path))
        raw = RawAudioMetadata()
        _populate_audio_info(raw, audio.info)

        tags = audio.tags
        if not tags:
            return raw

        raw.title = _id3_first_text(tags, "TIT2")
        raw.artists = _id3_multi_text(tags, "TXXX:ARTISTS", "TPE1")
        raw.composers = _id3_multi_text(tags, "TCOM")
        raw.album = _id3_first_text(tags, "TALB")
        raw.album_artists = _id3_multi_text(tags, "TPE2")
        raw.genres = _id3_multi_text(tags, "TCON")

        if trck := _id3_first_text(tags, "TRCK"):
            raw.track_number, raw.track_total = _parse_int_pair(trck)
        if tpos := _id3_first_text(tags, "TPOS"):
            raw.disc_number, raw.disc_total = _parse_int_pair(tpos)
        if tdrc := _id3_first_text(tags, "TDRC"):
            raw.year = tdrc[:4]

        comm = _id3_first_frame_by_prefix(
            tags, "COMM", lambda f: bool(getattr(f, "text", None)) and bool(str(f.text[0]).strip())
        )
        if comm is not None:
            raw.comment = str(comm.text[0]).strip()
        apic = _id3_first_frame_by_prefix(tags, "APIC", lambda f: bool(getattr(f, "data", b"")))
        if apic is not None:
            raw.cover_bytes = bytes(apic.data)
        uslt = _id3_first_frame_by_prefix(tags, "USLT", lambda f: bool(str(getattr(f, "text", "")).strip()))
        if uslt is not None:
            raw.embedded_lyrics = str(uslt.text)
        return raw

    def write_metadata(
        self,
        path: Path,
        meta: TrackMeta,
        lyrics_text: str | None,
        cover_bytes: bytes | None,
        loudness: LoudnessInfo | None,
        profile: ExportProfile,
        lyrics_lang: str = "",
    ) -> None:
        try:
            tags = ID3(str(path))
        except ID3NoHeaderError:
            tags = ID3()

        _clear_id3_tags(tags)
        _write_id3_core_tags(tags, meta, profile)
        if cover_bytes:
            tags.add(APIC(encoding=3, mime=_detect_mime(cover_bytes), type=3, desc="Cover", data=cover_bytes))
        if lyrics_text and lyrics_text.strip() and profile.lyrics_mode in ("embed", "both"):
            tags.add(USLT(encoding=3, lang=_iso639_2_lang(lyrics_lang), desc="", text=lyrics_text))
        if loudness is not None and profile.loudness == "replaygain":
            _write_id3_replaygain(tags, loudness)

        tags.save(str(path), v2_version=4)


class FLACFormatHandler:
    format_name = "flac"
    extensions: tuple[str, ...] = (".flac",)

    def read_metadata(self, path: Path) -> RawAudioMetadata:
        audio = FLAC(str(path))
        raw = RawAudioMetadata()
        _populate_audio_info(raw, audio.info)

        if isinstance(audio.tags, VCFLACDict):
            vc = audio.tags
            raw.title = _vc_first_text(vc, "title")
            raw.artists = _vc_multi_text(vc, "artists", "artist")
            raw.composers = _vc_multi_text(vc, "composer")
            raw.album = _vc_first_text(vc, "album")
            raw.album_artists = _vc_multi_text(vc, "albumartists", "albumartist")
            raw.genres = _vc_multi_text(vc, "genre")
            raw.comment = _vc_first_text(vc, "comment")
            raw.year = _vc_first_text(vc, "date")[:4]

            if trk := _vc_first_text(vc, "tracknumber"):
                raw.track_number, raw.track_total = _parse_int_pair(trk)
            if trk_tot := _vc_first_text(vc, "tracktotal"):
                raw.track_total = _parse_optional_int(trk_tot) or raw.track_total
            if dsc := _vc_first_text(vc, "discnumber"):
                raw.disc_number, raw.disc_total = _parse_int_pair(dsc)
            if dsc_tot := _vc_first_text(vc, "disctotal"):
                raw.disc_total = _parse_optional_int(dsc_tot) or raw.disc_total

            lyr = vc.get("lyrics") or vc.get("unsyncedlyrics") or []
            if lyr:
                raw.embedded_lyrics = str(lyr[0])

        if audio.pictures:
            raw.cover_bytes = bytes(audio.pictures[0].data)
        return raw

    def write_metadata(
        self,
        path: Path,
        meta: TrackMeta,
        lyrics_text: str | None,
        cover_bytes: bytes | None,
        loudness: LoudnessInfo | None,
        profile: ExportProfile,
        lyrics_lang: str = "",
    ) -> None:
        audio = FLAC(str(path))
        if audio.tags is None:
            audio.add_tags()
        if not isinstance(audio.tags, VCFLACDict):
            raise ValueError("Expected FLAC Vorbis comments")

        vc = audio.tags
        _clear_flac_tags(vc)
        _write_flac_core_tags(vc, meta, profile)
        if lyrics_text and lyrics_text.strip() and profile.lyrics_mode in ("embed", "both"):
            vc["lyrics"] = [lyrics_text]
        if loudness is not None and profile.loudness == "replaygain":
            _write_flac_replaygain(vc, loudness)

        _set_flac_cover(audio, cover_bytes)
        audio.save()


_BY_FORMAT: dict[str, AudioFormatHandler] = {}
_BY_EXT: dict[str, AudioFormatHandler] = {}


def register_handler(handler: AudioFormatHandler) -> None:
    _BY_FORMAT[handler.format_name.lower()] = handler
    for ext in handler.extensions:
        _BY_EXT[ext.lower()] = handler


def get_handler_by_ext(ext: str) -> AudioFormatHandler | None:
    return _BY_EXT.get(ext.lower())


def get_handler_by_format(fmt: str) -> AudioFormatHandler:
    handler = _BY_FORMAT.get(fmt.lower())
    if handler is None:
        raise ValueError(f"Unsupported audio format: {fmt}")
    return handler


def supported_extensions() -> set[str]:
    return set(_BY_EXT.keys())


# Built-in handlers for Phase 1
register_handler(MP3FormatHandler())
register_handler(FLACFormatHandler())
