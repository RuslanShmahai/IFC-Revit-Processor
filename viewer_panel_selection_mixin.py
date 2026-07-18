"""IfcViewerPanel mixin: selection synchronization (viewer-click, tree-click, checkbox).

This is the most fragile part of the viewer: it owns the feedback-loop
protections described in docs/DECISIONS.md (echo-window on viewer-origin
clicks, silent mode for tree-origin sync, checkbox selection kept isolated
from the active row/Details panel). Keep these methods together.
"""
from __future__ import annotations

import json
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QTreeWidgetItem

from ifc_structure_index import SPATIAL_TYPES
from ifc_visibility import collect_structure_selection_ids


class ViewerPanelSelectionMixin:
    def _is_native_viewer_mode(self) -> bool:
        mode_getter = getattr(self, "_selected_viewer_mode", None)
        if not callable(mode_getter):
            return False
        return str(mode_getter()) == "native-viewer"

    def _on_bridge_element_clicked(self, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            data = {"raw": payload}
        model_id = data.get("modelId")
        if isinstance(model_id, (str, int)) and model_id is not None:
            self._viewer_model_id = str(model_id)
        local_id = data.get("localId")
        try:
            entity_id = int(local_id) if local_id is not None else None
        except (TypeError, ValueError):
            entity_id = None
        if entity_id is not None and self._should_ignore_bridge_selection(entity_id):
            return
        if self._selected_element_payload and self._selection_payload_key(self._selected_element_payload) == self._selection_payload_key(data):
            return
        self._viewer_selection_echo_ids = set()
        self._viewer_selection_echo_until = 0.0
        self._selected_element_payload = data
        if entity_id is not None:
            self._queue_structure_selection_sync(
                entity_id,
                zoom=False,
                selection_ids=self._collect_selection_ids(entity_id),
                silent=True,
                focus=False,
            )
        self._sync_selected_element_panel()

    def _selection_payload_key(self, payload: dict[str, object] | None) -> tuple[object, object, object, object]:
        if not isinstance(payload, dict):
            return (None, None, None, None)
        return (
            payload.get("cleared"),
            payload.get("modelId"),
            payload.get("localId"),
            payload.get("globalId"),
        )

    def _should_ignore_bridge_selection(self, entity_id: int) -> bool:
        index = self._structure_index
        if index is None:
            return False
        if self._is_recent_viewer_selection_echo(entity_id):
            return True
        if index.node_kind(entity_id) not in SPATIAL_TYPES:
            return False
        current_ids = [item_id for item_id in self._current_selection_ids if isinstance(item_id, int)]
        current = self._current_structure_entity
        if current is not None and current not in current_ids:
            current_ids.append(current)
        if not current_ids or entity_id in current_ids:
            return False
        for selected_id in current_ids:
            ancestor = selected_id
            while ancestor is not None:
                ancestor = index.parent_by_child.get(ancestor)
                if ancestor == entity_id:
                    return True
        return False

    def _is_recent_viewer_selection_echo(self, entity_id: int) -> bool:
        if not self._viewer_selection_echo_ids or time.monotonic() > self._viewer_selection_echo_until:
            self._viewer_selection_echo_ids = set()
            return False
        if entity_id in self._viewer_selection_echo_ids:
            return True
        index = self._structure_index
        if index is None or index.node_kind(entity_id) not in SPATIAL_TYPES:
            return False
        for selected_id in self._viewer_selection_echo_ids:
            ancestor = selected_id
            while ancestor is not None:
                ancestor = index.parent_by_child.get(ancestor)
                if ancestor == entity_id:
                    return True
        return False

    def toggle_selection_mode(self) -> None:
        self._selection_mode = "assembly" if self._selection_mode == "element" else "element"
        if self.selection_mode_button is not None:
            self.selection_mode_button.blockSignals(True)
            self.selection_mode_button.setChecked(self._selection_mode == "assembly")
            self.selection_mode_button.setText("Assembly" if self._selection_mode == "assembly" else "Element")
            self.selection_mode_button.setToolTip(
                "Switch viewer selection mode to element"
                if self._selection_mode == "assembly"
                else "Switch viewer selection mode to assembly"
            )
            self.selection_mode_button.blockSignals(False)
        if self._current_structure_entity is not None:
            self._sync_structure_selection(self._current_structure_entity, zoom=False)

    def _collect_selection_ids(self, entity_id: int) -> list[int]:
        return self._expanded_selection_ids(entity_id, selection_mode=self._selection_mode)

    def _clear_selection_cache(self) -> None:
        if not hasattr(self, "_selection_expansion_cache") or self._selection_expansion_cache is None:
            self._selection_expansion_cache = {}
        self._selection_expansion_cache.clear()
        self._last_tree_selection_signature = None

    def _expanded_selection_ids(self, entity_id: int, *, selection_mode: str = "element") -> list[int]:
        index = self._structure_index
        if index is None:
            return [entity_id]
        if not hasattr(self, "_selection_expansion_cache") or self._selection_expansion_cache is None:
            self._selection_expansion_cache = {}
        key = (entity_id, selection_mode)
        cached = self._selection_expansion_cache.get(key)
        if cached is not None:
            return list(cached)
        expanded = collect_structure_selection_ids(index, entity_id, selection_mode=selection_mode)
        self._selection_expansion_cache[key] = list(expanded)
        return list(expanded)

    def _sync_viewer_selection(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = False,
    ) -> None:
        if self._structure_index is None:
            return
        ids = selection_ids if selection_ids is not None else self._collect_selection_ids(entity_id)
        if not zoom and ids == self._last_viewer_sync_ids and entity_id == self._last_viewer_sync_entity:
            return
        if not ids:
            self._current_selection_ids = []
            self._last_viewer_sync_entity = None
            self._last_viewer_sync_ids = []
            if self._is_native_viewer_mode() and hasattr(self, "native_viewer_controller"):
                self.native_viewer_controller.set_selection([])
            else:
                self._run_viewer_js(
                    "(function retryClear(attempts) {"
                    "  const controller = window.__viewerSelectionController;"
                    "  if (controller && typeof controller.clear === 'function') {"
                    "    controller.clear();"
                    "    return;"
                    "  }"
                    "  if (attempts > 0) {"
                    "    window.setTimeout(() => retryClear(attempts - 1), 100);"
                    "  }"
                    "})(6);"
                )
            return
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in ids
            if isinstance(item_id, int) and self._structure_index._global_id(item_id)
        ]
        self._current_selection_ids = ids
        self._last_viewer_sync_entity = entity_id
        self._last_viewer_sync_ids = ids
        if silent:
            self._viewer_selection_echo_ids = {item_id for item_id in ids if isinstance(item_id, int)}
            self._viewer_selection_echo_until = time.monotonic() + 1.2
        payload = {
            "entityId": entity_id,
            "localIds": ids,
            "globalIds": global_ids,
            "zoom": zoom,
            "silent": silent,
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        if self._is_native_viewer_mode() and hasattr(self, "native_viewer_controller"):
            self.native_viewer_controller.set_selection(ids)
        else:
            self._run_viewer_js(
                "(function retrySelect(attempts) {"
                "  const controller = window.__viewerSelectionController;"
                "  if (controller && typeof controller.select === 'function') {"
                "    controller.select("
                + json.dumps(payload)
                + ");"
                "    return;"
                "  }"
                "  if (attempts > 0) {"
                "    window.setTimeout(() => retrySelect(attempts - 1), 100);"
                "  }"
                "})(6);"
            )

    def _zoom_viewer_selection(
        self,
        entity_id: int,
        *,
        selection_ids: list[int] | None = None,
    ) -> None:
        if self._structure_index is None:
            return
        ids = selection_ids if selection_ids is not None else self._collect_selection_ids(entity_id)
        if not ids:
            return
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in ids
            if isinstance(item_id, int) and self._structure_index._global_id(item_id)
        ]
        payload = {
            "entityId": entity_id,
            "localIds": ids,
            "globalIds": global_ids,
            "zoom": True,
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        model_id_js = json.dumps(payload.get("modelId") or self._viewer_model_id or "")
        ids_js = json.dumps(ids)
        if self._is_native_viewer_mode() and hasattr(self, "native_viewer_controller"):
            self.native_viewer_controller.set_selection(ids)
        else:
            self._run_viewer_js(
                "(function retryFocus(attempts) {"
                "  const controller = window.__viewerSelectionController;"
                "  if (controller && typeof controller.focus === 'function') {"
                f"    controller.focus({model_id_js}, {ids_js});"
                "    return;"
                "  }"
                "  if (attempts > 0) {"
                "    window.setTimeout(() => retryFocus(attempts - 1), 100);"
                "  }"
                "})(6);"
            )

    def _sync_structure_selection(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = True,
    ) -> None:
        self._select_structure_entity(entity_id, None)
        active_ids = selection_ids if selection_ids is not None else self._active_structure_selection_ids(entity_id)
        self._sync_viewer_selection(entity_id, zoom=zoom, selection_ids=active_ids, silent=silent)

    def _queue_structure_selection_sync(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = True,
        focus: bool = True,
    ) -> None:
        self._pending_structure_selection_sync = (entity_id, zoom, selection_ids, silent)
        self._pending_structure_selection_focus = focus
        # Coalesce bursts from checkbox cascades / rapid clicking, but keep the
        # perceived latency as close to immediate as possible now that the IPC
        # path itself is non-blocking.
        self._structure_selection_sync_timer.start(0)

    def _flush_pending_structure_selection_sync(self) -> None:
        pending = self._pending_structure_selection_sync
        if pending is None:
            return
        self._pending_structure_selection_sync = None
        entity_id, zoom, selection_ids, silent = pending
        self._sync_viewer_selection(entity_id, zoom=zoom, selection_ids=selection_ids, silent=silent)
        if getattr(self, "_pending_structure_selection_focus", False):
            QTimer.singleShot(0, self._focus_viewer)
        self._pending_structure_selection_focus = False

    def _merge_selection_ids(self, *groups: list[int] | None) -> list[int]:
        merged: list[int] = []
        seen: set[int] = set()
        for group in groups:
            if not group:
                continue
            for entity_id in group:
                if not isinstance(entity_id, int) or entity_id in seen:
                    continue
                seen.add(entity_id)
                merged.append(entity_id)
        return merged

    def _ensure_checked_structure_cache(self) -> None:
        if not hasattr(self, "_checked_structure_ids") or self._checked_structure_ids is None:
            self._checked_structure_ids = []
        if not hasattr(self, "_checked_structure_id_counts") or self._checked_structure_id_counts is None:
            self._checked_structure_id_counts = {}
        if not hasattr(self, "_checked_structure_item_cache") or self._checked_structure_item_cache is None:
            self._checked_structure_item_cache = {}
        if not hasattr(self, "_checked_structure_signature") or self._checked_structure_signature is None:
            self._checked_structure_signature = ()

    def _clear_checked_structure_cache(self) -> None:
        self._ensure_checked_structure_cache()
        self._checked_structure_ids.clear()
        self._checked_structure_id_counts.clear()
        self._checked_structure_item_cache.clear()
        self._checked_structure_signature = ()

    def _schedule_checked_structure_reconcile(self) -> None:
        if getattr(self, "_checked_structure_reconcile_pending", False):
            return
        self._checked_structure_reconcile_pending = True
        QTimer.singleShot(0, self._run_checked_structure_reconcile)

    def _run_checked_structure_reconcile(self) -> None:
        self._checked_structure_reconcile_pending = False
        if self._structure_index is None or not hasattr(self, "structure_tree"):
            return
        self._reconcile_checked_structure_cache()

    def _record_checked_structure_id(self, entity_id: int) -> None:
        self._ensure_checked_structure_cache()
        count = self._checked_structure_id_counts.get(entity_id, 0) + 1
        self._checked_structure_id_counts[entity_id] = count
        if count == 1:
            self._checked_structure_ids.append(entity_id)

    def _forget_checked_structure_id(self, entity_id: int) -> None:
        self._ensure_checked_structure_cache()
        count = self._checked_structure_id_counts.get(entity_id, 0)
        if count <= 1:
            self._checked_structure_id_counts.pop(entity_id, None)
            try:
                self._checked_structure_ids.remove(entity_id)
            except ValueError:
                pass
            return
        self._checked_structure_id_counts[entity_id] = count - 1

    def _structure_item_checked_ids(self, item: QTreeWidgetItem) -> list[int]:
        if item.checkState(0) != Qt.Checked:
            return []
        index = self._structure_index
        if index is None:
            return []
        raw = item.data(0, Qt.UserRole)
        has_loaded_children = self._structure_item_has_loaded_children(item)
        if isinstance(raw, int):
            typ = index.node_kind(raw)
            if typ == "IFCELEMENTASSEMBLY" and not has_loaded_children:
                return [member for member in index._assembly_selection_ids(raw) if isinstance(member, int)]
            if has_loaded_children:
                return []
            return [raw]
        if isinstance(raw, dict) and raw.get("kind") == "group":
            if has_loaded_children:
                return []
            members = raw.get("members")
            if not isinstance(members, list):
                return []
            result: list[int] = []
            seen: set[int] = set()
            if raw.get("group") == "Assemblies":
                for member in members:
                    if not isinstance(member, int):
                        continue
                    if index._is_assembly(member):
                        for descendant_id in index._assembly_selection_ids(member):
                            if isinstance(descendant_id, int) and descendant_id not in seen:
                                seen.add(descendant_id)
                                result.append(descendant_id)
                    elif member not in seen:
                        seen.add(member)
                        result.append(member)
                return result
            for member in members:
                if isinstance(member, int) and member not in seen:
                    seen.add(member)
                    result.append(member)
            return result
        return []

    def _sync_checked_structure_cache_for_item(self, item: QTreeWidgetItem) -> None:
        self._ensure_checked_structure_cache()
        key = id(item)
        new_ids = tuple(self._structure_item_checked_ids(item))
        old_ids = self._checked_structure_item_cache.get(key, ())
        if old_ids == new_ids:
            return
        for entity_id in old_ids:
            self._forget_checked_structure_id(entity_id)
        for entity_id in new_ids:
            self._record_checked_structure_id(entity_id)
        if new_ids:
            self._checked_structure_item_cache[key] = new_ids
        else:
            self._checked_structure_item_cache.pop(key, None)
        self._checked_structure_signature = tuple(self._checked_structure_ids)

    def _refresh_checked_structure_cache_for_branch(self, item: QTreeWidgetItem) -> None:
        stack = [item]
        while stack:
            current = stack.pop()
            self._sync_checked_structure_cache_for_item(current)
            if self._structure_item_has_loaded_children(current):
                for i in range(current.childCount()):
                    stack.append(current.child(i))

    def _reconcile_checked_structure_cache(self) -> None:
        self._clear_checked_structure_cache()
        if not hasattr(self, "structure_tree"):
            return
        def visit(item: QTreeWidgetItem) -> None:
            self._sync_checked_structure_cache_for_item(item)
            if self._structure_item_has_loaded_children(item):
                for i in range(item.childCount()):
                    visit(item.child(i))
        for i in range(self.structure_tree.topLevelItemCount()):
            visit(self.structure_tree.topLevelItem(i))
        self._checked_structure_signature = tuple(self._checked_structure_ids)

    def _checked_descendant_count(self, entity_id: int) -> int:
        index = self._structure_index
        if index is None:
            return 0
        checked_ids = self._checked_structure_selection_ids()
        if not checked_ids:
            return 0
        count = 0
        for checked_id in checked_ids:
            current = checked_id
            while current is not None:
                if current == entity_id:
                    count += 1
                    break
                current = index.parent_by_child.get(current)
        return count

    def _first_spatial_storey_id(self, entity_id: int) -> int | None:
        index = self._structure_index
        if index is None:
            return None
        current = index.parent_by_child.get(entity_id)
        while current is not None:
            if index.node_kind(current) == "IFCBUILDINGSTOREY":
                return current
            current = index.parent_by_child.get(current)
        return None

    def _clear_structure_check_selection(self) -> None:
        if not hasattr(self, "structure_tree"):
            return
        self.structure_tree.blockSignals(True)
        try:
            for i in range(self.structure_tree.topLevelItemCount()):
                self._set_structure_subtree_state(self.structure_tree.topLevelItem(i), Qt.Unchecked)
        finally:
            self.structure_tree.blockSignals(False)
        self._clear_checked_structure_cache()
        self._update_structure_state_label()

    def _active_structure_selection_ids(self, entity_id: int, selection_ids: list[int] | None = None) -> list[int]:
        if selection_ids is not None:
            return selection_ids
        return collect_structure_selection_ids(self._structure_index, entity_id, selection_mode=self._selection_mode)

    def _checked_structure_selection_ids(self) -> list[int]:
        self._ensure_checked_structure_cache()
        return list(self._checked_structure_ids)

    def _reveal_structure_entity(self, entity_id: int, *, retries: int = 4) -> QTreeWidgetItem | None:
        index = self._structure_index
        if index is None:
            return None

        direct = self._structure_item_by_entity.get(entity_id)
        if direct is not None:
            return direct

        chain: list[int] = [entity_id]
        current = index.parent_by_child.get(entity_id)
        while current is not None and current not in chain:
            chain.append(current)
            current = index.parent_by_child.get(current)
        chain.reverse()

        root_id = next((item_id for item_id in chain if index.node_kind(item_id) in SPATIAL_TYPES), None)
        if root_id is None:
            return self._fallback_structure_item_for_entity(entity_id)

        parent_item = self._structure_item_by_entity.get(root_id)
        if parent_item is None:
            parent_item = self._fallback_structure_item_for_entity(root_id)
        if parent_item is None:
            return None

        start_index = chain.index(root_id)
        for child_entity in chain[start_index + 1 :]:
            parent_item.setExpanded(True)
            child_item = self._structure_item_by_entity.get(child_entity)
            if child_item is None:
                parent_entity_id = self._structure_item_entity_id(parent_item)
                if (
                    index.node_kind(child_entity) == "IFCELEMENTASSEMBLY"
                    and parent_entity_id is not None
                    and index.node_kind(parent_entity_id) == "IFCBUILDINGSTOREY"
                ):
                    group_name = "Assemblies"
                else:
                    group_name = index._group_label(index.node_kind(child_entity))
                group_item = self._find_structure_group_item(parent_item, group_name)
                if group_item is not None:
                    group_item.setExpanded(True)
                    child_item = self._structure_item_by_entity.get(child_entity)
                    if child_item is None:
                        child_item = self._fallback_structure_item_for_entity(child_entity)
                    if child_item is None and retries > 0:
                        QTimer.singleShot(40, lambda eid=entity_id, rt=retries - 1: self._reveal_structure_entity(eid, retries=rt))
                        return None
                    if child_item is None:
                        return None
                    parent_item = child_item
                    continue
                if retries > 0:
                    QTimer.singleShot(40, lambda eid=entity_id, rt=retries - 1: self._reveal_structure_entity(eid, retries=rt))
                return None
            parent_item = child_item
        return parent_item

    def _select_structure_entity(self, entity_id: int | None, payload: dict[str, object] | None = None) -> None:
        if self._structure_index is None or entity_id is None:
            return
        item = self._reveal_structure_entity(entity_id)
        if item is None:
            return

        def finalize_selection(retries: int = 4) -> None:
            exact_item = self._structure_item_by_entity.get(entity_id)
            if exact_item is None:
                exact_item = self._reveal_structure_entity(entity_id, retries=retries)
            if exact_item is None and retries > 0:
                QTimer.singleShot(40, lambda: finalize_selection(retries - 1))
                return
            target = exact_item if exact_item is not None else item
            self.structure_tree.blockSignals(True)
            try:
                self.structure_tree.setCurrentItem(target)
                self.structure_tree.scrollToItem(target)
            finally:
                self.structure_tree.blockSignals(False)
            self._set_structure_item_highlight(target)

        QTimer.singleShot(0, finalize_selection)
        self._current_structure_entity = entity_id
        if payload is not None:
            self._populate_structure_details(entity_id, payload)

    def _structure_entity_from_item(self, item: QTreeWidgetItem) -> tuple[int | None, list[int] | None]:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, int):
            return raw, None
        if isinstance(raw, dict) and raw.get("kind") == "group":
            members = raw.get("members")
            parent = raw.get("parent")
            if isinstance(parent, int) and isinstance(members, list):
                return parent, [member for member in members if isinstance(member, int)]
        return None, None

    def _fallback_structure_item_for_entity(self, entity_id: int) -> QTreeWidgetItem | None:
        index = self._structure_index
        if index is None:
            return None
        target_group = "Assemblies" if index.node_kind(entity_id) == "IFCELEMENTASSEMBLY" else index._group_label(index.node_kind(entity_id))

        def visit(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            raw = item.data(0, Qt.UserRole)
            if isinstance(raw, int) and raw == entity_id:
                return item
            if isinstance(raw, dict) and raw.get("kind") == "group":
                members = raw.get("members")
                if isinstance(members, list) and entity_id in members:
                    if raw.get("group") == target_group:
                        return item
            for i in range(item.childCount()):
                found = visit(item.child(i))
                if found is not None:
                    return found
            return None

        for i in range(self.structure_tree.topLevelItemCount()):
            found = visit(self.structure_tree.topLevelItem(i))
            if found is not None:
                return found
        return None

    def _apply_multi_selection_highlight(self, items: list[QTreeWidgetItem]) -> None:
        for old_item in self._multi_selected_items:
            if old_item not in items:
                self._apply_structure_item_style(old_item, selected=False)
        for new_item in items:
            self._apply_structure_item_style(new_item, selected=True)
        self._multi_selected_items = list(items)

    def _iter_visible_structure_items(self) -> list[QTreeWidgetItem]:
        items: list[QTreeWidgetItem] = []

        def visit(item: QTreeWidgetItem) -> None:
            items.append(item)
            if item.isExpanded():
                for i in range(item.childCount()):
                    visit(item.child(i))

        for i in range(self.structure_tree.topLevelItemCount()):
            visit(self.structure_tree.topLevelItem(i))
        return items

    def _collect_visible_range_items(
        self, start_item: QTreeWidgetItem, end_item: QTreeWidgetItem
    ) -> list[QTreeWidgetItem]:
        if start_item is end_item:
            return [start_item]
        visible = self._iter_visible_structure_items()
        try:
            start_idx = visible.index(start_item)
            end_idx = visible.index(end_item)
        except ValueError:
            return [end_item]
        lo, hi = sorted((start_idx, end_idx))
        return visible[lo : hi + 1]

    def _handle_structure_item_multi_click(
        self, item: QTreeWidgetItem, entity_id: int, *, shift: bool
    ) -> None:
        if shift and self._selection_anchor_item is not None:
            selected_items = self._collect_visible_range_items(self._selection_anchor_item, item)
        else:
            selected_items = list(self._multi_selected_items)
            if not selected_items and self._selection_anchor_item is not None and self._selection_anchor_item is not item:
                # Seed the multi-set with the item that was active via a plain click,
                # so the first Ctrl+click extends it instead of starting from scratch.
                selected_items = [self._selection_anchor_item]
            if item in selected_items:
                selected_items = [existing for existing in selected_items if existing is not item]
            else:
                selected_items = selected_items + [item]
            self._selection_anchor_item = item

        entity_ids: list[int] = []
        seen: set[int] = set()
        for sel_item in selected_items:
            eid, _selection_ids = self._structure_entity_from_item(sel_item)
            if not isinstance(eid, int) or eid in seen:
                continue
            index = self._structure_index
            kind = index.node_kind(eid) if index is not None else None
            if kind == "IFCGROUP":
                continue
            seen.add(eid)
            entity_ids.append(eid)

        if not entity_ids:
            return

        self._set_structure_item_highlight(None)
        self._apply_multi_selection_highlight(selected_items)
        self._multi_selected_entity_ids = entity_ids

        union_ids = self._merge_selection_ids(*[self._collect_selection_ids(eid) for eid in entity_ids])
        self._current_structure_entity = entity_id
        self._current_selection_ids = union_ids
        self._populate_structure_details(entity_id, None)
        if len(entity_ids) > 1:
            self.selected_element_meta.setText(
                f"{self.selected_element_meta.text()}  ·  {len(entity_ids)} elements selected"
            )
        self._queue_structure_selection_sync(
            entity_id,
            zoom=False,
            selection_ids=union_ids,
            silent=True,
            focus=True,
        )

    def _on_structure_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.text(1) == "Loading members":
            return
        if column == 0 and item.flags() & Qt.ItemIsUserCheckable:
            next_state = Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked
            self._set_structure_item_state(item, next_state)
            self._on_structure_item_changed(item, 0)
            return
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if isinstance(entity_id, int):
            index = self._structure_index
            kind = index.node_kind(entity_id) if index is not None else None
            raw = item.data(0, Qt.UserRole)
            browse_only = kind in {"IFCGROUP"} or (
                isinstance(raw, dict) and raw.get("kind") == "group"
            )
            if kind == "IFCELEMENTASSEMBLY" and not item.isExpanded():
                item.setExpanded(True)

            modifiers = QApplication.keyboardModifiers()
            if not browse_only and (modifiers & Qt.ControlModifier or modifiers & Qt.ShiftModifier):
                self._handle_structure_item_multi_click(item, entity_id, shift=bool(modifiers & Qt.ShiftModifier))
                return

            if self._multi_selected_items:
                self._apply_multi_selection_highlight([])
                self._multi_selected_entity_ids = []
            self._set_structure_item_highlight(item)
            self._selection_anchor_item = item
            previous_entity = self._current_structure_entity
            previous_ids = list(self._current_selection_ids)
            self._populate_structure_details(entity_id, None)
            if browse_only:
                self._current_structure_entity = previous_entity
                self._current_selection_ids = previous_ids
                return
            active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
            self._current_selection_ids = active_ids
            self._queue_structure_selection_sync(
                entity_id,
                zoom=False,
                selection_ids=active_ids,
                silent=True,
                focus=True,
            )

    def _on_structure_item_pressed(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0:
            return
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group" and item.childCount() > 0:
            item.setExpanded(not item.isExpanded())

    def _on_structure_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.text(1) == "Loading members":
            return
        if column == 0 and item.flags() & Qt.ItemIsUserCheckable:
            next_state = Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked
            self._set_structure_item_state(item, next_state)
            self._on_structure_item_changed(item, 0)
            return
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if isinstance(entity_id, int):
            checked_ids = self._checked_structure_selection_ids()
            active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
            index = self._structure_index
            if index is not None and index.node_kind(entity_id) == "IFCELEMENTASSEMBLY" and not item.isExpanded():
                item.setExpanded(True)
            self._zoom_viewer_selection(entity_id, selection_ids=active_ids)
            if checked_ids:
                self._current_selection_ids = checked_ids
                self._queue_structure_selection_sync(
                    entity_id,
                    zoom=False,
                    selection_ids=checked_ids,
                    silent=True,
                    focus=False,
                )

    def _on_structure_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0 or self._structure_tree_updating:
            return
        if item is None:
            return
        raw = item.data(0, Qt.UserRole)
        if not isinstance(raw, int) and not (isinstance(raw, dict) and raw.get("kind") == "group"):
            return
        self._structure_tree_updating = True
        self.structure_tree.blockSignals(True)
        try:
            state = item.checkState(0)
            if state in (Qt.Checked, Qt.Unchecked) and self._structure_item_has_loaded_children(item):
                for i in range(item.childCount()):
                    self._set_structure_subtree_state(item.child(i), state)
            self._update_structure_parent_check_state(item)
        finally:
            self.structure_tree.blockSignals(False)
            self._structure_tree_updating = False

        entity_id = self._structure_item_entity_id(item)
        if entity_id is None:
            return
        self._refresh_checked_structure_cache_for_branch(item)
        checked_ids = list(self._checked_structure_ids)
        active_ids = self._merge_selection_ids(self._current_selection_ids, checked_ids)
        self._update_structure_state_label()
        if self._current_structure_entity is None:
            self._select_structure_entity(entity_id, None)
            self._populate_structure_details(entity_id, None)
        if not checked_ids and not self._current_selection_ids:
            current = self._current_structure_entity
            if current is None:
                if getattr(self, '_viewer_click_sync_in_progress', False):
                    return
                self._current_selection_ids = []
                self._sync_viewer_selection(entity_id, zoom=False, selection_ids=[], silent=True)
                return
            active_ids = self._collect_selection_ids(current)
            entity_id = current
        self._current_selection_ids = active_ids
        self._queue_structure_selection_sync(
            entity_id,
            zoom=False,
            selection_ids=active_ids,
            silent=True,
            focus=True,
        )

    def _sync_selected_element_panel(self) -> None:
        payload = self._selected_element_payload
        if not payload or payload.get("cleared") or "raw" in payload:
            if hasattr(self, "structure_tree"):
                self.structure_tree.blockSignals(True)
                self.structure_tree.clearSelection()
                self.structure_tree.blockSignals(False)
            self._current_structure_entity = None
            self._current_selection_ids = []
            self._clear_structure_check_selection()
            self._set_structure_item_highlight(None)
            self._clear_structure_details()
            return
        local_id = payload.get("localId")
        entity_id = local_id if isinstance(local_id, int) else None
        if entity_id is None:
            try:
                entity_id = int(local_id) if local_id is not None else None
            except (TypeError, ValueError):
                entity_id = None
        if entity_id is None:
            self._clear_structure_details()
            return
        self._viewer_click_sync_in_progress = True
        try:
            self._select_structure_entity(entity_id, payload)
        finally:
            # Keep flag True briefly to absorb any deferred Qt signals
            QTimer.singleShot(800, self._clear_viewer_click_sync_flag)

    def _clear_viewer_click_sync_flag(self) -> None:
        self._viewer_click_sync_in_progress = False

