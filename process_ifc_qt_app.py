#!/usr/bin/env python3
"""
Qt front-end for the IFC post-processing pipeline.
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEngineView = None

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEnginePage = None
    QWebEngineSettings = None

try:
    from PySide6.QtWebChannel import QWebChannel
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebChannel = None

from ifc_structure_index import IfcStructureIndex
from ifc_visibility import (  # noqa: F401 (re-exported via process_ifc_qt.py's `import *`; used as process_ifc_qt.<name> in tests/test_structure_assemblies.py)
    collect_structure_selection_ids,
    resolve_visibility_target_ids,
)
from main_window_excel_mixin import MainWindowExcelMixin
from main_window_spatial_mixin import MainWindowSpatialMixin
from main_window_steps_mixin import MainWindowStepsMixin
from main_window_visible_psets_mixin import MainWindowVisiblePsetsMixin
from process_ifc import NON_ELEMENT
from process_ifc_ui import APP_NAME, OUTPUT_DIR, ROOT, SOURCE_DIR
from qt_workers import ProcessingWorker, StructureIndexWorker
from viewer_ipc import NativeViewerController
from viewer_panel_bridge_mixin import ViewerPanelBridgeMixin
from viewer_panel_details_mixin import ViewerPanelDetailsMixin
from viewer_panel_selection_mixin import ViewerPanelSelectionMixin
from viewer_panel_tree_mixin import ViewerPanelTreeMixin
from viewer_web import ViewerBridge, ViewerWebPage
from workspace_server import WORKSPACE_SERVER

ASSETS_DIR = ROOT / "assets"
APP_ICON_PNG = ASSETS_DIR / "app_icon.png"
APP_ICON_ICO = ASSETS_DIR / "app_icon.ico"
THATOPEN_COMPONENTS_CDN = "https://unpkg.com/@thatopen/components@3.4.0/dist/index.mjs"
THATOPEN_FRAGMENTS_CDN = "https://unpkg.com/@thatopen/fragments@3.4.5/dist/index.mjs"
WEB_IFC_WASM_CDN = "https://unpkg.com/web-ifc@0.0.77/"


def format_native_snapshot_summary(payload: dict[str, object]) -> str:
    source = str(payload.get("source") or "model")
    entity_count = payload.get("entity_count") or 0
    element_count = payload.get("element_count") or 0
    parts: list[str] = []
    cache_hit = payload.get("cache_hit")
    if isinstance(cache_hit, bool):
        parts.append("cache hit" if cache_hit else "cache miss")
    elapsed_ms = payload.get("elapsed_ms")
    if isinstance(elapsed_ms, (int, float)):
        parts.append(f"{float(elapsed_ms):.0f} ms")
    memory_mb = payload.get("process_rss_mb")
    if isinstance(memory_mb, (int, float)):
        parts.append(f"rss {float(memory_mb):.1f} MB")
    cache_bytes = payload.get("cache_bytes")
    if isinstance(cache_bytes, (int, float)):
        parts.append(f"cache {float(cache_bytes) / 1_048_576.0:.1f} MB")
    suffix = f" ({', '.join(parts)})" if parts else ""
    return f"Native viewer ready for {source}. Snapshot nodes: {entity_count}, elements: {element_count}.{suffix}"


QSS = """
QMainWindow, QWidget {
    background: #f6f8fb;
    color: #0f172a;
    font-family: "Segoe UI";
    font-size: 12px;
}

QFrame#Header {
    background: #0f172a;
    border-bottom: 1px solid #1e293b;
}

QFrame#Header QLabel {
    background: transparent;
}

QLabel#HeaderTitle {
    color: white;
    font-size: 14px;
    font-weight: 700;
}

QLabel#HeaderBadge {
    color: #d7e3f1;
    background: #1f3344;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
}

QGroupBox {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    margin-top: 8px;
    background: white;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
}

QGroupBox:disabled {
    background: #f8fafc;
    border: 1px dashed #cbd5e1;
}

QGroupBox[activeState="enabled"] {
    border-color: #cbd5e1;
}

QGroupBox[activeState="disabled"] {
    background: #f8fafc;
    border: 1px dashed #cbd5e1;
}

QGroupBox:disabled::title {
    color: #94a3b8;
}

QGroupBox[activeState="disabled"]::title {
    color: #64748b;
}

QGroupBox:disabled QLabel#SectionNote {
    color: #94a3b8;
}

QFrame#SectionCard {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
}

QLabel#SectionTitle {
    color: #0f172a;
    font-weight: 700;
}

QLabel#SectionNote {
    color: #94a3b8;
    font-size: 11px;
    font-weight: 500;
}

QLabel#SectionStatusBadge {
    border: 1px solid transparent;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}

QLabel#SectionStatusBadge[state="enabled"] {
    color: #166534;
    background: #dcfce7;
    border-color: #86efac;
}

QLabel#SectionStatusBadge[state="disabled"] {
    color: #475569;
    background: #e2e8f0;
    border-color: #cbd5e1;
}

QLabel#SectionCounter {
    color: #64748b;
    font-size: 11px;
    font-weight: 600;
}

QLabel#SectionCounter:disabled,
QLabel#SectionStatusBadge:disabled {
    color: inherit;
}

QFrame#SectionAccent {
    background: #cbd5e1;
    border-radius: 2px;
}

QFrame#SectionAccent[state="enabled"] {
    background: #2563eb;
}

QFrame#SectionAccent[state="disabled"] {
    background: #cbd5e1;
}

QLineEdit, QComboBox {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 28px;
}

QComboBox::drop-down {
    border: 0;
    width: 24px;
}

QPushButton, QToolButton {
    background: white;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 6px 12px;
    color: #475569;
}

QPushButton:hover, QToolButton:hover {
    background: #eef4ff;
    border-color: #93c5fd;
    color: #0f172a;
}

QPushButton[role="primary"] {
    background: #059669;
    border-color: #059669;
    color: white;
    font-weight: 700;
}

QPushButton[role="primary"]:hover {
    background: #047857;
    border-color: #047857;
    color: white;
}

QPushButton:disabled, QToolButton:disabled {
    color: #94a3b8;
    background: #f8fafc;
}

QPushButton[role="primary"]:disabled {
    background: #d1d5db;
    border-color: #cbd5e1;
    color: #94a3b8;
}

QPushButton[role="primary"][kind="run"]:disabled {
    background: #e5e7eb;
    border-color: #cbd5e1;
    color: #94a3b8;
}

QPushButton[role="primary"][kind="run"]:enabled {
    background: #059669;
    border-color: #059669;
    color: white;
}

QToolButton[disclosure="true"] {
    border: none;
    background: transparent;
    padding: 0;
    margin: 0;
    min-width: 16px;
    min-height: 16px;
    color: #64748b;
    font-size: 14px;
    font-weight: 700;
}

QToolButton[disclosure="true"]:hover {
    background: transparent;
    color: #0f172a;
}

QTabWidget::pane {
    border: 1px solid #e2e8f0;
    border-top: 0;
    background: white;
}

QTabBar::tab {
    background: white;
    border: 1px solid #e2e8f0;
    border-bottom: 0;
    padding: 7px 14px;
    margin-right: 4px;
    color: #64748b;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}

QTabBar::tab:selected {
    color: white;
    background: #13202c;
    border-color: #13202c;
    font-weight: 700;
    padding-bottom: 8px;
}

QTabBar::tab:hover:!selected {
    background: #f8fafc;
}

QSplitter::handle:vertical {
    background: #dbe4f0;
    height: 10px;
    margin: 3px 0;
    border-radius: 4px;
}

QSplitter::handle:vertical:hover {
    background: #94a3b8;
}

QSplitter::handle:horizontal {
    background: transparent;
    width: 6px;
    margin: 0 2px;
}

QSplitter::handle:horizontal:hover {
    background: #cbd5e1;
    width: 8px;
}

QScrollArea {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
}

QScrollBar:vertical {
    background: transparent;
    width: 12px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #cbd5e1;
    border-radius: 5px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background: #94a3b8;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
    width: 0;
    background: transparent;
    border: none;
}

QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical {
    background: transparent;
}

QTreeWidget {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
    alternate-background-color: #f8fafc;
}

QTreeWidget::item {
    height: 22px;
}

QTreeWidget::item:hover {
    background: #e0f2fe;
}

QTreeWidget::item:selected {
    background: #bfdbfe;
    color: #0f172a;
}

QTreeWidget::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
}

