"""Tests for core models, ruby invariants, artist registry, and LRC parsing/compiling."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from music_vault.audio.lyrics import (
    compile_lrc,
    merge_lrc_with_translation,
    parse_lrc,
    read_text_with_fallback,
)
from music_vault.core.models import ArtistEntry, ArtistRegistry, LyricLine
from music_vault.core.utils import render_ruby_inline, sanitize_filename, strip_ruby


def test_ruby_validation_and_rendering():
    line = LyricLine(
        start_ms=2280,
        text="決まった言葉垂れてまたヒューマン",
        ruby="{決|き}まった{言葉|ことば}{垂|た}れてまたヒューマン",
        translations={"zh": "吐出老套的话语又是人类"},
    )
    assert strip_ruby(line.ruby or "") == line.text
    assert render_ruby_inline(line.ruby or "") == "決(き)まった言葉(ことば)垂(た)れてまたヒューマン"

    with pytest.raises(ValidationError):
        LyricLine(
            start_ms=1000,
            text="宇宙へ",
            ruby="{空|そら}へ",
        )


def test_artist_registry_normalization():
    reg = ArtistRegistry(
        artists=[
            ArtistEntry(canonical="花譜", aliases=["花谱", "KAF"]),
            ArtistEntry(canonical="澤野弘之", aliases=["SawanoHiroyuki", "SawanoHiroyuk"]),
        ]
    )
    assert reg.normalize("花谱") == "花譜"
    assert reg.normalize("kaf") == "花譜"
    assert reg.normalize_list(["花谱", "KAF", "SawanoHiroyuk", "瑞葵"]) == ["花譜", "澤野弘之", "瑞葵"]


def test_sanitize_filename():
    assert sanitize_filename("who? - artist/name: test*") == "who？ - artist_name： test＊"
    assert sanitize_filename("  ...  ") == "untitled"


def test_gb18030_lrc_reading_and_parsing(tmp_path: Path):
    content = "[00:02.350]我发出奇怪的声音了吗？？\n[00:05.10]测试行\n"
    lrc_file = tmp_path / "gbk.lrc"
    lrc_file.write_bytes(content.encode("gb18030"))

    decoded = read_text_with_fallback(lrc_file)
    doc = parse_lrc(decoded, source="gbk.lrc")
    assert len(doc.lines) == 2
    assert doc.lines[0].start_ms == 2350
    assert doc.lines[0].text == "我发出奇怪的声音了吗？？"
    assert doc.lines[1].start_ms == 5100


def test_merge_and_compile_bilingual_lrc():
    orig = "[00:02.00]あいうえお\n[00:05.50]かきくけこ\n"
    trans = "[00:02.05]元音行\n[00:05.50]K行\n"
    doc = merge_lrc_with_translation(orig, trans, tolerance_ms=150)
    assert doc.lines[0].translations["zh"] == "元音行"
    assert doc.lines[1].translations["zh"] == "K行"

    spl = compile_lrc(doc, template="bilingual_same_ts")
    assert spl.splitlines() == [
        "[00:02.000]あいうえお",
        "[00:02.000]元音行",
        "[00:05.500]かきくけこ",
        "[00:05.500]K行",
    ]
    inline = compile_lrc(doc, template="bilingual_inline")
    assert "[00:02.000]あいうえお / 元音行" in inline
