from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QProgressBar, QPushButton

import process_ifc_qt_app


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_native_viewer_loading_state_updates_loader_and_disables_controls() -> None:
    panel = process_ifc_qt_app.IfcViewerPanel.__new__(process_ifc_qt_app.IfcViewerPanel)
    panel.load_button = QPushButton()
    panel.reload_button = QPushButton()
    panel.model_combo = QComboBox()
    panel.retry_button = QPushButton()
    panel.viewer_progress = QProgressBar()
    panel.viewer_state_badge = QLabel()
    panel.model_info_label = QLabel()

    panel._set_native_viewer_loading_state("loading", 42, "Loading 3D preview...")

    assert panel.viewer_state_badge.text() == "loading 42%"
    assert panel.model_info_label.text() == "Loading 3D preview..."
    assert panel.viewer_progress.isHidden() is False
    assert panel.viewer_progress.value() == 42
    assert panel.load_button.isEnabled() is False
    assert panel.reload_button.isEnabled() is False
    assert panel.model_combo.isEnabled() is False
    assert panel.retry_button.isVisible() is False

    panel._set_native_viewer_loading_state("ready", 100, "Native Viewer ready.")

    assert panel.viewer_state_badge.text() == "Ready"
    assert panel.viewer_progress.isHidden() is True
    assert panel.viewer_progress.value() == 100
    assert panel.load_button.isEnabled() is True
    assert panel.reload_button.isEnabled() is True
    assert panel.model_combo.isEnabled() is True
