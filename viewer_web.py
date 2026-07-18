"""Thin Qt/WebEngine glue classes for the embedded IFC viewer."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot

try:
    from PySide6.QtWebEngineCore import QWebEnginePage
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEnginePage = None  # type: ignore[assignment,misc]


class ViewerBridge(QObject):
    """Qt bridge for viewer events that will be expanded with element picking later."""

    elementClicked = Signal(str)
    toolbarAction = Signal(str)
    visibilityAction = Signal(str)

    @Slot(str)
    def reportElementClick(self, payload: str) -> None:
        self.elementClicked.emit(payload)

    @Slot(str)
    def reportToolbarAction(self, action: str) -> None:
        self.toolbarAction.emit(action)

    @Slot(str)
    def reportVisibilityAction(self, payload: str) -> None:
        self.visibilityAction.emit(payload)


class ViewerWebPage(QWebEnginePage if QWebEnginePage is not None else object):  # type: ignore[misc]
    def __init__(self, console_sink: Callable[[str], None], parent: QObject | None = None) -> None:
        if QWebEnginePage is not None:
            super().__init__(parent)
        self._console_sink = console_sink

    if QWebEnginePage is not None:
        def javaScriptConsoleMessage(self, level, message, line_number, source_id):  # type: ignore[override]
            self._console_sink(f"{level}: {message} ({source_id}:{line_number})")
            return super().javaScriptConsoleMessage(level, message, line_number, source_id)