QTreeWidget::indicator:checked {
    border-color: #18a84a;
    background: #18a84a;
}

QTreeWidget::indicator:indeterminate {
    border-color: #3b82f6;
    background: #dbeafe;
}

QHeaderView::section {
    background: #f8fafc;
    color: #64748b;
    padding: 6px 8px;
    border: 0;
    border-bottom: 1px solid #e2e8f0;
    font-weight: 700;
}

QTextEdit {
    background: #0f172a;
    color: #94a3b8;
    border: 1px solid #1e293b;
    border-radius: 10px;
    font-family: Consolas;
    font-size: 10pt;
}

QProgressBar {
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    background: #f1f5f9;
    text-align: center;
    color: #475569;
    font-weight: 700;
    height: 20px;
}

QProgressBar::chunk {
    background: #18a84a;
    border-radius: 3px;
}

QCheckBox {
    spacing: 8px;
}

QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
}

QCheckBox::indicator:checked {
    border-color: #18a84a;
    background: #18a84a;
}

QCheckBox::indicator:checked {
    image: none;
}

QWidget#StepRow {
    background: white;
    border-bottom: 1px solid #e2e8f0;
}

QWidget#StepRow:hover {
    background: #f8fafc;
}

QWidget#StepRow:disabled {
    background: #f8fafc;
    color: #94a3b8;
}

QWidget#StepRow:disabled QLabel {
    color: #94a3b8;
}

QWidget#StepRow:disabled QToolButton,
QWidget#StepRow:disabled QCheckBox {
    color: #94a3b8;
}

QWidget#StepRow:enabled QLabel {
    color: #0f172a;
}

QWidget#StepRow:enabled QToolButton,
QWidget#StepRow:enabled QCheckBox {
    color: #0f172a;
}

QWidget#StepRow[linkedSection="true"] {
    background: #f8fafc;
    border-left: 3px solid #0f172a;
}

QWidget#StepRow[linkedSection="true"] QLabel {
    color: #0f172a;
}

