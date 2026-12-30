"""Tests for domain models, ruby invariants, utilities, and multi-language LRC."""

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from pydantic import ValidationError

from music_vault.audio.lyrics import (
    compile_elrc,
    compile_lrc,
    compile_ttml,
    parse_lrc,
    read_text_with_fallback,
)
from music_vault.domain.models import ExportProfile, LyricLine, LyricsDocument, LyricWord
from music_vault.domain.utils import (
    RUBY_TEMPLATE_PRESETS,
    format_duration,
    has_ruby_markup,
    iter_ruby_tokens,
    render_ruby_inline,
    render_ruby_reading,
    sanitize_filename,
    split_multi_value,
    strip_ruby,
    validate_ruby_template,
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
    assert (
        render_ruby_inline(line.ruby or "", template="{base}（{reading}）")
        == "世界（せかい）と未来（みらい）"
    )
    assert render_ruby_inline(line.ruby or "", template="{base}[{reading}]") == "世界[せかい]と未来[みらい]"
    assert render_ruby_reading(line.ruby or "") == "せかいとみらい"

    with pytest.raises(ValueError, match="reading"):
        validate_ruby_template("{base}")
    with pytest.raises(ValueError, match="empty"):
        validate_ruby_template("   ")
    with pytest.raises(ValueError, match="placeholders"):
        validate_ruby_template("{unknown}")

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
    assert compile_lrc(doc, layout="same_ts", trans_lang="en").splitlines() == [
        "[00:01.000]Original",
        "[00:01.000]Translation EN",
    ]
    assert compile_lrc(doc, layout="inline", trans_lang="zh") == "[00:01.000]Original / 中文译文"
    assert compile_lrc(doc, include_translation=False, trans_lang="zh") == "[00:01.000]Original"


def test_orthogonal_compile_lrc():
    doc = LyricsDocument(
        lang="ja",
        lines=[
            LyricLine(
                start_ms=12_340,
                text="春の風が吹く",
                ruby="{春|はる}の{風|かぜ}が{吹|ふ}く",
                translations={"zh": "春风吹拂"},
            ),
            LyricLine(
                start_ms=15_000,
                text="あぁ",
                ruby="あぁ",
                translations={"zh": "啊"},
            ),
        ],
    )

    assert compile_lrc(
        doc,
        layout="same_ts",
        include_translation=True,
        trans_lang="zh",
        ruby_mode="inline",
        ruby_template="{base}[{reading}]",
    ).splitlines() == [
        "[00:12.340]春[はる]の風[かぜ]が吹[ふ]く",
        "[00:12.340]春风吹拂",
        "[00:15.000]あぁ",
        "[00:15.000]啊",
    ]

    # separate_line emits 3 layers for kanji line and avoids duplicating pure-kana line
    assert compile_lrc(
        doc,
        layout="same_ts",
        include_translation=True,
        trans_lang="zh",
        ruby_mode="separate_line",
    ).splitlines() == [
        "[00:12.340]春の風が吹く",
        "[00:12.340]はるのかぜがふく",
        "[00:12.340]春风吹拂",
        "[00:15.000]あぁ",
        "[00:15.000]啊",
    ]

    assert compile_lrc(
        doc,
        layout="inline",
        include_translation=True,
        trans_lang="zh",
        ruby_mode="reading_only",
    ).splitlines() == [
        "[00:12.340]はるのかぜがふく / 春风吹拂",
        "[00:15.000]あぁ / 啊",
    ]

    p_custom = ExportProfile(id="p1", name="P1", lyrics_ruby_template="{base}[{reading}]")
    assert p_custom.lyrics_ruby_template == "{base}[{reading}]"
    with pytest.raises(ValidationError):
        ExportProfile(id="p2", name="P2", lyrics_ruby_template="{base}")


def test_html_ruby_preset_and_tokens():
    assert any(tpl == "<ruby>{base}<rt>{reading}</rt></ruby>" for _, tpl in RUBY_TEMPLATE_PRESETS)
    assert has_ruby_markup("{春|はる}の{風|かぜ}") is True
    assert has_ruby_markup("春の風") is False
    assert iter_ruby_tokens("{春|はる}の{風|かぜ}") == [("春", "はる"), ("の", None), ("風", "かぜ")]
    assert (
        render_ruby_inline("{春|はる}の{風|かぜ}", template="<ruby>{base}<rt>{reading}</rt></ruby>")
        == "<ruby>春<rt>はる</rt></ruby>の<ruby>風<rt>かぜ</rt></ruby>"
    )


def test_lyric_word_validation_and_elrc_ttml():
    with pytest.raises(ValidationError):
        LyricWord(start_ms=2000, end_ms=1000, text="春")
    with pytest.raises(ValidationError):
        LyricLine(
            start_ms=1000,
            text="春の風",
            words=[LyricWord(start_ms=1000, text="春"), LyricWord(start_ms=1200, text="夏")],
        )
    with pytest.raises(ValidationError):
        LyricLine(
            start_ms=1000,
            text="春の風",
            words=[LyricWord(start_ms=1500, text="春"), LyricWord(start_ms=1200, text="の風")],
        )

    doc_word = LyricsDocument(
        lang="ja",
        lines=[
            LyricLine(
                start_ms=1000,
                end_ms=3500,
                text="春の風",
                ruby="{春|はる}の{風|かぜ}",
                words=[
                    LyricWord(start_ms=1000, end_ms=1800, text="春"),
                    LyricWord(start_ms=1800, end_ms=2200, text="の"),
                    LyricWord(start_ms=2200, end_ms=3500, text="風"),
                ],
                translations={"zh": "春风 & <花>"},
            )
        ],
    )
    elrc = compile_elrc(doc_word, ruby_mode="inline", trans_lang="zh")
    assert elrc.splitlines() == [
        "[00:01.000]<00:01.000>春(はる)<00:01.800>の<00:02.200>風(かぜ)<00:03.500>",
        "[00:01.000]春风 & <花>",
    ]

    ttml_word = compile_ttml(doc_word, ruby_mode="inline", trans_lang="zh")
    root = ET.fromstring(ttml_word)
    assert root.attrib["{http://music.apple.com/lyric-ttml-internal}timing"] == "Word"
    assert root.attrib["{http://www.w3.org/XML/1998/namespace}lang"] == "ja"
    assert 'tts:ruby="container"' in ttml_word
    assert 'tts:ruby="base">春</span>' in ttml_word
    assert 'tts:ruby="text">はる</span>' in ttml_word
    assert "春风 &amp; &lt;花&gt;" in ttml_word

    # Line-level TTML with x-roman
    doc_line = LyricsDocument(
        lang="ja",
        lines=[
            LyricLine(
                start_ms=1000,
                text="春の風",
                ruby="{春|はる}の{風|かぜ}",
                translations={"zh": "春风"},
            )
        ],
    )
    ttml_line = compile_ttml(doc_line, ruby_mode="separate_line", trans_lang="zh", duration_ms=4200)
    root_line = ET.fromstring(ttml_line)
    assert root_line.attrib["{http://music.apple.com/lyric-ttml-internal}timing"] == "Line"
    assert 'end="00:04.200"' in ttml_line
    assert '<span ttm:role="x-roman">はるのかぜ</span>' in ttml_line
    assert '<span ttm:role="x-translation" xml:lang="zh">春风</span>' in ttml_line
