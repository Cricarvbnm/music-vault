"""Tests for domain models, ruby invariants, utilities, and multi-language LRC."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from music_vault.audio.lyrics import compile_lrc, parse_lrc, read_text_with_fallback
from music_vault.domain.models import LyricLine
from music_vault.domain.utils import (
    format_duration,
    render_ruby_inline,
    sanitize_filename,
    split_multi_value,
    strip_ruby,
)


def test_ruby_validation_and_helpers():
    line = LyricLine(
        start_ms=1500,
        text="世界と未来",
        ruby="{世界|せかい}と{未来|みらい}",
        translations={"en": "The world and future", "zh": "世界与未来"},
    )
    assert strip_ruby(line.ruby or "") == line.text
    assert render_ruby_inline(line.ruby or "") == "世界(せかい)と未来(みらい)"

    with pytest.raises(ValidationError):
        LyricLine(start_ms=100, text="世界", ruby="{地球|ちきゅう}")


def test_utils_sanitize_split_duration():
    assert sanitize_filename("why?: a/b*c") == "why？： a_b＊c"
    assert sanitize_filename("   ...  ") == "untitled"
    assert split_multi_value("Alpha; Beta、Gamma / Delta; alpha") == ["Alpha", "Beta", "Gamma", "Delta"]
    assert format_duration(225000) == "03:45"
    assert format_duration(3723000) == "1:02:03"
    assert format_duration(None) == "--:--"


def test_gb18030_and_plain_text_lyrics(tmp_path: Path):
    lrc_file = tmp_path / "sample.lrc"
    lrc_file.write_bytes("[00:02.350]你好世界\n[00:05.10]第二行\n".encode("gb18030"))
    doc = parse_lrc(read_text_with_fallback(lrc_file), origin="sample.lrc")
    assert len(doc.lines) == 2
    assert doc.lines[0].start_ms == 2350
    assert doc.lines[0].text == "你好世界"

    plain = parse_lrc("First line\nSecond line\n", origin="plain.txt")
    assert len(plain.lines) == 2
    assert plain.lines[0].text == "First line"


def test_multilang_compile_lrc():
    doc = parse_lrc("[00:01.00]Original\n[00:01.00]Translation EN\n", default_trans_lang="en")
    doc.lines[0].translations["zh"] = "中文译文"
    assert compile_lrc(doc, template="bilingual_same_ts", trans_lang="en").splitlines() == [
        "[00:01.000]Original",
        "[00:01.000]Translation EN",
    ]
    assert compile_lrc(doc, template="bilingual_inline", trans_lang="zh") == "[00:01.000]Original / 中文译文"
    assert compile_lrc(doc, template="original_only", trans_lang="zh") == "[00:01.000]Original"
