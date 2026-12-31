"""Source manager & debugger dialog for unified subprocess JSON Lines sources."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...i18n import t
from ...sources.models import InstalledSource, SourceExecutionTrace, SourceSettingDef
from ...sources.registry import SourceRegistry
from ...sources.runner import SourceRunner
from ...storage.paths import AppSettings
from ..icons import make_icon
from ..workers import WorkerThread


class SourceManagerDialog(QDialog):
    def __init__(
        self,
        registry: SourceRegistry,
        app_settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.registry = registry
        self.app_settings = app_settings
        self.runner = SourceRunner(proxy_url=app_settings.proxy_url)
        self._workers: list[WorkerThread] = []
        self._current_source_id: str | None = None
        self._setting_widgets: dict[str, tuple[SourceSettingDef, QWidget]] = {}

        self.setWindowTitle(t("src_mgr.title"))
        self.resize(980, 660)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self._build_manage_tab()
        self._build_debug_tab()

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton(t("common.close"))
        close_btn.setMinimumWidth(84)
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

        self._refresh_sources()

    def _build_manage_tab(self) -> None:
        tab = QWidget()
        main_l = QVBoxLayout(tab)
        main_l.setContentsMargins(0, 10, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_l.addWidget(splitter, 1)

        # Left panel: list + actions
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(8)

        self.source_list = QListWidget()
        self.source_list.setSpacing(3)
        self.source_list.currentRowChanged.connect(self._on_source_selected)
        self.source_list.itemChanged.connect(self._on_item_toggled)
        ll.addWidget(self.source_list, 1)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.up_btn = QPushButton(t("src_mgr.move_up"))
        self.up_btn.setIcon(make_icon("chevron_up", "#cbd5e1", 13))
        self.up_btn.clicked.connect(lambda: self._move_selected(-1))
        self.down_btn = QPushButton(t("src_mgr.move_down"))
        self.down_btn.setIcon(make_icon("chevron_down", "#cbd5e1", 13))
        self.down_btn.clicked.connect(lambda: self._move_selected(1))
        self.remove_btn = QPushButton(t("src_mgr.remove_btn"))
        self.remove_btn.setObjectName("dangerBtn")
        self.remove_btn.clicked.connect(self._on_remove_source)
        row1.addWidget(self.up_btn)
        row1.addWidget(self.down_btn)
        row1.addStretch(1)
        row1.addWidget(self.remove_btn)
        ll.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        link_btn = QPushButton(t("src_mgr.link_local"))
        link_btn.clicked.connect(lambda: self._on_add_external(link_only=True))
        import_btn = QPushButton(t("src_mgr.import_dir"))
        import_btn.clicked.connect(lambda: self._on_add_external(link_only=False))
        row2.addWidget(link_btn, 1)
        row2.addWidget(import_btn, 1)
        ll.addLayout(row2)
        splitter.addWidget(left)

        # Right panel: detail card + dynamic settings + pinned save bar
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        detail_body = QWidget()
        dbl = QVBoxLayout(detail_body)
        dbl.setContentsMargins(0, 0, 4, 0)
        dbl.setSpacing(10)

        info_card = QWidget()
        info_card.setObjectName("panelCard")
        il = QVBoxLayout(info_card)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(6)

        hdr_row = QHBoxLayout()
        self.detail_title = QLabel(t("src_mgr.select_source_prompt"))
        self.detail_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f4f7fc;")
        self.detail_origin_pill = QLabel("")
        self.detail_origin_pill.setObjectName("techPill")
        self.detail_origin_pill.setVisible(False)
        hdr_row.addWidget(self.detail_title)
        hdr_row.addStretch(1)
        hdr_row.addWidget(self.detail_origin_pill)
        il.addLayout(hdr_row)

        self.detail_desc = QLabel("")
        self.detail_desc.setWordWrap(True)
        self.detail_desc.setStyleSheet("color: #c5cde0; font-size: 13px;")
        il.addWidget(self.detail_desc)

        self.detail_meta = QLabel("")
        self.detail_meta.setObjectName("monoText")
        self.detail_meta.setWordWrap(True)
        self.detail_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        il.addWidget(self.detail_meta)
        dbl.addWidget(info_card)

        self.settings_card = QWidget()
        self.settings_card.setObjectName("panelCard")
        sc_l = QVBoxLayout(self.settings_card)
        sc_l.setContentsMargins(14, 12, 14, 12)
        sc_l.setSpacing(8)
        sc_hdr = QLabel(t("src_mgr.settings_card_title"))
        sc_hdr.setObjectName("cardTitle")
        sc_l.addWidget(sc_hdr)

        self.settings_container = QWidget()
        self.settings_form = QFormLayout(self.settings_container)
        self.settings_form.setContentsMargins(0, 0, 0, 0)
        self.settings_form.setSpacing(8)
        sc_l.addWidget(self.settings_container)
        dbl.addWidget(self.settings_card)
        dbl.addStretch(1)

        scroll.setWidget(detail_body)
        rl.addWidget(scroll, 1)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.save_settings_btn = QPushButton(t("src_mgr.save_settings_btn"))
        self.save_settings_btn.setObjectName("primaryBtn")
        self.save_settings_btn.setIcon(make_icon("save", "#ffffff", 13))
        self.save_settings_btn.clicked.connect(self._on_save_settings)
        self.save_settings_btn.setEnabled(False)
        save_row.addWidget(self.save_settings_btn)
        rl.addLayout(save_row)

        splitter.addWidget(right)
        splitter.setSizes([360, 580])
        self.tabs.addTab(tab, t("src_mgr.tab.manage"))

    def _build_debug_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(10)

        ctrl_card = QWidget()
        ctrl_card.setObjectName("panelCard")
        cl = QVBoxLayout(ctrl_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.dbg_source_combo = QComboBox()
        self.dbg_action_combo = QComboBox()
        self.dbg_action_combo.addItems(["searchMetadata", "getMetadataDetail", "searchLyrics", "getLyrics"])
        self.dbg_run_btn = QPushButton(t("src_mgr.dbg.run_btn"))
        self.dbg_run_btn.setObjectName("primaryBtn")
        self.dbg_run_btn.setIcon(make_icon("sparkles", "#ffffff", 13))
        self.dbg_run_btn.clicked.connect(self._on_run_debug)
        top_row.addWidget(QLabel(t("src_mgr.dbg.source_label")))
        top_row.addWidget(self.dbg_source_combo, 1)
        top_row.addWidget(QLabel(t("src_mgr.dbg.action_label")))
        top_row.addWidget(self.dbg_action_combo)
        top_row.addWidget(self.dbg_run_btn)
        cl.addLayout(top_row)

        self.dbg_title = QLineEdit()
        self.dbg_artist = QLineEdit()
        self.dbg_album = QLineEdit()
        self.dbg_title.setPlaceholderText(t("src_mgr.dbg.title_placeholder"))
        self.dbg_artist.setPlaceholderText(t("scrape.optional_placeholder"))
        self.dbg_album.setPlaceholderText(t("scrape.optional_placeholder"))
        q_row = QHBoxLayout()
        q_row.setSpacing(8)
        q_row.addWidget(QLabel(t("panel.field.title")))
        q_row.addWidget(self.dbg_title, 2)
        q_row.addWidget(QLabel(t("panel.field.artists")))
        q_row.addWidget(self.dbg_artist, 2)
        q_row.addWidget(QLabel(t("panel.field.album")))
        q_row.addWidget(self.dbg_album, 1)
        cl.addLayout(q_row)

        cust_lbl = QLabel(t("src_mgr.dbg.custom_payload_label"))
        cust_lbl.setObjectName("mutedText")
        cl.addWidget(cust_lbl)
        self.dbg_custom_payload = QPlainTextEdit()
        self.dbg_custom_payload.setObjectName("monoEdit")
        self.dbg_custom_payload.setPlaceholderText(t("src_mgr.dbg.custom_payload_placeholder"))
        self.dbg_custom_payload.setMaximumHeight(76)
        cl.addWidget(self.dbg_custom_payload)
        layout.addWidget(ctrl_card)

        status_row = QHBoxLayout()
        self.dbg_status = QLabel(t("main.status.ready"))
        self.dbg_status.setObjectName("techPill")
        status_row.addWidget(self.dbg_status)
        status_row.addStretch(1)
        layout.addLayout(status_row)

        out_split = QSplitter(Qt.Orientation.Vertical)
        res_wrap = QWidget()
        res_l = QVBoxLayout(res_wrap)
        res_l.setContentsMargins(0, 0, 0, 4)
        res_l.setSpacing(4)
        r_lbl = QLabel(t("src_mgr.dbg.result_json"))
        r_lbl.setObjectName("cardTitle")
        res_l.addWidget(r_lbl)
        self.dbg_result = QPlainTextEdit()
        self.dbg_result.setObjectName("monoEdit")
        self.dbg_result.setReadOnly(True)
        res_l.addWidget(self.dbg_result, 1)
        out_split.addWidget(res_wrap)

        err_wrap = QWidget()
        err_l = QVBoxLayout(err_wrap)
        err_l.setContentsMargins(0, 4, 0, 0)
        err_l.setSpacing(4)
        e_lbl = QLabel(t("src_mgr.dbg.stderr_label"))
        e_lbl.setObjectName("cardTitle")
        err_l.addWidget(e_lbl)
        self.dbg_stderr = QPlainTextEdit()
        self.dbg_stderr.setObjectName("monoEdit")
        self.dbg_stderr.setReadOnly(True)
        err_l.addWidget(self.dbg_stderr, 1)
        out_split.addWidget(err_wrap)
        out_split.setSizes([250, 120])
        layout.addWidget(out_split, 1)

        self.tabs.addTab(tab, t("src_mgr.tab.debug"))

    # ---- Source list & settings ----
    def _refresh_sources(self, preserve_id: str | None = None) -> None:
        sources = self.registry.list_sources()
        target_id = preserve_id or self._current_source_id

        self.source_list.blockSignals(True)
        self.source_list.clear()
        sel_row = -1
        for idx, src in enumerate(sources):
            origin_tag = (
                t("src_mgr.origin_builtin")
                if src.builtin
                else (t("src_mgr.origin_linked") if src.linked else t("src_mgr.origin_imported"))
            )
            caps = " / ".join(src.manifest.capabilities)
            item = QListWidgetItem(f"{src.manifest.name}  v{src.manifest.version}\n{origin_tag} · {caps}")
            item.setData(Qt.ItemDataRole.UserRole, src.manifest.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if src.enabled else Qt.CheckState.Unchecked)
            self.source_list.addItem(item)
            if target_id and src.manifest.id == target_id:
                sel_row = idx
        if sel_row < 0 and sources:
            sel_row = 0
        if sel_row >= 0:
            self.source_list.setCurrentRow(sel_row)
        self.source_list.blockSignals(False)

        self.dbg_source_combo.clear()
        for src in sources:
            self.dbg_source_combo.addItem(f"{src.manifest.name} ({src.manifest.id})", src.manifest.id)

        if sel_row >= 0:
            self._on_source_selected(sel_row)
        else:
            self._clear_detail()

    def _clear_detail(self) -> None:
        self._current_source_id = None
        self.detail_title.setText(t("src_mgr.no_sources"))
        self.detail_origin_pill.setVisible(False)
        self.detail_meta.setText("")
        self.detail_desc.setText("")
        self.save_settings_btn.setEnabled(False)
        self.remove_btn.setEnabled(False)
        self._rebuild_settings_form(None)

    def _on_source_selected(self, row: int) -> None:
        item = self.source_list.item(row)
        if not item:
            self._clear_detail()
            return
        sid = str(item.data(Qt.ItemDataRole.UserRole))
        src = self.registry.get_source(sid)
        if not src:
            self._clear_detail()
            return
        self._current_source_id = sid
        m = src.manifest
        self.detail_title.setText(f"{m.name}  v{m.version}")
        origin_tag = (
            t("src_mgr.origin_builtin_long")
            if src.builtin
            else (t("src_mgr.origin_linked_long") if src.linked else t("src_mgr.origin_imported_long"))
        )
        self.detail_origin_pill.setText(origin_tag)
        self.detail_origin_pill.setVisible(True)
        mode = t("src_mgr.mode_persistent") if m.persistent else t("src_mgr.mode_oneshot")
        cmd_preview = " ".join(m.command)
        self.detail_meta.setText(
            t(
                "src_mgr.meta_summary",
                source_id=m.id,
                author=m.author or "—",
                mode=mode,
                rate_limit_ms=m.rate_limit_ms,
                source_dir=src.source_dir,
                command=cmd_preview,
            )
        )
        self.detail_desc.setText(m.description or "")
        self.detail_desc.setVisible(bool(m.description))
        self.remove_btn.setEnabled(not src.builtin)
        self._rebuild_settings_form(src)

    @staticmethod
    def _build_setting_widget(sdef: SourceSettingDef, val: Any) -> QWidget:
        if sdef.type == "boolean":
            cb = QCheckBox(sdef.description or "")
            cb.setChecked(bool(val))
            return cb
        if sdef.type == "select":
            combo = QComboBox()
            combo.addItems(sdef.options)
            cur = str(val or "")
            if cur and combo.findText(cur) < 0:
                combo.addItem(cur)
            combo.setCurrentText(cur)
            return combo
        if sdef.type == "number":
            sp = QSpinBox()
            sp.setRange(-100000, 100000)
            try:
                sp.setValue(int(val or 0))
            except (TypeError, ValueError):
                sp.setValue(0)
            return sp
        le = QLineEdit(str(val or ""))
        if sdef.is_secret:
            le.setEchoMode(QLineEdit.EchoMode.Password)
        if sdef.description:
            le.setPlaceholderText(sdef.description)
        return le

    def _rebuild_settings_form(self, src: InstalledSource | None) -> None:
        while self.settings_form.rowCount() > 0:
            self.settings_form.removeRow(0)
        self._setting_widgets.clear()

        if src is None or not src.manifest.settings:
            self.settings_card.setVisible(False)
            self.save_settings_btn.setEnabled(False)
            return

        self.settings_card.setVisible(True)
        effective = self.registry.get_effective_settings(src.manifest.id)
        for sdef in src.manifest.settings:
            widget = self._build_setting_widget(sdef, effective.get(sdef.key, sdef.default))
            label_text = t("src_mgr.secret_label", label=sdef.label) if sdef.is_secret else sdef.label
            self.settings_form.addRow(label_text, widget)
            self._setting_widgets[sdef.key] = (sdef, widget)
        self.save_settings_btn.setEnabled(True)

    def _on_save_settings(self) -> None:
        if not self._current_source_id:
            return
        values: dict[str, Any] = {}
        for key, (_sdef, widget) in self._setting_widgets.items():
            if isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                values[key] = widget.currentText()
            elif isinstance(widget, QSpinBox):
                values[key] = widget.value()
            elif isinstance(widget, QLineEdit):
                values[key] = widget.text().strip()
        self.registry.save_source_settings(self._current_source_id, values)
        QMessageBox.information(self, t("src_mgr.saved_title"), t("src_mgr.saved_body"))

    def _on_item_toggled(self, item: QListWidgetItem) -> None:
        sid = item.data(Qt.ItemDataRole.UserRole)
        if not sid:
            return
        self.registry.set_enabled(str(sid), item.checkState() == Qt.CheckState.Checked)

    def _move_selected(self, delta: int) -> None:
        if not self._current_source_id:
            return
        self.registry.move_priority(self._current_source_id, delta)
        self._refresh_sources(preserve_id=self._current_source_id)

    def _on_add_external(self, link_only: bool) -> None:
        chosen = QFileDialog.getExistingDirectory(self, t("src_mgr.pick_source_dir"))
        if not chosen:
            return
        folder = Path(chosen)
        try:
            manifest = self.registry.validate_source_dir(folder)
        except Exception as exc:
            QMessageBox.warning(
                self,
                t("src_mgr.manifest_invalid_title"),
                t("src_mgr.manifest_invalid_body", error=exc),
            )
            return

        action_label = t("src_mgr.action_link") if link_only else t("src_mgr.action_import")
        cmd_str = " ".join(manifest.command)
        ans = QMessageBox.question(
            self,
            t("src_mgr.confirm_add_title", action=action_label),
            t(
                "src_mgr.confirm_add_body",
                name=manifest.name,
                source_id=manifest.id,
                version=manifest.version,
                capabilities=", ".join(manifest.capabilities),
                command=cmd_str,
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            installed = self.registry.import_source_dir(folder, link_only=link_only)
        except Exception as exc:
            QMessageBox.warning(self, t("src_mgr.add_failed_title"), str(exc))
            return
        self._refresh_sources(preserve_id=installed.manifest.id)

    def _on_remove_source(self) -> None:
        if not self._current_source_id:
            return
        src = self.registry.get_source(self._current_source_id)
        if not src or src.builtin:
            return
        msg = (
            t("src_mgr.unlink_body", name=src.manifest.name)
            if src.linked
            else t("src_mgr.remove_body", name=src.manifest.name)
        )
        ans = QMessageBox.question(
            self,
            t("src_mgr.remove_title"),
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.runner.close_source(src.manifest.id)
        self.registry.remove_source(src.manifest.id)
        self._current_source_id = None
        self._refresh_sources()

    def _set_dbg_status(self, text: str, obj_name: str = "techPill") -> None:
        self.dbg_status.setText(text)
        self.dbg_status.setObjectName(obj_name)
        self.dbg_status.style().unpolish(self.dbg_status)
        self.dbg_status.style().polish(self.dbg_status)

    # ---- Debugger ----
    def _build_debug_payload(self) -> dict[str, Any] | None:
        raw_custom = self.dbg_custom_payload.toPlainText().strip()
        if raw_custom:
            try:
                payload = json.loads(raw_custom)
                if not isinstance(payload, dict):
                    raise ValueError(t("src_mgr.dbg.payload_must_be_object"))
                return payload
            except Exception as exc:
                QMessageBox.warning(self, t("src_mgr.dbg.json_error_title"), str(exc))
                return None

        title = self.dbg_title.text().strip()
        artist = self.dbg_artist.text().strip()
        album = self.dbg_album.text().strip()
        return {
            "title": title,
            "artist": artist,
            "artists": [artist] if artist else [],
            "album": album,
            "durationMs": None,
            "keyword": " ".join(p for p in (title, artist) if p).strip(),
        }

    def _finish_debug_worker(self, worker: WorkerThread) -> None:
        if worker in self._workers:
            self._workers.remove(worker)
        self.dbg_run_btn.setEnabled(True)

    def _render_debug_trace(self, worker: WorkerThread, trace: SourceExecutionTrace) -> None:
        self._finish_debug_worker(worker)
        if trace.ok:
            self._set_dbg_status(t("src_mgr.dbg.ok", elapsed_ms=trace.elapsed_ms), "statusOkPill")
            self.dbg_result.setPlainText(json.dumps(trace.result, ensure_ascii=False, indent=2))
        else:
            self._set_dbg_status(
                t(
                    "src_mgr.dbg.failed",
                    code=trace.error_code,
                    elapsed_ms=trace.elapsed_ms,
                ),
                "statusErrPill",
            )
            self.dbg_result.setPlainText(
                json.dumps(
                    {"error_code": trace.error_code, "error_message": trace.error_message},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        self.dbg_stderr.setPlainText("\n".join(trace.stderr_logs))

    def _render_debug_error(self, worker: WorkerThread, msg: str) -> None:
        self._finish_debug_worker(worker)
        self._set_dbg_status(t("src_mgr.dbg.exception"), "statusErrPill")
        self.dbg_stderr.setPlainText(msg)

    def _on_run_debug(self) -> None:
        sid = str(self.dbg_source_combo.currentData() or "")
        src = self.registry.get_source(sid)
        if not src:
            return
        payload = self._build_debug_payload()
        if payload is None:
            return

        action = self.dbg_action_combo.currentText()
        self.dbg_run_btn.setEnabled(False)
        self._set_dbg_status(t("src_mgr.dbg.running", source_id=sid, action=action), "statusWarnPill")
        self.dbg_result.clear()
        self.dbg_stderr.clear()
        settings = self.registry.get_effective_settings(sid)

        worker = WorkerThread(lambda: self.runner.invoke(src, action, payload, settings=settings))
        self._workers.append(worker)
        worker.finished_ok.connect(lambda trace: self._render_debug_trace(worker, trace))
        worker.failed.connect(lambda msg: self._render_debug_error(worker, msg))
        worker.start()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.runner.close_all()
        for w in list(self._workers):
            w.wait(1000)
        super().closeEvent(event)

    def done(self, r: int) -> None:
        self.runner.close_all()
        super().done(r)
