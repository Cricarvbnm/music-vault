"""Settings dialog: Source Rules, Custom Providers, Export Profiles, and Artist Registry."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.library import EXAMPLE_CUSTOM_HTTP_PROVIDER, MusicLibrary
from ..core.models import ArtistEntry, ArtistRegistry, CollectionConfig, ExportProfile
from ..core.utils import atomic_write_text
from ..providers.engine import ProviderEngine


class SettingsDialog(QDialog):
    def __init__(self, library: MusicLibrary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.library = library
        self.config = library.load_config()
        self.artists = library.load_artists()
        self.setWindowTitle("源规则、导出配置与作者词典")
        self.resize(920, 640)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        self._build_rules_tab()
        self._build_collections_tab()
        self._build_profiles_tab()
        self._build_artists_tab()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _build_rules_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        form = QFormLayout()
        self.default_meta_edit = QLineEdit(", ".join(self.config.source_rules.default_metadata_providers))
        self.default_lyrics_edit = QLineEdit(", ".join(self.config.source_rules.default_lyrics_providers))
        self.strip_patterns_edit = QPlainTextEdit("\n".join(self.config.source_rules.strip_title_patterns))
        self.strip_patterns_edit.setMaximumHeight(80)
        self.field_priority_edit = QPlainTextEdit(
            json.dumps(self.config.source_rules.field_priority, ensure_ascii=False, indent=2)
        )
        self.field_priority_edit.setMaximumHeight(160)

        form.addRow("默认元数据优先级（逗号分隔）:", self.default_meta_edit)
        form.addRow("默认歌词源优先级（逗号分隔）:", self.default_lyrics_edit)
        form.addRow("标题清理正则（每行一条）:", self.strip_patterns_edit)
        form.addRow("按字段合并优先级 (JSON):", self.field_priority_edit)
        layout.addLayout(form)

        # Custom provider JSON rule files
        lbl = QLabel("自定义源规则文件（位于 providers/*.json，支持 http_json 与 command）:")
        layout.addWidget(lbl)

        splitter = QSplitter()
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.custom_list = QListWidget()
        self.custom_list.currentTextChanged.connect(self._load_custom_file)
        lv.addWidget(self.custom_list)
        btn_row = QHBoxLayout()
        add_btn = QPushButton("新建 HTTP 规则")
        add_btn.clicked.connect(self._create_custom_http_rule)
        save_rule_btn = QPushButton("保存当前规则")
        save_rule_btn.clicked.connect(self._save_custom_file)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(save_rule_btn)
        lv.addLayout(btn_row)
        splitter.addWidget(left)

        self.custom_editor = QPlainTextEdit()
        splitter.addWidget(self.custom_editor)
        splitter.setSizes([240, 560])
        layout.addWidget(splitter, 1)

        self._refresh_custom_list()
        self.tabs.addTab(w, "源规则与自定义源")

    def _refresh_custom_list(self) -> None:
        self.custom_list.clear()
        pdir = self.library.providers_dir
        if not pdir.is_dir():
            return
        for p in sorted(pdir.glob("*.json")):
            self.custom_list.addItem(p.name)

    def _load_custom_file(self, filename: str) -> None:
        if not filename:
            return
        p = self.library.providers_dir / filename
        if p.is_file():
            self.custom_editor.setPlainText(p.read_text(encoding="utf-8"))

    def _create_custom_http_rule(self) -> None:
        name, ok = QInputDialog.getText(self, "新建自定义源", "输入源 ID（英文/下划线）:")
        if not ok or not name.strip():
            return
        pid = name.strip().lower().replace(" ", "_")
        spec = dict(EXAMPLE_CUSTOM_HTTP_PROVIDER)
        spec["id"] = pid
        spec["name"] = f"Custom: {pid}"
        path = self.library.providers_dir / f"{pid}.json"
        atomic_write_text(path, json.dumps(spec, ensure_ascii=False, indent=2) + "\n")
        self._refresh_custom_list()
        items = self.custom_list.findItems(path.name, Qt.MatchFlag.MatchExactly)
        if items:
            self.custom_list.setCurrentItem(items[0])

    def _save_custom_file(self) -> None:
        item = self.custom_list.currentItem()
        if not item:
            return
        raw = self.custom_editor.toPlainText()
        try:
            json.loads(raw)
        except json.JSONDecodeError as exc:
            QMessageBox.warning(self, "JSON 无效", f"规则文件 JSON 语法错误：\n{exc}")
            return
        path = self.library.providers_dir / item.text()
        atomic_write_text(path, raw.strip() + "\n")
        engine = ProviderEngine(self.library)
        msg = "已保存规则文件。"
        if engine.load_errors:
            msg += f"\n注意存在加载告警：{engine.load_errors}"
        QMessageBox.information(self, "已保存", msg)

    def _build_profiles_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.addItems(list(self.config.profiles.keys()))
        self.profile_combo.currentTextChanged.connect(self._load_profile_form)
        top.addWidget(QLabel("选择导出配置:"))
        top.addWidget(self.profile_combo, 1)
        new_btn = QPushButton("新建配置")
        new_btn.clicked.connect(self._new_profile)
        top.addWidget(new_btn)
        layout.addLayout(top)

        form = QFormLayout()
        self.prof_format = QComboBox()
        self.prof_format.addItems(["mp3-v0", "passthrough"])
        self.prof_loudness = QComboBox()
        self.prof_loudness.addItems(["replaygain", "bake", "none"])
        self.prof_lufs = QDoubleSpinBox()
        self.prof_lufs.setRange(-36.0, -6.0)
        self.prof_lufs.setSingleStep(0.5)
        self.prof_tp = QDoubleSpinBox()
        self.prof_tp.setRange(-6.0, 0.0)
        self.prof_tp.setSingleStep(0.5)
        self.prof_sr = QSpinBox()
        self.prof_sr.setRange(8000, 192000)
        self.prof_sr.setSingleStep(100)
        self.prof_include_comp = QCheckBox("将作曲/P主同时写入 ARTIST 以便任意播放器搜索")
        self.prof_sidecar = QCheckBox("同时导出外置同名 .lrc 文件")
        self.prof_lyr_tpl = QComboBox()
        self.prof_lyr_tpl.addItems(["bilingual_same_ts", "original_only", "bilingual_inline"])
        self.prof_fn_tpl = QLineEdit()

        form.addRow("音频格式策略:", self.prof_format)
        form.addRow("响度策略:", self.prof_loudness)
        form.addRow("目标响度 (LUFS):", self.prof_lufs)
        form.addRow("真峰值上限 (dBTP):", self.prof_tp)
        form.addRow("采样率 (Hz):", self.prof_sr)
        form.addRow("多作者搜索兜底:", self.prof_include_comp)
        form.addRow("歌词文件:", self.prof_sidecar)
        form.addRow("内嵌歌词排版:", self.prof_lyr_tpl)
        form.addRow("导出文件名模板:", self.prof_fn_tpl)
        layout.addLayout(form)

        apply_prof = QPushButton("暂存当前配置修改")
        apply_prof.clicked.connect(self._store_current_profile_form)
        layout.addWidget(apply_prof)
        layout.addStretch(1)

        if self.profile_combo.count() > 0:
            self._load_profile_form(self.profile_combo.currentText())
        self.tabs.addTab(w, "导出配置 (Profiles)")

    def _load_profile_form(self, pid: str) -> None:
        if pid not in self.config.profiles:
            return
        p = self.config.profiles[pid]
        self.prof_format.setCurrentText(p.format)
        self.prof_loudness.setCurrentText(p.loudness)
        self.prof_lufs.setValue(p.target_lufs)
        self.prof_tp.setValue(p.true_peak_db)
        self.prof_sr.setValue(p.sample_rate)
        self.prof_include_comp.setChecked(p.include_composers_in_artists)
        self.prof_sidecar.setChecked(p.write_sidecar_lrc)
        self.prof_lyr_tpl.setCurrentText(p.lyrics_template)
        self.prof_fn_tpl.setText(p.filename_template)

    def _store_current_profile_form(self) -> None:
        pid = self.profile_combo.currentText()
        if not pid:
            return
        self.config.profiles[pid] = ExportProfile(
            id=pid,
            format=self.prof_format.currentText(),  # type: ignore[arg-type]
            loudness=self.prof_loudness.currentText(),  # type: ignore[arg-type]
            target_lufs=self.prof_lufs.value(),
            true_peak_db=self.prof_tp.value(),
            sample_rate=self.prof_sr.value(),
            include_composers_in_artists=self.prof_include_comp.isChecked(),
            write_sidecar_lrc=self.prof_sidecar.isChecked(),
            lyrics_template=self.prof_lyr_tpl.currentText(),  # type: ignore[arg-type]
            filename_template=self.prof_fn_tpl.text().strip() or "{title} - {artists}",
        )

    def _new_profile(self) -> None:
        pid, ok = QInputDialog.getText(self, "新建导出配置", "输入配置 ID（例如 car-bake）:")
        if not ok or not pid.strip():
            return
        pid = pid.strip().lower().replace(" ", "-")
        if pid in self.config.profiles:
            QMessageBox.warning(self, "已存在", f"配置 {pid} 已存在")
            return
        self.config.profiles[pid] = ExportProfile(id=pid)
        self.profile_combo.addItem(pid)
        self.profile_combo.setCurrentText(pid)

    def _build_collections_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("管理分组 (Collections)：每个分组拥有独立的原件/导出目录，并可覆盖刮削策略。"))

        self.collections_table = QTableWidget(0, 5)
        self.collections_table.setHorizontalHeaderLabels(
            ["分组 ID", "显示名称", "允许自动刮削", "元数据覆盖源（可选，逗号分隔）", "歌词覆盖源（可选，逗号分隔）"]
        )
        self.collections_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for col in self.config.collections.values():
            self._append_collection_row(
                col.id,
                col.display_name,
                col.allow_auto_scrape,
                ", ".join(col.metadata_providers) if col.metadata_providers else "",
                ", ".join(col.lyrics_providers) if col.lyrics_providers else "",
            )
        layout.addWidget(self.collections_table, 1)

        btns = QHBoxLayout()
        add_btn = QPushButton("添加分组")
        add_btn.clicked.connect(lambda: self._append_collection_row("", "", True, "", ""))
        del_btn = QPushButton("删除选中分组")
        del_btn.clicked.connect(self._delete_collection_row)
        btns.addWidget(add_btn)
        btns.addWidget(del_btn)
        btns.addStretch(1)
        layout.addLayout(btns)
        self.tabs.addTab(w, "分组 (Collections)")

    def _append_collection_row(
        self,
        cid: str,
        display_name: str,
        allow_auto: bool,
        meta_provs: str,
        lyrics_provs: str,
    ) -> None:
        r = self.collections_table.rowCount()
        self.collections_table.insertRow(r)
        self.collections_table.setItem(r, 0, QTableWidgetItem(cid))
        self.collections_table.setItem(r, 1, QTableWidgetItem(display_name))
        chk_item = QTableWidgetItem("是" if allow_auto else "否")
        chk_item.setCheckState(Qt.CheckState.Checked if allow_auto else Qt.CheckState.Unchecked)
        self.collections_table.setItem(r, 2, chk_item)
        self.collections_table.setItem(r, 3, QTableWidgetItem(meta_provs))
        self.collections_table.setItem(r, 4, QTableWidgetItem(lyrics_provs))

    def _delete_collection_row(self) -> None:
        if self.collections_table.rowCount() <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个分组。")
            return
        row = self.collections_table.currentRow()
        if row >= 0:
            self.collections_table.removeRow(row)

    def _build_artists_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("全局共享作者规范词典（别名用逗号分隔，入库和智能合并时自动归并到主名）："))

        self.artists_table = QTableWidget(0, 3)
        self.artists_table.setHorizontalHeaderLabels(["规范主名 (Canonical)", "别名 / 马甲 (逗号分隔)", "MusicBrainz ID"])
        self.artists_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for entry in self.artists.artists:
            self._append_artist_row(entry.canonical, ", ".join(entry.aliases), entry.mbid or "")
        layout.addWidget(self.artists_table, 1)

        btns = QHBoxLayout()
        add_btn = QPushButton("添加一行")
        add_btn.clicked.connect(lambda: self._append_artist_row("", "", ""))
        del_btn = QPushButton("删除选中行")
        del_btn.clicked.connect(self._delete_artist_row)
        btns.addWidget(add_btn)
        btns.addWidget(del_btn)
        btns.addStretch(1)
        layout.addLayout(btns)
        self.tabs.addTab(w, "作者规范词典")

    def _append_artist_row(self, canonical: str, aliases: str, mbid: str) -> None:
        r = self.artists_table.rowCount()
        self.artists_table.insertRow(r)
        self.artists_table.setItem(r, 0, QTableWidgetItem(canonical))
        self.artists_table.setItem(r, 1, QTableWidgetItem(aliases))
        self.artists_table.setItem(r, 2, QTableWidgetItem(mbid))

    def _delete_artist_row(self) -> None:
        row = self.artists_table.currentRow()
        if row >= 0:
            self.artists_table.removeRow(row)

    def _on_save(self) -> None:
        # 1. Source rules
        try:
            fp = json.loads(self.field_priority_edit.toPlainText())
            if not isinstance(fp, dict):
                raise ValueError("field_priority must be a JSON object")
        except Exception as exc:
            QMessageBox.warning(self, "配置错误", f"按字段合并优先级 JSON 无效：\n{exc}")
            return

        self.config.source_rules.default_metadata_providers = [
            p.strip() for p in self.default_meta_edit.text().split(",") if p.strip()
        ]
        self.config.source_rules.default_lyrics_providers = [
            p.strip() for p in self.default_lyrics_edit.text().split(",") if p.strip()
        ]
        self.config.source_rules.strip_title_patterns = [
            line.strip() for line in self.strip_patterns_edit.toPlainText().splitlines() if line.strip()
        ]
        self.config.source_rules.field_priority = fp

        # 2. Collections
        new_cols: dict[str, CollectionConfig] = {}
        for r in range(self.collections_table.rowCount()):
            id_item = self.collections_table.item(r, 0)
            name_item = self.collections_table.item(r, 1)
            auto_item = self.collections_table.item(r, 2)
            mp_item = self.collections_table.item(r, 3)
            lp_item = self.collections_table.item(r, 4)
            cid = id_item.text().strip() if id_item else ""
            if not cid:
                continue
            dname = (name_item.text().strip() if name_item else "") or cid
            allow_auto = (auto_item.checkState() == Qt.CheckState.Checked) if auto_item else True
            mp_raw = (mp_item.text().strip() if mp_item else "")
            lp_raw = (lp_item.text().strip() if lp_item else "")
            new_cols[cid] = CollectionConfig(
                id=cid,
                display_name=dname,
                allow_auto_scrape=allow_auto,
                metadata_providers=[x.strip() for x in mp_raw.split(",") if x.strip()] or None,
                lyrics_providers=[x.strip() for x in lp_raw.split(",") if x.strip()] or None,
            )
        if not new_cols:
            QMessageBox.warning(self, "配置错误", "至少需要配置一个分组 (Collection)。")
            return
        self.config.collections = new_cols

        # 3. Export profile
        self._store_current_profile_form()
        self.library.save_config(self.config)

        # 4. Artist registry
        entries: list[ArtistEntry] = []
        for r in range(self.artists_table.rowCount()):
            c_item = self.artists_table.item(r, 0)
            a_item = self.artists_table.item(r, 1)
            m_item = self.artists_table.item(r, 2)
            canon = c_item.text().strip() if c_item else ""
            if not canon:
                continue
            aliases = [x.strip() for x in (a_item.text() if a_item else "").split(",") if x.strip()]
            mbid = (m_item.text().strip() if m_item else "") or None
            entries.append(ArtistEntry(canonical=canon, aliases=aliases, mbid=mbid))
        self.library.save_artists(ArtistRegistry(artists=entries))

        self.accept()
