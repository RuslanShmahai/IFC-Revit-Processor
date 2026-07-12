#!/usr/bin/env python3
"""
Qt front-end for the IFC post-processing pipeline.
"""
from __future__ import annotations

import html
import json
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot, QUrl
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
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
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStyle,
    QTabWidget,
    QStackedWidget,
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

from process_ifc_ui import APP_NAME, OUTPUT_DIR, ROOT, SOURCE_DIR
from process_ifc import NON_ELEMENT
from ifc_structure_index import IfcStructureIndex
from ifc_visibility import collect_structure_selection_ids, resolve_visibility_target_ids
from viewer_ipc import NativeViewerController
from viewer_web import ViewerBridge, ViewerWebPage
from workspace_server import WORKSPACE_SERVER
from qt_workers import ProcessingWorker, StructureIndexWorker
from viewer_panel_details_mixin import ViewerPanelDetailsMixin
from viewer_panel_tree_mixin import ViewerPanelTreeMixin
from viewer_panel_bridge_mixin import ViewerPanelBridgeMixin
from viewer_panel_selection_mixin import ViewerPanelSelectionMixin
from main_window_steps_mixin import MainWindowStepsMixin
from main_window_spatial_mixin import MainWindowSpatialMixin
from main_window_visible_psets_mixin import MainWindowVisiblePsetsMixin
from main_window_excel_mixin import MainWindowExcelMixin


