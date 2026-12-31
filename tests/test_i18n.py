"""Tests for i18n catalog integrity, locale resolution, and SettingsDialog localization."""

from __future__ import annotations

import ast
import os
import string
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from music_vault.i18n import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    get_locale,
    init_locale,
    load_catalog,
    t,
)
from music_vault.storage.paths import AppSettings, load_app_settings, save_app_settings
from music_vault.storage.workspace import Workspace
from music_vault.ui.dialogs.settings_dialog import SettingsDialog

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "music_vault"


def _placeholders(template: str) -> set[str]:
    return {
        field_name for _, field_name, _, _ in string.Formatter().parse(template) if field_name is not None
    }


def _collect_t_keys() -> list[tuple[Path, int, str]]:
    found: list[tuple[Path, int, str]] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            is_t = (isinstance(func, ast.Name) and func.id == "t") or (
                isinstance(func, ast.Attribute) and func.attr == "t"
            )
            first_arg = node.args[0]
            if is_t and isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                found.append((path.relative_to(SRC_ROOT), node.lineno, first_arg.value))
    return found


def test_locale_catalogs_have_matching_keys_and_placeholders():
    catalogs = {code: load_catalog(code) for code in SUPPORTED_LOCALES}
    base_code = SUPPORTED_LOCALES[0]
    base_keys = set(catalogs[base_code])
    assert base_keys, "Locale catalog must not be empty"

    for code, catalog in catalogs.items():
        assert set(catalog) == base_keys, f"Key mismatch in {code}"
        for key, value in catalog.items():
            assert isinstance(value, str) and value.strip(), f"Empty value for {code}:{key}"
            assert _placeholders(value) == _placeholders(catalogs[base_code][key]), (
                f"Placeholder mismatch for {code}:{key}"
            )


def test_source_t_calls_reference_existing_keys():
    valid_keys = set(load_catalog(DEFAULT_LOCALE))
    calls = _collect_t_keys()
    assert calls, "Expected at least one t(...) call in src/music_vault"
    missing = [(str(path), line, key) for path, line, key in calls if key not in valid_keys]
    assert not missing, f"Unknown i18n keys referenced in source: {missing}"


def test_locale_resolution_and_formatting(monkeypatch):
    try:
        assert init_locale("en_US") == "en_US"
        assert get_locale() == "en_US"
        assert t("settings.title") == "Settings"
        assert "/tmp/backup" in t("settings.dialog.copy_done_body", target="/tmp/backup")
        assert t("nonexistent.key") == "nonexistent.key"

        assert init_locale("zh_CN") == "zh_CN"
        assert t("settings.title") == "设置"

        monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
        assert init_locale("auto") == "en_US"
        assert init_locale("unknown_locale") == "en_US"

        monkeypatch.setenv("LC_ALL", "zh_CN.UTF-8")
        assert init_locale("auto") == "zh_CN"
    finally:
        init_locale(DEFAULT_LOCALE)


def test_app_settings_language_roundtrip(tmp_path: Path, monkeypatch):
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_DATA_HOME", "HOME"):
        monkeypatch.setenv(key, str(tmp_path / "profile"))

    assert load_app_settings().language == "auto"

    save_app_settings(AppSettings(proxy_url="http://127.0.0.1:7890", language="en_US"))
    loaded = load_app_settings()
    assert loaded.language == "en_US"
    assert loaded.proxy_url == "http://127.0.0.1:7890"


def test_settings_dialog_localization_and_language_save(tmp_path: Path, monkeypatch):
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_DATA_HOME", "HOME"):
        monkeypatch.setenv(key, str(tmp_path / "profile"))
    _ = QApplication.instance() or QApplication([])
    ws = Workspace(tmp_path / "ws")
    ws.load_config()

    infos: list[tuple[str, str]] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _p, title, text: infos.append((title, text)))

    try:
        init_locale("en_US")
        app_settings = AppSettings(language="auto")
        dlg_en = SettingsDialog(ws, app_settings)
        assert dlg_en.windowTitle() == "Settings"
        assert dlg_en.lang_combo.currentData() == "auto"
        dlg_en.close()

        init_locale("zh_CN")
        dlg_zh = SettingsDialog(ws, app_settings)
        assert dlg_zh.windowTitle() == "设置"
        idx_en = dlg_zh.lang_combo.findData("en_US")
        assert idx_en >= 0
        dlg_zh.lang_combo.setCurrentIndex(idx_en)
        dlg_zh._save()
        assert app_settings.language == "en_US"
        assert load_app_settings().language == "en_US"
        assert len(infos) == 1
        assert infos[0][0] == "语言设置已更新"
        dlg_zh.close()
    finally:
        init_locale(DEFAULT_LOCALE)
