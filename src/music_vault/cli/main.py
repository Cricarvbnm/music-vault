"""Deterministic CLI commands for scripting, automation, and AI agent access."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer

from ..audio.exporter import build_all, build_track
from ..core.cache_db import LocalCacheDB
from ..core.library import MusicLibrary
from ..providers.base import LyricsQuery, MetadataQuery
from ..providers.engine import ProviderEngine

app = typer.Typer(
    name="music-vault",
    help="Declarative music library manager, multi-source metadata/lyrics workbench, and export compiler.",
    no_args_is_help=True,
)


def _echo_json(data: object) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


@app.command("init")
def cmd_init(
    library_dir: Path = typer.Argument(..., help="Path to create/initialize the music vault"),
    name: str = typer.Option("Music Vault", "--name", help="Display name for the library"),
) -> None:
    """Initialize a new music-vault directory."""
    lib = MusicLibrary.init(library_dir, name=name)
    lib.ensure_cache().sync_library(lib.root)
    _echo_json({"status": "initialized", "root": str(lib.root)})


@app.command("import-files")
def cmd_import_files(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    files: list[Path] = typer.Argument(..., help="One or more .mp3/.flac files to import"),
    collection: str = typer.Option("default", "--collection", "-c", help="Target collection ID"),
    mode: str = typer.Option("managed", "--mode", "-m", help="managed (copy into sources/) or external_ref"),
    lrc: Optional[Path] = typer.Option(None, "--lrc", help="Optional explicit .lrc file (for single file import)"),
) -> None:
    """Import one or more audio files into the library."""
    cache = LocalCacheDB()
    lib = MusicLibrary(library_dir, cache_db=cache)
    results = []
    for f in files:
        meta, created = lib.import_audio(f, collection=collection, mode=mode, lrc_path=lrc if len(files) == 1 else None)
        results.append(
            {
                "track_id": meta.track_id,
                "title": meta.title,
                "artists": meta.artists,
                "collection": meta.collection,
                "created": created,
            }
        )
    _echo_json({"imported": results})


@app.command("import-dir")
def cmd_import_dir(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    source_dir: Path = typer.Argument(..., help="Directory containing .mp3/.flac files to import"),
    collection: str = typer.Option("default", "--collection", "-c", help="Target collection ID"),
    mode: str = typer.Option("managed", "--mode", "-m", help="managed (copy into sources/) or external_ref (read-only ref)"),
    recursive: bool = typer.Option(False, "--recursive/--no-recursive", "-r", help="Scan subdirectories recursively"),
) -> None:
    """Scan and import all .mp3/.flac files (and sibling .lrc) from any directory."""
    cache = LocalCacheDB()
    lib = MusicLibrary(library_dir, cache_db=cache)
    stats = lib.import_directory(source_dir, collection=collection, mode=mode, recursive=recursive)
    _echo_json(stats)


@app.command("reindex")
def cmd_reindex(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    force: bool = typer.Option(False, "--force", help="Rebuild local SQLite cache from scratch"),
) -> None:
    """Sync plain-text track metadata into the local SQLite cache."""
    cache = LocalCacheDB()
    stats = cache.sync_library(library_dir.resolve(), force=force)
    _echo_json(stats)


@app.command("list")
def cmd_list(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    query: str = typer.Option("", "--query", "-q", help="Search query across title/artists/composers/album"),
    collection: Optional[str] = typer.Option(None, "--collection", "-c"),
    status: Optional[str] = typer.Option(None, "--status"),
    missing_lyrics: bool = typer.Option(False, "--missing-lyrics"),
    missing_cover: bool = typer.Option(False, "--missing-cover"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List and filter tracks using the fast local SQLite index."""
    cache = LocalCacheDB()
    lib = MusicLibrary(library_dir, cache_db=cache)
    cache.sync_library(lib.root)
    rows = cache.search(
        lib.library_key,
        query=query,
        collection=collection,
        status=status,
        missing_lyrics=missing_lyrics,
        missing_cover=missing_cover,
    )
    if as_json:
        _echo_json(rows)
        return
    for r in rows:
        art = ", ".join(r["artists"]) or "Unknown"
        lyr = "L" if r["has_lyrics"] else "-"
        cov = "C" if r["has_cover"] else "-"
        typer.echo(f"{r['track_id']}  [{r['collection']}] [{lyr}{cov}] {r['title']} - {art}")
    typer.echo(f"Total: {len(rows)}")


