"""Unified subprocess JSON Lines source engine for music-vault (zero Qt dependencies)."""

from .matcher import (
    BatchTrackProposal,
    MetadataFieldDiff,
    apply_batch_proposals,
    apply_metadata_fields,
    build_query_from_meta,
    compute_metadata_diff,
    download_cover_bytes,
    fetch_lyrics_document,
    fetch_metadata_detail,
    format_traces_log,
    merge_lyrics_translations_into_doc,
    prepare_batch_proposals,
    score_candidate,
    search_lyrics_multi,
    search_metadata_multi,
)
from .models import (
    InstalledSource,
    LyricsCandidate,
    LyricsPayload,
    MetadataCandidate,
    SearchQuery,
    SourceExecutionTrace,
    SourceManifest,
    SourceSettingDef,
)
from .registry import SourceRegistry
from .runner import SourceRunner

__all__ = [
    "BatchTrackProposal",
    "InstalledSource",
    "LyricsCandidate",
    "LyricsPayload",
    "MetadataCandidate",
    "MetadataFieldDiff",
    "SearchQuery",
    "SourceExecutionTrace",
    "SourceManifest",
    "SourceRegistry",
    "SourceRunner",
    "SourceSettingDef",
    "apply_batch_proposals",
    "apply_metadata_fields",
    "build_query_from_meta",
    "compute_metadata_diff",
    "download_cover_bytes",
    "fetch_lyrics_document",
    "fetch_metadata_detail",
    "format_traces_log",
    "merge_lyrics_translations_into_doc",
    "prepare_batch_proposals",
    "score_candidate",
    "search_lyrics_multi",
    "search_metadata_multi",
]