QWidget#StepRow[linkedSection="true"] QToolButton {
    background: #eff6ff;
}
"""







class IfcViewerPanel(
    ViewerPanelDetailsMixin,
    ViewerPanelTreeMixin,
    ViewerPanelBridgeMixin,
    ViewerPanelSelectionMixin,
    QWidget,
):
    """Embedded viewer shell for IFC preview and That Open / Fragments integration."""

    def __init__(
        self,
        source_getter: Callable[[], str],
        output_getter: Callable[[], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._source_getter = source_getter
        self._output_getter = output_getter
        self._current_mode = "source"
        self._current_path = ""
        self._web_channel: QWebChannel | None = None
        self._viewer_bridge: ViewerBridge | None = None
        self._selected_element_payload: dict[str, object] = {}
        self._structure_index: IfcStructureIndex | None = None
        self._structure_item_by_entity: dict[int, QTreeWidgetItem] = {}
        self._selected_structure_item: QTreeWidgetItem | None = None
        self._current_structure_entity: int | None = None
        self._current_selection_ids: list[int] = []
        self._last_viewer_sync_entity: int | None = None
        self._last_viewer_sync_ids: list[int] = []
        self._selection_expansion_cache: dict[tuple[int, str], list[int]] = {}
        self._multi_selected_entity_ids: list[int] = []
        self._multi_selected_items: list[QTreeWidgetItem] = []
        self._selection_anchor_item: QTreeWidgetItem | None = None
        self._viewer_selection_echo_ids: set[int] = set()
        self._viewer_selection_echo_until = 0.0
        self._checked_structure_ids: list[int] = []
        self._selection_mode = "element"
        self._viewer_model_id: str | None = None
        self._structure_tree_updating = False
        self._structure_selection_sync_timer = QTimer(self)
        self._structure_selection_sync_timer.setSingleShot(True)
        self._structure_selection_sync_timer.timeout.connect(self._flush_pending_structure_selection_sync)
        self._pending_structure_selection_sync: tuple[int, bool, list[int] | None, bool] | None = None
        self._pending_structure_selection_focus = False
        self._structure_worker_thread: QThread | None = None
        self._structure_worker: StructureIndexWorker | None = None
        self._structure_load_path: Path | None = None
        self._pending_structure_path: Path | None = None
        self._structure_load_token = 0
        self._preview_loaded_key: tuple[object, ...] | None = None
        self._pending_preview_key: tuple[object, ...] | None = None
        self._viewer_page_loaded = False
        self._viewer_sanity_retry_key: tuple[object, ...] | None = None
        self._refresh_preview_force = False
        self._native_launch_requested = False
        self._refresh_preview_timer = QTimer(self)
        self._refresh_preview_timer.setSingleShot(True)
        self._refresh_preview_timer.timeout.connect(self.refresh_preview)
        self.viewer_mode_combo: QComboBox | None = None
        self.viewer_controls_body: QWidget | None = None
        self.viewer_controls_toggle: QToolButton | None = None
        self.selection_mode_button: QToolButton | None = None
        self.visibility_hide_button: QPushButton | None = None
        self.visibility_isolate_button: QPushButton | None = None
        self.visibility_show_all_button: QPushButton | None = None
        self.structure_body: QWidget | None = None
        self.structure_toggle: QToolButton | None = None
        self.structure_tree_panel: QWidget | None = None
        self.structure_splitter: QSplitter | None = None
        self._structure_splitter_saved_sizes: list[int] | None = None
        self.native_viewer_controller = NativeViewerController(self)
        self.native_viewer_controller.statusChanged.connect(self._on_native_viewer_status_changed)
        self.native_viewer_controller.messageReceived.connect(self._on_native_viewer_message)
        self.native_viewer_controller.failed.connect(self._on_native_viewer_failed)
        self._build_ui()
        self._install_bridge()
        self.refresh_preview()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.viewer_splitter = QSplitter(Qt.Horizontal)
        self.viewer_splitter.setChildrenCollapsible(False)

        left = QFrame()
        left.setObjectName("SectionCard")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_layout.setSpacing(10)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        title = QLabel("Native Viewer")
        title.setObjectName("SectionTitle")
        badge = QLabel("single viewer")
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "enabled")
        self.viewer_controls_toggle = QToolButton()
        self.viewer_controls_toggle.setProperty("disclosure", True)
        self.viewer_controls_toggle.setText("▸")
        self.viewer_controls_toggle.setToolTip("Expand viewer controls")
        self.viewer_controls_toggle.setCursor(Qt.PointingHandCursor)
        self.viewer_controls_toggle.clicked.connect(self.toggle_viewer_controls)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(badge)
        header_layout.addWidget(self.viewer_controls_toggle)
        left_layout.addWidget(header)

        self.viewer_controls_body = QWidget()
        body_layout = QVBoxLayout(self.viewer_controls_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        note = QLabel(
            "Choose an IFC model and open the Native Viewer when you are ready. "
            "Selecting a file does not start geometry loading automatically."
        )
        note.setObjectName("SectionNote")
        note.setWordWrap(True)
        body_layout.addWidget(note)

        form = QWidget()
        form_layout = QGridLayout(form)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setHorizontalSpacing(8)
        form_layout.setVerticalSpacing(6)

        self.model_combo = QComboBox()
        self.model_combo.addItems(["Source IFC", "Output IFC"])
        self.model_combo.currentIndexChanged.connect(lambda _index: self.request_refresh_preview())
        form_layout.addWidget(QLabel("Model"), 0, 0)
        form_layout.addWidget(self.model_combo, 0, 1)

        self.load_button = QPushButton("Open Native Viewer")
        self.load_button.setProperty("accent", True)
        self.load_button.clicked.connect(self._launch_selected_native_viewer)
        form_layout.addWidget(QLabel("Action"), 1, 0)
        form_layout.addWidget(self.load_button, 1, 1)

        self.reload_button = QPushButton("Reload in Native Viewer")
        self.reload_button.clicked.connect(self._launch_selected_native_viewer)
        form_layout.addWidget(QLabel(""), 2, 0)
        form_layout.addWidget(self.reload_button, 2, 1)

        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(self._launch_selected_native_viewer)
        self.retry_button.setVisible(False)
        form_layout.addWidget(QLabel(""), 3, 0)
        form_layout.addWidget(self.retry_button, 3, 1)

        self.current_path_edit = QLineEdit()
        self.current_path_edit.setReadOnly(True)
        self.current_path_edit.setPlaceholderText("Selected IFC path")
        form_layout.addWidget(QLabel("Path"), 4, 0)
        form_layout.addWidget(self.current_path_edit, 4, 1)

        self.model_info_label = QLabel("Choose Source IFC or Output IFC to preview details here.")
        self.model_info_label.setWordWrap(True)
        self.model_info_label.setStyleSheet("color: #475569; line-height: 1.4;")
        form_layout.addWidget(QLabel("Info"), 5, 0, Qt.AlignTop)
        form_layout.addWidget(self.model_info_label, 5, 1)

        self.viewer_progress = QProgressBar()
        self.viewer_progress.setRange(0, 100)
        self.viewer_progress.setValue(0)
        self.viewer_progress.setFormat("%p%")
        self.viewer_progress.setVisible(False)
        form_layout.addWidget(QLabel("Progress"), 6, 0)
        form_layout.addWidget(self.viewer_progress, 6, 1)

        self.grid_visibility_checkbox = QCheckBox("Show grid")
        self.grid_visibility_checkbox.setChecked(False)
        self.grid_visibility_checkbox.toggled.connect(self.toggle_grid_visibility)
        self.grid_visibility_checkbox.setVisible(False)

        form_layout.setColumnStretch(1, 1)
        body_layout.addWidget(form)
        self.viewer_controls_body.setVisible(True)
        self.viewer_controls_toggle.setText("-")
        self.viewer_controls_toggle.setToolTip("Collapse viewer controls")
        left_layout.addWidget(self.viewer_controls_body)

        left_layout.addStretch(1)

        self.viewer_state_badge = QLabel("Ready")
        self.viewer_state_badge.setObjectName("SectionStatusBadge")
        self.viewer_state_badge.setProperty("state", "enabled")
        header_layout.insertWidget(2, self.viewer_state_badge)

        self.web_view_container = QStackedWidget()
        fallback = QLabel("Native Viewer opens in one dedicated window.")
        self.web_view = fallback
        self.web_view_container.addWidget(fallback)

        self.viewer_splitter.addWidget(left)
        self.viewer_splitter.setStretchFactor(0, 1)
        layout.addWidget(self.viewer_splitter, 1)

    def _count_model_entities(self, index: IfcStructureIndex) -> int:
        total = 0
        for entity_id, entity_type in index.processor.types.items():
            if entity_id in index.processor.deleted:
                continue
            if entity_type in NON_ELEMENT:
                continue
            total += 1
        return total

    def _load_structure_async(self, path: Path) -> None:
        self._structure_load_token += 1
        self._structure_index = None
        self._selection_expansion_cache.clear()
        self._current_structure_entity = None
        self._last_viewer_sync_entity = None
        self._last_viewer_sync_ids = []
        self._multi_selected_entity_ids = []
        self._multi_selected_items = []
        self._selection_anchor_item = None
        self._selected_structure_item = None
        if self.structure_tree_panel is not None and self.structure_toggle is not None and self.structure_splitter is not None:
            self.structure_tree_panel.setVisible(True)
            self.structure_toggle.setText("▾")
            self.structure_toggle.setToolTip("Collapse IFC structure tree")
            if self._structure_splitter_saved_sizes:
                self.structure_splitter.setSizes(self._structure_splitter_saved_sizes)
        self._clear_structure_tree()
        if hasattr(self, "viewer_state_badge"):
            self.viewer_state_badge.setText("Loading")
            self.viewer_state_badge.setProperty("state", "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
        self.model_info_label.setText("File found. Building IFC structure tree in the background...")

        if self._structure_worker_thread is not None and self._structure_worker_thread.isRunning():
            self._pending_structure_path = path
            return
        self._pending_structure_path = None
        self._structure_load_path = path

        thread = QThread(self)
        worker = StructureIndexWorker(path)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.finished.connect(self._on_structure_worker_finished)
        worker.finished.connect(thread.quit)
        worker.failed.connect(self._on_structure_worker_failed)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._cleanup_structure_worker)
        self._structure_worker_thread = thread
        self._structure_worker = worker
        thread.start()

    def _on_structure_worker_finished(self, index: object) -> None:
        sender = self.sender()
        if sender is not self._structure_worker:
            return
        if not isinstance(index, dict):
            return
        snapshot = index.get("snapshot")
        prebuilt_index = index.get("index")
        if isinstance(prebuilt_index, IfcStructureIndex):
            self._structure_index = prebuilt_index
        elif isinstance(snapshot, dict):
            self._structure_index = IfcStructureIndex.from_snapshot(snapshot)
        else:
            return
        self._build_structure_tree()
        if isinstance(snapshot, dict):
            element_count = snapshot.get("element_count")
        else:
            element_count = None
        self._update_viewer_model_count(int(element_count) if isinstance(element_count, int) else None)
        self.model_info_label.setText("File found. IFC structure tree is ready.")

    def _on_structure_worker_failed(self, message: str) -> None:
        sender = self.sender()
        if sender is not self._structure_worker:
            return
        self.model_info_label.setText(f"File found, but IFC structure tree could not be built: {message}")
        self._clear_structure_tree()
        self.viewer_state_badge.setText("Error")
        self.viewer_state_badge.setProperty("state", "disabled")
        self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
        self.viewer_state_badge.style().polish(self.viewer_state_badge)
        self.viewer_state_badge.update()

    def _cleanup_structure_worker(self) -> None:
        if self._structure_worker_thread is not None:
            self._structure_worker_thread = None
        self._structure_worker = None
        self._structure_load_path = None
        pending = self._pending_structure_path
        self._pending_structure_path = None
        if pending is not None:
            QTimer.singleShot(0, lambda p=pending: self._load_structure_async(p))

    def shutdown(self, timeout_ms: int = 1500) -> None:
        thread = self._structure_worker_thread
        if thread is not None and thread.isRunning():
            if not thread.wait(timeout_ms):
                thread.terminate()

    def request_refresh_preview(self, delay_ms: int = 100, *, force: bool = False) -> None:
        self._refresh_preview_force = self._refresh_preview_force or force
        self._refresh_preview_timer.start(max(0, int(delay_ms)))

    def _selected_path(self) -> Path | None:
        text = self._source_getter() if self.model_combo.currentIndex() == 0 else self._output_getter()
        if not text:
            return None
        return Path(text)

    def _selected_mode_label(self) -> str:
        return "Source IFC" if self.model_combo.currentIndex() == 0 else "Output IFC"

    def _selected_viewer_mode(self) -> str:
        return "native-viewer"

    def _launch_selected_native_viewer(self, _checked: bool = False) -> None:
        path = self._selected_path()
        if path is None or not path.exists():
            QMessageBox.information(self, APP_NAME, "Select an existing Source IFC or Output IFC first.")
            return
        self.retry_button.setVisible(False)
        self._set_native_viewer_loading_state("starting", 0, "Starting Native Viewer...")
        self.native_viewer_controller.open_model(path)

    def _ensure_legacy_web_view(self) -> bool:
        if QWebEngineView is None:
            return False
        if isinstance(self.web_view, QWebEngineView):
            return True
        web_view = QWebEngineView()
        web_view.setMinimumHeight(460)
        web_view.setFocusPolicy(Qt.StrongFocus)
        if QWebEnginePage is not None:
            web_view.setPage(ViewerWebPage(self._on_viewer_console_message, web_view))
        web_view.loadFinished.connect(self._on_viewer_load_finished)
        if QWebEngineSettings is not None:
            settings = web_view.page().settings()
            settings.setAttribute(QWebEngineSettings.WebGLEnabled, True)
            settings.setAttribute(QWebEngineSettings.Accelerated2dCanvasEnabled, True)
            settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
            settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        if hasattr(web_view.page(), "renderProcessTerminated"):
            web_view.page().renderProcessTerminated.connect(self._on_viewer_render_process_terminated)
        self.web_view_container.addWidget(web_view)
        self.web_view_container.setCurrentWidget(web_view)
        self.web_view = web_view
        self._install_bridge()
        return True

    def _native_viewer_placeholder_html(self, path: Path | None) -> str:
        if path is None:
            summary = "No IFC selected"
        else:
            summary = f"Native viewer-process will open {html.escape(str(path))}"
        return f"""
