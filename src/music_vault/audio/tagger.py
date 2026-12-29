"""Audio tag reading and writing (ID3v2.4 UTF-8 for MP3, Vorbis Comments for FLAC)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    ID3,
    ID3NoHeaderError,
    TALB,
    TCOM,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TXXX,
    USLT,
)
from mutagen.mp3 import MP3

from ..core.models import ExportProfile, LoudnessInfo, TrackMeta
from ..core.utils import split_artist_string


def _detect_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = item.strip()
        if clean and clean.casefold() not in seen:
            seen.add(clean.casefold())
            out.append(clean)
    return out


def read_basic_tags(path: Path) -> dict[str, Any]:
    """Extract normalized basic tags, duration, and cover image from MP3 or FLAC."""
    ext = path.suffix.lower()
    result: dict[str, Any] = {
        "title": "",
        "artists": [],
        "composers": [],
        "album": "",
        "album_artists": [],
        "year": "",
        "duration_ms": None,
        "cover_bytes": None,
    }
    if ext == ".mp3":
        audio = MP3(str(path))
        if audio.info and audio.info.length:
            result["duration_ms"] = int(audio.info.length * 1000)
        tags = audio.tags
        if not tags:
            return result
        if "TIT2" in tags and tags["TIT2"].text:
            result["title"] = str(tags["TIT2"].text[0]).strip()

        # Prefer explicit multi-value TXXX:ARTISTS if present
        artists: list[str] = []
        if "TXXX:ARTISTS" in tags and tags["TXXX:ARTISTS"].text:
            for val in tags["TXXX:ARTISTS"].text:
                artists.extend(split_artist_string(str(val)))
        elif "TPE1" in tags and tags["TPE1"].text:
            for val in tags["TPE1"].text:
                artists.extend(split_artist_string(str(val)))
        result["artists"] = _dedupe(artists)

        if "TCOM" in tags and tags["TCOM"].text:
            comps: list[str] = []
            for val in tags["TCOM"].text:
                comps.extend(split_artist_string(str(val)))
            result["composers"] = _dedupe(comps)

        if "TALB" in tags and tags["TALB"].text:
            result["album"] = str(tags["TALB"].text[0]).strip()

        if "TPE2" in tags and tags["TPE2"].text:
            aa: list[str] = []
            for val in tags["TPE2"].text:
                aa.extend(split_artist_string(str(val)))
            result["album_artists"] = _dedupe(aa)

        if "TDRC" in tags and tags["TDRC"].text:
            result["year"] = str(tags["TDRC"].text[0]).strip()[:4]

        for key in tags.keys():
            if key.startswith("APIC"):
                result["cover_bytes"] = bytes(tags[key].data)
                break
        return result

    if ext == ".flac":
        audio = FLAC(str(path))
        if audio.info and audio.info.length:
            result["duration_ms"] = int(audio.info.length * 1000)
        if audio.tags:
            if "title" in audio.tags and audio.tags["title"]:
                result["title"] = str(audio.tags["title"][0]).strip()
            artists_raw = audio.tags.get("artists") or audio.tags.get("artist") or []
            artists_list: list[str] = []
            for val in artists_raw:
                artists_list.extend(split_artist_string(str(val)))
            result["artists"] = _dedupe(artists_list)

            comp_raw = audio.tags.get("composer") or []
            comps_list: list[str] = []
            for val in comp_raw:
                comps_list.extend(split_artist_string(str(val)))
            result["composers"] = _dedupe(comps_list)

            if "album" in audio.tags and audio.tags["album"]:
                result["album"] = str(audio.tags["album"][0]).strip()

            aa_raw = audio.tags.get("albumartists") or audio.tags.get("albumartist") or []
            aa_list: list[str] = []
            for val in aa_raw:
                aa_list.extend(split_artist_string(str(val)))
            result["album_artists"] = _dedupe(aa_list)

            if "date" in audio.tags and audio.tags["date"]:
                result["year"] = str(audio.tags["date"][0]).strip()[:4]

        if audio.pictures:
            result["cover_bytes"] = bytes(audio.pictures[0].data)
        return result

    return result


def _effective_artists(meta: TrackMeta, profile: ExportProfile) -> list[str]:
    if profile.include_composers_in_artists and meta.composers:
        return _dedupe(meta.artists + meta.composers)
    return _dedupe(meta.artists)


def write_tags(
    audio_path: Path,
    fmt: str,
    meta: TrackMeta,
    lyrics_text: str | None,
    cover_bytes: bytes | None,
    loudness: LoudnessInfo | None,
    profile: ExportProfile,
) -> None:
    """Write canonical ID3v2.4 (MP3) or Vorbis Comment (FLAC) tags."""
    artists_eff = _effective_artists(meta, profile)
    album_val = meta.album.strip() or meta.title
    album_artists = _dedupe(meta.album_artists) or (artists_eff[:1] if artists_eff else [])

    if fmt == "mp3":
        try:
            tags = ID3(str(audio_path))
        except ID3NoHeaderError:
            tags = ID3()

        # Remove frames we own (and explicitly remove SYLT to avoid player conflicts)
        for frame_prefix in ("TIT2", "TPE1", "TPE2", "TCOM", "TALB", "TDRC", "USLT", "SYLT", "APIC"):
            tags.delall(frame_prefix)
        for desc in (
            "ARTISTS",
            "ALBUMARTISTS",
            "REPLAYGAIN_TRACK_GAIN",
            "REPLAYGAIN_TRACK_PEAK",
            "REPLAYGAIN_REFERENCE_LOUDNESS",
        ):
            tags.delall(f"TXXX:{desc}")

        tags.add(TIT2(encoding=3, text=[meta.title]))
        if artists_eff:
            tags.add(TPE1(encoding=3, text=artists_eff))
            tags.add(TXXX(encoding=3, desc="ARTISTS", text=artists_eff))
        if album_artists:
            tags.add(TPE2(encoding=3, text=album_artists))
            tags.add(TXXX(encoding=3, desc="ALBUMARTISTS", text=album_artists))
        if meta.composers:
            tags.add(TCOM(encoding=3, text=_dedupe(meta.composers)))
        tags.add(TALB(encoding=3, text=[album_val]))
        if meta.year:
            tags.add(TDRC(encoding=3, text=[meta.year]))
        if cover_bytes:
            tags.add(
                APIC(
                    encoding=3,
                    mime=_detect_mime(cover_bytes),
                    type=3,
                    desc="Cover",
                    data=cover_bytes,
                )
            )
        if lyrics_text and lyrics_text.strip():
            tags.add(USLT(encoding=3, lang="eng", desc="", text=lyrics_text))
        if loudness is not None and profile.loudness in ("replaygain", "bake"):
            tags.add(
                TXXX(
                    encoding=3,
                    desc="REPLAYGAIN_TRACK_GAIN",
                    text=[f"{loudness.track_gain_db:+.2f} dB"],
                )
            )
            tags.add(
                TXXX(
                    encoding=3,
                    desc="REPLAYGAIN_TRACK_PEAK",
                    text=[f"{loudness.track_peak_linear:.6f}"],
                )
            )
            tags.add(
                TXXX(
                    encoding=3,
                    desc="REPLAYGAIN_REFERENCE_LOUDNESS",
                    text=[f"{loudness.reference_lufs:.2f} LUFS"],
                )
            )

        tags.save(str(audio_path), v2_version=4)
        return

    if fmt == "flac":
        audio = FLAC(str(audio_path))
        if audio.tags is None:
            audio.add_tags()
        assert audio.tags is not None

        for key in (
            "title",
            "artist",
            "artists",
            "albumartist",
            "albumartists",
            "composer",
            "album",
            "date",
            "lyrics",
            "unsyncedlyrics",
            "replaygain_track_gain",
            "replaygain_track_peak",
            "replaygain_reference_loudness",
        ):
            if key in audio.tags:
                del audio.tags[key]

        audio.tags["title"] = [meta.title]
        if artists_eff:
            audio.tags["artist"] = artists_eff
            audio.tags["artists"] = artists_eff
        if album_artists:
            audio.tags["albumartist"] = album_artists
            audio.tags["albumartists"] = album_artists
        if meta.composers:
            audio.tags["composer"] = _dedupe(meta.composers)
        audio.tags["album"] = [album_val]
        if meta.year:
            audio.tags["date"] = [meta.year]
        if lyrics_text and lyrics_text.strip():
            audio.tags["lyrics"] = [lyrics_text]
        if loudness is not None and profile.loudness in ("replaygain", "bake"):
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
        return

    raise ValueError(f"Unsupported format for tagging: {fmt}")
