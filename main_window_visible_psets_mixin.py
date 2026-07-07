"""MainWindow mixin: 'Visible Psets in IFC' tree (Pset/parameter visibility control)."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidgetItem


class MainWindowVisiblePsetsMixin:
    def _visible_psets_section_text(self) -> str:
        source_selected = bool(self.source_edit.text().strip())
        enabled = source_selected and self._step_is_enabled_and_checked("filter_pset_relations")
        if not source_selected:
            return "Select Source IFC to scan visible Psets and parameters."
        if not enabled:
            return "Step 4/11 is off. The tree stays visible, but selection controls are disabled."
        if self.visible_pset_tree is None or self.visible_pset_tree.topLevelItemCount() == 0:
            return "Click Scan to load visible Psets from IFC."
        return "Step 4/11 is on. Locked groups stay selected. Use Scan / All / None for the editable tree."

    def _visible_psets_section_count_text(self) -> str:
        if self.visible_pset_tree is None:
            return "Groups: 0"
        return f"Groups: {self.visible_pset_tree.topLevelItemCount()}"

    def _visible_psets_scan_text(self) -> str:
        if self.visible_pset_tree is None:
            return "Scanned: 0 / 0"
        groups = self.visible_pset_tree.topLevelItemCount()
        params = 0
        for i in range(groups):
            item = self.visible_pset_tree.topLevelItem(i)
            if item is not None:
                params += item.childCount()
        return f"Scanned: {groups:,} / {params:,}"

    def _populate_visible_pset_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        if self.visible_pset_tree is None:
            return
        self.visible_pset_tree.blockSignals(True)
        self.visible_pset_tree.clear()
        self.visible_pset_selection.clear()
        self.visible_pset_items.clear()
        for group, params in groups:
            filled = sum(item[1] for item in params)
            total = sum(item[2] for item in params)
            item = QTreeWidgetItem([group, f"{filled:,}", f"{total:,}"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            is_locked = group in self.locked_visible_psets
            if is_locked:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            item.setCheckState(0, Qt.Checked)
            self.visible_pset_tree.addTopLevelItem(item)
            self.visible_pset_selection[(group, None)] = True
            self.visible_pset_items[id(item)] = (group, None)
            for name, filled_count, total_count in params:
                child = QTreeWidgetItem([name, f"{filled_count:,}", f"{total_count:,}"])
                child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                if is_locked:
                    child.setFlags(child.flags() & ~Qt.ItemIsEnabled)
                child.setCheckState(0, Qt.Checked)
                item.addChild(child)
                self.visible_pset_selection[(group, name)] = True
                self.visible_pset_items[id(child)] = (group, name)
            item.setExpanded(False)
        self.visible_pset_tree.blockSignals(False)
        self.visible_pset_tree.expandAll()
        self._resize_visible_pset_tree(groups)

    def _resize_visible_pset_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        if self.visible_pset_tree is None:
            return
        if not groups:
            self.visible_pset_tree.setMinimumHeight(180)
            self.visible_pset_tree.updateGeometry()
            return
        row_count = 1  # header
        for _group, params in groups:
            row_count += 1 + len(params)
        desired = 40 + row_count * 24
        desired = max(320, min(desired, 820))
        self.visible_pset_tree.setMinimumHeight(desired)
        self.visible_pset_tree.updateGeometry()

    def _on_visible_pset_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self.visible_pset_tree is None:
            return
        key = self.visible_pset_items.get(id(item))
        if key is None:
            return
        group, name = key
        if group in self.locked_visible_psets:
            self.visible_pset_tree.blockSignals(True)
            item.setCheckState(0, Qt.Checked)
            self.visible_pset_tree.blockSignals(False)
            self.visible_pset_selection[key] = True
            return
        state = item.checkState(0) == Qt.Checked
        self.visible_pset_selection[key] = state
        if name is None:
            self.visible_pset_tree.blockSignals(True)
            for i in range(item.childCount()):
                child = item.child(i)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is None:
                    continue
                child.setCheckState(0, Qt.Checked if state else Qt.Unchecked)
                self.visible_pset_selection[child_key] = state
            self.visible_pset_tree.blockSignals(False)
        else:
            parent = item.parent()
            if parent is not None:
                child_states = [
                    parent.child(i).checkState(0) == Qt.Checked
                    for i in range(parent.childCount())
                ]
                self.visible_pset_tree.blockSignals(True)
                parent.setCheckState(
                    0,
                    Qt.Checked if all(child_states) else Qt.PartiallyChecked if any(child_states) else Qt.Unchecked,
                )
                self.visible_pset_selection[(group, None)] = any(child_states)
                self.visible_pset_tree.blockSignals(False)

    def set_all_visible_psets(self, enabled: bool) -> None:
        if self.visible_pset_tree is None:
            return
        self.visible_pset_tree.blockSignals(True)
        for i in range(self.visible_pset_tree.topLevelItemCount()):
            item = self.visible_pset_tree.topLevelItem(i)
            key = self.visible_pset_items.get(id(item))
            if key is None:
                continue
            group, _ = key
            if group in self.locked_visible_psets:
                item.setCheckState(0, Qt.Checked)
                self.visible_pset_selection[(group, None)] = True
                for j in range(item.childCount()):
                    child = item.child(j)
                    child_key = self.visible_pset_items.get(id(child))
                    if child_key is not None:
                        child.setCheckState(0, Qt.Checked)
                        self.visible_pset_selection[child_key] = True
                continue
            item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
            self.visible_pset_selection[(group, None)] = enabled
            for j in range(item.childCount()):
                child = item.child(j)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is not None:
                    child.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
                    self.visible_pset_selection[child_key] = enabled
        self.visible_pset_tree.blockSignals(False)

    def selected_visible_pset_props(self) -> dict[str, set[str]] | None:
        if self.visible_pset_tree is None or self.visible_pset_tree.topLevelItemCount() == 0:
            return None
        selected: dict[str, set[str]] = {}
        for i in range(self.visible_pset_tree.topLevelItemCount()):
            item = self.visible_pset_tree.topLevelItem(i)
            key = self.visible_pset_items.get(id(item))
            if key is None:
                continue
            group, name = key
            if name is not None:
                continue
            child_names: set[str] = set()
            for j in range(item.childCount()):
                child = item.child(j)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is None:
                    continue
                _g, child_name = child_key
                if child_name is None:
                    continue
                if child.checkState(0) == Qt.Checked:
                    child_names.add(child_name)
            if child_names:
                selected[group] = child_names
        return selected

    def selected_visible_psets(self) -> set[str] | None:
        props = self.selected_visible_pset_props()
        if props is None:
            return None
        return set(props)
