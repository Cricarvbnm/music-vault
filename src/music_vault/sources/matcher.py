"""Multi-source query orchestration, scoring, diff computation, and safe fill-empty merging."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlparse

import requests

from ..audio.lyrics import merge_lrc_translations, parse_lrc
from ..domain.models import LyricLine, LyricsDocument, TrackMeta
from ..storage.fs_utils import is_valid_image_bytes
from ..storage.workspace import Workspace
from .models import (
    LyricsCandidate,
    LyricsPayload,
    MetadataCandidate,
    SearchQuery,
    SourceExecutionTrace,
)
from .registry import SourceRegistry
from .runner import APP_USER_AGENT, SourceRunner


def _norm_text(s: str) -> str:
    return " ".join((s or "").lower().strip().split())


def build_query_from_meta(meta: TrackMeta) -> SearchQuery:
    artist = meta.artists[0] if meta.artists else ""
    parts = [meta.title]
    if artist:
        parts.append(artist)
    return SearchQuery(
        title=meta.title,
        artist=artist,
        artists=list(meta.artists),
        album=meta.album,
        duration_ms=meta.source.duration_ms,
        keyword=" ".join(p for p in parts if p).strip(),
    )


def score_candidate(
    query: SearchQuery,
    title: str,
    artists: list[str],
    album: str = "",
    duration_ms: int | None = None,
) -> float:
    """Compute match confidence in [0.0, 1.0] based on title, artist, and duration."""
    q_title = _norm_text(query.title or query.keyword)
    c_title = _norm_text(title)
    title_sim = SequenceMatcher(None, q_title, c_title).ratio() if (q_title and c_title) else 0.0

    q_artists = [
        _norm_text(a) for a in (query.artists or ([query.artist] if query.artist else [])) if _norm_text(a)
    ]
    c_artists = [_norm_text(a) for a in artists if _norm_text(a)]

    if q_artists and c_artists:
        artist_sim = max(SequenceMatcher(None, qa, ca).ratio() for qa in q_artists for ca in c_artists)
        w_title, w_artist, w_dur = 0.55, 0.30, 0.15
    elif q_artists and not c_artists:
        artist_sim = 0.0
        w_title, w_artist, w_dur = 0.55, 0.30, 0.15
    else:
        artist_sim = 0.0
        w_title, w_artist, w_dur = 0.80, 0.0, 0.20

    if query.duration_ms and duration_ms:
        diff_s = abs(query.duration_ms - duration_ms) / 1000.0
        if diff_s <= 3.0:
            dur_sim = 1.0
        elif diff_s >= 30.0:
            dur_sim = 0.0
        else:
            dur_sim = 1.0 - (diff_s - 3.0) / 27.0
    else:
        dur_sim = 0.5

    total = w_title * title_sim + w_artist * artist_sim + w_dur * dur_sim
    return round(max(0.0, min(1.0, total)), 4)


def search_metadata_multi(
    registry: SourceRegistry,
    runner: SourceRunner,
    query: SearchQuery,
    source_ids: list[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[MetadataCandidate], list[SourceExecutionTrace]]:
    sources = registry.list_sources(capability="metadata", enabled_only=(source_ids is None))
    if source_ids is not None:
        wanted = set(source_ids)
        sources = [s for s in sources if s.manifest.id in wanted]

    candidates: list[MetadataCandidate] = []
    traces: list[SourceExecutionTrace] = []
    if not sources:
        return candidates, traces

    def _run_one(src):
        settings = registry.get_effective_settings(src.manifest.id)
        trace = runner.invoke(
            src,
            "searchMetadata",
            query.to_protocol_dict(),
            settings=settings,
            cancel_event=cancel_event,
        )
        return src.manifest.id, trace

    with ThreadPoolExecutor(max_workers=min(4, len(sources))) as pool:
        futs = [pool.submit(_run_one, s) for s in sources]
        for fut in as_completed(futs):
            sid, trace = fut.result()
            traces.append(trace)
            if not trace.ok or not isinstance(trace.result, list):
                continue
            for item in trace.result:
                if not isinstance(item, dict):
                    continue
                try:
                    cand = MetadataCandidate.model_validate(item)
                except Exception:
                    continue
                cand.source_id = sid
                cand.score = score_candidate(query, cand.title, cand.artists, cand.album, cand.duration_ms)
                candidates.append(cand)

    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates, traces


def fetch_metadata_detail(
    registry: SourceRegistry,
    runner: SourceRunner,
    candidate: MetadataCandidate,
    cancel_event: threading.Event | None = None,
) -> tuple[MetadataCandidate, SourceExecutionTrace | None]:
    src = registry.get_source(candidate.source_id)
    if src is None or not src.manifest.supports_detail:
        return candidate, None
    settings = registry.get_effective_settings(src.manifest.id)
    trace = runner.invoke(
        src,
        "getMetadataDetail",
        candidate.model_dump(by_alias=True),
        settings=settings,
        cancel_event=cancel_event,
    )
    if not trace.ok or not isinstance(trace.result, dict):
        return candidate, trace
    try:
        detail = MetadataCandidate.model_validate(trace.result)
    except Exception:
        return candidate, trace

    merged = candidate.model_copy(deep=True)
    for field_name in (
        "title",
        "artists",
        "composers",
        "album",
        "album_artists",
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
        "year",
        "genres",
        "duration_ms",
        "cover_url",
        "cover_headers",
        "comment",
        "summary",
    ):
        val = getattr(detail, field_name)
        if val not in (None, "", [], {}):
            setattr(merged, field_name, val)
    if detail.extra:
        merged.extra.update(detail.extra)
    merged.source_id = candidate.source_id
    merged.score = candidate.score
    return merged, trace


def search_lyrics_multi(
    registry: SourceRegistry,
    runner: SourceRunner,
    query: SearchQuery,
    source_ids: list[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[LyricsCandidate], list[SourceExecutionTrace]]:
    sources = registry.list_sources(capability="lyrics", enabled_only=(source_ids is None))
    if source_ids is not None:
        wanted = set(source_ids)
        sources = [s for s in sources if s.manifest.id in wanted]

    candidates: list[LyricsCandidate] = []
    traces: list[SourceExecutionTrace] = []
    if not sources:
        return candidates, traces

    def _run_one(src):
        settings = registry.get_effective_settings(src.manifest.id)
        trace = runner.invoke(
            src,
            "searchLyrics",
            query.to_protocol_dict(),
            settings=settings,
            cancel_event=cancel_event,
        )
        return src.manifest.id, trace

    with ThreadPoolExecutor(max_workers=min(4, len(sources))) as pool:
        futs = [pool.submit(_run_one, s) for s in sources]
        for fut in as_completed(futs):
            sid, trace = fut.result()
            traces.append(trace)
            if not trace.ok or not isinstance(trace.result, list):
                continue
            for item in trace.result:
                if not isinstance(item, dict):
                    continue
                try:
                    cand = LyricsCandidate.model_validate(item)
                except Exception:
                    continue
                cand.source_id = sid
                cand.score = score_candidate(query, cand.title, cand.artists, cand.album, cand.duration_ms)
                candidates.append(cand)

    # Sort primarily by score, preferring synced lyrics on ties
    candidates.sort(key=lambda c: (c.score, 1 if c.has_synced else 0), reverse=True)
    return candidates, traces


def _build_track_search_query(
    title: str,
    artist: str,
    album: str,
    duration_ms: int | None,
) -> SearchQuery:
    return SearchQuery(
        title=title,
        artist=artist,
        artists=[artist] if artist else [],
        album=album,
        duration_ms=duration_ms,
        keyword=" ".join(p for p in (title, artist) if p).strip(),
    )


FALLBACK_MIN_SCORE = 0.5


def _select_fast_source_ids(
    registry: SourceRegistry,
    capability: str,
    source_ids: list[str] | None,
) -> list[str]:
    sources = registry.list_sources(capability=capability, enabled_only=(source_ids is None))
    if source_ids is not None:
        wanted = set(source_ids)
        sources = [s for s in sources if s.manifest.id in wanted]
    return [s.manifest.id for s in sources if s.manifest.rate_limit_ms == 0]


def _merge_candidates(
    primary: list[Any],
    fallback: list[Any],
    *,
    is_lyrics: bool = False,
) -> list[Any]:
    def _rank(c: Any) -> Any:
        return (c.score, 1 if c.has_synced else 0) if is_lyrics else c.score

    best: dict[tuple[str, str], Any] = {}
    for c in list(primary) + list(fallback):
        key = (c.source_id, c.id)
        prev = best.get(key)
        if prev is None or _rank(c) > _rank(prev):
            best[key] = c
    merged = list(best.values())
    merged.sort(key=_rank, reverse=True)
    return merged


def search_metadata_for_track(
    registry: SourceRegistry,
    runner: SourceRunner,
    meta: TrackMeta,
    *,
    title: str | None = None,
    artist: str | None = None,
    album: str = "",
    source_ids: list[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[MetadataCandidate], list[SourceExecutionTrace]]:
    """Search title + artist first, falling back to title-only on fast sources when weak/empty."""
    q_title = (title if title is not None else meta.title).strip()
    q_artist = (artist if artist is not None else (meta.artists[0] if meta.artists else "")).strip()
    q_album = album.strip()
    rank_artists = list(
        dict.fromkeys([a for a in ([q_artist] if q_artist else []) + list(meta.artists) if a])
    )
    rank_query = SearchQuery(
        title=q_title,
        artist=rank_artists[0] if rank_artists else "",
        artists=rank_artists,
        album=q_album,
        duration_ms=meta.source.duration_ms,
        keyword=q_title,
    )

    query = _build_track_search_query(q_title, q_artist, q_album, meta.source.duration_ms)
    cands, traces = search_metadata_multi(
        registry,
        runner,
        query,
        source_ids=source_ids,
        cancel_event=cancel_event,
    )
    if rank_artists != query.artists:
        for c in cands:
            c.score = score_candidate(rank_query, c.title, c.artists, c.album, c.duration_ms)
        cands.sort(key=lambda c: c.score, reverse=True)

    if q_title and q_artist and (not cands or cands[0].score < FALLBACK_MIN_SCORE):
        fast_ids = _select_fast_source_ids(registry, "metadata", source_ids)
        if fast_ids:
            fb_query = _build_track_search_query(q_title, "", "", meta.source.duration_ms)
            fb_cands, fb_traces = search_metadata_multi(
                registry,
                runner,
                fb_query,
                source_ids=fast_ids,
                cancel_event=cancel_event,
            )
            traces.extend(fb_traces)
            for c in fb_cands:
                c.score = score_candidate(rank_query, c.title, c.artists, c.album, c.duration_ms)
            cands = _merge_candidates(cands, fb_cands, is_lyrics=False)
    return cands, traces


def search_lyrics_for_track(
    registry: SourceRegistry,
    runner: SourceRunner,
    meta: TrackMeta,
    *,
    title: str | None = None,
    artist: str | None = None,
    album: str = "",
    source_ids: list[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[LyricsCandidate], list[SourceExecutionTrace]]:
    """Search title + artist first, falling back to title-only on fast sources when weak/empty."""
    q_title = (title if title is not None else meta.title).strip()
    q_artist = (artist if artist is not None else (meta.artists[0] if meta.artists else "")).strip()
    q_album = album.strip()
    rank_artists = list(
        dict.fromkeys([a for a in ([q_artist] if q_artist else []) + list(meta.artists) if a])
    )
    rank_query = SearchQuery(
        title=q_title,
        artist=rank_artists[0] if rank_artists else "",
        artists=rank_artists,
        album=q_album,
        duration_ms=meta.source.duration_ms,
        keyword=q_title,
    )

    query = _build_track_search_query(q_title, q_artist, q_album, meta.source.duration_ms)
    cands, traces = search_lyrics_multi(
        registry,
        runner,
        query,
        source_ids=source_ids,
        cancel_event=cancel_event,
    )
    if rank_artists != query.artists:
        for c in cands:
            c.score = score_candidate(rank_query, c.title, c.artists, c.album, c.duration_ms)
        cands.sort(key=lambda c: (c.score, 1 if c.has_synced else 0), reverse=True)

    if q_title and q_artist and (not cands or cands[0].score < FALLBACK_MIN_SCORE):
        fast_ids = _select_fast_source_ids(registry, "lyrics", source_ids)
        if fast_ids:
            fb_query = _build_track_search_query(q_title, "", "", meta.source.duration_ms)
            fb_cands, fb_traces = search_lyrics_multi(
                registry,
                runner,
                fb_query,
                source_ids=fast_ids,
                cancel_event=cancel_event,
            )
            traces.extend(fb_traces)
            for c in fb_cands:
                c.score = score_candidate(rank_query, c.title, c.artists, c.album, c.duration_ms)
            cands = _merge_candidates(cands, fb_cands, is_lyrics=True)
    return cands, traces


def _payload_to_document(payload: LyricsPayload, fallback_origin: str) -> LyricsDocument:
    origin = payload.origin or fallback_origin
    if payload.format == "plain":
        return LyricsDocument(
            lang=payload.lang,
            origin=origin,
            lines=[LyricLine(start_ms=0, text=ln.strip()) for ln in payload.plain.splitlines() if ln.strip()],
        )
    if payload.format == "structured":
        lines: list[LyricLine] = []
        for raw in payload.lines:
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            start_ms = max(0, int(raw.get("startMs", raw.get("start_ms", 0)) or 0))
            end_raw = raw.get("endMs", raw.get("end_ms"))
            end_ms = int(end_raw) if end_raw is not None else None
            ruby = raw.get("ruby") or None
            trans = {
                str(k): str(v)
                for k, v in (raw.get("translations") or {}).items()
                if str(k).strip() and str(v).strip()
            }
            lines.append(
                LyricLine(start_ms=start_ms, end_ms=end_ms, text=text, ruby=ruby, translations=trans)
            )
        lines.sort(key=lambda ln: ln.start_ms)
        return LyricsDocument(lang=payload.lang, origin=origin, lines=lines)

    # Default: "lrc"
    if payload.translations:
        return merge_lrc_translations(
            payload.lrc,
            payload.translations,
            lang=payload.lang,
            origin=origin,
        )
    doc = parse_lrc(payload.lrc, origin=origin)
    doc.lang = payload.lang
    return doc


def fetch_lyrics_document(
    registry: SourceRegistry,
    runner: SourceRunner,
    candidate: LyricsCandidate,
    cancel_event: threading.Event | None = None,
) -> tuple[LyricsDocument, SourceExecutionTrace]:
    src = registry.get_source(candidate.source_id)
    if src is None:
        trace = SourceExecutionTrace(
            source_id=candidate.source_id,
            action="getLyrics",
            ok=False,
            error_code="NOT_FOUND",
            error_message=f"Source not found: {candidate.source_id}",
        )
        return LyricsDocument(), trace
    settings = registry.get_effective_settings(src.manifest.id)
    trace = runner.invoke(
        src,
        "getLyrics",
        candidate.model_dump(by_alias=True),
        settings=settings,
        cancel_event=cancel_event,
    )
    if not trace.ok or not isinstance(trace.result, dict):
        return LyricsDocument(), trace
    payload = LyricsPayload.model_validate(trace.result)
    return _payload_to_document(payload, f"{candidate.source_id}:{candidate.id}"), trace


def download_cover_bytes(
    url: str,
    headers: dict[str, str] | None = None,
    proxy_url: str = "",
    timeout_sec: float = 15.0,
    max_bytes: int = 15 * 1024 * 1024,
) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported cover URL scheme: {parsed.scheme!r}")
    req_headers = {"User-Agent": APP_USER_AGENT}
    if headers:
        req_headers.update(headers)
    with requests.Session() as session:
        if proxy_url.strip():
            p = proxy_url.strip()
            session.proxies.update({"http": p, "https": p})
        with session.get(url, headers=req_headers, stream=True, timeout=timeout_sec) as resp:
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    raise ValueError(f"Cover image exceeds size limit ({max_bytes} bytes)")
    data = bytes(buf)
    if not is_valid_image_bytes(data):
        raise ValueError("Downloaded cover data is not a valid JPEG/PNG/WEBP image.")
    return data


# ---- Diff & Safe Application ----
def _field_labels() -> dict[str, str]:
    from ..i18n import t

    return {
        "title": t("panel.field.title"),
        "artists": t("panel.field.artists"),
        "composers": t("panel.field.composers"),
        "album": t("panel.field.album"),
        "album_artists": t("panel.field.album_artists"),
        "track_number": t("panel.field.track_no"),
        "track_total": t("matcher.field.track_total"),
        "disc_number": t("panel.field.disc_no"),
        "disc_total": t("matcher.field.disc_total"),
        "year": t("panel.field.year"),
        "genres": t("panel.field.genres"),
        "comment": t("panel.field.comment"),
        "cover": t("matcher.field.cover"),
    }


_FILL_EMPTY_META_FIELDS = (
    "artists",
    "composers",
    "album",
    "album_artists",
    "track_number",
    "track_total",
    "disc_number",
    "disc_total",
    "year",
    "genres",
)


def _format_val(val: Any) -> str:
    if val is None or val == "" or val == []:
        return ""
    if isinstance(val, list):
        return "; ".join(str(x) for x in val)
    return str(val)


def _is_empty_val(val: Any) -> bool:
    return val is None or val == "" or val == []


@dataclass
class MetadataFieldDiff:
    field: str
    label: str
    current_display: str
    candidate_display: str
    is_current_empty: bool
    has_candidate_value: bool
    is_different: bool
    default_checked: bool


def compute_metadata_diff(meta: TrackMeta, candidate: MetadataCandidate) -> list[MetadataFieldDiff]:
    diffs: list[MetadataFieldDiff] = []
    for fname in (
        "title",
        "artists",
        "composers",
        "album",
        "album_artists",
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
        "year",
        "genres",
        "comment",
    ):
        cur = getattr(meta, fname)
        cand = getattr(candidate, fname)
        cur_empty = _is_empty_val(cur)
        cand_has = not _is_empty_val(cand)
        cur_disp = _format_val(cur)
        cand_disp = _format_val(cand)
        is_diff = cur_disp != cand_disp
        labels = _field_labels()
        diffs.append(
            MetadataFieldDiff(
                field=fname,
                label=labels[fname],
                current_display=cur_disp,
                candidate_display=cand_disp,
                is_current_empty=cur_empty,
                has_candidate_value=cand_has,
                is_different=is_diff,
                default_checked=cur_empty and cand_has,
            )
        )

    cover_empty = not bool(meta.cover_hash)
    cover_has = bool(candidate.cover_url)
    diffs.append(
        MetadataFieldDiff(
            field="cover",
            label=labels["cover"],
            current_display="（已有封面）" if meta.cover_hash else "",
            candidate_display=candidate.cover_url or "",
            is_current_empty=cover_empty,
            has_candidate_value=cover_has,
            is_different=cover_has,
            default_checked=cover_empty and cover_has,
        )
    )
    return diffs


def select_metadata_diff_fields(
    diffs: list[MetadataFieldDiff],
    *,
    fields: set[str] | None = None,
    overwrite: bool = False,
) -> set[str]:
    """Select which diff fields to apply based on explicit field filter or overwrite policy."""
    if fields is not None:
        return {d.field for d in diffs if d.field in fields and d.has_candidate_value}
    if overwrite:
        return {d.field for d in diffs if d.has_candidate_value}
    return {d.field for d in diffs if d.default_checked}


def apply_metadata_fields(
    workspace: Workspace,
    meta: TrackMeta,
    candidate: MetadataCandidate,
    selected_fields: set[str],
    cover_bytes: bytes | None = None,
) -> TrackMeta:
    for fname in selected_fields:
        if fname == "cover":
            if cover_bytes:
                meta.cover_hash = workspace.store_cover(cover_bytes)
            continue
        labels = _field_labels()
        if fname in labels and hasattr(candidate, fname) and hasattr(meta, fname):
            val = getattr(candidate, fname)
            if not _is_empty_val(val):
                if isinstance(val, list):
                    setattr(meta, fname, list(val))
                else:
                    setattr(meta, fname, val)
    if candidate.source_id and candidate.id:
        meta.external_ids[candidate.source_id] = candidate.id
    workspace.save_track_meta(meta)
    return meta


def merge_lyrics_translations_into_doc(
    existing: LyricsDocument,
    incoming: LyricsDocument,
    tolerance_ms: int = 50,
) -> LyricsDocument:
    """Merge translation entries from incoming doc into existing doc without replacing original lines."""
    if not existing.lines:
        return incoming.model_copy(deep=True)
    merged = existing.model_copy(deep=True)
    for line in merged.lines:
        best_inc: LyricLine | None = None
        best_diff = tolerance_ms + 1
        for inc in incoming.lines:
            if not inc.translations:
                continue
            diff = abs(line.start_ms - inc.start_ms)
            if diff <= tolerance_ms and diff < best_diff:
                best_diff = diff
                best_inc = inc
        if best_inc is not None:
            for t_lang, t_val in best_inc.translations.items():
                if t_val and not line.translations.get(t_lang):
                    line.translations[t_lang] = t_val
    return merged


# ---- Safe Batch Proposals (fill-empty-only) ----
@dataclass
class BatchTrackProposal:
    track_id: str
    title: str
    source_id: str = ""
    lyrics_source_id: str = ""
    confidence: float = 0.0
    checked: bool = False
    meta_candidate: MetadataCandidate | None = None
    meta_fields_to_fill: list[str] = field(default_factory=list)
    fill_cover: bool = False
    lyrics_doc: LyricsDocument | None = None
    note: str = ""

    def summary_text(self) -> str:
        labels = _field_labels()
        parts: list[str] = []
        for f in self.meta_fields_to_fill:
            parts.append(f"+{labels.get(f, f)}")
        if self.fill_cover:
            parts.append("+封面")
        if self.lyrics_doc and self.lyrics_doc.lines:
            has_trans = any(ln.translations for ln in self.lyrics_doc.lines)
            parts.append("+双语歌词" if has_trans else "+歌词")
        if not parts:
            return self.note or "无需补齐"
        return ", ".join(parts)


def format_traces_log(
    traces: list[SourceExecutionTrace],
    extra_notes: list[str] | None = None,
) -> str:
    """Format subprocess source execution traces and stderr logs for human inspection."""
    blocks: list[str] = []
    for t in traces:
        if t.ok:
            count_hint = f" · {len(t.result)} 条" if isinstance(t.result, list) else ""
            header = f"[成功] {t.source_id} · {t.action} · {t.elapsed_ms} ms{count_hint}"
            lines = [header]
        else:
            header = f"[失败] {t.source_id} · {t.action} · {t.elapsed_ms} ms · {t.error_code}"
            lines = [header]
            if t.error_message:
                lines.append(f"  错误: {t.error_message}")
        for err_ln in t.stderr_logs:
            lines.append(f"  stderr: {err_ln}")
        blocks.append("\n".join(lines))
    for note in extra_notes or []:
        if note and note.strip():
            blocks.append(f"[提示] {note.strip()}")
    return "\n\n".join(blocks) if blocks else "暂无执行日志。"


def _populate_proposal_metadata(
    registry: SourceRegistry,
    runner: SourceRunner,
    query: SearchQuery,
    prop: BatchTrackProposal,
    *,
    fill_metadata: bool,
    need_meta_fields: list[str],
    need_cover: bool,
    cancel_event: threading.Event | None,
    traces_out: list[SourceExecutionTrace] | None,
) -> None:
    cands, traces = search_metadata_multi(registry, runner, query, cancel_event=cancel_event)
    if traces_out is not None:
        traces_out.extend(traces)
    if not cands:
        return

    detailed, detail_trace = fetch_metadata_detail(registry, runner, cands[0], cancel_event=cancel_event)
    if traces_out is not None and detail_trace is not None:
        traces_out.append(detail_trace)

    prop.source_id = detailed.source_id
    prop.confidence = detailed.score
    prop.meta_candidate = detailed
    if fill_metadata:
        prop.meta_fields_to_fill.extend(
            f for f in need_meta_fields if not _is_empty_val(getattr(detailed, f))
        )
    if need_cover and detailed.cover_url:
        prop.fill_cover = True


def _populate_proposal_lyrics(
    registry: SourceRegistry,
    runner: SourceRunner,
    query: SearchQuery,
    prop: BatchTrackProposal,
    *,
    cancel_event: threading.Event | None,
    traces_out: list[SourceExecutionTrace] | None,
) -> None:
    lcands, ltraces = search_lyrics_multi(registry, runner, query, cancel_event=cancel_event)
    if traces_out is not None:
        traces_out.extend(ltraces)
    if not lcands:
        return

    lbest = lcands[0]
    doc, ltrace = fetch_lyrics_document(registry, runner, lbest, cancel_event=cancel_event)
    if traces_out is not None:
        traces_out.append(ltrace)
    if not doc.lines:
        return

    prop.lyrics_source_id = lbest.source_id
    prop.lyrics_doc = doc
    if prop.confidence == 0.0:
        prop.confidence = lbest.score
    if not prop.source_id:
        prop.source_id = lbest.source_id


def _prepare_single_proposal(
    workspace: Workspace,
    registry: SourceRegistry,
    runner: SourceRunner,
    meta: TrackMeta,
    *,
    fill_metadata: bool,
    fill_cover: bool,
    fill_lyrics: bool,
    min_confidence: float,
    cancel_event: threading.Event | None,
    traces_out: list[SourceExecutionTrace] | None,
) -> BatchTrackProposal:
    query = build_query_from_meta(meta)
    prop = BatchTrackProposal(track_id=meta.track_id, title=meta.title)

    need_meta_fields = [f for f in _FILL_EMPTY_META_FIELDS if _is_empty_val(getattr(meta, f))]
    need_cover = fill_cover and not bool(meta.cover_hash)
    need_lyrics = fill_lyrics and not bool(workspace.load_lyrics(meta.track_id).lines)

    if (fill_metadata and need_meta_fields) or need_cover:
        _populate_proposal_metadata(
            registry,
            runner,
            query,
            prop,
            fill_metadata=fill_metadata,
            need_meta_fields=need_meta_fields,
            need_cover=need_cover,
            cancel_event=cancel_event,
            traces_out=traces_out,
        )

    if need_lyrics and not (cancel_event and cancel_event.is_set()):
        _populate_proposal_lyrics(
            registry,
            runner,
            query,
            prop,
            cancel_event=cancel_event,
            traces_out=traces_out,
        )

    has_changes = bool(
        prop.meta_fields_to_fill or prop.fill_cover or (prop.lyrics_doc and prop.lyrics_doc.lines)
    )
    if not has_changes:
        prop.note = "无新增空字段可补齐"
    prop.checked = has_changes and (prop.confidence >= min_confidence)
    return prop


def prepare_batch_proposals(
    workspace: Workspace,
    registry: SourceRegistry,
    runner: SourceRunner,
    track_ids: list[str],
    fill_metadata: bool = True,
    fill_cover: bool = True,
    fill_lyrics: bool = True,
    min_confidence: float = 0.65,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
    traces_out: list[SourceExecutionTrace] | None = None,
) -> list[BatchTrackProposal]:
    proposals: list[BatchTrackProposal] = []
    total = len(track_ids)

    for idx, tid in enumerate(track_ids):
        if cancel_event is not None and cancel_event.is_set():
            break
        try:
            meta = workspace.load_track_meta(tid)
        except Exception:
            continue
        if progress_cb:
            progress_cb(idx + 1, total, meta.title)
        proposals.append(
            _prepare_single_proposal(
                workspace,
                registry,
                runner,
                meta,
                fill_metadata=fill_metadata,
                fill_cover=fill_cover,
                fill_lyrics=fill_lyrics,
                min_confidence=min_confidence,
                cancel_event=cancel_event,
                traces_out=traces_out,
            )
        )

    return proposals


def _apply_proposal_metadata(
    workspace: Workspace,
    meta: TrackMeta,
    prop: BatchTrackProposal,
    proxy_url: str,
    summary: dict[str, Any],
) -> bool:
    cand = prop.meta_candidate
    if cand is None:
        return False

    changed = False
    # Defensively re-check emptiness so non-empty fields are never overwritten
    for f in prop.meta_fields_to_fill:
        if f not in _FILL_EMPTY_META_FIELDS:
            continue
        if _is_empty_val(getattr(meta, f)) and not _is_empty_val(getattr(cand, f)):
            val = getattr(cand, f)
            setattr(meta, f, list(val) if isinstance(val, list) else val)
            changed = True

    if prop.fill_cover and not meta.cover_hash and cand.cover_url:
        try:
            img = download_cover_bytes(cand.cover_url, headers=cand.cover_headers, proxy_url=proxy_url)
            meta.cover_hash = workspace.store_cover(img)
            summary["covers"] += 1
            changed = True
        except Exception as exc:
            summary["errors"].append({"track_id": prop.track_id, "error": f"Cover download failed: {exc}"})

    if changed and cand.source_id and cand.id:
        meta.external_ids[cand.source_id] = cand.id
    return changed


def _apply_single_proposal(
    workspace: Workspace,
    prop: BatchTrackProposal,
    proxy_url: str,
    summary: dict[str, Any],
) -> None:
    meta = workspace.load_track_meta(prop.track_id)
    changed = _apply_proposal_metadata(workspace, meta, prop, proxy_url, summary)
    if changed:
        workspace.save_track_meta(meta)

    if prop.lyrics_doc and prop.lyrics_doc.lines:
        existing_lyrics = workspace.load_lyrics(prop.track_id)
        if not existing_lyrics.lines:
            workspace.save_lyrics(prop.track_id, prop.lyrics_doc)
            summary["lyrics"] += 1
            changed = True

    if changed:
        summary["updated"] += 1


def apply_batch_proposals(
    workspace: Workspace,
    proposals: list[BatchTrackProposal],
    proxy_url: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    selected = [p for p in proposals if p.checked]
    summary: dict[str, Any] = {"updated": 0, "covers": 0, "lyrics": 0, "errors": []}
    total = len(selected)

    for idx, prop in enumerate(selected):
        if progress_cb:
            progress_cb(idx + 1, total, prop.title)
        try:
            _apply_single_proposal(workspace, prop, proxy_url, summary)
        except Exception as exc:
            summary["errors"].append({"track_id": prop.track_id, "error": str(exc)})

    return summary