ASSETS_DIR = ROOT / "assets"
APP_ICON_PNG = ASSETS_DIR / "app_icon.png"
APP_ICON_ICO = ASSETS_DIR / "app_icon.ico"
THATOPEN_COMPONENTS_CDN = "https://unpkg.com/@thatopen/components@3.4.0/dist/index.mjs"
THATOPEN_FRAGMENTS_CDN = "https://unpkg.com/@thatopen/fragments@3.4.5/dist/index.mjs"
WEB_IFC_WASM_CDN = "https://unpkg.com/web-ifc@0.0.77/"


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
        title = QLabel("Viewer Controls")
        title.setObjectName("SectionTitle")
        badge = QLabel("shell")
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
            "This tab is the embedded viewer foundation. It is wired to the current IFC file "
            "selection and is ready for That Open loading, tree sync, and storey navigation."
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

        self.viewer_mode_combo = QComboBox()
        self.viewer_mode_combo.addItems(["native-viewer", "legacy-web"])
        self.viewer_mode_combo.setCurrentText("native-viewer")
        self.viewer_mode_combo.currentIndexChanged.connect(lambda _index: self.request_refresh_preview(0, force=True))
        form_layout.addWidget(QLabel("Viewer mode"), 1, 0)
        form_layout.addWidget(self.viewer_mode_combo, 1, 1)

        self.load_button = QPushButton("Preview")
        self.load_button.clicked.connect(lambda _checked=False: self.request_refresh_preview(0, force=True))
        form_layout.addWidget(QLabel("Action"), 2, 0)
        form_layout.addWidget(self.load_button, 2, 1)

        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(lambda _checked=False: self.request_refresh_preview(0, force=True))
        form_layout.addWidget(QLabel(""), 3, 0)
        form_layout.addWidget(self.reload_button, 3, 1)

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

        self.grid_visibility_checkbox = QCheckBox("Show grid")
        self.grid_visibility_checkbox.setChecked(False)
        self.grid_visibility_checkbox.toggled.connect(self.toggle_grid_visibility)
        form_layout.addWidget(QLabel("Grid"), 6, 0)
        form_layout.addWidget(self.grid_visibility_checkbox, 6, 1)

        form_layout.setColumnStretch(1, 1)
        body_layout.addWidget(form)
        self.viewer_controls_body.setVisible(False)
        left_layout.addWidget(self.viewer_controls_body)

        left_layout.addWidget(self._make_structure_box(), 1)

        right = QFrame()
        right.setObjectName("SectionCard")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(12, 12, 12, 12)
        right_layout.setSpacing(8)

        right_header = QWidget()
        right_header_layout = QHBoxLayout(right_header)
        right_header_layout.setContentsMargins(0, 0, 0, 0)
        right_header_layout.setSpacing(8)
        right_title = QLabel("Embedded View")
        right_title.setObjectName("SectionTitle")
        self.viewer_state_badge = QLabel("Ready")
        self.viewer_state_badge.setObjectName("SectionStatusBadge")
        self.viewer_state_badge.setProperty("state", "enabled")
        right_header_layout.addWidget(right_title)
        right_header_layout.addStretch(1)
        right_header_layout.addWidget(self.viewer_state_badge)
        right_layout.addWidget(right_header)

        self.web_view_container = QStackedWidget()
        self.web_view_container.setMinimumHeight(460)
        fallback = QLabel(
            "Viewer shell is deferred until needed.\n"
            "Select legacy-web to load the embedded viewer."
        )
        fallback.setAlignment(Qt.AlignCenter)
        fallback.setWordWrap(True)
        fallback.setStyleSheet("color: #64748b; padding: 24px; border: 1px dashed #cbd5e1; border-radius: 10px;")
        self.web_view = fallback
        self.web_view_container.addWidget(fallback)
        right_layout.addWidget(self.web_view_container, 1)

        self.viewer_splitter.addWidget(left)
        self.viewer_splitter.addWidget(right)
        self.viewer_splitter.setStretchFactor(0, 3)
        self.viewer_splitter.setStretchFactor(1, 2)
        self.viewer_splitter.setSizes([920, 680])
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
        self._structure_index = IfcStructureIndex.from_snapshot(index)
        self._build_structure_tree()
        self._update_viewer_model_count(int(index.get("element_count")) if isinstance(index.get("element_count"), int) else None)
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
        if self.viewer_mode_combo is None:
            return "legacy-web"
        return self.viewer_mode_combo.currentText().strip() or "legacy-web"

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
            self.viewer_state_badge.setText(status or "Native")
            self.viewer_state_badge.setProperty("state", "enabled" if status.lower() in {"ready", "alive", "ok"} else "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()

    def _on_native_viewer_message(self, message: dict[str, object]) -> None:
        message_type = str(message.get("type") or "")
        if message_type == "stderr":
            self._append(f"[native-viewer] {message.get('message', '')}\n")
            return
        if message_type == "event":
            event = str(message.get("event") or "")
            payload = message.get("payload")
            if event == "snapshot_ready" and isinstance(payload, dict):
                source = payload.get("source") or ""
                entity_count = payload.get("entity_count") or 0
                element_count = payload.get("element_count") or 0
                self.model_info_label.setText(
                    f"Native viewer ready for {source}. Snapshot nodes: {entity_count}, elements: {element_count}."
                )
            elif event == "selection_changed" and isinstance(payload, dict):
                entity_id = payload.get("entity_id")
                cleared = bool(payload.get("cleared", entity_id is None))
                self._selected_element_payload = {
                    "cleared": cleared,
                    "entity_id": entity_id,
                    # _sync_selected_element_panel() (viewer_panel_selection_mixin.py)
                    # reads "localId", not "entity_id" - that's the key the legacy
                    # JS click payload uses and the one this shared method expects.
                    # See docs/DECISIONS.md #18.
                    "localId": payload.get("localId", entity_id),
                    "properties": payload.get("properties") or {},
                }
                self._sync_selected_element_panel()
            return
        if message_type == "response":
            status = str(message.get("status") or "")
            if status and status != "ok":
                self._append(f"[native-viewer] {status}\n")

    def _on_native_viewer_failed(self, message: str) -> None:
        self._append(f"[native-viewer] {message}\n")
        if self.viewer_mode_combo is not None:
            self.viewer_mode_combo.setCurrentText("legacy-web")
        QMessageBox.warning(self, APP_NAME, f"Native viewer failed, falling back to legacy-web.\n{message}")

    def _start_native_viewer(self, path: Path | None) -> None:
        if path is None or not path.exists():
            self.native_viewer_controller.stop()
            return
        self.native_viewer_controller.load_model(path)
        self.native_viewer_controller.heartbeat()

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
            mode_line = self._selected_mode_label()
            model_src = ""
        elif not path.exists():
            title = path.stem
            subtitle = "The path is configured, but the file is not on disk yet."
            status = "Missing file"
            path_line = str(path)
            size_line = "Size: -"
            modified_line = "Modified: -"
            mode_line = self._selected_mode_label()
            model_src = ""
        else:
            size, modified, raw_path = self._format_file_info(path)
            title = path.stem
            subtitle = "That Open / Fragments is loading the IFC model directly from the selected file."
            status = "File ready"
            path_line = raw_path
            size_line = f"Size: {size}"
            modified_line = f"Modified: {modified}"
            mode_line = self._selected_mode_label()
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

        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    :root {{
      color-scheme: light;
      --bg: #f6f8fb;
      --panel: #ffffff;
      --panel-soft: #f8fafc;
      --ink: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --accent: #059669;
      --accent-soft: #dcfce7;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      font-family: "Segoe UI", sans-serif;
      background:
        radial-gradient(circle at top left, rgba(37, 99, 235, 0.10), transparent 34%),
        radial-gradient(circle at bottom right, rgba(5, 150, 105, 0.09), transparent 28%),
        var(--bg);
      color: var(--ink);
    }}
    .shell {{
      height: 100vh;
      padding: 8px 12px 10px;
      display: flex;
      align-items: stretch;
      justify-content: stretch;
    }}
    .card {{
      width: 100%;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      box-shadow: 0 8px 20px rgba(15, 23, 42, 0.05);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      min-height: 0;
    }}
    .hero {{
      padding: 8px 12px;
      border-bottom: 1px solid var(--border);
      background:
        linear-gradient(180deg, rgba(255,255,255,0.96), rgba(248,250,252,0.96));
      display: grid;
      grid-template-columns: minmax(180px, auto) 1fr;
      gap: 8px 16px;
      align-items: center;
    }}
    .kicker {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 10px;
      letter-spacing: .08em;
      text-transform: uppercase;
      font-weight: 700;
      color: var(--muted);
    }}
    .kicker span {{
      width: 7px;
      height: 7px;
      border-radius: 999px;
      background: var(--accent);
      box-shadow: 0 0 0 3px var(--accent-soft);
    }}
    h1 {{
      margin: 0;
      font-size: 16px;
      line-height: 1.2;
      letter-spacing: 0;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    p {{
      margin: 0;
      color: var(--muted);
      line-height: 1.35;
      font-size: 12px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 6px;
      padding: 6px 12px 0;
    }}
    .toolbar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 8px 12px 0;
    }}
    .toolbar-group {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }}
    .toolbar-label {{
      font-size: 10px;
      letter-spacing: .08em;
      text-transform: uppercase;
      font-weight: 700;
      color: var(--muted);
      margin-right: 4px;
    }}
    .toolbar-button {{
      appearance: none;
      border: 1px solid var(--border);
      background: linear-gradient(180deg, #ffffff, #f8fafc);
      color: var(--ink);
      border-radius: 8px;
      height: 30px;
      padding: 0 12px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: transform 120ms ease, box-shadow 120ms ease, border-color 120ms ease;
    }}
    .toolbar-button .toolbar-icon {{
      display: inline-flex;
      width: 12px;
      height: 12px;
      margin-right: 6px;
      align-items: center;
      justify-content: center;
      flex: 0 0 auto;
    }}
    .toolbar-button .toolbar-icon svg {{
      width: 12px;
      height: 12px;
      stroke: currentColor;
      fill: none;
      stroke-width: 1.8;
      stroke-linecap: round;
      stroke-linejoin: round;
    }}
    .toolbar-button:hover {{
      border-color: #94a3b8;
      box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
      transform: translateY(-1px);
    }}
    .toolbar-button:active {{
      transform: translateY(0);
      box-shadow: none;
    }}
    .toolbar-button:disabled {{
      cursor: not-allowed;
      opacity: 0.6;
      box-shadow: none;
      transform: none;
    }}
    .toolbar-tip {{
      font-size: 11px;
      color: var(--muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .stat {{
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--panel-soft);
      padding: 6px 8px;
      min-width: 0;
    }}
    .label {{
      font-size: 9px;
      letter-spacing: .06em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 3px;
      font-weight: 700;
    }}
    .value {{
      font-size: 11px;
      line-height: 1.3;
      word-break: break-word;
    }}
    .stage {{
      margin: 8px 12px 12px;
      border: 1px dashed #cbd5e1;
      border-radius: 10px;
      background:
        linear-gradient(135deg, rgba(15,23,42,0.03), rgba(37,99,235,0.04));
      flex: 1;
      min-height: 560px;
      display: flex;
      align-items: center;
      justify-content: center;
      position: relative;
      overflow: hidden;
    }}
    .stage::before {{
      content: '';
      position: absolute;
      inset: 8px;
      border-radius: 8px;
      border: 1px solid rgba(148, 163, 184, 0.25);
      pointer-events: none;
    }}
    .stage-inner {{
      text-align: center;
      max-width: 620px;
      padding: 28px;
    }}
    .viewer-wrap {{
      position: absolute;
      inset: 0;
    }}
    #viewport {{
      width: 100%;
      height: 100%;
      display: block;
    }}
    .overlay {{
      position: absolute;
      inset: 18px auto auto 18px;
      max-width: 460px;
      background: rgba(15, 23, 42, 0.82);
      color: white;
      padding: 12px 14px;
      border-radius: 12px;
      font-size: 12px;
      line-height: 1.45;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.24);
      backdrop-filter: blur(8px);
      z-index: 3;
    }}
    .loading-badge {{
      position: absolute;
      top: 18px;
      left: 18px;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      max-width: min(420px, calc(100% - 36px));
      background: rgba(255, 255, 255, 0.9);
      color: var(--ink);
      border: 1px solid rgba(148, 163, 184, 0.35);
      border-radius: 999px;
      padding: 8px 12px;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.08);
      font-size: 12px;
      font-weight: 700;
      z-index: 4;
    }}
    .loading-badge[hidden] {{
      display: none !important;
    }}
    .loading-badge i {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: #10b981;
      display: inline-block;
      flex: 0 0 auto;
    }}
    .loading-badge span {{
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }}
    .loading-panel {{
      position: absolute;
      inset: 50% auto auto 50%;
      transform: translate(-50%, -50%);
      width: min(520px, calc(100% - 48px));
      background: rgba(255, 255, 255, 0.92);
      border: 1px solid rgba(148, 163, 184, 0.35);
      border-radius: 18px;
      box-shadow: 0 18px 42px rgba(15, 23, 42, 0.14);
      padding: 22px 24px;
      text-align: left;
      z-index: 4;
    }}
    .loading-panel[hidden] {{
      display: none !important;
    }}
    .loading-top {{
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 16px;
      margin-bottom: 14px;
    }}
    .loading-title {{
      font-size: 18px;
      font-weight: 800;
      color: var(--ink);
      margin: 0;
    }}
    .loading-subtitle {{
      margin: 6px 0 0;
      color: var(--muted);
      font-size: 12px;
      line-height: 1.45;
    }}
    .loading-bar {{
      position: relative;
      height: 10px;
      background: #e2e8f0;
      border-radius: 999px;
      overflow: hidden;
      margin: 14px 0 10px;
    }}
    .loading-bar > span {{
      display: block;
      height: 100%;
      width: 0%;
      border-radius: inherit;
      background: linear-gradient(90deg, #059669, #0ea5e9);
      transition: width 220ms ease;
    }}
    .loading-meta {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      color: var(--muted);
      font-size: 11px;
      margin-top: 2px;
    }}
    .overlay strong {{
      display: block;
      margin-bottom: 4px;
      font-size: 12px;
      letter-spacing: .04em;
    }}
    .badge {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 8px 12px;
      border-radius: 999px;
      background: rgba(5, 150, 105, 0.08);
      color: #065f46;
      font-size: 12px;
      font-weight: 700;
      margin-bottom: 14px;
    }}
    .badge i {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: #10b981;
      display: inline-block;
    }}
    .muted {{
      color: var(--muted);
      font-size: 12px;
      margin-top: 14px;
    }}
    code {{
      font-family: Consolas, monospace;
      font-size: 12px;
      background: rgba(15, 23, 42, 0.05);
      padding: 2px 6px;
      border-radius: 6px;
    }}
    @media (max-width: 960px) {{
      .hero {{ grid-template-columns: 1fr; }}
      .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      h1 {{ font-size: 14px; }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="hero">
        <div class="kicker"><span></span> IFC Viewer foundation</div>
        <h1 id="viewerTitle">{display_title}</h1>
        <p id="viewerSubtitle">{display_subtitle}</p>
      </div>
      <div class="stats">
        <div class="stat">
          <div class="label">Mode</div>
          <div class="value" id="viewerMode">{display_mode}</div>
        </div>
        <div class="stat">
          <div class="label">Status</div>
          <div class="value" id="viewerStatus">{display_status}</div>
        </div>
        <div class="stat">
          <div class="label">Path</div>
          <div class="value" id="viewerPath">{display_path}</div>
        </div>
        <div class="stat">
          <div class="label">Size</div>
          <div class="value" id="viewerSize">{display_size}</div>
        </div>
        <div class="stat">
          <div class="label">Modified</div>
          <div class="value" id="viewerModified">{display_modified}</div>
        </div>
        <div class="stat">
          <div class="label">Elements</div>
          <div class="value" id="viewerElementCount">-</div>
        </div>
      </div>
      <div class="stage">
        <div class="viewer-wrap">
          <div id="viewport" tabindex="-1"></div>
          <div class="loading-badge" id="loadingBadge" hidden>
            <i aria-hidden="true"></i>
            <span id="loadingBadgeText">IFC loaded</span>
          </div>
          <div class="loading-panel" id="loadingPanel">
            <div class="loading-top">
              <div>
                <div class="loading-title" id="loadingTitle">Loading IFC model</div>
                <p class="loading-subtitle" id="loadingSubtitle">Preparing viewer modules and building fragments. Large IFCs may stay here for a while.</p>
              </div>
            </div>
            <div class="loading-bar" aria-hidden="true"><span id="loadingBarFill"></span></div>
            <div class="loading-meta">
              <span id="loadingPhase">Waiting</span>
              <span id="loadingProgress">0%</span>
              <span id="loadingElapsed">0.0s</span>
            </div>
          </div>
          <div class="overlay" id="viewerOverlay">
            <strong id="overlayTitle">{display_status}</strong>
            <div id="overlayBody">{display_subtitle}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
  <script type="importmap">
{import_map_json}
  </script>
  <script src="qrc:///qtwebchannel/qwebchannel.js"></script>
  <script type="module">
    const INITIAL_MODEL_PATH = {initial_model_src};
    const INITIAL_MODE_LABEL = {initial_mode_label};
    const INITIAL_STATUS = {initial_status};
    const INITIAL_TITLE = {initial_title};
    const INITIAL_SUBTITLE = {initial_subtitle};
    const INITIAL_PATH = {initial_path_line};
    const INITIAL_SIZE = {initial_size_line};
    const INITIAL_MODIFIED = {initial_modified_line};
    const THATOPEN_COMPONENTS_URL = {json.dumps(THATOPEN_COMPONENTS_CDN)};
    const THATOPEN_FRAGMENTS_URL = {json.dumps(THATOPEN_FRAGMENTS_CDN)};
    const FILE_SERVER_BASE = {json.dumps(WORKSPACE_SERVER.base_url)};
    const WEB_IFC_WASM_PATH = {json.dumps(WEB_IFC_WASM_CDN)};
    const WEB_IFC_WASM_FALLBACK_PATHS = [
      WEB_IFC_WASM_PATH,
      "https://cdn.jsdelivr.net/npm/web-ifc@0.0.77/",
    ];
    const INITIAL_CAMERA_HOME = {{
      position: {{ x: 78, y: 20, z: -2.2 }},
      target: {{ x: 26, y: -4, z: 25 }},
    }};
    let OBC = null;
    let FRAGS = null;
    let THREE = null;
    let qtBridge = null;
    let homePose = {{ ...INITIAL_CAMERA_HOME }};
    let progressState = {{
      active: false,
      done: false,
      reported: 0,
      visible: 0,
      lastEventAt: 0,
      frameId: null,
      phase: "Idle",
      phaseStart: 0,
      phaseEnd: 100,
    }};
    let loadTimerId = null;
    let loadStartedAt = 0;
    const selectionResolveCache = new Map();
    const itemDataCache = new Map();
    let selectionOverlayGroup = null;
    let _persistedHighlight = null; // true when element is highlighted (worker holds persistent state)
    let _currentSelection = null;   // {{ modelId, ids, modelIdMap }} — last successfully highlighted selection
    const _transparentSelectionKeys = new Set(); // "modelId:localId" keys currently forced to 40% opacity
    let _cameraStopTimer = null;    // debounce timer to re-apply highlight after camera stops
    let _highlightKeepAliveId = null; // setInterval id for periodic highlight refresh

    const viewerTitle = document.getElementById("viewerTitle");
    const viewerSubtitle = document.getElementById("viewerSubtitle");
    const viewerMode = document.getElementById("viewerMode");
    const viewerStatus = document.getElementById("viewerStatus");
    const viewerPath = document.getElementById("viewerPath");
    const viewerSize = document.getElementById("viewerSize");
    const viewerModified = document.getElementById("viewerModified");
    const overlayTitle = document.getElementById("overlayTitle");
    const overlayBody = document.getElementById("overlayBody");
    const overlay = document.getElementById("viewerOverlay");
    const loadingBadge = document.getElementById("loadingBadge");
    const loadingBadgeText = document.getElementById("loadingBadgeText");
    const loadingPanel = document.getElementById("loadingPanel");
    const loadingTitle = document.getElementById("loadingTitle");
    const loadingSubtitle = document.getElementById("loadingSubtitle");
    const loadingPhase = document.getElementById("loadingPhase");
    const loadingProgress = document.getElementById("loadingProgress");
    const loadingElapsed = document.getElementById("loadingElapsed");
    const loadingBarFill = document.getElementById("loadingBarFill");
    const viewerViewport = document.getElementById("viewport");
    const toolbarTip = document.getElementById("toolbarTip");
    const viewButtons = Array.from(document.querySelectorAll("[data-view-action]"));

    viewerTitle.textContent = INITIAL_TITLE;
    viewerSubtitle.textContent = INITIAL_SUBTITLE;
    viewerMode.textContent = INITIAL_MODE_LABEL;
    viewerStatus.textContent = INITIAL_STATUS;
    viewerPath.textContent = INITIAL_PATH;
    viewerSize.textContent = INITIAL_SIZE;
    viewerModified.textContent = INITIAL_MODIFIED;
    overlayTitle.textContent = INITIAL_STATUS;
    overlayBody.textContent = INITIAL_SUBTITLE;
    setToolbarEnabled(false);
    setLoadingState("Loading IFC model", "Preparing viewer modules and building fragments.", "Waiting", 0);
    setLoadedBadge(false);

    function clearSelectionCaches() {{
      selectionResolveCache.clear();
      itemDataCache.clear();
      clearSelectionOverlay();
    }}

    function setToolbarEnabled(enabled) {{
      for (const button of viewButtons) {{
        button.disabled = !enabled;
      }}
      if (toolbarTip) {{
        toolbarTip.textContent = enabled
          ? "Toolbar is active. Camera actions work now; element picking bridge is ready for the next step."
          : "Toolbar is waiting for IFC load.";
      }}
    }}

    function setOverlay(title, body, visible = true) {{
      overlayTitle.textContent = title;
      overlayBody.textContent = body;
      overlay.style.display = visible ? "block" : "none";
    }}

    function reportViewerFatalError(title, error) {{
      const message = String(error && error.message ? error.message : error);
      console.error(title, error);
      setToolbarEnabled(false);
      hideLoadingState();
      setLoadedBadge(false);
      setStatus(title, message);
      setOverlay(title, message, true);
    }}

    window.addEventListener("error", (event) => {{
      const error = event?.error ?? event?.message ?? "Unknown viewer error";
      reportViewerFatalError("Viewer runtime error", error);
    }});

    window.addEventListener("unhandledrejection", (event) => {{
      const reason = event?.reason ?? "Unhandled viewer promise rejection";
      reportViewerFatalError("Viewer promise rejection", reason);
    }});

    function setLoadingState(title, subtitle, phase, progress) {{
      if (loadingPanel) {{
        loadingPanel.hidden = false;
      }}
      setLoadedBadge(false);
      if (loadingTitle) {{
        loadingTitle.textContent = title;
      }}
      if (loadingSubtitle) {{
        loadingSubtitle.textContent = subtitle;
      }}
      if (loadingPhase) {{
        loadingPhase.textContent = phase;
      }}
      const pct = Math.max(0, Math.min(100, Math.round(Number(progress) || 0)));
      if (loadingProgress) {{
        loadingProgress.textContent = `${{pct}}%`;
      }}
      if (loadingBarFill) {{
        loadingBarFill.style.width = `${{pct}}%`;
      }}
      updateLoadingElapsed();
    }}

    function hideLoadingState() {{
      if (loadingPanel) {{
        loadingPanel.hidden = true;
      }}
    }}

    function finishLoadingUI(message) {{
      stopProgressAnimation();
      hideLoadingState();
      clearLoadTimer();
      const elapsed = updateLoadingElapsed();
      setLoadedBadge(true, message || `IFC loaded in ${{elapsed.toFixed(1)}}s`);
    }}

    function setLoadedBadge(visible, text) {{
      if (loadingBadge) {{
        loadingBadge.hidden = !visible;
      }}
      if (loadingBadgeText && typeof text === "string" && text) {{
        loadingBadgeText.textContent = text;
      }}
    }}

    function clearLoadTimer() {{
      if (loadTimerId !== null) {{
        window.clearInterval(loadTimerId);
        loadTimerId = null;
      }}
    }}

    function updateLoadingElapsed() {{
      const elapsed = loadStartedAt > 0 ? (performance.now() - loadStartedAt) / 1000 : 0;
      if (loadingElapsed) {{
        loadingElapsed.textContent = `${{elapsed.toFixed(1)}}s`;
      }}
      if (loadingPhase && loadingTitle && progressState.phase === "Parsing" && elapsed >= 12) {{
        loadingPhase.textContent = "Still parsing";
        loadingTitle.textContent = "Large IFC is still loading";
        if (loadingSubtitle) {{
          loadingSubtitle.textContent = "The file is being parsed. Large IFCs can take a long time here, but the app is still working.";
        }}
        setLoadedBadge(true, `Still parsing after ${{elapsed.toFixed(1)}}s`);
      }}
      return elapsed;
    }}

    function startLoadTimer() {{
      loadStartedAt = performance.now();
      updateLoadingElapsed();
      clearLoadTimer();
      loadTimerId = window.setInterval(updateLoadingElapsed, 200);
    }}

    function setStatus(status, subtitle) {{
      viewerStatus.textContent = status;
      overlayTitle.textContent = status;
      overlayBody.textContent = subtitle;
      overlay.style.display = subtitle ? "block" : "none";
      if (status === "Ready") {{
        finishLoadingUI();
      }}
    }}

    function renderProgress(value) {{
      const pct = Math.max(0, Math.min(100, Math.round(value)));
      const phase = progressState.phase || "Loading";
      viewerStatus.textContent = `${{phase}} ${{pct}}%`;
      overlayTitle.textContent = "Converting IFC";
      overlayBody.textContent = `${{phase}} · ${{pct}}%`;
      overlay.style.display = "block";
      setLoadingState("Loading IFC model", "Preparing viewer modules and building fragments.", phase, pct);
    }}

    function setProgressPhase(phase, start, end) {{
      progressState.phase = phase;
      progressState.phaseStart = Math.max(0, Math.min(100, Number(start) || 0));
      progressState.phaseEnd = Math.max(progressState.phaseStart, Math.min(100, Number(end) || 100));
      progressState.done = false;
      progressState.lastEventAt = performance.now();
      progressState.reported = Math.max(progressState.phaseStart, Math.min(progressState.phaseEnd, progressState.reported));
      progressState.visible = Math.max(progressState.phaseStart, Math.min(progressState.phaseEnd, progressState.visible));
    }}

    function mapProgressToPhase(progress) {{
      const raw = Math.max(0, Math.min(100, Number(progress) || 0));
      const span = Math.max(1, progressState.phaseEnd - progressState.phaseStart);
      return progressState.phaseStart + (raw / 100) * span;
    }}

    function stopProgressAnimation() {{
      progressState.active = false;
      if (progressState.frameId !== null) {{
        window.cancelAnimationFrame(progressState.frameId);
        progressState.frameId = null;
      }}
    }}

    function tickProgress() {{
      if (!progressState.active) {{
        progressState.frameId = null;
        return;
      }}

      const now = performance.now();
      const idleMs = Math.max(0, now - progressState.lastEventAt);
      const driftCap = progressState.done
        ? progressState.phaseEnd
        : Math.min(progressState.phaseEnd, progressState.reported + Math.min(45, idleMs / 180));
      const target = Math.max(progressState.reported, driftCap);
      const delta = target - progressState.visible;

      if (Math.abs(delta) < 0.15) {{
        progressState.visible = target;
      }} else {{
        progressState.visible += delta * 0.09 + Math.sign(delta) * 0.12;
      }}

      renderProgress(progressState.visible);

      if (progressState.done && progressState.visible >= 99.5) {{
        progressState.visible = 100;
        renderProgress(100);
        stopProgressAnimation();
        return;
      }}

      progressState.frameId = window.requestAnimationFrame(tickProgress);
    }}

    function setProgress(progress) {{
      const clamped = mapProgressToPhase(progress);
      progressState.active = true;
      progressState.lastEventAt = performance.now();
      progressState.reported = Math.max(progressState.reported, clamped);
      if (clamped >= progressState.phaseEnd) {{
        progressState.done = true;
        progressState.reported = progressState.phaseEnd;
      }}
      if (progressState.frameId === null) {{
        progressState.frameId = window.requestAnimationFrame(tickProgress);
      }}
    }}

    function fileUrl(path) {{
      return new URL(`__file__?path=${{encodeURIComponent(path)}}`, FILE_SERVER_BASE).toString();
    }}

    function withTimeout(promise, timeoutMs, label) {{
      return Promise.race([
        promise,
        new Promise((_, reject) => {{
          window.setTimeout(() => reject(new Error(`${{label}} timed out after ${{Math.round(timeoutMs / 1000)}}s`)), timeoutMs);
        }}),
      ]);
    }}

    function reportToolbarAction(action) {{
      if (qtBridge && typeof qtBridge.reportToolbarAction === "function") {{
        qtBridge.reportToolbarAction(action);
      }}
    }}

    function reportElementClick(payload) {{
      if (qtBridge && typeof qtBridge.reportElementClick === "function") {{
        qtBridge.reportElementClick(JSON.stringify(payload ?? {{}}));
      }}
    }}

    function reportVisibilityAction(payload) {{
      if (qtBridge && typeof qtBridge.reportVisibilityAction === "function") {{
        qtBridge.reportVisibilityAction(JSON.stringify(payload ?? {{}}));
      }}
    }}

    const DEFAULT_MODEL_ID = "ifc-model";

    function inferModelId(model, fragments) {{
      const candidates = [
        model?.modelId,
        model?.id,
        model?.uuid,
        model?.name,
        model?.modelID,
        window.__thatOpenModelId,
      ];
      for (const candidate of candidates) {{
        if (candidate !== null && candidate !== undefined && String(candidate).trim()) {{
          return String(candidate);
        }}
      }}
      try {{
        const list = fragments?.list;
        if (list && typeof list.keys === "function") {{
          for (const id of list.keys()) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Unable to infer model id from fragments list", error);
      }}
      return null;
    }}

    function setCurrentModelId(modelId) {{
      if (!modelId) {{
        return;
      }}
      window.__thatOpenModelId = String(modelId);
      if (window.__viewerSelectionController) {{
        window.__viewerSelectionController.currentModelId = String(modelId);
      }}
    }}

    function resolveSelectionModelId(explicitModelId = null) {{
      const candidate = explicitModelId ?? window.__thatOpenModelId ?? window.__viewerSelectionController?.currentModelId ?? null;
      return candidate ? String(candidate) : null;
    }}

    function getActiveModelId(app, explicitModelId = null) {{
      const resolved = resolveSelectionModelId(explicitModelId);
      if (resolved && app?.fragments?.list?.get && app.fragments.list.get(resolved)) {{
        return resolved;
      }}
      if (app?.fragments?.list?.get && app.fragments.list.get(DEFAULT_MODEL_ID)) {{
        return DEFAULT_MODEL_ID;
      }}
      const list = app?.fragments?.list;
      try {{
        if (list && typeof list.keys === "function") {{
          for (const id of list.keys()) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
        if (list && typeof list[Symbol.iterator] === "function") {{
          for (const [id] of list) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Unable to resolve active model id", error);
      }}
      return resolved;
    }}

    function makeSelectionMaterial() {{
      return {{
        color: new THREE.Color("#00d5ff"),
        renderedFaces: 1,  // RenderedFaces.TWO = DoubleSide — highlight visible from both sides
        opacity: 1,
        transparent: false,
      }};
    }}

    function setGridVisible(visible) {{
      const app = window.__thatOpen;
      const world = app?.world;
      if (!app || !world) {{
        return false;
      }}
      try {{
        const gridsManager = app.components?.get?.(OBC.Grids);
        const grid = gridsManager?.list?.get?.(world.uuid) ?? null;
        if (grid && grid.config) {{
          grid.config.visible = visible;
          return true;
        }}
        console.warn("Grid visibility toggle: grid instance not found for this world", grid);
      }} catch (error) {{
        console.warn("Grid visibility toggle failed", error);
      }}
      return false;
    }}

    function startHighlightKeepAlive() {{
      return;
    }}

    function stopHighlightKeepAlive() {{
      if (_highlightKeepAliveId !== null) {{
        clearInterval(_highlightKeepAliveId);
        _highlightKeepAliveId = null;
      }}
    }}

    function disposeObject3D(object) {{
      object.traverse?.((child) => {{
        child.geometry?.dispose?.();
        if (Array.isArray(child.material)) {{
          for (const material of child.material) {{
            material?.dispose?.();
          }}
        }} else {{
          child.material?.dispose?.();
        }}
      }});
    }}

    function clearSelectionOverlay() {{
      if (!selectionOverlayGroup) {{
        const app = window.__thatOpen;
        const scene = app?.world?.scene?.three;
        if (scene) {{
          const stale = [];
          scene.traverse((child) => {{
            if (child?.name === "codex-selection-overlay") {{
              stale.push(child);
            }}
          }});
          for (const object of stale) {{
            object.parent?.remove(object);
            disposeObject3D(object);
          }}
        }}
        return;
      }}
      selectionOverlayGroup.parent?.remove(selectionOverlayGroup);
      disposeObject3D(selectionOverlayGroup);
      selectionOverlayGroup = null;
    }}

    function firstModelIdMapEntry(modelIdMap) {{
      if (!modelIdMap || typeof modelIdMap !== "object") {{
        return null;
      }}
      for (const [modelId, rawIds] of Object.entries(modelIdMap)) {{
        const ids = Array.from(rawIds ?? []).filter((value) => Number.isInteger(value));
        if (modelId && ids.length > 0) {{
          return {{ modelId, ids, modelIdMap: {{ [modelId]: new Set(ids) }} }};
        }}
      }}
      return null;
    }}

    function selectionCacheKey(selection) {{
      const modelId = selection?.modelId === null || selection?.modelId === undefined ? "" : String(selection.modelId);
      const localIds = Array.isArray(selection?.localIds)
        ? selection.localIds.filter((value) => Number.isInteger(value)).join(",")
        : "";
      const globalIds = Array.isArray(selection?.globalIds)
        ? selection.globalIds.filter((value) => typeof value === "string" && value.trim()).join(",")
        : "";
      return `${{modelId}}|${{localIds}}|${{globalIds}}`;
    }}

    async function getCachedItemData(model, modelId, localId) {{
      if (!model || typeof model.getItemsData !== "function" || !Number.isInteger(localId)) {{
        return null;
      }}
      const key = `${{modelId}}:${{localId}}`;
      if (itemDataCache.has(key)) {{
        return itemDataCache.get(key);
      }}
      // Request relations (IsDefinedBy gives us Psets)
      let data = null;
      try {{
        const opts = {{ includeRelations: ["IsDefinedBy", "IsGroupedBy", "HasAssociations"] }};
        [data] = await model.getItemsData([localId], opts);
      }} catch (_e) {{
        // Fallback: no relation options
        [data] = await model.getItemsData([localId]);
      }}
      const normalized = data ?? null;
      itemDataCache.set(key, normalized);
      return normalized;
    }}

    async function resolveSelectionItems(app, selection) {{
      const cacheKey = selectionCacheKey(selection);
      if (selectionResolveCache.has(cacheKey)) {{
        return selectionResolveCache.get(cacheKey);
      }}
      const globalIds = Array.isArray(selection?.globalIds)
        ? selection.globalIds.filter((value) => typeof value === "string" && value.trim())
        : [];
      if (globalIds.length > 0 && app?.fragments && typeof app.fragments.guidsToModelIdMap === "function") {{
        try {{
          const modelIdMap = await app.fragments.guidsToModelIdMap(globalIds);
          const entry = firstModelIdMapEntry(modelIdMap);
          if (entry) {{
            selectionResolveCache.set(cacheKey, entry);
            return entry;
          }}
        }} catch (error) {{
          console.warn("Unable to resolve selection by GlobalId", error);
        }}
      }}

      const modelId = getActiveModelId(app, selection?.modelId ?? null);
      const ids = Array.isArray(selection?.localIds)
        ? selection.localIds.filter((value) => Number.isInteger(value))
        : [];
      if (!modelId || ids.length === 0 || !app?.fragments?.list?.get(modelId)) {{
        return null;
      }}
      const entry = {{ modelId, ids, modelIdMap: {{ [modelId]: new Set(ids) }} }};
      selectionResolveCache.set(cacheKey, entry);
      return entry;
    }}

    function normalizeModelIdMap(modelIdMap) {{
      const normalized = {{}};
      if (!modelIdMap || typeof modelIdMap !== "object") {{
        return normalized;
      }}
      for (const [modelId, rawIds] of Object.entries(modelIdMap)) {{
        const ids = Array.from(rawIds ?? []).filter((value) => Number.isInteger(value));
        if (modelId && ids.length > 0) {{
          normalized[modelId] = ids;
        }}
      }}
      return normalized;
    }}

    function countModelIdMapItems(modelIdMap) {{
      return Object.values(normalizeModelIdMap(modelIdMap)).reduce((total, ids) => total + ids.length, 0);
    }}

    async function resetAllFragmentsVisible(app) {{
      const fragments = app?.fragments;
      if (!fragments?.list) {{
        return false;
      }}
      let handled = false;
      if (typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, model] of fragments.list) {{
          if (!model) {{
            continue;
          }}
          if (typeof model.resetVisible === "function") {{
            await model.resetVisible();
            handled = true;
            continue;
          }}
          if (typeof model.setVisible === "function") {{
            await model.setVisible(undefined, true);
            handled = true;
            continue;
          }}
          if (typeof model.setVisibility === "function") {{
            await model.setVisibility(undefined, true);
            handled = true;
            continue;
          }}
        }}
      }}
      if (!handled && typeof fragments.resetVisible === "function") {{
        await fragments.resetVisible();
        handled = true;
      }}
      if (!handled && fragments.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      return handled;
    }}

    async function setSelectionVisibility(app, resolved, visible) {{
      const fragments = app?.fragments;
      if (!fragments || !resolved) {{
        return false;
      }}
      const normalized = normalizeModelIdMap(resolved.modelIdMap);
      let handled = false;
      for (const [modelId, ids] of Object.entries(normalized)) {{
        const model = fragments.list?.get(modelId);
        if (!model) {{
          continue;
        }}
        if (typeof model.setVisible === "function") {{
          await model.setVisible(ids, visible);
          handled = true;
          continue;
        }}
        if (typeof model.setVisibility === "function") {{
          await model.setVisibility(ids, visible);
          handled = true;
          continue;
        }}
        if (visible && typeof model.show === "function") {{
          await model.show(ids);
          handled = true;
          continue;
        }}
        if (!visible && typeof model.hide === "function") {{
          await model.hide(ids);
          handled = true;
          continue;
        }}
      }}
      if (handled && fragments.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      return handled;
    }}

    async function hideSelectionWithFallback(app, resolved) {{
      const hider = app?.components?.get?.(OBC.Hider);
      const normalized = normalizeModelIdMap(resolved?.modelIdMap);
      if (hider && typeof hider.set === "function") {{
        await hider.set(false, normalized);
        return true;
      }}
      return setSelectionVisibility(app, resolved, false);
    }}

    async function isolateSelectionWithFallback(app, resolved) {{
      const hider = app?.components?.get?.(OBC.Hider);
      const normalized = normalizeModelIdMap(resolved?.modelIdMap);
      if (!Object.keys(normalized).length) {{
        return false;
      }}
      if (hider && typeof hider.isolate === "function") {{
        await hider.isolate(normalized);
        return true;
      }}
      if (hider && typeof hider.set === "function") {{
        await hider.set(false);
        await hider.set(true, normalized);
        return true;
      }}
      const fragments = app?.fragments;
      if (!fragments?.list) {{
        return false;
      }}
      if (typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, model] of fragments.list) {{
          if (!model) {{
            continue;
          }}
          if (typeof model.setVisible === "function") {{
            await model.setVisible(undefined, false);
          }} else if (typeof model.setVisibility === "function") {{
            await model.setVisibility(undefined, false);
          }} else if (typeof model.hide === "function") {{
            await model.hide();
          }}
        }}
      }}
      await setSelectionVisibility(app, resolved, true);
      return true;
    }}

    async function setSelectionOpacity(app, resolved, opacityValue) {{
      const fragments = app?.fragments;
      if (!fragments || !resolved) {{
        return false;
      }}
      const normalized = normalizeModelIdMap(resolved.modelIdMap);
      let handled = false;
      for (const [modelId, ids] of Object.entries(normalized)) {{
        const model = fragments.list?.get(modelId);
        if (!model) {{
          continue;
        }}
        if (typeof model.setOpacity === "function") {{
          await model.setOpacity(ids, opacityValue);
          handled = true;
          continue;
        }}
        if (typeof model.resetOpacity === "function" && opacityValue >= 1) {{
          await model.resetOpacity(ids);
          handled = true;
          continue;
        }}
      }}
      if (handled && fragments.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      return handled;
    }}

    async function toggleSelectionTransparency(app, resolved) {{
      const normalized = normalizeModelIdMap(resolved?.modelIdMap);
      const keys = [];
      for (const [modelId, ids] of Object.entries(normalized)) {{
        for (const id of ids) {{
          keys.push(`${{modelId}}:${{id}}`);
        }}
      }}
      if (!keys.length) {{
        return false;
      }}
      const makeTransparent = !keys.every((key) => _transparentSelectionKeys.has(key));
      const success = await setSelectionOpacity(app, resolved, makeTransparent ? 0.4 : 1);
      if (!success) {{
        return false;
      }}
      for (const key of keys) {{
        if (makeTransparent) {{
          _transparentSelectionKeys.add(key);
        }} else {{
          _transparentSelectionKeys.delete(key);
        }}
      }}
      return true;
    }}

    function visibilityActionLabel(action, count) {{
      if (action === "hide") {{
        return `Hidden: ${{count}} elements`;
      }}
      if (action === "isolate") {{
        return `Isolated: ${{count}} elements`;
      }}
      if (action === "transparent") {{
        return `Transparency toggled: ${{count}} elements`;
      }}
      return "All elements visible";
    }}

    async function applyVisibilityAction(action, selection) {{
      const app = window.__thatOpen;
      if (!app) {{
        const message = "Load an IFC model before changing visibility.";
        setOverlay("Viewer is not ready", message, true);
        reportVisibilityAction({{ ok: false, action, message }});
        return false;
      }}

      if (action === "showAll") {{
        try {{
          const hider = app?.components?.get?.(OBC.Hider);
          let success = false;
          if (hider && typeof hider.set === "function") {{
            await hider.set(true);
            success = true;
          }} else {{
            success = await resetAllFragmentsVisible(app);
          }}
          if (!success) {{
            throw new Error("Visibility changes are not supported by the loaded viewer runtime.");
          }}
          const message = visibilityActionLabel(action, 0);
          if (app.fragments?.core && typeof app.fragments.core.update === "function") {{
            await app.fragments.core.update(true);
          }}
          setOverlay(message, "Visibility restored for the whole model.", true);
          reportVisibilityAction({{ ok: true, action, count: 0, message }});
          return true;
        }} catch (error) {{
          const message = String(error && error.message ? error.message : error);
          setOverlay("Visibility action failed", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
      }}

      try {{
        const resolved = await resolveSelectionItems(app, selection);
        if (!resolved) {{
          const message = "No active tree row selected.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        const count = countModelIdMapItems(resolved.modelIdMap);
        if (!count) {{
          const message = "No resolved IFC elements available for visibility.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        let success = false;
        if (action === "hide") {{
          success = await hideSelectionWithFallback(app, resolved);
        }} else if (action === "isolate") {{
          success = await isolateSelectionWithFallback(app, resolved);
        }} else if (action === "transparent") {{
          success = await toggleSelectionTransparency(app, resolved);
        }} else {{
          throw new Error(`Unsupported visibility action: ${{action}}`);
        }}
        if (!success) {{
          const message = "Visibility changes are not supported by the loaded viewer runtime.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        const message = visibilityActionLabel(action, count);
        let overlayBody = "Only the requested elements are visible.";
        if (action === "hide") {{
          overlayBody = "Selected elements are now hidden.";
        }} else if (action === "transparent") {{
          overlayBody = "Selected elements' transparency was toggled.";
        }}
        setOverlay(message, overlayBody, true);
        reportVisibilityAction({{ ok: true, action, count, message }});
        if (app.fragments?.core && typeof app.fragments.core.update === "function") {{
          await app.fragments.core.update(true);
        }}
        return true;
      }} catch (error) {{
        const message = String(error && error.message ? error.message : error);
        setOverlay("Visibility action failed", message, true);
        reportVisibilityAction({{ ok: false, action, message }});
        return false;
      }}
    }}

    function setupQtBridge() {{
      return new Promise((resolve) => {{
        if (typeof QWebChannel === "undefined" || typeof qt === "undefined" || !qt.webChannelTransport) {{
          resolve(false);
          return;
        }}
        new QWebChannel(qt.webChannelTransport, (channel) => {{
          qtBridge = channel.objects.viewerBridge || null;
          resolve(Boolean(qtBridge));
        }});
      }});
    }}

    function getControls() {{
      return window.__thatOpen?.world?.camera?.controls ?? null;
    }}

    function getTargetVector() {{
      const controls = getControls();
      const target = new THREE.Vector3();
      if (controls && typeof controls.getTarget === "function") {{
        controls.getTarget(target);
      }} else if (controls && controls.target) {{
        target.copy(controls.target);
      }}
      return target;
    }}

    function getPositionVector() {{
      const controls = getControls();
      const position = new THREE.Vector3();
      if (controls && typeof controls.getPosition === "function") {{
        controls.getPosition(position);
      }} else if (controls && controls.position) {{
        position.copy(controls.position);
      }}
      return position;
    }}

    function readItemValue(itemData, key) {{
      const value = itemData?.[key];
      if (value && typeof value === "object" && "value" in value) {{
        return value.value;
      }}
      return value ?? null;
    }}

    function buildSelectionLabel(itemData, localId, modelId) {{
      const name = readItemValue(itemData, "Name") ?? readItemValue(itemData, "name") ?? readItemValue(itemData, "ObjectType") ?? readItemValue(itemData, "Tag");
      const ifcClass = readItemValue(itemData, "type") ?? readItemValue(itemData, "className");
      return name || ifcClass || `Element #${{localId}}`;
    }}

    function toSelectionText(value) {{
      if (value === null || value === undefined) {{
        return "";
      }}
      if (typeof value === "string") {{
        return value.trim();
      }}
      if (typeof value === "number" || typeof value === "boolean") {{
        return String(value);
      }}
      if (Array.isArray(value)) {{
        return value.map((item) => toSelectionText(item)).filter(Boolean).join(", ");
      }}
      if (typeof value === "object") {{
        if ("value" in value && Object.keys(value).length <= 4) {{
          return toSelectionText(value.value);
        }}
        if ("Name" in value) {{
          return toSelectionText(value.Name);
        }}
        if ("name" in value) {{
          return toSelectionText(value.name);
        }}
        if ("LongName" in value) {{
          return toSelectionText(value.LongName);
        }}
        if ("label" in value) {{
          return toSelectionText(value.label);
        }}
      }}
      return String(value);
    }}

    function walkSelectionData(root, visitor, seen = new Set()) {{
      if (!root || typeof root !== "object" || seen.has(root)) {{
        return false;
      }}
      seen.add(root);
      if (visitor(root) === true) {{
        return true;
      }}
      if (Array.isArray(root)) {{
        for (const item of root) {{
          if (walkSelectionData(item, visitor, seen)) {{
            return true;
          }}
        }}
        return false;
      }}
      for (const value of Object.values(root)) {{
        if (walkSelectionData(value, visitor, seen)) {{
          return true;
        }}
      }}
      return false;
    }}

    function findSelectionNodeByType(root, typeName) {{
      const needle = String(typeName || "").toLowerCase();
      let match = null;
      walkSelectionData(root, (node) => {{
        const nodeType = toSelectionText(
          readItemValue(node, "type") ??
          readItemValue(node, "className") ??
          readItemValue(node, "ifcClass")
        ).toLowerCase();
        if (nodeType && nodeType.includes(needle)) {{
          match = node;
          return true;
        }}
        return false;
      }});
      return match;
    }}

    function findSelectionValue(root, keys) {{
      const lookup = new Set(keys.map((key) => String(key).toLowerCase()));
      let match = null;
      walkSelectionData(root, (node) => {{
        if (!node || typeof node !== "object") {{
          return false;
        }}
        for (const [key, value] of Object.entries(node)) {{
          if (!lookup.has(String(key).toLowerCase())) {{
            continue;
          }}
          const text = toSelectionText(value);
          if (text) {{
            match = text;
            return true;
          }}
        }}
        return false;
      }});
      return match;
    }}

    function getSelectionDisplayName(node, fallback = "-") {{
      if (!node) {{
        return fallback;
      }}
      return (
        toSelectionText(readItemValue(node, "Name")) ||
        toSelectionText(readItemValue(node, "LongName")) ||
        toSelectionText(readItemValue(node, "name")) ||
        toSelectionText(readItemValue(node, "ObjectType")) ||
        toSelectionText(readItemValue(node, "Tag")) ||
        fallback
      );
    }}

    function buildSelectionHierarchy(itemData, label) {{
      const projectNode = findSelectionNodeByType(itemData, "IfcProject");
      const buildingNode = findSelectionNodeByType(itemData, "IfcBuilding");
      const storeyNode = findSelectionNodeByType(itemData, "IfcBuildingStorey");
      const project = getSelectionDisplayName(projectNode, findSelectionValue(itemData, ["Project"]) || "-");
      const building = getSelectionDisplayName(buildingNode, findSelectionValue(itemData, ["Building"]) || "-");
      const storey = getSelectionDisplayName(storeyNode, findSelectionValue(itemData, ["Storey", "Level", "Floor"]) || "-");
      return {{
        project,
        building,
        storey,
        hierarchy: [
          {{ level: "Project", value: project }},
          {{ level: "Building", value: building }},
          {{ level: "Storey", value: storey }},
          {{ level: "Element", value: label }},
        ],
      }};
    }}

    function collectSelectionProperties(itemData, modelId, localId, label, hierarchy) {{
      const entries = [];
      const seen = new Set();
      const add = (name, value) => {{
        const text = toSelectionText(value);
        if (!name || !text) {{
          return;
        }}
        const key = `${{name}}::${{text}}`;
        if (seen.has(key)) {{
          return;
        }}
        seen.add(key);
        entries.push({{ label: name, value: text }});
      }};

      add("Element", label);
      add("Class", readItemValue(itemData, "type") ?? readItemValue(itemData, "className") ?? readItemValue(itemData, "ifcClass"));
      add("Name", readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"));
      add("GlobalId", readItemValue(itemData, "GlobalId"));
      add("ObjectType", readItemValue(itemData, "ObjectType"));
      add("PredefinedType", readItemValue(itemData, "PredefinedType"));
      add("Tag", readItemValue(itemData, "Tag"));
      add("Description", readItemValue(itemData, "Description"));
      add("Model", modelId);
      add("LocalId", localId);
      add("Project", hierarchy.project);
      add("Building", hierarchy.building);
      add("Storey", hierarchy.storey);

      if (itemData && typeof itemData === "object") {{
        for (const [key, value] of Object.entries(itemData)) {{
          if (value && typeof value === "object" && !Array.isArray(value)) {{
            if ("label" in value && "value" in value) {{
              add(String(value.label ?? key), value.value);
            }}
            continue;
          }}
          if (["properties", "hierarchy", "psets", "propertySets", "relations"].includes(key)) {{
            continue;
          }}
          if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {{
            const normalized = String(key).trim();
            if (normalized && normalized.length <= 40) {{
              add(normalized, value);
            }}
          }}
        }}
      }}

      return entries.slice(0, 14);
    }}

    async function getPsetsViaIndexer(components, model, localId) {{
      const groups = [];
      try {{
        const indexer = components.get(OBC.IfcRelationsIndexer);
        if (!indexer) return groups;
        // IsDefinedBy: element → IfcRelDefinesByProperties → Pset
        const psetIds = indexer.getEntityRelations(model, localId, "IsDefinedBy");
        if (!psetIds || psetIds.length === 0) return groups;
        for (const psetId of psetIds) {{
          const [psetData] = await model.getItemsData([psetId]);
          if (!psetData) continue;
          const psetName = psetData.Name?.value ?? `Pset_${{psetId}}`;
          // HasProperties: Pset → individual IfcPropertySingleValue entries
          const propIds = indexer.getEntityRelations(model, psetId, "HasProperties");
          if (!propIds || propIds.length === 0) continue;
          const propItems = await model.getItemsData(propIds);
          const props = [];
          for (const propData of propItems) {{
            if (!propData) continue;
            const name = propData.Name?.value;
            const nomVal = propData.NominalValue?.value
              ?? propData.LengthValue?.value
              ?? propData.AreaValue?.value
              ?? propData.VolumeValue?.value
              ?? propData.WeightValue?.value
              ?? propData.CountValue?.value
              ?? propData.Value?.value;
            if (name != null && nomVal != null) {{
              props.push({{ label: String(name), value: String(nomVal), unit: "" }});
            }}
          }}
          if (props.length > 0) groups.push({{ name: String(psetName), props }});
        }}
      }} catch (e) {{
        console.warn("getPsetsViaIndexer failed", e);
      }}
      return groups;
    }}

    function configureCameraClipping(camera) {{
      const camera3d = camera?.three ?? camera?.camera ?? camera;
      if (!camera3d) {{
        return;
      }}
      // Base near/far on the camera-to-target distance so the clip planes
      // scale with the model actually being viewed (its own size, not the
      // model's absolute offset from the world origin, which Revit exports
      // can place arbitrarily far away). A fixed static range either clips
      // large/offset models entirely or, if left too wide, loses depth
      // precision at distance and causes thin geometry (e.g. rebar) to
      // z-fight/bleed through solid elements when zoomed out.
      let distance = 0;
      try {{
        const position = getPositionVector();
        const target = getTargetVector();
        distance = position.distanceTo(target);
      }} catch (error) {{
        distance = 0;
      }}
      if (!Number.isFinite(distance) || distance <= 0) {{
        camera3d.near = 0.1;
        camera3d.far = 1000000;
      }} else {{
        camera3d.near = Math.min(Math.max(distance * 0.0005, 0.01), 5);
        camera3d.far = Math.max(distance * 50, 1000);
      }}
      if (typeof camera3d.updateProjectionMatrix === "function") {{
        camera3d.updateProjectionMatrix();
      }}
    }}

    async function applyCameraPreset(action) {{
      const app = window.__thatOpen;
      if (!app) {{
        setOverlay("Viewer is not ready", "Load an IFC first before using camera tools.");
        return;
      }}

      const controls = getControls();
      if (!controls) {{
        setOverlay("Viewer controls missing", "Camera controls are not ready yet.");
        return;
      }}

      if (action === "fit") {{
        viewerStatus.textContent = "Fitting view";
        setLoadingState("Viewer ready", "The IFC is loaded. Framing the model to the current view.", "Ready", 100);
        hideLoadingState();
        await app.world.camera.fitToItems();
        configureCameraClipping(app.world.camera);
        app.fragments.core.update(true);
        reportToolbarAction("fit");
        setOverlay("View fitted", "Camera framed to the loaded IFC model.", true);
        return;
      }}

      const target = getTargetVector();
      const position = getPositionVector();
      const distance = Math.max(position.distanceTo(target), 50);

      async function moveTo(x, y, z, label, message) {{
        await controls.setLookAt(x, y, z, target.x, target.y, target.z, true);
        app.fragments.core.update(true);
        reportToolbarAction(action);
        setOverlay(label, message, true);
      }}

      if (action === "reset") {{
        const pose = homePose || INITIAL_CAMERA_HOME;
        await controls.setLookAt(
          pose.position.x,
          pose.position.y,
          pose.position.z,
          pose.target.x,
          pose.target.y,
          pose.target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("reset");
        setOverlay("View reset", "Camera returned to the default shell pose.", true);
        return;
      }}

      if (action === "front") {{
        await moveTo(
          target.x,
          target.y + distance * 1.8,
          target.z + distance * 0.06,
          "Front view",
          "Camera switched to a front elevation."
        );
        return;
      }}

      if (action === "back") {{
        await moveTo(
          target.x,
          target.y - distance * 1.8,
          target.z + distance * 0.06,
          "Back view",
          "Camera switched to a back elevation."
        );
        return;
      }}

      if (action === "left") {{
        await moveTo(
          target.x - distance * 1.8,
          target.y,
          target.z + distance * 0.06,
          "Left view",
          "Camera switched to a left-side elevation."
        );
        return;
      }}

      if (action === "right") {{
        await moveTo(
          target.x + distance * 1.8,
          target.y,
          target.z + distance * 0.06,
          "Right view",
          "Camera switched to a right-side elevation."
        );
        return;
      }}

      if (action === "top") {{
        await controls.setLookAt(
          target.x,
          target.y + distance * 1.8,
          target.z + 0.01,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("top");
        setOverlay("Top view", "Camera switched to a top-focused angle.", true);
        return;
      }}

      if (action === "iso") {{
        await controls.setLookAt(
          target.x + distance * 1.25,
          target.y + distance * 1.05,
          target.z + distance * 1.25,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("iso");
        setOverlay("Isometric view", "Camera switched to an isometric angle.", true);
        return;
      }}

      if (action === "axo") {{
        await controls.setLookAt(
          target.x + distance * 1.65,
          target.y + distance * 1.65,
          target.z + distance * 0.82,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("axo");
        setOverlay("Axonometric view", "Camera switched to a classic engineering axonometric angle.", true);
        return;
      }}
    }}

    function bindToolbarActions() {{
      for (const button of viewButtons) {{
        button.addEventListener("click", async () => {{
          const action = button.dataset.viewAction;
          try {{
            await applyCameraPreset(action);
          }} catch (error) {{
            console.error(error);
            setOverlay("Camera action failed", String(error && error.message ? error.message : error));
          }}
        }});
      }}
    }}

    function isUsableBox(box) {{
      return Boolean(
        box &&
        box.min &&
        box.max &&
        Number.isFinite(box.min.x) &&
        Number.isFinite(box.min.y) &&
        Number.isFinite(box.min.z) &&
        Number.isFinite(box.max.x) &&
        Number.isFinite(box.max.y) &&
        Number.isFinite(box.max.z) &&
        box.max.x >= box.min.x &&
        box.max.y >= box.min.y &&
        box.max.z >= box.min.z
      );
    }}

    async function resolveSelectionBox(app, resolved) {{
      const model = app?.fragments?.list?.get(resolved?.modelId);
      if (!app || !resolved || !model) {{
        return null;
      }}

      const exactIds = Array.isArray(resolved?.ids)
        ? resolved.ids.filter((value) => Number.isInteger(value))
        : [];

      try {{
        for (const methodName of ["getBBoxes", "getBoxes", "getBox", "getBoundingBox", "getBoundingBoxes"]) {{
          const method = model?.[methodName];
          if (typeof method !== "function") {{
            continue;
          }}
          const value = await method.call(model, exactIds.length > 0 ? exactIds : resolved.ids);
          if (isUsableBox(value)) {{
            return value;
          }}
          if (Array.isArray(value)) {{
            const box = new THREE.Box3();
            for (const item of value) {{
              if (isUsableBox(item)) {{
                box.union(item);
              }}
            }}
            if (isUsableBox(box)) {{
              return box;
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Selection exact fit failed", error);
      }}

      try {{
        const boxer = app.components.get(OBC.BoundingBoxer);
        if (boxer && typeof boxer.addFromModelIdMap === "function" && typeof boxer.get === "function") {{
          boxer.list?.clear?.();
          await boxer.addFromModelIdMap(resolved.modelIdMap);
          const box = boxer.get();
          boxer.list?.clear?.();
          if (isUsableBox(box)) {{
            return box;
          }}
        }}
      }} catch (error) {{
        console.warn("Selection BoundingBoxer fit failed", error);
      }}

      return null;
    }}

    async function fitCameraToSelectionBox(app, box) {{
      if (!isUsableBox(box)) {{
        return false;
      }}
      const controls = app.world?.camera?.controls ?? null;
      if (!controls) {{
        return false;
      }}
      const sphere = new THREE.Sphere();
      box.getBoundingSphere(sphere);
      if (!Number.isFinite(sphere.radius) || sphere.radius <= 0 || !Number.isFinite(sphere.center.x)) {{
        return false;
      }}
      const radius = Math.max(sphere.radius, 0.5);
      if (typeof controls.fitToSphere === "function") {{
        await controls.fitToSphere(new THREE.Sphere(sphere.center, radius * 1.35), true);
        return true;
      }}
      if (typeof controls.setLookAt === "function") {{
        const currentPosition = getPositionVector();
        const currentTarget = getTargetVector();
        const direction = currentPosition.clone().sub(currentTarget);
        if (!Number.isFinite(direction.length()) || direction.length() <= 0.01) {{
          direction.set(1.35, 1.15, 0.95);
        }}
        direction.normalize().multiplyScalar(Math.max(radius * 4, 12));
        const position = sphere.center.clone().add(direction);
        await controls.setLookAt(
          position.x,
          position.y,
          position.z,
          sphere.center.x,
          sphere.center.y,
          sphere.center.z,
          true
        );
        return true;
      }}
      return false;
    }}

    async function focusSelection(modelId, localIds) {{
      const app = window.__thatOpen;
      const resolved = await resolveSelectionItems(app, {{ modelId, localIds }});
      if (!app || !resolved) {{
        return false;
      }}
      const model = app.fragments.list.get(resolved.modelId);
      if (!model) {{
        return false;
      }}
      await new Promise((resolve) => window.requestAnimationFrame(() => resolve()));
      let focused = false;
      try {{
        const box = await resolveSelectionBox(app, resolved);
        focused = await fitCameraToSelectionBox(app, box);
      }} catch (error) {{
        console.warn("Selection box fit failed", error);
      }}
      if (!focused && typeof app.world?.camera?.fitToItems === "function") {{
        try {{
          await app.world.camera.fitToItems(resolved.modelIdMap);
          focused = true;
        }} catch (error) {{
          console.warn("Selection fitToItems(modelIdMap) failed", error);
        }}
      }}
      if (!focused && typeof app.world?.camera?.fitToItems === "function") {{
        console.warn("Selection fit fell back to full model fit");
        await app.world.camera.fitToItems();
        focused = true;
      }}
      configureCameraClipping(app.world.camera);
      app.fragments.core.update(true);
      return focused;
    }}

    async function resetAllHighlights(app) {{
      _persistedHighlight = null;
      _currentSelection = null;
      stopHighlightKeepAlive();
      const fragments = app?.fragments;
      if (!fragments) {{
        return;
      }}
      if (fragments.list && typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, candidate] of fragments.list) {{
          if (!candidate) {{
            continue;
          }}
          let highlightedIds = null;
          if (typeof candidate.getHighlightItemIds === "function") {{
            try {{
              highlightedIds = await candidate.getHighlightItemIds();
            }} catch (error) {{
              console.warn("Model getHighlightItemIds failed", error);
            }}
          }}
          for (const methodName of ["resetColor", "resetOpacity", "resetHighlight"]) {{
            const method = candidate[methodName];
            if (typeof method !== "function") {{
              continue;
            }}
            try {{
              if (Array.isArray(highlightedIds) && highlightedIds.length > 0) {{
                await method.call(candidate, highlightedIds);
              }}
              await method.call(candidate);
            }} catch (error) {{
              console.warn(`Model ${{methodName}} failed`, error);
            }}
          }}
        }}
        return;
      }}
      if (typeof fragments.resetHighlight === "function") {{
        await fragments.resetHighlight();
      }}
    }}

    async function applySelectionHighlight(resolved, options = {{}}) {{
      const app = window.__thatOpen;
      const model = app?.fragments?.list?.get(resolved?.modelId);
      if (!app || !resolved || !model) {{
        return false;
      }}
      const ids = Array.isArray(resolved.ids) ? resolved.ids.filter((value) => Number.isInteger(value)) : [];
      if (!ids.length) {{
        return false;
      }}
      const shouldReset = options.reset !== false;
      const shouldUpdate = options.update !== false;
      const selectionMaterial = makeSelectionMaterial();

      if (shouldReset) {{
        await resetAllHighlights(app);
        clearSelectionOverlay();
      }}

      let highlighted = false;
      if (typeof app.fragments.highlight === "function") {{
        try {{
          await app.fragments.highlight(selectionMaterial, resolved.modelIdMap);
          highlighted = true;
        }} catch (error) {{
          console.warn("FragmentsManager highlight failed", error);
        }}
      }}
      if (typeof model.highlight === "function") {{
        try {{
          await model.highlight(ids, selectionMaterial);
          highlighted = true;
        }} catch (error) {{
          console.warn("Model highlight failed", error);
        }}
      }}
      if (!highlighted) {{
        return false;
      }}
      _persistedHighlight = true; // worker holds persistent highlight state
      _currentSelection = resolved;
      startHighlightKeepAlive();
      if (shouldUpdate && app.fragments?.core && typeof app.fragments.core.update === "function") {{
        await app.fragments.core.update(true);
      }}
      return true;
    }}

    async function clearSelection() {{
      const app = window.__thatOpen;
      const fragments = app?.fragments ?? null;
      clearSelectionOverlay();
      await resetAllHighlights(app);
      if (fragments?.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      reportElementClick({{ cleared: true }});
      setOverlay("Selection cleared", "Click an element in the viewer to inspect it again.", false);
    }}

    async function applySelection(selection) {{
      const app = window.__thatOpen;
      if (!app) {{
        setOverlay("Viewer is not ready", "The IFC model is still loading. Try the selection again in a moment.", true);
        return;
      }}
      const resolved = await resolveSelectionItems(app, selection);
      if (!resolved) {{
        const idsText = Array.isArray(selection?.localIds) ? selection.localIds.join(", ") : "-";
        const gidsText = Array.isArray(selection?.globalIds) ? selection.globalIds.join(", ") : "-";
        setOverlay("Selection not found", `Viewer could not match IFC ids: ${{idsText}} / ${{gidsText}}`, true);
        return;
      }}

      const modelId = resolved.modelId;
      const ids = resolved.ids;
      const model = app.fragments.list.get(modelId);
      const localId = ids[0];

      const highlighted = await applySelectionHighlight(resolved, {{ reset: true, persist: true, update: true }});
      if (!highlighted) {{
        setOverlay("Selection unavailable", "The loaded viewer runtime does not expose a highlight API.", true);
        return;
      }}

      let itemData = null;
      if (model && typeof model.getItemsData === "function") {{
        itemData = await getCachedItemData(model, modelId, localId);
      }}

      const baseLabel = buildSelectionLabel(itemData, localId, modelId);
      const label = ids.length > 1 ? `${{baseLabel}} (${{ids.length}} items)` : baseLabel;
          const hierarchy = buildSelectionHierarchy(itemData, label);
          if (!selection?.silent) {{
            reportElementClick({{
              cleared: false,
              label,
          modelId,
          localId,
          selectionIds: ids,
          ifcClass: readItemValue(itemData, "type") ?? readItemValue(itemData, "className"),
          name: readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"),
          globalId: readItemValue(itemData, "GlobalId"),
          project: hierarchy.project,
              building: hierarchy.building,
              storey: hierarchy.storey,
              hierarchy: hierarchy.hierarchy,
              properties: collectSelectionProperties(itemData, modelId, localId, label, hierarchy),
              psets: [],
            }});
          }}
      setOverlay("Selection applied", label, true);

      if (selection?.zoom) {{
        try {{
          await new Promise((resolve) => window.setTimeout(resolve, 0));
          const focused = await focusSelection(modelId, ids);
          setOverlay(
            focused ? "Zoomed to selection" : "Zoom fallback",
            focused ? label : "Selection bounds were not available; camera fitted the model.",
            true
          );
        }} catch (error) {{
          console.error(error);
          setOverlay("Zoom failed", String(error && error.message ? error.message : error), true);
        }}
      }}
    }}

    window.__viewerSelectionController = {{
      select: applySelection,
      focus: focusSelection,
      clear: clearSelection,
      currentModelId: null,
    }};

    window.__viewerVisibilityController = {{
      hide: (selection) => applyVisibilityAction("hide", selection),
      isolate: (selection) => applyVisibilityAction("isolate", selection),
      showAll: (selection) => applyVisibilityAction("showAll", selection),
      transparent: (selection) => applyVisibilityAction("transparent", selection),
    }};

    window.__thatOpenBridge = {{
      reportElementClick,
      reportToolbarAction,
      reportVisibilityAction,
      applyCameraPreset,
      setGridVisible,
    }};

    function normalizeProgress(progress) {{
      if (typeof progress === "number" && Number.isFinite(progress)) {{
        return progress <= 1 ? progress * 100 : progress;
      }}
      if (progress && typeof progress === "object") {{
        const candidate = progress.progress ?? progress.value ?? progress.percentage ?? progress.percent;
        if (typeof candidate === "number" && Number.isFinite(candidate)) {{
          return candidate <= 1 ? candidate * 100 : candidate;
        }}
      }}
      return null;
    }}

    window.addEventListener("error", (event) => {{
      setOverlay("Viewer error", event.message || "Unknown error");
    }}, true);

    window.addEventListener("unhandledrejection", (event) => {{
      const reason = event.reason;
      const message = reason && reason.message ? reason.message : String(reason || "Unhandled promise rejection");
      setOverlay("Viewer error", message);
    }});

    async function loadViewerModules() {{
      if (OBC && FRAGS) {{
        return;
      }}
      if (HTMLScriptElement.supports && !HTMLScriptElement.supports("importmap")) {{
        throw new Error("Qt WebEngine does not support import maps. Use bundled viewer assets or a newer WebEngine runtime.");
      }}
      setStatus("Loading That Open", "Downloading viewer modules...");
      const modules = await Promise.all([
        import(THATOPEN_COMPONENTS_URL),
        import(THATOPEN_FRAGMENTS_URL),
        import("three"),
      ]);
      OBC = modules[0];
      FRAGS = modules[1];
      THREE = modules[2];
    }}

    async function createViewer() {{
      await loadViewerModules();
      await setupQtBridge();
      bindToolbarActions();
      const waitForViewportReady = async (attempts = 40) => {{
        for (let i = 0; i < attempts; i += 1) {{
          if (viewerViewport && viewerViewport.clientWidth > 16 && viewerViewport.clientHeight > 16) {{
            return true;
          }}
          await new Promise((resolve) => window.setTimeout(resolve, 50));
        }}
        return Boolean(viewerViewport && viewerViewport.clientWidth > 0 && viewerViewport.clientHeight > 0);
      }};
      await waitForViewportReady();
      const components = new OBC.Components();
      const worlds = components.get(OBC.Worlds);
      const world = worlds.create();
      world.scene = new OBC.SimpleScene(components);
      world.scene.setup();
      world.scene.three.background = null;
      let rendererReady = false;
      for (let attempt = 0; attempt < 3 && !rendererReady; attempt += 1) {{
        try {{
          world.renderer = new OBC.SimpleRenderer(components, viewerViewport, {{ logarithmicDepthBuffer: true }});
          rendererReady = true;
        }} catch (error) {{
          console.warn(`SimpleRenderer creation failed (attempt ${{attempt + 1}}/3)`, error);
          if (attempt < 2) {{
            await new Promise((resolve) => window.setTimeout(resolve, 120));
          }}
        }}
      }}
      if (!rendererReady) {{
        throw new Error("Error creating WebGL context");
      }}
      world.camera = new OBC.OrthoPerspectiveCamera(components);
      configureCameraClipping(world.camera);
      await world.camera.controls.setLookAt(78, 20, -2.2, 26, -4, 25);
      components.init();
      components.get(OBC.Grids).create(world);
      const raycasters = components.get(OBC.Raycasters);
      const caster = raycasters.get(world);
      const fragments = components.get(OBC.FragmentsManager);
      const workerUrl = await FRAGS.FragmentsModels.getWorker();
      const classicWorkerUrl = await FRAGS.toClassicWorker(workerUrl);
      await fragments.init(classicWorkerUrl, {{ classicWorker: true }});
      let coreUpdateTimer = null;
      function scheduleCoreUpdate(delay = 120) {{
        if (coreUpdateTimer !== null) {{
          window.clearTimeout(coreUpdateTimer);
        }}
        coreUpdateTimer = window.setTimeout(() => {{
          coreUpdateTimer = null;
          try {{
            fragments.core.update(true);
          }} catch (_error) {{}}
        }}, delay);
      }}
      world.camera.controls.addEventListener("update", () => {{
        // Keep camera movement lightweight; selection refresh happens on explicit
        // model load / camera presets / selection actions instead of every frame.
        // Clip planes are cheap to recompute though, and must track the live
        // camera-to-target distance (not just fit-time distance) or depth
        // precision drifts as the user manually zooms/pans, causing thin
        // geometry (e.g. rebar) to z-fight through solid elements.
        configureCameraClipping(world.camera);
      }});
      world.onCameraChanged.add((camera) => {{
        for (const [, model] of fragments.list) {{
          model.useCamera(camera.three);
        }}
      }});
      fragments.list.onItemSet.add(({{ value: model }}) => {{
        model.useCamera(world.camera.three);
        world.scene.three.add(model.object);
        setCurrentModelId(getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID));
        scheduleCoreUpdate(120);
      }});
      fragments.core.models.materials.list.onItemSet.add(({{ value: material }}) => {{
        if (!("isLodMaterial" in material && material.isLodMaterial)) {{
          material.polygonOffset = true;
          material.polygonOffsetUnits = 1;
          material.polygonOffsetFactor = 1;
        }}
      }});

      const dragPickState = {{
        startX: 0,
        startY: 0,
        tracking: false,
        moved: false,
        suppressClick: false,
      }};
      const pickDragThreshold = 5;

      viewerViewport.addEventListener("pointerdown", (event) => {{
        if (event.button !== 0) {{
          return;
        }}
        dragPickState.startX = event.clientX;
        dragPickState.startY = event.clientY;
        dragPickState.tracking = true;
        dragPickState.moved = false;
      }}, true);

      viewerViewport.addEventListener("pointermove", (event) => {{
        if (!dragPickState.tracking) {{
          return;
        }}
        const dx = event.clientX - dragPickState.startX;
        const dy = event.clientY - dragPickState.startY;
        if (Math.hypot(dx, dy) > pickDragThreshold) {{
          dragPickState.moved = true;
        }}
      }}, true);

      viewerViewport.addEventListener("pointerup", () => {{
        if (dragPickState.tracking && dragPickState.moved) {{
          dragPickState.suppressClick = true;
          window.setTimeout(() => {{
            dragPickState.suppressClick = false;
          }}, 180);
        }}
        dragPickState.tracking = false;
      }}, true);

      viewerViewport.addEventListener("pointercancel", () => {{
        dragPickState.tracking = false;
        dragPickState.moved = false;
      }}, true);

      viewerViewport.addEventListener("click", async (event) => {{
        if (dragPickState.suppressClick || dragPickState.moved) {{
          event.preventDefault();
          event.stopPropagation();
          dragPickState.suppressClick = false;
          dragPickState.moved = false;
          return;
        }}
        try {{
          const result = await caster.castRay();
          if (!result || result.localId === undefined || result.localId === null) {{
            await clearSelection();
            return;
          }}

          const modelId = result.fragments?.modelId ?? result.modelId ?? getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID);
          if (!modelId || !fragments.list.get(modelId)) {{
            await clearSelection();
            return;
          }}

          const model = fragments.list.get(modelId);
          const localId = result.localId;
          const resolved = {{
            modelId,
            ids: [localId],
            modelIdMap: {{ [modelId]: new Set([localId]) }},
          }};

          const highlighted = await applySelectionHighlight(resolved, {{ reset: true, persist: true, update: true }});
          if (!highlighted) {{
            setOverlay("Selection unavailable", "The loaded viewer runtime does not expose a highlight API.", true);
            return;
          }}

          let itemData = null;
          if (model && typeof model.getItemsData === "function") {{
            itemData = await getCachedItemData(model, modelId, localId);
          }}

          const label = buildSelectionLabel(itemData, localId, modelId);
          const hierarchy = buildSelectionHierarchy(itemData, label);
          const payload = {{
            cleared: false,
            label,
            modelId,
            localId,
            ifcClass: readItemValue(itemData, "type") ?? readItemValue(itemData, "className"),
            name: readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"),
            globalId: readItemValue(itemData, "GlobalId"),
            project: hierarchy.project,
            building: hierarchy.building,
            storey: hierarchy.storey,
            hierarchy: hierarchy.hierarchy,
            properties: collectSelectionProperties(itemData, modelId, localId, label, hierarchy),
            psets: [],
          }};
          reportElementClick(payload);
          setOverlay("Element selected", label, true);
        }} catch (error) {{
          console.error(error);
          setOverlay("Selection failed", String(error && error.message ? error.message : error));
        }}
      }});

      viewerViewport.addEventListener("dblclick", async (event) => {{
        event.preventDefault();
        try {{
          const result = await caster.castRay();
          if (!result || result.localId === undefined || result.localId === null) {{
            return;
          }}

          const modelId = result.fragments?.modelId ?? result.modelId ?? getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID);
          if (!modelId || !fragments.list.get(modelId)) {{
            return;
          }}

          const localId = result.localId;
          await applySelection({{
            modelId,
            localIds: [localId],
            zoom: true,
          }});
        }} catch (error) {{
          console.error(error);
          setOverlay("Zoom failed", String(error && error.message ? error.message : error), true);
        }}
      }});

      const ifcLoader = components.get(OBC.IfcLoader);
      setStatus("Preparing IFC loader", "Loading web-ifc wasm runtime...");
      let setupError = null;
      for (const wasmPath of WEB_IFC_WASM_FALLBACK_PATHS) {{
        try {{
          setStatus("Preparing IFC loader", `Loading web-ifc wasm runtime from ${{new URL(wasmPath).hostname}}...`);
          await withTimeout(
            ifcLoader.setup({{
              autoSetWasm: false,
              wasm: {{
                path: wasmPath,
                absolute: true,
              }},
            }}),
            18000,
            "web-ifc wasm setup",
          );
          setupError = null;
          break;
        }} catch (error) {{
          console.warn("web-ifc wasm setup failed", wasmPath, error);
          setupError = error;
        }}
      }}
      if (setupError) {{
        throw setupError;
      }}

      window.__thatOpen = {{ components, world, fragments, ifcLoader }};
      setGridVisible(false);
      return window.__thatOpen;
    }}

    async function loadModel() {{
      clearSelectionCaches();
      if (!INITIAL_MODEL_PATH) {{
        setOverlay(
          "No IFC selected",
          "Pick Source IFC or Output IFC on the left to load a model into That Open."
        );
        return;
      }}

      try {{
        stopProgressAnimation();
        startLoadTimer();
        progressState = {{
          active: true,
          done: false,
          reported: 0,
          visible: 0,
          lastEventAt: performance.now(),
          frameId: null,
        }};
        setProgressPhase("Booting", 0, 12);
        renderProgress(0);
        setStatus("Booting That Open", "Initializing Components, Worlds, and Fragments...");
        const app = await createViewer();
        const response = await fetch(fileUrl(INITIAL_MODEL_PATH));
        if (!response.ok) {{
          throw new Error(`Failed to fetch IFC file (${{response.status}})`);
        }}
        const buffer = new Uint8Array(await response.arrayBuffer());
        setProgressPhase("Parsing", 12, 82);
        setStatus("Parsing IFC", `Parsing ${{Math.round(buffer.byteLength / 1048576)}} MB IFC and building the fragment model...`);
      const model = await app.ifcLoader.load(buffer, false, DEFAULT_MODEL_ID, {{
        processData: {{
          progressCallback: (progress) => {{
            const pct = normalizeProgress(progress);
            if (pct !== null) {{
              setProgress(Math.round(Math.min(100, Math.max(0, pct))));
            }}
          }},
        }},
      }});
      window.__thatOpenModel = model;
      setCurrentModelId(getActiveModelId(app, DEFAULT_MODEL_ID));
      // Build IFC relations index for Pset queries
      void (async () => {{
        try {{
          const indexer = app.components.get(OBC.IfcRelationsIndexer);
          await indexer.process(model);
          console.log("IfcRelationsIndexer ready");
        }} catch (e) {{
          console.warn("IfcRelationsIndexer.process failed", e);
        }}
      }})();
      setProgressPhase("Building fragments", 82, 94);
      setStatus("Building fragments", "Attaching the loaded IFC model to the fragment scene...");
      setProgress(0);
      app.fragments.core.update(true);
      setProgressPhase("Finalizing", 94, 100);
      setStatus("Finalizing", "Framing the model and preparing the viewer for interaction...");
      setToolbarEnabled(true);
      viewerStatus.textContent = "Ready";
      finishLoadingUI(`IFC loaded in ${{updateLoadingElapsed().toFixed(1)}}s`);
      setOverlay("Model loaded", "That Open / Fragments is ready. Tree sync and selection are available.", false);
      setCurrentModelId(getActiveModelId(app, DEFAULT_MODEL_ID));
      void (async () => {{
        try {{
          await app.world.camera.fitToItems();
          configureCameraClipping(app.world.camera);
          app.fragments.core.update(true);
          // The grid is hidden right after creation, before the model
          // finishes loading; re-apply here in case that first call raced
          // against grid/world initialization and silently no-opped.
          (function retryHideGrid(attempts) {{
            if (setGridVisible(false) || attempts <= 0) {{
              return;
            }}
            window.setTimeout(() => retryHideGrid(attempts - 1), 200);
          }})(3);
        }} catch (error) {{
          console.error(error);
        }}
      }})();
    }} catch (error) {{
        console.error(error);
        stopProgressAnimation();
        clearLoadTimer();
        hideLoadingState();
        setOverlay(
          "Failed to load IFC",
          String(error && error.message ? error.message : error)
        );
        viewerStatus.textContent = "Error";
      }}
    }}

    loadModel().catch((error) => {{
      console.error(error);
      setOverlay("Failed to load IFC", String(error && error.message ? error.message : error));
      viewerStatus.textContent = "Error";
    }});
  </script>
</body>
</html>"""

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
        self._sync_selected_element_panel()
        self._structure_index = None
        self._clear_structure_tree()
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
            pending_structure_path = path

        self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
        self.viewer_state_badge.style().polish(self.viewer_state_badge)
        self.viewer_state_badge.update()

        try:
            if self._selected_viewer_mode() == "native-viewer":
                self._viewer_page_loaded = False
                self._pending_preview_key = None
                self._preview_loaded_key = stat_key
                self._start_native_viewer(path)
                placeholder_html = self._native_viewer_placeholder_html(path)
                if QWebEngineView is not None and isinstance(self.web_view, QWebEngineView):
                    self.web_view.setHtml(placeholder_html, QUrl("about:blank"))
                else:
                    self.web_view.setText("Native viewer-process is running in a separate window.")
                if pending_structure_path is not None:
                    QTimer.singleShot(0, lambda p=pending_structure_path: self._load_structure_async(p))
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
        if self.viewer_panel is not None and self.viewer_panel.viewer_controls_body is not None:
            if self.viewer_panel.viewer_controls_body.isVisible():
                self.viewer_panel.toggle_viewer_controls()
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
