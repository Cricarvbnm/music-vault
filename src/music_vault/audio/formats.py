"""Extensible audio format handler registry (MP3 ID3v2.4 & FLAC Vorbis Comments)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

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


class MP3FormatHandler:
    format_name = "mp3"
    extensions: tuple[str, ...] = (".mp3",)

    def read_metadata(self, path: Path) -> RawAudioMetadata:
        audio = MP3(str(path))
        raw = RawAudioMetadata()
        if audio.info:
            if audio.info.length:
                raw.duration_ms = int(audio.info.length * 1000)
            raw.bitrate = int(value) if (value := getattr(audio.info, "bitrate", None)) else None
            raw.sample_rate = int(value) if (value := getattr(audio.info, "sample_rate", None)) else None

        tags = audio.tags
        if not tags:
            return raw

        if "TIT2" in tags and tags["TIT2"].text:
            raw.title = str(tags["TIT2"].text[0]).strip()

        artists: list[str] = []
        if "TXXX:ARTISTS" in tags and tags["TXXX:ARTISTS"].text:
            for val in tags["TXXX:ARTISTS"].text:
                artists.extend(split_multi_value(str(val)))
        elif "TPE1" in tags and tags["TPE1"].text:
            for val in tags["TPE1"].text:
                artists.extend(split_multi_value(str(val)))
        raw.artists = dedupe_strings(artists)

        if "TCOM" in tags and tags["TCOM"].text:
            comps: list[str] = []
            for val in tags["TCOM"].text:
                comps.extend(split_multi_value(str(val)))
            raw.composers = dedupe_strings(comps)

        if "TALB" in tags and tags["TALB"].text:
            raw.album = str(tags["TALB"].text[0]).strip()

        if "TPE2" in tags and tags["TPE2"].text:
            aa: list[str] = []
            for val in tags["TPE2"].text:
                aa.extend(split_multi_value(str(val)))
            raw.album_artists = dedupe_strings(aa)

        if "TRCK" in tags and tags["TRCK"].text:
            raw.track_number, raw.track_total = _parse_int_pair(str(tags["TRCK"].text[0]))
        if "TPOS" in tags and tags["TPOS"].text:
            raw.disc_number, raw.disc_total = _parse_int_pair(str(tags["TPOS"].text[0]))
        if "TDRC" in tags and tags["TDRC"].text:
            raw.year = str(tags["TDRC"].text[0]).strip()[:4]

        if "TCON" in tags and tags["TCON"].text:
            genres: list[str] = []
            for val in tags["TCON"].text:
                genres.extend(split_multi_value(str(val)))
            raw.genres = dedupe_strings(genres)

        for key in tags.keys():
            if key.startswith("COMM") and tags[key].text:
                raw.comment = str(tags[key].text[0]).strip()
                break
        for key in tags.keys():
            if key.startswith("APIC"):
                raw.cover_bytes = bytes(tags[key].data)
                break
        for key in tags.keys():
            if key.startswith("USLT") and getattr(tags[key], "text", ""):
                raw.embedded_lyrics = str(tags[key].text)
                break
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

        artists_eff = _effective_artists(meta, profile)
        album_val = meta.album.strip() or meta.title
        album_artists = dedupe_strings(meta.album_artists) or (artists_eff[:1] if artists_eff else [])

        tags.add(TIT2(encoding=3, text=[meta.title]))
        if artists_eff:
            tags.add(TPE1(encoding=3, text=artists_eff))
            tags.add(TXXX(encoding=3, desc="ARTISTS", text=artists_eff))
        if album_artists:
            tags.add(TPE2(encoding=3, text=album_artists))
            tags.add(TXXX(encoding=3, desc="ALBUMARTISTS", text=album_artists))
        if meta.composers:
            tags.add(TCOM(encoding=3, text=dedupe_strings(meta.composers)))
        tags.add(TALB(encoding=3, text=[album_val]))
        trck = _format_int_pair(meta.track_number, meta.track_total)
        if trck:
            tags.add(TRCK(encoding=3, text=[trck]))
        tpos = _format_int_pair(meta.disc_number, meta.disc_total)
        if tpos:
            tags.add(TPOS(encoding=3, text=[tpos]))
        if meta.year:
            tags.add(TDRC(encoding=3, text=[meta.year]))
        if meta.genres:
            tags.add(TCON(encoding=3, text=dedupe_strings(meta.genres)))
        if meta.comment.strip():
            tags.add(COMM(encoding=3, lang="eng", desc="", text=[meta.comment.strip()]))
        if cover_bytes:
            tags.add(APIC(encoding=3, mime=_detect_mime(cover_bytes), type=3, desc="Cover", data=cover_bytes))
        if lyrics_text and lyrics_text.strip() and profile.lyrics_mode in ("embed", "both"):
            tags.add(USLT(encoding=3, lang=_iso639_2_lang(lyrics_lang), desc="", text=lyrics_text))
        if loudness is not None and profile.loudness == "replaygain":
            tags.add(
                TXXX(encoding=3, desc="REPLAYGAIN_TRACK_GAIN", text=[f"{loudness.track_gain_db:+.2f} dB"])
            )
            tags.add(
                TXXX(encoding=3, desc="REPLAYGAIN_TRACK_PEAK", text=[f"{loudness.track_peak_linear:.6f}"])
            )
            tags.add(
                TXXX(
                    encoding=3,
                    desc="REPLAYGAIN_REFERENCE_LOUDNESS",
                    text=[f"{loudness.reference_lufs:.2f} LUFS"],
                )
            )

        tags.save(str(path), v2_version=4)


class FLACFormatHandler:
    format_name = "flac"
    extensions: tuple[str, ...] = (".flac",)

    def read_metadata(self, path: Path) -> RawAudioMetadata:
        audio = FLAC(str(path))
        raw = RawAudioMetadata()
        if audio.info:
            if audio.info.length:
                raw.duration_ms = int(audio.info.length * 1000)
            raw.bitrate = int(value) if (value := getattr(audio.info, "bitrate", None)) else None
            raw.sample_rate = int(value) if (value := getattr(audio.info, "sample_rate", None)) else None

        if isinstance(audio.tags, VCFLACDict):
            if "title" in audio.tags and audio.tags["title"]:
                raw.title = str(audio.tags["title"][0]).strip()
            artists_list: list[str] = []
            for val in audio.tags.get("artists") or audio.tags.get("artist") or []:
                artists_list.extend(split_multi_value(str(val)))
            raw.artists = dedupe_strings(artists_list)

            comp_list: list[str] = []
            for val in audio.tags.get("composer") or []:
                comp_list.extend(split_multi_value(str(val)))
            raw.composers = dedupe_strings(comp_list)

            if "album" in audio.tags and audio.tags["album"]:
                raw.album = str(audio.tags["album"][0]).strip()

            aa_list: list[str] = []
            for val in audio.tags.get("albumartists") or audio.tags.get("albumartist") or []:
                aa_list.extend(split_multi_value(str(val)))
            raw.album_artists = dedupe_strings(aa_list)

            if "tracknumber" in audio.tags and audio.tags["tracknumber"]:
                tn, tt = _parse_int_pair(str(audio.tags["tracknumber"][0]))
                raw.track_number = tn
                raw.track_total = tt
            if "tracktotal" in audio.tags and audio.tags["tracktotal"]:
                raw.track_total = _parse_optional_int(str(audio.tags["tracktotal"][0])) or raw.track_total
            if "discnumber" in audio.tags and audio.tags["discnumber"]:
                dn, dt = _parse_int_pair(str(audio.tags["discnumber"][0]))
                raw.disc_number = dn
                raw.disc_total = dt
            if "disctotal" in audio.tags and audio.tags["disctotal"]:
                raw.disc_total = _parse_optional_int(str(audio.tags["disctotal"][0])) or raw.disc_total

            if "date" in audio.tags and audio.tags["date"]:
                raw.year = str(audio.tags["date"][0]).strip()[:4]

            g_list: list[str] = []
            for val in audio.tags.get("genre") or []:
                g_list.extend(split_multi_value(str(val)))
            raw.genres = dedupe_strings(g_list)

            if "comment" in audio.tags and audio.tags["comment"]:
                raw.comment = str(audio.tags["comment"][0]).strip()

            lyr = audio.tags.get("lyrics") or audio.tags.get("unsyncedlyrics") or []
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
            if key in audio.tags:
                del audio.tags[key]

        artists_eff = _effective_artists(meta, profile)
        album_val = meta.album.strip() or meta.title
        album_artists = dedupe_strings(meta.album_artists) or (artists_eff[:1] if artists_eff else [])

        audio.tags["title"] = [meta.title]
        if artists_eff:
            audio.tags["artist"] = artists_eff
            audio.tags["artists"] = artists_eff
        if album_artists:
            audio.tags["albumartist"] = album_artists
            audio.tags["albumartists"] = album_artists
        if meta.composers:
            audio.tags["composer"] = dedupe_strings(meta.composers)
        audio.tags["album"] = [album_val]
        if meta.track_number is not None:
            audio.tags["tracknumber"] = [str(meta.track_number)]
        if meta.track_total is not None:
            audio.tags["tracktotal"] = [str(meta.track_total)]
        if meta.disc_number is not None:
            audio.tags["discnumber"] = [str(meta.disc_number)]
        if meta.disc_total is not None:
            audio.tags["disctotal"] = [str(meta.disc_total)]
        if meta.year:
            audio.tags["date"] = [meta.year]
        if meta.genres:
            audio.tags["genre"] = dedupe_strings(meta.genres)
        if meta.comment.strip():
            audio.tags["comment"] = [meta.comment.strip()]
        if lyrics_text and lyrics_text.strip() and profile.lyrics_mode in ("embed", "both"):
            audio.tags["lyrics"] = [lyrics_text]
        if loudness is not None and profile.loudness == "replaygain":
            audio.tags["replaygain_track_gain"] = [f"{loudness.track_gain_db:+.2f} dB"]
            audio.tags["replaygain_track_peak"] = [f"{loudness.track_peak_linear:.6f}"]
            audio.tags["replaygain_reference_loudness"] = [f"{loudness.reference_lufs:.2f} LUFS"]

        audio.clear_pictures()
        if cover_bytes:
            pic = Picture()
            pic.type = 3
            pic.mime = _detect_mime(cover_bytes)
            pic.desc = "Cover"
            pic.data = cover_bytes
            audio.add_picture(pic)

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