@app.command("audit")
def cmd_audit(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    profile: str = typer.Option("default", "--profile", "-p"),
    as_json: bool = typer.Option(True, "--json/--no-json"),
) -> None:
    """Run health audit on the library."""
    lib = MusicLibrary(library_dir)
    report = lib.audit(profile_id=profile)
    if as_json:
        _echo_json(report)
    else:
        for k, v in report.items():
            typer.echo(f"{k}: {v}")


@app.command("lookup")
def cmd_lookup(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    track_id: str = typer.Argument(..., help="Track ID"),
    providers: Optional[str] = typer.Option(None, "--providers", help="Comma-separated provider IDs override"),
    as_json: bool = typer.Option(True, "--json/--no-json"),
) -> None:
    """Query configured metadata providers for a track."""
    lib = MusicLibrary(library_dir)
    meta = lib.load_track_meta(track_id)
    engine = ProviderEngine(lib)
    pids = [p.strip() for p in providers.split(",") if p.strip()] if providers else None
    q = MetadataQuery(
        title=meta.title,
        artists=meta.artists,
        album=meta.album,
        duration_ms=meta.source.duration_ms,
        filename=Path(meta.source.path).name,
    )
    res = engine.search_metadata(q, collection=meta.collection, provider_ids=pids)
    merged = engine.smart_merge(res["by_provider"], lib.load_config().source_rules, lib.load_artists())
    payload = {
        "track_id": track_id,
        "providers_used": res["providers_used"],
        "errors": res["errors"],
        "smart_merged": merged,
        "candidates": [c.to_dict() for c in res["candidates"]],
    }
    if as_json:
        _echo_json(payload)
    else:
        for c in res["candidates"][:10]:
            typer.echo(f"[{c.provider}] {c.title} - {', '.join(c.artists)} | {c.album} ({c.year})")


@app.command("lyrics-fetch")
def cmd_lyrics_fetch(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    track_id: str = typer.Argument(..., help="Track ID"),
    providers: Optional[str] = typer.Option(None, "--providers", help="Comma-separated provider IDs override"),
    as_json: bool = typer.Option(True, "--json/--no-json"),
) -> None:
    """Query configured lyrics providers for a track."""
    lib = MusicLibrary(library_dir)
    meta = lib.load_track_meta(track_id)
    engine = ProviderEngine(lib)
    pids = [p.strip() for p in providers.split(",") if p.strip()] if providers else None
    q = LyricsQuery(title=meta.title, artists=meta.artists, album=meta.album, duration_ms=meta.source.duration_ms)
    res = engine.search_lyrics(q, collection=meta.collection, provider_ids=pids)
    payload = {
        "track_id": track_id,
        "providers_used": res["providers_used"],
        "errors": res["errors"],
        "candidates": [c.to_dict() for c in res["candidates"]],
    }
    if as_json:
        _echo_json(payload)
    else:
        for c in res["candidates"][:10]:
            tr = "ZH" if c.has_translation else "--"
            typer.echo(f"[{c.provider}] [{tr}] {c.title} - {c.artist}")


@app.command("build")
def cmd_build(
    library_dir: Path = typer.Argument(..., help="Library root directory"),
    profile: str = typer.Option("default", "--profile", "-p", help="Export profile ID"),
    collection: Optional[str] = typer.Option(None, "--collection", "-c", help="Limit build to a collection"),
    track_id: Optional[str] = typer.Option(None, "--track", "-t", help="Build a single track ID"),
    force: bool = typer.Option(False, "--force", help="Force rebuild even if unchanged"),
    as_json: bool = typer.Option(True, "--json/--no-json"),
) -> None:
    """Compile tracks into exports/<profile>/<collection>/."""
    cache = LocalCacheDB()
    lib = MusicLibrary(library_dir, cache_db=cache)
    if track_id:
        res = build_track(lib, track_id, profile_id=profile, force=force)
        if as_json:
            _echo_json(res)
        else:
            typer.echo(f"{res['status']}: {res['output']}")
        return

    summary = build_all(lib, profile_id=profile, collection=collection, force=force)
    if as_json:
        _echo_json(summary)
    else:
        typer.echo(
            f"built={summary['built']} retagged={summary['retagged']} skipped={summary['skipped']} errors={len(summary['errors'])}"
        )


if __name__ == "__main__":
    app()
