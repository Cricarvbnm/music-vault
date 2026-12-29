"""Declarative custom provider rules loaded from <library>/providers/*.json."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from .base import LyricsCandidate, LyricsQuery, MetadataCandidate, MetadataQuery


def _dot_get(obj: Any, path: str | None) -> Any:
    if not path:
        return None
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if cur is None:
            return None
    return cur


def _apply_transforms(value: Any, steps: list[dict[str, Any]]) -> Any:
    cur = value
    for step in steps:
        t = step.get("type")
        if t == "split":
            sep = step.get("sep", ";")
            if isinstance(cur, str):
                cur = [p.strip() for p in cur.split(sep) if p.strip()]
        elif t == "regex_replace":
            pattern = step.get("pattern", "")
            repl = step.get("repl", "")
            if isinstance(cur, str):
                cur = re.sub(pattern, repl, cur)
            elif isinstance(cur, list):
                cur = [re.sub(pattern, repl, str(item)) for item in cur]
        elif t == "prefix":
            pfx = str(step.get("value", ""))
            if isinstance(cur, str):
                cur = pfx + cur
        elif t == "suffix":
            sfx = str(step.get("value", ""))
            if isinstance(cur, str):
                cur = cur + sfx
    return cur


def _ensure_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(v).strip() for v in val if str(v).strip()]
    s = str(val).strip()
    return [s] if s else []


class CustomHTTPMetadataProvider:
    """Declarative HTTP JSON metadata provider defined by a JSON rule file."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.id = str(spec["id"])
        self.name = str(spec.get("name", self.id))

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        req = self.spec.get("request") or {}
        method = str(req.get("method", "GET")).upper()
        url_template = str(req["url_template"])
        headers = dict(req.get("headers") or {})
        timeout = float((settings or {}).get("timeout", self.spec.get("timeout", 10.0)))

        ctx = {
            "title": query.title,
            "title_encoded": quote(query.title),
            "artist": query.artists[0] if query.artists else "",
            "artist_encoded": quote(query.artists[0] if query.artists else ""),
            "album": query.album,
            "album_encoded": quote(query.album),
            "query": query.combined_query,
            "query_encoded": quote(query.combined_query),
        }
        url = url_template.format(**ctx)

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            if method == "POST":
                resp = client.post(url, json={"title": query.title, "artists": query.artists, "album": query.album})
            else:
                resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()

        items = _dot_get(payload, self.spec.get("results_path")) if self.spec.get("results_path") else payload
        if not isinstance(items, list):
            return []

        field_map = self.spec.get("field_map") or {}
        transforms = self.spec.get("transforms") or {}

        candidates: list[MetadataCandidate] = []
        for idx, item in enumerate(items):
            mapped: dict[str, Any] = {}
            for target_field, src_path in field_map.items():
                val = _dot_get(item, src_path)
                if target_field in transforms:
                    val = _apply_transforms(val, transforms[target_field])
                mapped[target_field] = val

            candidates.append(
                MetadataCandidate(
                    provider=self.id,
                    provider_id=str(mapped.get("id") or idx),
                    title=str(mapped.get("title") or "").strip(),
                    artists=_ensure_str_list(mapped.get("artists")),
                    composers=_ensure_str_list(mapped.get("composers")),
                    album=str(mapped.get("album") or "").strip(),
                    album_artists=_ensure_str_list(mapped.get("album_artists")),
                    year=str(mapped.get("year") or "").strip()[:4],
                    cover_url=str(mapped["cover_url"]).strip() if mapped.get("cover_url") else None,
                    score=max(0.1, 0.9 - idx * 0.05),
                )
            )
        return candidates


