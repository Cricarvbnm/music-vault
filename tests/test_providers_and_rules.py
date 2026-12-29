"""Tests for custom provider rules (http_json & command) and smart_merge priority."""

import json
import sys
from pathlib import Path

from music_vault.core.library import MusicLibrary
from music_vault.core.models import ArtistEntry, ArtistRegistry, SourceRulesConfig
from music_vault.providers.base import LyricsQuery, MetadataCandidate, MetadataQuery
from music_vault.providers.custom import CustomHTTPMetadataProvider, load_custom_providers
from music_vault.providers.engine import ProviderEngine


def test_custom_http_provider_mapping_and_transforms(monkeypatch):
    spec = {
        "id": "mock_http",
        "name": "Mock HTTP",
        "kind": "http_json",
        "capability": "metadata",
        "request": {"method": "GET", "url_template": "https://fake.local/search?q={query_encoded}"},
        "results_path": "data.items",
        "field_map": {
            "id": "song_id",
            "title": "name",
            "artists": "artist_str",
            "album": "album.title",
            "year": "date",
            "cover_url": "art",
        },
        "transforms": {
            "artists": [{"type": "split", "sep": ";"}],
            "year": [{"type": "regex_replace", "pattern": r"^(\d{4}).*$", "repl": r"\1"}],
        },
    }

    class FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": {
                    "items": [
                        {
                            "song_id": "42",
                            "name": "Test Song",
                            "artist_str": "Artist A; Artist B",
                            "album": {"title": "Test Album"},
                            "date": "2024-09-12",
                            "art": "https://fake.local/cover.jpg",
                        }
                    ]
                }
            }

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            assert "Test" in url
            return FakeResp()

    monkeypatch.setattr("music_vault.providers.custom.httpx.Client", FakeClient)

    prov = CustomHTTPMetadataProvider(spec)
    cands = prov.search(MetadataQuery(title="Test Song", artists=["Artist A"]))
    assert len(cands) == 1
    c = cands[0]
    assert c.provider == "mock_http"
    assert c.provider_id == "42"
    assert c.artists == ["Artist A", "Artist B"]
    assert c.album == "Test Album"
    assert c.year == "2024"
    assert c.cover_url == "https://fake.local/cover.jpg"


def test_custom_command_provider_metadata_and_lyrics(tmp_path: Path):
    script = tmp_path / "echo_provider.py"
    script.write_text(
        """
import json, sys
q = json.loads(sys.stdin.read())
if q["capability"] == "metadata":
    print(json.dumps([{
        "id": "cmd-1",
        "title": q["title"] + " (CMD)",
        "artists": ["花谱"],
        "composers": ["いよわ"],
        "album": "CMD Album",
        "year": "2025",
    }]))
else:
    print(json.dumps([{
        "id": "cmd-lyr-1",
        "title": q["title"],
        "artist": "花譜",
        "synced_lrc": "[00:01.00]テスト",
        "translation_lrc": "[00:01.00]测试",
    }]))
""",
        encoding="utf-8",
    )

    lib = MusicLibrary.init(tmp_path / "vault")
    rule = {
        "id": "cmd_test",
        "name": "CMD Test",
        "kind": "command",
        "capability": "both",
        "command": [sys.executable, str(script)],
    }
    (lib.providers_dir / "cmd_test.json").write_text(json.dumps(rule), encoding="utf-8")

    meta_provs, lyr_provs, errors = load_custom_providers(lib.providers_dir)
    assert not errors
    assert "cmd_test" in meta_provs
    assert "cmd_test" in lyr_provs

    mc = meta_provs["cmd_test"].search(MetadataQuery(title="Hello"))
    assert mc[0].title == "Hello (CMD)"
    assert mc[0].composers == ["いよわ"]

    lc = lyr_provs["cmd_test"].search(LyricsQuery(title="Hello"))
    assert lc[0].has_translation is True
    assert "测试" in lc[0].translation_lrc


def test_smart_merge_field_priority_and_normalization():
    rules = SourceRulesConfig(
        field_priority={
            "title": ["musicbrainz", "itunes"],
            "artists": ["musicbrainz", "itunes"],
            "composers": ["musicbrainz"],
            "album": ["vgmdb", "musicbrainz"],
            "year": ["musicbrainz"],
            "cover_url": ["itunes", "musicbrainz"],
        },
        strip_title_patterns=[r"\s*\(Explicit\)\s*$"],
    )
    by_provider = {
        "musicbrainz": [
            MetadataCandidate(
                provider="musicbrainz",
                provider_id="mb-1",
                title="Track Name (Explicit)",
                artists=["花谱"],
                composers=["いよわ"],
                album="MB Album",
                year="2023",
                cover_url="https://mb/cover.jpg",
            )
        ],
        "itunes": [
            MetadataCandidate(
                provider="itunes",
                provider_id="it-1",
                title="Wrong Title",
                artists=["KAF"],
                album="iTunes Album",
                cover_url="https://itunes/1200.jpg",
            )
        ],
        "vgmdb": [
            MetadataCandidate(
                provider="vgmdb",
                provider_id="vg-1",
                album="VGMdb OST Album",
            )
        ],
    }
    reg = ArtistRegistry(artists=[ArtistEntry(canonical="花譜", aliases=["花谱", "KAF"])])
    merged = ProviderEngine.smart_merge(by_provider, rules, reg)
    assert merged["title"] == "Track Name"
    assert merged["artists"] == ["花譜"]
    assert merged["composers"] == ["いよわ"]
    assert merged["album"] == "VGMdb OST Album"
    assert merged["cover_url"] == "https://itunes/1200.jpg"
    assert merged["source_ids"] == {"musicbrainz": "mb-1", "itunes": "it-1", "vgmdb": "vg-1"}
