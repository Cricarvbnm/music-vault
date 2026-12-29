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
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...sources.models import InstalledSource, SourceExecutionTrace, SourceSettingDef
from ...sources.registry import SourceRegistry
from ...sources.runner import SourceRunner
from ...storage.paths import AppSettings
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

        self.setWindowTitle("数据源管理与调试")
        self.resize(960, 640)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self._build_manage_tab()
        self._build_debug_tab()
        self._refresh_sources()

    def _build_manage_tab(self) -> None:
        tab = QWidget()
        main_l = QVBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        main_l.addWidget(splitter, 1)

        # Left panel: list + actions
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)

        self.source_list = QListWidget()
        self.source_list.currentRowChanged.connect(self._on_source_selected)
        self.source_list.itemChanged.connect(self._on_item_toggled)
        ll.addWidget(self.source_list, 1)

        row1 = QHBoxLayout()
        self.up_btn = QPushButton("上移")
        self.up_btn.clicked.connect(lambda: self._move_selected(-1))
        self.down_btn = QPushButton("下移")
        self.down_btn.clicked.connect(lambda: self._move_selected(1))
        self.remove_btn = QPushButton("移除")
        self.remove_btn.setObjectName("dangerBtn")
        self.remove_btn.clicked.connect(self._on_remove_source)
        row1.addWidget(self.up_btn)
        row1.addWidget(self.down_btn)
        row1.addStretch(1)
        row1.addWidget(self.remove_btn)
        ll.addLayout(row1)

        row2 = QHBoxLayout()
        link_btn = QPushButton("链接本地目录...")
        link_btn.clicked.connect(lambda: self._on_add_external(link_only=True))
        import_btn = QPushButton("导入源目录...")
        import_btn.clicked.connect(lambda: self._on_add_external(link_only=False))
        row2.addWidget(link_btn, 1)
        row2.addWidget(import_btn, 1)
        ll.addLayout(row2)
        splitter.addWidget(left)

        # Right panel: details + dynamic settings form
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 4, 4, 4)
        rl.setSpacing(10)

        self.detail_title = QLabel("请选择一个数据源")
        self.detail_title.setStyleSheet("font-size: 15px; font-weight: 700;")
        self.detail_meta = QLabel("")
        self.detail_meta.setObjectName("mutedText")
        self.detail_meta.setWordWrap(True)
        self.detail_desc = QLabel("")
        self.detail_desc.setWordWrap(True)
        rl.addWidget(self.detail_title)
        rl.addWidget(self.detail_meta)
        rl.addWidget(self.detail_desc)

        self.settings_container = QWidget()
        self.settings_form = QFormLayout(self.settings_container)
        self.settings_form.setContentsMargins(0, 8, 0, 0)
        self.settings_form.setSpacing(8)
        rl.addWidget(self.settings_container)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self.save_settings_btn = QPushButton("保存配置")
        self.save_settings_btn.setObjectName("primaryBtn")
        self.save_settings_btn.clicked.connect(self._on_save_settings)
        self.save_settings_btn.setEnabled(False)
        save_row.addWidget(self.save_settings_btn)
        rl.addLayout(save_row)
        rl.addStretch(1)
        splitter.addWidget(right)
        splitter.setSizes([380, 540])

        self.tabs.addTab(tab, "数据源管理")

    def _build_debug_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        form = QFormLayout()
        top_row = QHBoxLayout()
        self.dbg_source_combo = QComboBox()
        self.dbg_action_combo = QComboBox()
        self.dbg_action_combo.addItems(["searchMetadata", "getMetadataDetail", "searchLyrics", "getLyrics"])
        self.dbg_run_btn = QPushButton("运行测试")
        self.dbg_run_btn.setObjectName("primaryBtn")
        self.dbg_run_btn.clicked.connect(self._on_run_debug)
        top_row.addWidget(QLabel("源:"))
        top_row.addWidget(self.dbg_source_combo, 1)
        top_row.addWidget(QLabel("方法:"))
        top_row.addWidget(self.dbg_action_combo)
        top_row.addWidget(self.dbg_run_btn)
        form.addRow(top_row)

        self.dbg_title = QLineEdit()
        self.dbg_artist = QLineEdit()
        self.dbg_album = QLineEdit()
        self.dbg_title.setPlaceholderText("例如：Unravel")
        self.dbg_artist.setPlaceholderText("可选")
        self.dbg_album.setPlaceholderText("可选")
        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("标题:"))
        q_row.addWidget(self.dbg_title, 2)
        q_row.addWidget(QLabel("艺术家:"))
        q_row.addWidget(self.dbg_artist, 2)
        q_row.addWidget(QLabel("专辑:"))
        q_row.addWidget(self.dbg_album, 1)
        form.addRow(q_row)

        self.dbg_custom_payload = QPlainTextEdit()
        self.dbg_custom_payload.setPlaceholderText("可选：自定义 JSON payload（用于 getMetadataDetail / getLyrics；留空则使用上方搜索参数）")
        self.dbg_custom_payload.setMaximumHeight(82)
        form.addRow("自定义 JSON:", self.dbg_custom_payload)
        layout.addLayout(form)

        self.dbg_status = QLabel("就绪")
        self.dbg_status.setObjectName("mutedText")
        layout.addWidget(self.dbg_status)

        out_split = QSplitter(Qt.Orientation.Vertical)
        res_wrap = QWidget()
        res_l = QVBoxLayout(res_wrap)
        res_l.setContentsMargins(0, 0, 0, 0)
        res_l.addWidget(QLabel("返回值 JSON:"))
        self.dbg_result = QPlainTextEdit()
        self.dbg_result.setReadOnly(True)
        res_l.addWidget(self.dbg_result, 1)
        out_split.addWidget(res_wrap)

        err_wrap = QWidget()
        err_l = QVBoxLayout(err_wrap)
        err_l.setContentsMargins(0, 0, 0, 0)
        err_l.addWidget(QLabel("子进程调试日志 (stderr):"))
        self.dbg_stderr = QPlainTextEdit()
        self.dbg_stderr.setReadOnly(True)
        err_l.addWidget(self.dbg_stderr, 1)
        out_split.addWidget(err_wrap)
        out_split.setSizes([280, 120])
        layout.addWidget(out_split, 1)

        self.tabs.addTab(tab, "源测试与调试")

    # ---- Source list & settings ----
    def _refresh_sources(self, preserve_id: str | None = None) -> None:
        sources = self.registry.list_sources()
        target_id = preserve_id or self._current_source_id

        self.source_list.blockSignals(True)
        self.source_list.clear()
        sel_row = -1
        for idx, src in enumerate(sources):
            origin_tag = "[内置]" if src.builtin else ("[链接]" if src.linked else "[导入]")
            caps = ", ".join(src.manifest.capabilities)
            item = QListWidgetItem(f"{src.manifest.name}  v{src.manifest.version}  {origin_tag}\n{caps}")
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
        self.detail_title.setText("无数据源")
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
        mode = "常驻复用" if m.persistent else "单次执行"
        cmd_preview = " ".join(m.command)
        self.detail_meta.setText(
            f"ID: {m.id}  |  作者: {m.author or '—'}  |  模式: {mode}  |  限流: {m.rate_limit_ms}ms\n"
            f"目录: {src.source_dir}\n"
            f"命令: {cmd_preview}"
        )
        self.detail_desc.setText(m.description or "")
        self.remove_btn.setEnabled(not src.builtin)
        self._rebuild_settings_form(src)

    def _rebuild_settings_form(self, src: InstalledSource | None) -> None:
        while self.settings_form.rowCount() > 0:
            self.settings_form.removeRow(0)
        self._setting_widgets.clear()

        if src is None or not src.manifest.settings:
            self.save_settings_btn.setEnabled(False)
            return

        effective = self.registry.get_effective_settings(src.manifest.id)
        for sdef in src.manifest.settings:
            val = effective.get(sdef.key, sdef.default)
            widget: QWidget
            if sdef.type == "boolean":
                cb = QCheckBox(sdef.description or "")
                cb.setChecked(bool(val))
                widget = cb
            elif sdef.type == "select":
                combo = QComboBox()
                combo.addItems(sdef.options)
                cur = str(val or "")
                if cur and combo.findText(cur) < 0:
                    combo.addItem(cur)
                combo.setCurrentText(cur)
                widget = combo
            elif sdef.type == "number":
                sp = QSpinBox()
                sp.setRange(-100000, 100000)
                try:
                    sp.setValue(int(val or 0))
                except (TypeError, ValueError):
                    sp.setValue(0)
                widget = sp
            else:
                le = QLineEdit(str(val or ""))
                if sdef.is_secret:
                    le.setEchoMode(QLineEdit.EchoMode.Password)
                if sdef.description:
                    le.setPlaceholderText(sdef.description)
                widget = le
            label_text = f"{sdef.label} (本机敏感项):" if sdef.is_secret else f"{sdef.label}:"
            self.settings_form.addRow(label_text, widget)
            self._setting_widgets[sdef.key] = (sdef, widget)
        self.save_settings_btn.setEnabled(True)

    def _on_save_settings(self) -> None:
        if not self._current_source_id:
            return
        values: dict[str, Any] = {}
        for key, (sdef, widget) in self._setting_widgets.items():
            if isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                values[key] = widget.currentText()
            elif isinstance(widget, QSpinBox):
                values[key] = widget.value()
            elif isinstance(widget, QLineEdit):
                values[key] = widget.text().strip()
        self.registry.save_source_settings(self._current_source_id, values)
        QMessageBox.information(self, "已保存", "数据源配置已保存。")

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
        chosen = QFileDialog.getExistingDirectory(self, "选择包含 source.json 的源目录")
        if not chosen:
            return
        folder = Path(chosen)
        try:
            manifest = self.registry.validate_source_dir(folder)
        except Exception as exc:
            QMessageBox.warning(self, "清单校验失败", f"无法加载 source.json：\n{exc}")
            return

        action_label = "链接本地目录" if link_only else "导入源目录副本"
        cmd_str = " ".join(manifest.command)
        ans = QMessageBox.question(
            self,
            f"确认{action_label}",
            f"即将添加外部数据源：\n\n"
            f"名称：{manifest.name} ({manifest.id}) v{manifest.version}\n"
            f"能力：{', '.join(manifest.capabilities)}\n"
            f"将执行的命令：{cmd_str}\n\n"
            f"外部源以独立子进程运行，请确保你信任该目录中的脚本或程序。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            installed = self.registry.import_source_dir(folder, link_only=link_only)
        except Exception as exc:
            QMessageBox.warning(self, "添加失败", str(exc))
            return
        self._refresh_sources(preserve_id=installed.manifest.id)

    def _on_remove_source(self) -> None:
        if not self._current_source_id:
            return
        src = self.registry.get_source(self._current_source_id)
        if not src or src.builtin:
            return
        msg = (
            f"确定取消链接外部源「{src.manifest.name}」吗？（原目录不会被删除）"
            if src.linked
            else f"确定移除已导入源「{src.manifest.name}」及其配置吗？"
        )
        ans = QMessageBox.question(
            self,
            "移除数据源",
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

    # ---- Debugger ----
    def _on_run_debug(self) -> None:
        sid = str(self.dbg_source_combo.currentData() or "")
        src = self.registry.get_source(sid)
        if not src:
            return
        action = self.dbg_action_combo.currentText()
        raw_custom = self.dbg_custom_payload.toPlainText().strip()
        if raw_custom:
            try:
                payload = json.loads(raw_custom)
                if not isinstance(payload, dict):
                    raise ValueError("JSON payload 必须是一个对象 ({...})")
            except Exception as exc:
                QMessageBox.warning(self, "JSON 格式错误", str(exc))
                return
        else:
            title = self.dbg_title.text().strip()
            artist = self.dbg_artist.text().strip()
            album = self.dbg_album.text().strip()
            payload = {
                "title": title,
                "artist": artist,
                "artists": [artist] if artist else [],
                "album": album,
                "durationMs": None,
                "keyword": " ".join(p for p in (title, artist) if p).strip(),
            }

        self.dbg_run_btn.setEnabled(False)
        self.dbg_status.setText(f"正在运行 {sid} -> {action}...")
        self.dbg_result.clear()
        self.dbg_stderr.clear()
        settings = self.registry.get_effective_settings(sid)

        def _work() -> SourceExecutionTrace:
            return self.runner.invoke(src, action, payload, settings=settings)

        worker = WorkerThread(_work)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            self.dbg_run_btn.setEnabled(True)

        def _ok(trace: SourceExecutionTrace) -> None:
            _cleanup()
            if trace.ok:
                self.dbg_status.setText(f"成功 · {trace.elapsed_ms} ms")
                self.dbg_result.setPlainText(json.dumps(trace.result, ensure_ascii=False, indent=2))
            else:
                self.dbg_status.setText(f"失败 ({trace.error_code}) · {trace.elapsed_ms} ms")
                self.dbg_result.setPlainText(
                    json.dumps(
                        {"error_code": trace.error_code, "error_message": trace.error_message},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            self.dbg_stderr.setPlainText("\n".join(trace.stderr_logs))

        def _err(msg: str) -> None:
            _cleanup()
            self.dbg_status.setText("执行异常")
            self.dbg_stderr.setPlainText(msg)

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.runner.close_all()
        for w in list(self._workers):
            w.wait(1000)
        super().closeEvent(event)

    def done(self, r: int) -> None:
        self.runner.close_all()
        super().done(r)