class CustomHTTPLyricsProvider:
    """Declarative HTTP JSON lyrics provider defined by a JSON rule file."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.id = str(spec["id"])
        self.name = str(spec.get("name", self.id))

    def search(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        req = self.spec.get("request") or {}
        method = str(req.get("method", "GET")).upper()
        url_template = str(req["url_template"])
        headers = dict(req.get("headers") or {})
        timeout = float((settings or {}).get("timeout", self.spec.get("timeout", 10.0)))

        artist = query.artists[0] if query.artists else ""
        combined = f"{query.title} {artist}".strip()
        ctx = {
            "title": query.title,
            "title_encoded": quote(query.title),
            "artist": artist,
            "artist_encoded": quote(artist),
            "album": query.album,
            "album_encoded": quote(query.album),
            "query": combined,
            "query_encoded": quote(combined),
        }
        url = url_template.format(**ctx)

        with httpx.Client(timeout=timeout, headers=headers, follow_redirects=True) as client:
            if method == "POST":
                resp = client.post(url, json={"title": query.title, "artists": query.artists, "album": query.album})
            else:
                resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()

        items = _dot_get(payload, self.spec.get("results_path")) if self.spec.get("results_path") else payload
        if not isinstance(items, list):
            return []
        field_map = self.spec.get("field_map") or {}
        out: list[LyricsCandidate] = []
        for idx, item in enumerate(items):
            synced = str(_dot_get(item, field_map.get("synced_lrc")) or "")
            trans = str(_dot_get(item, field_map.get("translation_lrc")) or "")
            plain = str(_dot_get(item, field_map.get("plain_lyrics")) or "")
            out.append(
                LyricsCandidate(
                    provider=self.id,
                    provider_id=str(_dot_get(item, field_map.get("id")) or idx),
                    title=str(_dot_get(item, field_map.get("title")) or query.title),
                    artist=str(_dot_get(item, field_map.get("artist")) or artist),
                    synced_lrc=synced,
                    translation_lrc=trans,
                    plain_lyrics=plain,
                    has_translation=bool(trans.strip()),
                    score=max(0.1, 0.9 - idx * 0.05),
                )
            )
        return out


class CustomCommandProvider:
    """External CLI/script provider passing query JSON via stdin and reading candidate JSON from stdout."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.id = str(spec["id"])
        self.name = str(spec.get("name", self.id))
        self.capability = str(spec.get("capability", "metadata"))

    def _run(self, payload: dict[str, Any], settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        cmd_spec = self.spec["command"]
        if isinstance(cmd_spec, str):
            args = shlex.split(cmd_spec, posix=False)
        else:
            args = [str(x) for x in cmd_spec]
        timeout = float((settings or {}).get("timeout", self.spec.get("timeout", 20.0)))
        proc = subprocess.run(
            args,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Custom provider '{self.id}' exited {proc.returncode}: {proc.stderr[-500:]}")
        data = json.loads(proc.stdout)
        if isinstance(data, dict):
            data = data.get("candidates") or data.get("results") or []
        return data if isinstance(data, list) else []

    def search_metadata(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        items = self._run(
            {
                "capability": "metadata",
                "title": query.title,
                "artists": query.artists,
                "album": query.album,
                "duration_ms": query.duration_ms,
                "filename": query.filename,
            },
            settings=settings,
        )
        out: list[MetadataCandidate] = []
        for idx, item in enumerate(items):
            out.append(
                MetadataCandidate(
                    provider=self.id,
                    provider_id=str(item.get("provider_id") or item.get("id") or idx),
                    title=str(item.get("title") or "").strip(),
                    artists=_ensure_str_list(item.get("artists")),
                    composers=_ensure_str_list(item.get("composers")),
                    album=str(item.get("album") or "").strip(),
                    album_artists=_ensure_str_list(item.get("album_artists")),
                    year=str(item.get("year") or "").strip()[:4],
                    cover_url=item.get("cover_url"),
                    score=float(item.get("score", 0.8)),
                )
            )
        return out

    def search_lyrics(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        items = self._run(
            {
                "capability": "lyrics",
                "title": query.title,
                "artists": query.artists,
                "album": query.album,
                "duration_ms": query.duration_ms,
            },
            settings=settings,
        )
        out: list[LyricsCandidate] = []
        for idx, item in enumerate(items):
            trans = str(item.get("translation_lrc") or "")
            out.append(
                LyricsCandidate(
                    provider=self.id,
                    provider_id=str(item.get("provider_id") or item.get("id") or idx),
                    title=str(item.get("title") or query.title),
                    artist=str(item.get("artist") or (query.artists[0] if query.artists else "")),
                    synced_lrc=str(item.get("synced_lrc") or ""),
                    translation_lrc=trans,
                    plain_lyrics=str(item.get("plain_lyrics") or ""),
                    has_translation=bool(item.get("has_translation", bool(trans.strip()))),
                    score=float(item.get("score", 0.8)),
                )
            )
        return out


class _CommandMetadataAdapter:
    def __init__(self, inner: CustomCommandProvider) -> None:
        self._inner = inner
        self.id = inner.id
        self.name = inner.name

    def search(self, query: MetadataQuery, settings: dict[str, Any] | None = None) -> list[MetadataCandidate]:
        return self._inner.search_metadata(query, settings=settings)


class _CommandLyricsAdapter:
    def __init__(self, inner: CustomCommandProvider) -> None:
        self._inner = inner
        self.id = inner.id
        self.name = inner.name

    def search(self, query: LyricsQuery, settings: dict[str, Any] | None = None) -> list[LyricsCandidate]:
        return self._inner.search_lyrics(query, settings=settings)


def load_custom_providers(
    providers_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Load custom JSON provider rules from providers_dir.

    Returns (metadata_providers, lyrics_providers, errors).
    """
    meta_map: dict[str, Any] = {}
    lyrics_map: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    if not providers_dir.is_dir():
        return meta_map, lyrics_map, errors

    for p in sorted(providers_dir.glob("*.json")):
        try:
            spec = json.loads(p.read_text(encoding="utf-8"))
            if not spec.get("enabled", True):
                continue
            kind = spec.get("kind")
            cap = spec.get("capability", "metadata")
            if kind == "http_json":
                if cap == "lyrics":
                    prov = CustomHTTPLyricsProvider(spec)
                    lyrics_map[prov.id] = prov
                else:
                    prov = CustomHTTPMetadataProvider(spec)
                    meta_map[prov.id] = prov
            elif kind == "command":
                cmd_prov = CustomCommandProvider(spec)
                if cap in ("metadata", "both"):
                    meta_map[cmd_prov.id] = _CommandMetadataAdapter(cmd_prov)
                if cap in ("lyrics", "both"):
                    lyrics_map[cmd_prov.id] = _CommandLyricsAdapter(cmd_prov)
            else:
                errors.append({"file": str(p), "error": f"Unknown provider kind: {kind}"})
        except Exception as exc:
            errors.append({"file": str(p), "error": str(exc)})
    return meta_map, lyrics_map, errors
