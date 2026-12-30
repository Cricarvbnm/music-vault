"""Built-in MusicBrainz + Cover Art Archive source (standalone JSON Lines protocol)."""

from __future__ import annotations

import json
import sys
from typing import Any

import requests


def _escape_lucene(value: str) -> str:
    specials = r'+-&|!(){}[]^"~*?:\/'
    out = []
    for ch in value:
        if ch in specials:
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def _join_artist_credit(credits: list[dict[str, Any]] | None) -> list[str]:
    if not credits:
        return []
    names: list[str] = []
    for item in credits:
        artist = item.get("artist") or {}
        name = (item.get("name") or artist.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _extract_year(date_str: str | None) -> str:
    if not date_str:
        return ""
    s = str(date_str).strip()
    return s[:4] if len(s) >= 4 and s[:4].isdigit() else ""


def _pick_best_release(
    releases: list[dict[str, Any]] | None,
    preferred_album: str = "",
) -> dict[str, Any] | None:
    if not releases:
        return None
    want = preferred_album.strip().lower()
    if want:
        for rel in releases:
            if (
                str(rel.get("status") or "").lower() == "official"
                and str(rel.get("title") or "").strip().lower() == want
            ):
                return rel
        for rel in releases:
            if str(rel.get("title") or "").strip().lower() == want:
                return rel
    for rel in releases:
        if str(rel.get("status") or "").lower() == "official":
            return rel
    return releases[0]


def _make_session(context: dict[str, Any]) -> requests.Session:
    ua = context.get("userAgent") or "music-vault (https://github.com/Cricarvbnm/music-vault)"
    session = requests.Session()
    session.headers.update({"User-Agent": ua, "Accept": "application/json"})
    proxy = (context.get("proxyUrl") or "").strip()
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session


def _extract_error_snippet(resp: requests.Response) -> str:
    try:
        body = resp.json()
        if isinstance(body, dict) and body.get("error"):
            return str(body["error"]).strip()[:200]
    except Exception:
        pass
    return (resp.text or "").strip().replace("\n", " ")[:200]


def _get_json(session: requests.Session, url: str, params: dict[str, Any]) -> dict[str, Any]:
    resp = session.get(url, params=params, timeout=20.0)
    if resp.status_code >= 400:
        snippet = _extract_error_snippet(resp)
        extra = f" ({snippet})" if snippet else ""
        print(f"[musicbrainz] GET {url} -> {resp.status_code}{extra}", file=sys.stderr, flush=True)
    else:
        print(f"[musicbrainz] GET {url} -> {resp.status_code}", file=sys.stderr, flush=True)
    resp.raise_for_status()
    return resp.json()


def _search_metadata(
    payload: dict[str, Any], settings: dict[str, Any], context: dict[str, Any]
) -> list[dict[str, Any]]:
    base = (settings.get("baseUrl") or "https://musicbrainz.org/ws/2").rstrip("/")
    caa_base = (settings.get("coverArtBaseUrl") or "https://coverartarchive.org").rstrip("/")

    title = (payload.get("title") or "").strip()
    artist = (payload.get("artist") or "").strip()
    album = (payload.get("album") or "").strip()
    keyword = (payload.get("keyword") or "").strip()

    clauses: list[str] = []
    if title:
        clauses.append(f'recording:"{_escape_lucene(title)}"')
    if artist:
        clauses.append(f'artist:"{_escape_lucene(artist)}"')
    if not clauses and album:
        clauses.append(f'release:"{_escape_lucene(album)}"')
    query_str = " AND ".join(clauses) if clauses else keyword
    if not query_str:
        return []

    with _make_session(context) as session:
        data = _get_json(session, f"{base}/recording", {"query": query_str, "fmt": "json", "limit": 12})
    print(
        f"[musicbrainz] query={query_str!r} -> {len(data.get('recordings') or [])} recordings",
        file=sys.stderr,
        flush=True,
    )

    results: list[dict[str, Any]] = []
    for rec in data.get("recordings") or []:
        rec_id = str(rec.get("id") or "")
        if not rec_id:
            continue
        releases = rec.get("releases") or []
        best_rel = _pick_best_release(releases, preferred_album=album)
        rel_id = str(best_rel.get("id") or "") if best_rel else ""
        rel_title = str(best_rel.get("title") or "") if best_rel else ""
        rel_date = str(best_rel.get("date") or "") if best_rel else ""
        rel_country = str(best_rel.get("country") or "") if best_rel else ""
        summary_parts = [p for p in (rel_country, rel_date) if p]
        cover_url = f"{caa_base}/release/{rel_id}/front-500" if rel_id else None

        results.append(
            {
                "id": rec_id,
                "title": rec.get("title") or "",
                "artists": _join_artist_credit(rec.get("artist-credit")),
                "album": rel_title,
                "year": _extract_year(rel_date or rec.get("first-release-date")),
                "durationMs": rec.get("length"),
                "coverUrl": cover_url,
                "summary": " · ".join(summary_parts),
                "extra": {"releaseId": rel_id} if rel_id else {},
            }
        )
    return results


def _collect_composer_names(relations: list[dict[str, Any]], out: list[str]) -> None:
    for rel in relations:
        if str(rel.get("type") or "").lower() == "composer" and rel.get("artist"):
            name = str(rel["artist"].get("name") or "").strip()
            if name and name not in out:
                out.append(name)


def _extract_composers(rec: dict[str, Any]) -> list[str]:
    composers: list[str] = []
    relations = rec.get("relations") or []
    _collect_composer_names(relations, composers)
    for rel in relations:
        work = rel.get("work") or {}
        _collect_composer_names(work.get("relations") or [], composers)
    return composers


def _extract_genres(rec: dict[str, Any]) -> list[str]:
    genres: list[str] = []
    for g in rec.get("genres") or []:
        name = str(g.get("name") or "").strip()
        if name and name not in genres:
            genres.append(name)
    if genres:
        return genres[:6]
    for t in rec.get("tags") or []:
        name = str(t.get("name") or "").strip()
        if name and name not in genres:
            genres.append(name)
        if len(genres) >= 5:
            break
    return genres


def _select_release(releases: list[dict[str, Any]], preferred_release_id: str) -> dict[str, Any] | None:
    if preferred_release_id:
        for rel in releases:
            if str(rel.get("id") or "") == preferred_release_id:
                return rel
    return _pick_best_release(releases)


def _extract_media_numbers(chosen_rel: dict[str, Any] | None) -> dict[str, int]:
    if not chosen_rel:
        return {}
    media = chosen_rel.get("media") or []
    if not media:
        return {}

    m0 = media[0]
    nums: dict[str, int] = {"discTotal": len(media)}
    if (disc_number := m0.get("position")) is not None:
        nums["discNumber"] = disc_number
    if (track_total := m0.get("track-count")) is not None:
        nums["trackTotal"] = track_total
    tracks = m0.get("tracks") or []
    if tracks:
        num_str = str(tracks[0].get("number") or "").strip()
        if num_str.isdigit():
            nums["trackNumber"] = int(num_str)
    return nums


def _get_metadata_detail(
    payload: dict[str, Any], settings: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    base = (settings.get("baseUrl") or "https://musicbrainz.org/ws/2").rstrip("/")
    caa_base = (settings.get("coverArtBaseUrl") or "https://coverartarchive.org").rstrip("/")

    rec_id = str(payload.get("id") or "").strip()
    if not rec_id:
        raise ValueError("Missing recording id in getMetadataDetail payload")

    extra = payload.get("extra") or {}
    preferred_release_id = str(extra.get("releaseId") or "")

    with _make_session(context) as session:
        rec = _get_json(
            session,
            f"{base}/recording/{rec_id}",
            {"inc": "artists+releases+work-rels+artist-rels+genres+tags", "fmt": "json"},
        )

    chosen_rel = _select_release(rec.get("releases") or [], preferred_release_id)
    rel_id = str(chosen_rel.get("id") or "") if chosen_rel else preferred_release_id
    cover_url = f"{caa_base}/release/{rel_id}/front-500" if rel_id else payload.get("coverUrl")

    out: dict[str, Any] = {
        "id": rec_id,
        "title": rec.get("title") or payload.get("title") or "",
        "artists": _join_artist_credit(rec.get("artist-credit")) or list(payload.get("artists") or []),
        "composers": _extract_composers(rec),
        "album": (chosen_rel.get("title") if chosen_rel else "") or payload.get("album") or "",
        "year": _extract_year(
            (chosen_rel.get("date") if chosen_rel else "") or rec.get("first-release-date")
        ),
        "genres": _extract_genres(rec),
        "durationMs": rec.get("length") or payload.get("durationMs"),
        "coverUrl": cover_url,
        "extra": {"releaseId": rel_id} if rel_id else dict(extra),
    }
    out.update(_extract_media_numbers(chosen_rel))
    return out


def handle_request(req: dict[str, Any]) -> dict[str, Any]:
    req_id = req.get("id", "")
    action = req.get("action", "")
    payload = req.get("payload") or {}
    settings = req.get("settings") or {}
    context = req.get("context") or {}

    try:
        if action == "searchMetadata":
            result = _search_metadata(payload, settings, context)
        elif action == "getMetadataDetail":
            result = _get_metadata_detail(payload, settings, context)
        else:
            return {
                "id": req_id,
                "ok": False,
                "error": {"code": "UNSUPPORTED_ACTION", "message": f"Unsupported action: {action}"},
            }
        return {"id": req_id, "ok": True, "result": result}
    except requests.HTTPError as exc:
        code = f"HTTP_{exc.response.status_code}" if exc.response is not None else "HTTP_ERROR"
        detail = _extract_error_snippet(exc.response) if exc.response is not None else ""
        msg = f"{exc} | {detail}" if detail else str(exc)
        return {
            "id": req_id,
            "ok": False,
            "error": {"code": code, "message": msg},
        }
    except Exception as exc:
        return {"id": req_id, "ok": False, "error": {"code": "ERROR", "message": str(exc)}}


def main() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except Exception as exc:
            print(
                json.dumps({"id": "", "ok": False, "error": {"code": "BAD_JSON", "message": str(exc)}}),
                flush=True,
            )
            continue
        resp = handle_request(req)
        print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
