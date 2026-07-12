"""IfcViewerPanel mixin: WebEngine/QWebChannel glue (page lifecycle, toolbar/visibility actions, JS runner)."""
from __future__ import annotations

import json

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QTreeWidgetItem

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEngineView = None

try:
    from PySide6.QtWebChannel import QWebChannel
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebChannel = None

from viewer_web import ViewerBridge


class ViewerPanelBridgeMixin:
    def _is_native_viewer_mode(self) -> bool:
        mode_getter = getattr(self, "_selected_viewer_mode", None)
        if not callable(mode_getter):
            return False
        return str(mode_getter()) == "native-viewer"

    def _install_bridge(self) -> None:
        if QWebChannel is None or not hasattr(self, "web_view"):
            return
        if QWebEngineView is None or not isinstance(self.web_view, QWebEngineView):
            return

        self._web_channel = QWebChannel(self.web_view.page())
        self._viewer_bridge = ViewerBridge(self)
        self._viewer_bridge.elementClicked.connect(self._on_bridge_element_clicked)
        self._viewer_bridge.toolbarAction.connect(self._on_bridge_toolbar_action)
        self._viewer_bridge.visibilityAction.connect(self._on_bridge_visibility_action)
        self._web_channel.registerObject("viewerBridge", self._viewer_bridge)
        self.web_view.page().setWebChannel(self._web_channel)

    def _on_viewer_load_finished(self, ok: bool) -> None:
        self._viewer_page_loaded = bool(ok)
        if ok:
            self._preview_loaded_key = self._pending_preview_key
            QTimer.singleShot(700, self._check_viewer_document_ready)
        else:
            self._preview_loaded_key = None
        self._pending_preview_key = None

    def _check_viewer_document_ready(self) -> None:
        page = self._viewer_page()
        if page is None or not self._viewer_page_loaded:
            return

        def handle_ready(is_ready: object) -> None:
            if bool(is_ready):
                self._viewer_sanity_retry_key = None
                self.viewer_state_badge.setText("Viewer loaded")
                self.viewer_state_badge.setProperty("state", "enabled")
                self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
                self.viewer_state_badge.style().polish(self.viewer_state_badge)
                self.viewer_state_badge.update()
                return
            current_key = self._preview_loaded_key
            if current_key is None or self._viewer_sanity_retry_key == current_key:
                self.viewer_state_badge.setText("Viewer error")
                self.viewer_state_badge.setProperty("state", "disabled")
                self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
                self.viewer_state_badge.style().polish(self.viewer_state_badge)
                self.viewer_state_badge.update()
                return
            self._viewer_sanity_retry_key = current_key
            self._preview_loaded_key = None
            self._viewer_page_loaded = False
            self.request_refresh_preview(0, force=True)

        page.runJavaScript(
            "Boolean(document.body && document.getElementById('viewerTitle') && document.getElementById('viewport'))",
            handle_ready,
        )

    def _on_viewer_render_process_terminated(self, *args: object) -> None:
        self._viewer_page_loaded = False
        self._preview_loaded_key = None
        self._pending_preview_key = None
        self.request_refresh_preview(250, force=True)

    def _on_bridge_toolbar_action(self, action: str) -> None:
        self.model_info_label.setText(f"Viewer toolbar action: {action}")

    def _on_bridge_visibility_action(self, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            data = {"message": payload or ""}
        message = str(data.get("message") or data.get("status") or payload or "")
        if message:
            self._set_visibility_status(message)
        if not data.get("ok", True):
            self.model_info_label.setText(f"Visibility action failed: {message}")

    def _set_visibility_status(self, text: str) -> None:
        if hasattr(self, "visibility_state_label") and self.visibility_state_label is not None:
            self.visibility_state_label.setText(text)

    def _current_structure_action_item(self) -> QTreeWidgetItem | None:
        if hasattr(self, "structure_tree") and self.structure_tree is not None:
            item = self.structure_tree.currentItem()
            if item is not None and item.text(1) != "Loading members":
                return item
        if self._selected_structure_item is not None and self._selected_structure_item.text(1) != "Loading members":
            return self._selected_structure_item
        return None

    def _selected_visibility_ids(self) -> tuple[int | None, list[int], str]:
        checked_ids = self._checked_structure_selection_ids()
        if checked_ids:
            entity_id = None
            item = self._current_structure_action_item()
            if item is not None:
                entity_id, _selection_ids = self._structure_entity_from_item(item)
            if entity_id is None:
                entity_id = self._current_structure_entity
            return entity_id, checked_ids, "checked"

        item = self._current_structure_action_item()
        if item is None:
            return None, [], "No active tree row selected."
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if entity_id is None:
            return None, [], "No active tree row selected."
        active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
        return entity_id, active_ids, "active"

    def _build_visibility_payload(self, entity_id: int | None, selection_ids: list[int]) -> dict[str, object]:
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in selection_ids
            if isinstance(item_id, int) and self._structure_index is not None and self._structure_index._global_id(item_id)
        ]
        payload: dict[str, object] = {
            "entityId": entity_id,
            "localIds": selection_ids,
            "globalIds": global_ids,
            "selectionSource": "checked" if self._checked_structure_selection_ids() else "active",
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        return payload

    def _dispatch_visibility_action(self, action: str) -> None:
        if self._structure_index is None:
            self._set_visibility_status("Select an IFC model first.")
            return
        if self._is_native_viewer_mode() and hasattr(self, "native_viewer_controller"):
            entity_id, selection_ids, source = self._selected_visibility_ids()
            if action != "showAll" and not selection_ids:
                self._set_visibility_status(source)
                return
            self.native_viewer_controller.set_visibility(action, selection_ids if action != "showAll" else [])
            self._set_visibility_status(f"{action} sent")
            return
        if action == "showAll":
            payload: dict[str, object] = {}
            if self._viewer_model_id:
                payload["modelId"] = self._viewer_model_id
            payload_json = json.dumps(payload)
            failure_json = json.dumps(
                {"ok": False, "action": "showAll", "message": "Visibility controller is not ready."}
            )
            self._run_viewer_js(
                "(function retryVisibility(attempts) {"
                "  const controller = window.__viewerVisibilityController;"
                "  if (controller && typeof controller.showAll === 'function') {"
                "    controller.showAll("
                + payload_json
                + ");"
                "    return;"
                "  }"
                "  if (attempts > 0) {"
                "    window.setTimeout(() => retryVisibility(attempts - 1), 100);"
                "    return;"
                "  }"
                "  if (window.__thatOpenBridge && typeof window.__thatOpenBridge.reportVisibilityAction === 'function') {"
                "    window.__thatOpenBridge.reportVisibilityAction("
                + failure_json
                + ");"
                "  }"
                "})(6);"
            )
            return

        entity_id, selection_ids, source = self._selected_visibility_ids()
        if not selection_ids:
            self._set_visibility_status(source)
            return
        payload = self._build_visibility_payload(entity_id, selection_ids)
        payload["selectionSource"] = source
        payload_json = json.dumps(payload)
        failure_json = json.dumps({"ok": False, "action": action, "message": "Visibility controller is not ready."})
        controller_name = f"controller.{action}"
        self._run_viewer_js(
            "(function retryVisibility(attempts) {"
            "  const controller = window.__viewerVisibilityController;"
            "  if (controller && typeof "
            + controller_name
            + " === 'function') {"
            + "    "
            + controller_name
            + "("
            + payload_json
            + ");"
            "    return;"
            "  }"
            "  if (attempts > 0) {"
            "    window.setTimeout(() => retryVisibility(attempts - 1), 100);"
            "    return;"
            "  }"
            "  if (window.__thatOpenBridge && typeof window.__thatOpenBridge.reportVisibilityAction === 'function') {"
            "    window.__thatOpenBridge.reportVisibilityAction("
            + failure_json
            + ");"
            "  }"
            "})(6);"
        )

    def toggle_viewer_controls(self) -> None:
        if self.viewer_controls_body is None or self.viewer_controls_toggle is None:
            return
        collapsed = self.viewer_controls_body.isVisible()
        self.viewer_controls_body.setVisible(not collapsed)
        self.viewer_controls_toggle.setText("▸" if collapsed else "▾")
        self.viewer_controls_toggle.setToolTip("Expand viewer controls" if collapsed else "Collapse viewer controls")

    def toggle_grid_visibility(self, checked: bool) -> None:
        state = "true" if checked else "false"
        self._run_viewer_js(
            f"if (window.__thatOpenBridge && typeof window.__thatOpenBridge.setGridVisible === 'function') {{"
            f"  window.__thatOpenBridge.setGridVisible({state});"
            f"}}"
        )

    def _viewer_page(self):
        if QWebEngineView is None or not hasattr(self, "web_view"):
            return None
        if not isinstance(self.web_view, QWebEngineView):
            return None
        return self.web_view.page()

    def _on_viewer_console_message(self, message: str) -> None:
        message = str(message)
        self._last_viewer_console_message = message
        is_error = message.startswith("JavaScriptConsoleMessageLevel.ErrorMessageLevel:") or message.startswith(
            "JavaScriptConsoleMessageLevel.FatalMessageLevel:"
        )
        if is_error:
            self.model_info_label.setText(message[:240])
            self.viewer_state_badge.setText("JS error")
            self.viewer_state_badge.setProperty("state", "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
        else:
            self._last_viewer_console_warning = message

    def _run_viewer_js(self, script: str) -> None:
        page = self._viewer_page()
        if page is None:
            return
        page.runJavaScript(script)

    def _focus_viewer(self) -> None:
        if QWebEngineView is not None and isinstance(getattr(self, "web_view", None), QWebEngineView):
            self.web_view.setFocus(Qt.OtherFocusReason)
        self._run_viewer_js(
                "const focusViewportEl = document.getElementById('viewport');"
                "if (focusViewportEl) { focusViewportEl.focus({ preventScroll: true }); }"
            )

    def _update_viewer_model_count(self, count: int | None) -> None:
        text = "-" if count is None else f"{count:,}"
        self._run_viewer_js(
            "const el = document.getElementById('viewerElementCount');"
            f"if (el) {{ el.textContent = {json.dumps(text)}; }}"
        )