<html>
  <body style="font-family:Segoe UI,sans-serif;padding:24px;background:#f6f8fb;color:#0f172a;">
    <h3>Native viewer-process</h3>
    <p>{summary}</p>
    <p>The model is opened in a separate Qt process so large IFC files do not block the host UI.</p>
  </body>
</html>
"""

    def _on_native_viewer_status_changed(self, status: str) -> None:
        if hasattr(self, "viewer_state_badge") and self.viewer_state_badge is not None:
            status_key = status.lower() if isinstance(status, str) else ""
            busy = status_key in {"starting", "loading"}
            ready = status_key in {"ready", "alive", "ok", "loaded"}
            error = status_key == "error"
            if busy:
                self.viewer_state_badge.setText(status)
            elif ready:
                self.viewer_state_badge.setText("Ready")
            elif error:
                self.viewer_state_badge.setText("Error")
            else:
                self.viewer_state_badge.setText(status or "Native")
            self.viewer_state_badge.setProperty("state", "enabled" if ready else "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
            if busy:
                self.viewer_progress.setVisible(True)
            elif ready:
                self.viewer_progress.setValue(100)
                self.viewer_progress.setVisible(False)
            elif error:
                self.viewer_progress.setVisible(False)
            self.load_button.setEnabled(not busy)
            self.reload_button.setEnabled(not busy)
            self.model_combo.setEnabled(not busy)

    def _on_native_viewer_message(self, message: dict[str, object]) -> None:
        message_type = str(message.get("type") or "")
        if message_type == "log":
            self._append_host_log(f"{message.get('message', '')}\n")
            return
        if message_type == "stderr":
            self._append_host_log(f"[native-viewer] {message.get('message', '')}\n")
            return
        if message_type == "event":
            event = str(message.get("event") or "")
            payload = message.get("payload")
            if event == "load_status" and isinstance(payload, dict):
                phase = str(payload.get("phase") or "loading")
                progress = int(payload.get("progress") or 0)
                detail = str(payload.get("message") or phase)
                self._set_native_viewer_loading_state(phase, progress, detail)
                self.retry_button.setVisible(phase == "error")
            elif event == "load_failed" and isinstance(payload, dict):
                detail = str(payload.get("message") or "Native Viewer load failed")
                self._set_native_viewer_loading_state("error", 0, detail)
                self.retry_button.setVisible(True)
            elif event == "snapshot_ready" and isinstance(payload, dict):
                self.model_info_label.setText(format_native_snapshot_summary(payload))
            return
        if message_type == "response":
            status = str(message.get("status") or "")
            if status and status not in {"ok", "accepted"}:
                self._append_host_log(f"[native-viewer] {status}\n")

    def _append_host_log(self, text: str) -> None:
        host = self.window()
        append = getattr(host, "_append", None)
        if callable(append):
            append(text)

    def _on_native_viewer_failed(self, message: str) -> None:
        self._append_host_log(f"[native-viewer] {message}\n")
        self._set_native_viewer_loading_state("error", 0, message)
        self.retry_button.setVisible(True)

    def _set_native_viewer_loading_state(self, phase: str, progress: int, detail: str) -> None:
        phase_key = str(phase or "loading").lower()
        progress_value = int(max(0, min(100, progress)))
        busy = phase_key not in {"ready", "ok", "alive"} and phase_key != "error"
        if hasattr(self, "viewer_state_badge") and self.viewer_state_badge is not None:
            if phase_key == "error":
                badge_text = "Error"
            elif phase_key in {"ready", "ok", "alive"}:
                badge_text = "Ready"
            else:
                badge_text = f"{phase_key} {progress_value}%"
            self.viewer_state_badge.setText(badge_text)
            self.viewer_state_badge.setProperty("state", "enabled" if not busy and phase_key != "error" else "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
        if hasattr(self, "model_info_label") and self.model_info_label is not None:
            self.model_info_label.setText(detail)
        if hasattr(self, "viewer_progress") and self.viewer_progress is not None:
            self.viewer_progress.setVisible(busy or phase_key == "error")
            self.viewer_progress.setValue(progress_value)
        for widget in (self.load_button, self.reload_button, self.model_combo):
            if widget is not None:
                widget.setEnabled(not busy)
        self.retry_button.setVisible(phase_key == "error")

    def _start_native_viewer(self, path: Path | None) -> None:
        if path is None or not path.exists():
            self.native_viewer_controller.stop()
            return
        self.native_viewer_controller.open_model(path)

    def _format_file_info(self, path: Path) -> tuple[str, str, str]:
        stat = path.stat()
        size_mb = stat.st_size / 1_048_576
        modified = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
        return (f"{size_mb:.2f} MB", modified, str(path))

    def _render_html(self, path: Path | None) -> str:
        if path is None:
            title = "No IFC selected"
            subtitle = "Pick Source IFC or Output IFC to start previewing the model."
            status = "Waiting for file"
            path_line = "No file path selected yet."
            size_line = "Size: -"
            modified_line = "Modified: -"
            model_src = ""
        elif not path.exists():
            title = path.stem
            subtitle = "The path is configured, but the file is not on disk yet."
            status = "Missing file"
            path_line = str(path)
            size_line = "Size: -"
            modified_line = "Modified: -"
            model_src = ""
        else:
            size, modified, raw_path = self._format_file_info(path)
            title = path.stem
            subtitle = "That Open / Fragments is loading the IFC model directly from the selected file."
            status = "File ready"
            path_line = raw_path
            size_line = f"Size: {size}"
            modified_line = f"Modified: {modified}"
            model_src = str(path.resolve())

        initial_model_src = json.dumps(model_src)
        initial_mode_label = json.dumps(self._selected_mode_label())
        initial_status = json.dumps(status)
        initial_title = json.dumps(title)
        initial_subtitle = json.dumps(subtitle)
        initial_path_line = json.dumps(path_line)
        initial_size_line = json.dumps(size_line)
        initial_modified_line = json.dumps(modified_line)
        display_title = html.escape(title)
        display_subtitle = html.escape(subtitle)
        display_mode = html.escape(self._selected_mode_label())
        display_status = html.escape(status)
        display_path = html.escape(path_line)
        display_size = html.escape(size_line)
        display_modified = html.escape(modified_line)
        import_map_json = json.dumps(
            {
                "imports": {
                    "@thatopen/fragments": THATOPEN_FRAGMENTS_CDN,
                    "camera-controls": "https://unpkg.com/camera-controls@3.1.2/dist/camera-controls.module.js",
                    "fast-xml-parser": "https://esm.sh/fast-xml-parser@5.3.7",
                    "jszip": "https://esm.sh/jszip@3.10.1",
                    "three": "https://unpkg.com/three@0.182.0/build/three.module.js",
                    "three/": "https://unpkg.com/three@0.182.0/",
                    "three-mesh-bvh": "https://unpkg.com/three-mesh-bvh@0.9.9/build/index.module.js",
                    "web-ifc": "https://unpkg.com/web-ifc@0.0.77/web-ifc-api.js",
                }
            },
            indent=2,
        )

        return self._render_legacy_viewer_html(
            display_title=display_title,
            display_subtitle=display_subtitle,
            display_mode=display_mode,
            display_status=display_status,
            display_path=display_path,
            display_size=display_size,
            display_modified=display_modified,
            import_map_json=import_map_json,
            initial_model_src=initial_model_src,
            initial_mode_label=initial_mode_label,
            initial_status=initial_status,
            initial_title=initial_title,
            initial_subtitle=initial_subtitle,
            initial_path_line=initial_path_line,
            initial_size_line=initial_size_line,
            initial_modified_line=initial_modified_line,
        )

    _LEGACY_VIEWER_TEMPLATE_PATH = ASSETS_DIR / "viewer" / "legacy_viewer_template.html"
    _legacy_viewer_template_cache: str | None = None

    @classmethod
    def _legacy_viewer_template(cls) -> str:
        if cls._legacy_viewer_template_cache is None:
            cls._legacy_viewer_template_cache = cls._LEGACY_VIEWER_TEMPLATE_PATH.read_text(encoding="utf-8")
        return cls._legacy_viewer_template_cache

    def _render_legacy_viewer_html(self, **values: str) -> str:
        # Token names are the kwarg names upper-cased and wrapped in "__" - see
        # assets/viewer/legacy_viewer_template.html for where they're consumed.
        values = {
            **values,
            "thatopen_components_cdn_json": json.dumps(THATOPEN_COMPONENTS_CDN),
            "thatopen_fragments_cdn_json": json.dumps(THATOPEN_FRAGMENTS_CDN),
            "workspace_server_base_url_json": json.dumps(WORKSPACE_SERVER.base_url),
            "web_ifc_wasm_cdn_json": json.dumps(WEB_IFC_WASM_CDN),
        }
        replacements = {f"__{key.upper()}__": value for key, value in values.items()}
        pattern = re.compile("|".join(re.escape(token) for token in replacements))
        return pattern.sub(lambda m: replacements[m.group(0)], self._legacy_viewer_template())

    def refresh_preview(self, *, force: bool = False) -> None:
        if hasattr(self, "_refresh_preview_timer"):
            self._refresh_preview_timer.stop()
        force = bool(force or getattr(self, "_refresh_preview_force", False))
        self._refresh_preview_force = False
        path = self._selected_path()
        self._current_mode = "source" if self.model_combo.currentIndex() == 0 else "output"
        current_path = str(path) if path is not None else ""
        self.current_path_edit.setText(current_path or "No file selected")
        stat_key: tuple[object, ...]
        try:
            viewer_build_token: object = Path(__file__).stat().st_mtime_ns
        except OSError:
            viewer_build_token = time.time_ns()
        if path is not None and path.exists():
            try:
                stat = path.stat()
                stat_key = (self._current_mode, str(path.resolve()), stat.st_size, stat.st_mtime_ns, viewer_build_token)
            except OSError:
                stat_key = (self._current_mode, str(path), "stat-error", viewer_build_token)
        else:
            stat_key = (self._current_mode, current_path, "missing", viewer_build_token)
        if not force and self._viewer_page_loaded and self._preview_loaded_key == stat_key:
            return
        self._current_path = current_path
        self._selected_element_payload = {"cleared": True}
        self._viewer_model_id = None
        pending_structure_path: Path | None = None
        if path is None:
            self.model_info_label.setText(
                f"{self._selected_mode_label()} is not available yet. "
                "Use the top file pickers or load a processed output file."
            )
            self.viewer_state_badge.setText("Waiting")
            self.viewer_state_badge.setProperty("state", "disabled")
        elif not path.exists():
            self.model_info_label.setText(
                f"{self._selected_mode_label()} points to a file that does not exist yet."
            )
            self.viewer_state_badge.setText("Missing")
            self.viewer_state_badge.setProperty("state", "disabled")
        else:
            self.model_info_label.setText("File found. Building IFC structure tree in the background...")
            if self._selected_viewer_mode() == "native-viewer":
                self.viewer_state_badge.setText("Native")
                self.viewer_state_badge.setProperty("state", "enabled")
            else:
                self.viewer_state_badge.setText("Loading")
                self.viewer_state_badge.setProperty("state", "disabled")
            pending_structure_path = None

        self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
        self.viewer_state_badge.style().polish(self.viewer_state_badge)
        self.viewer_state_badge.update()

        try:
            if self._selected_viewer_mode() == "native-viewer":
                self._viewer_page_loaded = False
                self._pending_preview_key = None
                self._preview_loaded_key = stat_key
                self.model_info_label.setText("Model is ready. Click Open Native Viewer when needed.")
                self.viewer_state_badge.setText("Ready")
            else:
                self._ensure_legacy_web_view()
                WORKSPACE_SERVER.start()
                html_text = self._render_html(path)
                self._viewer_page_loaded = False
                self._pending_preview_key = stat_key
                if QWebEngineView is not None and isinstance(self.web_view, QWebEngineView):
                    self.web_view.setHtml(html_text, QUrl(WORKSPACE_SERVER.base_url))
                else:
                    self.web_view.setText(html_text)
                    self._viewer_page_loaded = True
                    self._preview_loaded_key = stat_key
                    self._pending_preview_key = None
                if pending_structure_path is not None:
                    QTimer.singleShot(0, lambda p=pending_structure_path: self._load_structure_async(p))
        except Exception as exc:
            self._preview_loaded_key = None
            self._pending_preview_key = None
            self._viewer_page_loaded = False
            fallback_html = (
                "<html><body style='font-family:Segoe UI,sans-serif;padding:20px;'>"
                "<h3>Viewer unavailable</h3>"
                f"<p>{html.escape(str(exc))}</p>"
                "</body></html>"
            )
            if QWebEngineView is not None and isinstance(self.web_view, QWebEngineView):
                self.web_view.setHtml(fallback_html)
            else:
                self.web_view.setText(f"Viewer unavailable: {exc}")


class MainWindow(
    MainWindowStepsMixin,
    MainWindowSpatialMixin,
    MainWindowVisiblePsetsMixin,
    MainWindowExcelMixin,
    QMainWindow,
):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 760)
        self.setMinimumSize(1020, 680)

        self.source_edit = QLineEdit()
        self.source_edit.textChanged.connect(lambda _text: self._on_source_changed())
        self.output_edit = QLineEdit()
        self.output_edit.textChanged.connect(lambda _text: self._on_output_changed())
        self.xlsx_output_edit = QLineEdit()
        self.xlsx_input_edit = QLineEdit()
        self.script_combo = QComboBox()
        self.status_label = QLabel("Выберите IFC-файл и нажмите Run.")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(120)
        self.log_collapsed = False

        self.selected_steps_state: dict[str, bool] = {}
        self.step_rows: dict[str, QWidget] = {}
        self.step_name_labels: dict[str, QLabel] = {}
        self.step_checkboxes: dict[str, QCheckBox] = {}
        self.step_detail_buttons: dict[str, QToolButton] = {}
        self.step_detail_labels: dict[str, QLabel] = {}
        self.step_method_available: set[str] = set()
        self.spatial_section_card: QGroupBox | None = None
        self.spatial_section_note: QLabel | None = None
        self.spatial_section_badge: QLabel | None = None
        self.spatial_section_count: QLabel | None = None
        self.spatial_section_accent: QFrame | None = None
        self.spatial_section_layout: QVBoxLayout | None = None
        self.spatial_content_widget: QWidget | None = None
        self.spatial_model_placeholder: QLabel | None = None
        self.visible_pset_section_card: QGroupBox | None = None
        self.visible_pset_section_note: QLabel | None = None
        self.visible_pset_section_badge: QLabel | None = None
        self.visible_pset_section_count: QLabel | None = None
        self.visible_pset_section_accent: QFrame | None = None
        self.visible_pset_section_layout: QVBoxLayout | None = None
        self.visible_pset_content_widget: QWidget | None = None
        self.visible_pset_model_placeholder: QLabel | None = None
        self.visible_pset_scan_counter: QLabel | None = None
        self.visible_pset_tree: QTreeWidget | None = None
        self.visible_pset_selection: dict[tuple[str, str | None], bool] = {}
        self.visible_pset_items: dict[int, tuple[str, str | None]] = {}
        self.locked_visible_psets = {"General Attributes", "Pset_Common", "Qto_BaseQuantities", "IfcMaterial"}
        self.spatial_templates: dict[str, dict[str, str]] = {}
        self.viewer_panel: IfcViewerPanel | None = None

        self.param_selection: dict[tuple[str, str | None], bool] = {}
        self.param_tree_items: dict[int, tuple[str, str | None]] = {}
        self.param_tree_group_items: dict[str, QTreeWidgetItem] = {}

        self.worker_thread: QThread | None = None
        self.worker_obj: QObject | None = None

        self._build_ui()
        if not self.log_collapsed:
            self.toggle_log()
        self._load_spatial_templates()
        self._load_scripts()
        self._update_run_button_state()
        self._append("Готово к запуску.\n")

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.setChildrenCollapsible(False)
        root.addWidget(self.main_splitter, 1)

        top_panel = QWidget()
        top_layout = QVBoxLayout(top_panel)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(10)

        files = QGroupBox("Файлы")
        files_layout = QGridLayout(files)
        files_layout.setContentsMargins(12, 14, 12, 12)
        files_layout.setHorizontalSpacing(8)
        files_layout.setVerticalSpacing(6)
        source_label = QLabel("Source IFC")
        source_label.setFixedWidth(82)
        files_layout.addWidget(source_label, 0, 0)
        files_layout.addWidget(self._button("Browse", self.browse_source), 0, 1)
        files_layout.addWidget(self.source_edit, 0, 2)
        output_label = QLabel("Output IFC")
        output_label.setFixedWidth(82)
        files_layout.addWidget(output_label, 1, 0)
        files_layout.addWidget(self._button("Save As", self.browse_output), 1, 1)
        files_layout.addWidget(self.output_edit, 1, 2)
        files_layout.setColumnStretch(2, 1)
        top_layout.addWidget(files)

        tabs = QTabWidget()
        tabs.addTab(self._build_ifc_tab(), "IFC processing")
        tabs.addTab(self._build_viewer_tab(), "IFC Viewer")
        tabs.addTab(self._build_excel_tab(), "Excel Export/Import")
        top_layout.addWidget(tabs, 1)
        self.main_splitter.addWidget(top_panel)

        bottom = QWidget()
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)
        controls = QHBoxLayout()
        self.run_button = self._button("Run", self.run)
        self.clear_button = self._button("Clear Log", self.clear_log)
        self.toggle_log_button = self._button("Hide Log", self.toggle_log)
        controls.addWidget(self.run_button)
        controls.addWidget(self.clear_button)
        controls.addWidget(self.toggle_log_button)
        controls.addWidget(self.progress, 1)
        self.step_label = QLabel("0 / 0")
        self.step_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(self.step_label)
        bottom_layout.addLayout(controls)
        bottom_layout.addWidget(self.status_label)
        bottom_layout.addWidget(self.log, 1)
        self.log_panel = bottom
        self.main_splitter.addWidget(bottom)
        self.main_splitter.setStretchFactor(0, 8)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([720, 180])

        self.setCentralWidget(central)

    def _icon_widget(self) -> QWidget:
        widget = QLabel()
        widget.setFixedSize(26, 26)
        widget.setStyleSheet("background: white; border-radius: 5px;")
        pixmap = self._app_icon_pixmap(18)
        if pixmap is not None:
            widget.setPixmap(pixmap)
            widget.setAlignment(Qt.AlignCenter)
        return widget

    def _app_icon_pixmap(self, size: int = 18) -> QPixmap | None:
        for icon_path in (APP_ICON_PNG, APP_ICON_ICO):
            if icon_path.is_file():
                pixmap = QPixmap(str(icon_path))
                if not pixmap.isNull():
                    return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return None

    def _button(self, text: str, callback) -> QPushButton:
        btn = QPushButton(text)
        if text in {"Browse", "Save As", "Run"}:
            btn.setProperty("role", "primary")
        if text == "Run":
            btn.setProperty("kind", "run")
        btn.clicked.connect(callback)
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        return btn

    def _update_run_button_state(self) -> None:
        if not hasattr(self, "run_button") or self.run_button is None:
            return
        source_text = self.source_edit.text().strip()
        source_selected = bool(source_text) and Path(source_text).is_file()
        busy = self.run_button.property("busy") is True
        self.run_button.setEnabled(source_selected and not busy)
        if source_selected and not busy:
            self.run_button.setCursor(Qt.PointingHandCursor)
            self.run_button.setToolTip("Run IFC processing")
        else:
            self.run_button.setCursor(Qt.ForbiddenCursor)
            self.run_button.setToolTip("Select model first")
        self.run_button.style().unpolish(self.run_button)
        self.run_button.style().polish(self.run_button)
        self.run_button.update()

    def _create_section(self, key: str, title: str, note: str) -> tuple[QGroupBox, QLabel]:
        card = QGroupBox()
        card.setObjectName("SectionCard")
        card.setProperty("sectionTitle", title)
        note_label = QLabel(note)
        note_label.setObjectName("SectionNote")
        note_label.setVisible(False)
        return card, note_label

    def _create_section_header(
        self,
        title: str,
        badge_text: str,
        count_text: str,
    ) -> tuple[QWidget, QFrame, QLabel, QLabel]:
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        accent = QFrame()
        accent.setObjectName("SectionAccent")
        accent.setFixedWidth(4)
        accent.setMinimumHeight(22)

        title_label = QLabel(title)
        title_label.setObjectName("SectionTitle")

        badge = QLabel(badge_text)
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "disabled")

        counter = QLabel(count_text)
        counter.setObjectName("SectionCounter")

        header_layout.addWidget(accent)
        header_layout.addWidget(title_label)
        header_layout.addWidget(badge)
        header_layout.addStretch(1)
        header_layout.addWidget(counter)
        return header, accent, badge, counter

    def _build_ifc_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.addWidget(QLabel("Script"))
        self.script_combo.currentIndexChanged.connect(self.refresh_step_availability)
        row.addWidget(self.script_combo, 1)
        row.addWidget(self._button("Refresh", self.refresh_scripts))
        row.addStretch(1)
        self.steps_all_button = self._button("All", lambda: self.set_all_steps(True))
        self.steps_none_button = self._button("None", lambda: self.set_all_steps(False))
        row.addWidget(self.steps_all_button)
        row.addWidget(self.steps_none_button)
        layout.addLayout(row)

        steps_container = QWidget()
        self.steps_layout = QVBoxLayout(steps_container)
        self.steps_layout.setContentsMargins(0, 0, 0, 0)
        self.steps_layout.setSpacing(0)
        self.steps_layout.setAlignment(Qt.AlignTop)
        layout.addWidget(steps_container)

        self.steps_hint_label = QLabel("Select Source IFC to enable step controls.")
        self.steps_hint_label.setObjectName("SectionNote")
        self.steps_hint_label.setWordWrap(True)
        layout.addWidget(self.steps_hint_label)

        spatial_box, spatial_note = self._create_section(
            "spatial",
            "Rename spatial elements",
            "Status updates automatically.",
        )
        spatial_layout = QVBoxLayout(spatial_box)
        spatial_layout.setContentsMargins(12, 28, 12, 12)
        spatial_layout.setSpacing(8)
        spatial_header, spatial_accent, spatial_badge, spatial_count = self._create_section_header(
            "Rename spatial elements",
            "Disabled",
            "Templates: 0",
        )
        spatial_layout.addWidget(spatial_header)
        spatial_layout.addWidget(spatial_note)
        self.spatial_model_placeholder = QLabel("Select model first")
        self.spatial_model_placeholder.setObjectName("SectionTitle")
        self.spatial_model_placeholder.setAlignment(Qt.AlignCenter)
        self.spatial_model_placeholder.setMinimumHeight(72)
        self.spatial_model_placeholder.setStyleSheet("color: #64748b; font-size: 13px;")
        spatial_layout.addWidget(self.spatial_model_placeholder)
        self.spatial_content_widget = QWidget()
        spatial_content_layout = QGridLayout(self.spatial_content_widget)
        spatial_content_layout.setContentsMargins(0, 0, 0, 0)
        spatial_content_layout.setHorizontalSpacing(8)
        spatial_content_layout.setVerticalSpacing(6)
        self.spatial_template_combo = QComboBox()
        self.spatial_template_combo.setMinimumWidth(220)
        self.spatial_template_combo.setToolTip("Saved spatial-name presets")
        self.spatial_template_name_edit = QLineEdit()
        self.spatial_template_name_edit.setPlaceholderText("New template name")
        self.spatial_template_load_button = self._button("Load", self.load_spatial_template)
        self.spatial_template_save_button = self._button("Save", self.save_spatial_template)
        self.spatial_template_delete_button = self._button("Delete", self.delete_spatial_template)
        template_bar = QWidget()
        template_bar_layout = QHBoxLayout(template_bar)
        template_bar_layout.setContentsMargins(0, 0, 0, 0)
        template_bar_layout.setSpacing(8)
        template_bar_layout.addWidget(QLabel("Template"))
        template_bar_layout.addWidget(self.spatial_template_combo, 1)
        template_bar_layout.addWidget(self.spatial_template_load_button)
        template_bar_layout.addWidget(self.spatial_template_delete_button)
        spatial_content_layout.addWidget(template_bar, 0, 0, 1, 2)

        save_bar = QWidget()
        save_bar_layout = QHBoxLayout(save_bar)
        save_bar_layout.setContentsMargins(0, 0, 0, 0)
        save_bar_layout.setSpacing(8)
        save_bar_layout.addWidget(QLabel("Save as"))
        save_bar_layout.addWidget(self.spatial_template_save_button)
        save_bar_layout.addWidget(self.spatial_template_name_edit, 1)
        save_bar_layout.addStretch(1)
        spatial_content_layout.addWidget(save_bar, 1, 0, 1, 2)

        spatial_divider = QFrame()
        spatial_divider.setFrameShape(QFrame.HLine)
        spatial_divider.setFrameShadow(QFrame.Sunken)
        spatial_divider.setStyleSheet("color: #e2e8f0;")
        spatial_content_layout.addWidget(spatial_divider, 2, 0, 1, 2)
        self.project_name_edit = QLineEdit()
        self.building_name_edit = QLineEdit()
        self.site_name_edit = QLineEdit()
        self.project_name_edit.setPlaceholderText("Project name override")
        self.building_name_edit.setPlaceholderText("Building name override")
        self.site_name_edit.setPlaceholderText("Site name override")
        overrides_label = QLabel("Overrides")
        overrides_label.setObjectName("SectionTitle")
        overrides_label.setStyleSheet("font-size: 11px; color: #64748b;")
        spatial_content_layout.addWidget(overrides_label, 3, 0, 1, 2)
        spatial_content_layout.addWidget(QLabel("Project"), 4, 0)
        spatial_content_layout.addWidget(self.project_name_edit, 4, 1)
        spatial_content_layout.addWidget(QLabel("Building"), 5, 0)
        spatial_content_layout.addWidget(self.building_name_edit, 5, 1)
        spatial_content_layout.addWidget(QLabel("Site"), 6, 0)
        spatial_content_layout.addWidget(self.site_name_edit, 6, 1)
        spatial_content_layout.setColumnStretch(1, 1)
        spatial_layout.addWidget(self.spatial_content_widget)
        self.spatial_section_card = spatial_box
        self.spatial_section_note = spatial_note
        self.spatial_section_accent = spatial_accent
        self.spatial_section_badge = spatial_badge
        self.spatial_section_count = spatial_count
        self.spatial_section_layout = spatial_layout

        pset_box, pset_note = self._create_section(
            "visible_psets",
            "Visible Psets in IFC",
            "Status updates automatically.",
        )
        pset_layout = QVBoxLayout(pset_box)
        pset_layout.setContentsMargins(12, 28, 12, 12)
        pset_layout.setSpacing(8)
        pset_header, pset_accent, pset_badge, pset_count = self._create_section_header(
            "Visible Psets in IFC",
            "Disabled",
            "Groups: 0",
        )
        pset_layout.addWidget(pset_header)
        pset_layout.addWidget(pset_note)
        self.visible_pset_model_placeholder = QLabel("Select model first")
        self.visible_pset_model_placeholder.setObjectName("SectionTitle")
        self.visible_pset_model_placeholder.setAlignment(Qt.AlignCenter)
        self.visible_pset_model_placeholder.setMinimumHeight(72)
        self.visible_pset_model_placeholder.setStyleSheet("color: #64748b; font-size: 13px;")
        pset_layout.addWidget(self.visible_pset_model_placeholder)
        self.visible_pset_content_widget = QWidget()
        pset_content_layout = QVBoxLayout(self.visible_pset_content_widget)
        pset_content_layout.setContentsMargins(0, 0, 0, 0)
        pset_content_layout.setSpacing(8)
        pset_toolbar = QWidget()
        pset_toolbar_layout = QHBoxLayout(pset_toolbar)
        pset_toolbar_layout.setContentsMargins(0, 0, 0, 0)
        pset_toolbar_layout.setSpacing(8)
        pset_toolbar_layout.addWidget(QLabel("Actions"))
        self.scan_visible_button = self._button("Scan", self.scan_excel_params)
        pset_toolbar_layout.addWidget(self.scan_visible_button)
        pset_toolbar_layout.addWidget(self._button("All", lambda: self.set_all_visible_psets(True)))
        pset_toolbar_layout.addWidget(self._button("None", lambda: self.set_all_visible_psets(False)))
        pset_toolbar_layout.addStretch(1)
        self.visible_pset_scan_counter = QLabel("Scanned: 0 / 0")
        self.visible_pset_scan_counter.setObjectName("SectionCounter")
        pset_toolbar_layout.addWidget(self.visible_pset_scan_counter)
        pset_content_layout.addWidget(pset_toolbar)

        pset_tree_label = QLabel("Editable tree")
        pset_tree_label.setObjectName("SectionTitle")
        pset_tree_label.setStyleSheet("font-size: 11px; color: #64748b;")
        pset_content_layout.addWidget(pset_tree_label)

        pset_tree_panel = QFrame()
        pset_tree_panel.setObjectName("SectionCard")
        pset_tree_panel_layout = QVBoxLayout(pset_tree_panel)
        pset_tree_panel_layout.setContentsMargins(8, 8, 8, 8)
        pset_tree_panel_layout.setSpacing(0)
        self.visible_pset_tree = QTreeWidget()
        self.visible_pset_tree.setHeaderLabels(["Pset / Parameter", "Filled", "Total"])
        self.visible_pset_tree.setAlternatingRowColors(True)
        self.visible_pset_tree.setRootIsDecorated(True)
        self.visible_pset_tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.MinimumExpanding)
        self.visible_pset_tree.setMinimumHeight(180)
        self.visible_pset_tree.setColumnWidth(0, 420)
        self.visible_pset_tree.setColumnWidth(1, 100)
        self.visible_pset_tree.setColumnWidth(2, 100)
        self.visible_pset_tree.itemChanged.connect(self._on_visible_pset_item_changed)
        pset_tree_panel_layout.addWidget(self.visible_pset_tree, 1)
        pset_content_layout.addWidget(pset_tree_panel, 1)
        pset_layout.addWidget(self.visible_pset_content_widget)
        self.visible_pset_section_card = pset_box
        self.visible_pset_section_note = pset_note
        self.visible_pset_section_accent = pset_accent
        self.visible_pset_section_badge = pset_badge
        self.visible_pset_section_count = pset_count
        self.visible_pset_section_layout = pset_layout

        scroll.setWidget(tab)
        return scroll

    def _build_viewer_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        intro = QLabel(
            "Embedded viewer shell for IFC preview, structure navigation, and That Open / Fragments integration."
        )
        intro.setObjectName("SectionNote")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.viewer_panel = IfcViewerPanel(
            lambda: self.source_edit.text().strip(),
            lambda: self.output_edit.text().strip(),
        )
        layout.addWidget(self.viewer_panel, 1)
        return tab

    def _on_source_changed(self) -> None:
        source_selected = bool(self.source_edit.text().strip())
        self._update_run_button_state()
        for method, cb in self.step_checkboxes.items():
            enabled = source_selected and method in self.step_method_available
            row = self.step_rows.get(method)
            if row is not None:
                row.setEnabled(enabled)
            cb.setEnabled(enabled)
            self._set_step_row_text_color(method, enabled)
            detail_button = self.step_detail_buttons.get(method)
            if detail_button is not None:
                detail_button.setEnabled(enabled)
            if not enabled:
                cb.setChecked(False)
        self._set_steps_interactive(source_selected)
        if hasattr(self, "steps_hint_label") and self.steps_hint_label is not None:
            self.steps_hint_label.setVisible(not source_selected)
        self._sync_step_dependent_sections()
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview()

    def _on_output_changed(self) -> None:
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview()

    def _section_parts(
        self,
        key: str,
    ) -> tuple[QGroupBox | None, QLabel | None]:
        if key == "spatial":
            return self.spatial_section_card, self.spatial_section_note
        if key == "visible_psets":
            return self.visible_pset_section_card, self.visible_pset_section_note
        return None, None

    def _set_section_active(
        self,
        card: QGroupBox | None,
        note: QLabel | None,
        enabled: bool,
        badge: QLabel | None = None,
        count: QLabel | None = None,
        accent: QFrame | None = None,
        count_text: str | None = None,
    ) -> None:
        if card is None:
            return
        card.setEnabled(enabled)
        card.setProperty("activeState", "enabled" if enabled else "disabled")
        if note is not None:
            note.setVisible(True)
        if badge is not None:
            badge.setText("Ready" if enabled else "Disabled")
            badge.setProperty("state", "enabled" if enabled else "disabled")
        if count is not None and count_text is not None:
            count.setText(count_text)
        if accent is not None:
            accent.setProperty("state", "enabled" if enabled else "disabled")
        card.style().unpolish(card)
        card.style().polish(card)
        card.update()
        if badge is not None:
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.update()
        if count is not None:
            count.style().unpolish(count)
            count.style().polish(count)
            count.update()
        if accent is not None:
            accent.style().unpolish(accent)
            accent.style().polish(accent)
            accent.update()

    def _set_model_visibility(
        self,
        content: QWidget | None,
        placeholder: QLabel | None,
        source_selected: bool,
    ) -> None:
        if content is not None:
            content.setVisible(source_selected)
        if placeholder is not None:
            placeholder.setVisible(not source_selected)

    def _sync_step_dependent_sections(self) -> None:
        source_selected = bool(self.source_edit.text().strip())
        spatial_enabled = self._step_is_enabled_and_checked("rename_spatial")
        visible_psets_enabled = self._step_is_enabled_and_checked("filter_pset_relations")
        spatial_enabled = source_selected and spatial_enabled
        visible_psets_enabled = source_selected and visible_psets_enabled
        self._set_model_visibility(self.spatial_content_widget, self.spatial_model_placeholder, source_selected)
        self._set_model_visibility(self.visible_pset_content_widget, self.visible_pset_model_placeholder, source_selected)
        self._set_section_active(
            self.spatial_section_card,
            self.spatial_section_note,
            spatial_enabled,
            self.spatial_section_badge,
            self.spatial_section_count,
            self.spatial_section_accent,
            self._spatial_section_count_text(),
        )
        self._set_section_active(
            self.visible_pset_section_card,
            self.visible_pset_section_note,
            visible_psets_enabled,
            self.visible_pset_section_badge,
            self.visible_pset_section_count,
            self.visible_pset_section_accent,
            self._visible_psets_section_count_text(),
        )
        if self.spatial_section_note is not None:
            self.spatial_section_note.setText(self._spatial_section_text())
        if self.visible_pset_section_note is not None:
            self.visible_pset_section_note.setText(self._visible_psets_section_text())
        if self.visible_pset_scan_counter is not None:
            self.visible_pset_scan_counter.setText(self._visible_psets_scan_text())

    def browse_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите IFC-файл", str(SOURCE_DIR if SOURCE_DIR.exists() else ROOT), "IFC files (*.ifc);;All files (*.*)")
        if not path:
            return
        source = Path(path)
        self.source_edit.setText(str(source))
        if not self.output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            self.output_edit.setText(str(OUTPUT_DIR / f"{source.stem}_processed.ifc"))
        if not self.xlsx_output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            default_xlsx = str(OUTPUT_DIR / f"{source.stem}_parameters.xlsx")
            self.xlsx_output_edit.setText(default_xlsx)
            if not self.xlsx_input_edit.text().strip():
                self.xlsx_input_edit.setText(default_xlsx)

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Куда сохранить обработанный IFC", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "IFC files (*.ifc);;All files (*.*)")
        if path:
            self.output_edit.setText(path)

    def _set_busy(self, busy: bool) -> None:
        for w in [
            self.clear_button,
            getattr(self, "scan_params_button", None),
            getattr(self, "scan_visible_button", None),
            getattr(self, "export_button", None),
            getattr(self, "import_button", None),
        ]:
            if w is not None:
                w.setEnabled(not busy)
        if hasattr(self, "run_button") and self.run_button is not None:
            self.run_button.setProperty("busy", busy)
            self._update_run_button_state()

    def _set_progress(self, value: float, step_text: str) -> None:
        self.progress.setValue(int(max(0, min(100, value))))
        self.step_label.setText(step_text)

    def clear_log(self) -> None:
        self.log.clear()

    def toggle_log(self) -> None:
        self.log_collapsed = not self.log_collapsed
        self.log.setVisible(not self.log_collapsed)
        self.status_label.setVisible(not self.log_collapsed)
        self.toggle_log_button.setText("Show Log" if self.log_collapsed else "Hide Log")
        if self.log_collapsed:
            self.log_panel.setMaximumHeight(42)
            self.main_splitter.setSizes([900, 42])
        else:
            self.log_panel.setMaximumHeight(16777215)
            self.main_splitter.setSizes([720, 180])

    def _append(self, text: str) -> None:
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(text)
        self.log.moveCursor(QTextCursor.End)
        if self.log_collapsed:
            self.toggle_log_button.setText("Show Log *")

    def run(self) -> None:
        source = Path(self.source_edit.text().strip())
        output = Path(self.output_edit.text().strip())
        script = self.selected_script_path()
        steps = self.selected_steps()
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if script is None or not script.exists():
            QMessageBox.critical(self, "Script", "Выберите существующий Python-скрипт.")
            return
        if not steps:
            QMessageBox.critical(self, "Functions", "Выберите хотя бы одну функцию.")
            return
        if source.resolve() == output.resolve():
            QMessageBox.critical(self, "Output IFC", "Output должен отличаться от исходного файла.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        visible_pset_props = self.selected_visible_pset_props()
        visible_psets = set(visible_pset_props) if visible_pset_props is not None else None
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "0 / 0")
        self.status_label.setText("Обработка выполняется...")
        self._run_worker(
            ProcessingWorker(
                script,
                source,
                output,
                steps,
                visible_psets=visible_psets,
                visible_pset_props=visible_pset_props,
                spatial_name_overrides=self.spatial_name_overrides(),
            ),
            self._on_run_done,
            self._on_worker_failed,
        )

    def _run_worker(self, worker: QObject, on_done, on_failed) -> None:
        if self.worker_thread is not None:
            return
        thread = QThread(self)
        worker.moveToThread(thread)
        if hasattr(worker, "log"):
            worker.log.connect(self._append)
        if hasattr(worker, "progress"):
            worker.progress.connect(self._set_progress)
        worker.finished.connect(thread.quit)
        worker.finished.connect(lambda msg: on_done(msg))
        worker.failed.connect(thread.quit)
        worker.failed.connect(lambda msg: on_failed(msg))
        thread.started.connect(worker.run)

        def _on_thread_finished() -> None:
            self.worker_thread = None
            self.worker_obj = None

        thread.finished.connect(_on_thread_finished)
        thread.finished.connect(thread.deleteLater)
        self.worker_thread = thread
        self.worker_obj = worker
        thread.start()

    def _on_run_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview(0, force=True)
        QMessageBox.information(self, APP_NAME, message)

    def _on_worker_failed(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(0.0, "Error")
        self._set_busy(False)
        QMessageBox.critical(self, APP_NAME, message)

    def closeEvent(self, event) -> None:
        if self.viewer_panel is not None:
            self.viewer_panel.shutdown()
        if hasattr(self, "native_viewer_controller") and self.native_viewer_controller is not None:
            self.native_viewer_controller.stop()
        WORKSPACE_SERVER.stop()
        if self.worker_thread is not None and self.worker_thread.isRunning():
            self.worker_thread.quit()
            self.worker_thread.wait(2000)
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    for icon_path in (APP_ICON_PNG, APP_ICON_ICO):
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
            break
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
