"""IfcViewerPanel mixin: Details panel (Properties/Location/Classification/Relations)."""
from __future__ import annotations

from PySide6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem


class ViewerPanelDetailsMixin:
    def _make_detail_tree(self, headers: list[str]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setHeaderLabels(headers)
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(True)
        tree.setUniformRowHeights(True)
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setSelectionMode(QAbstractItemView.SingleSelection)
        tree.setMinimumHeight(160)
        tree.setColumnWidth(0, 160)
        tree.setColumnWidth(1, 220)
        tree.setColumnWidth(2, 90)
        return tree

    def _clear_detail_tree(self, tree: QTreeWidget) -> None:
        tree.blockSignals(True)
        tree.setUpdatesEnabled(False)
        tree.clear()
        tree.setUpdatesEnabled(True)
        tree.blockSignals(False)

    def _clear_structure_details(self) -> None:
        self.selected_element_title.setText("No element selected")
        self.selected_element_meta.setText("Select a node in the tree or click an element in the viewer.")
        self.selected_storey_label.setText("Storey: -")
        for tree in (self.properties_tree, self.location_tree, self.classification_tree, self.relations_tree):
            self._clear_detail_tree(tree)

    def _set_detail_rows(self, tree: QTreeWidget, rows: list[tuple[str, str, str]]) -> None:
        self._clear_detail_tree(tree)
        tree.setUpdatesEnabled(False)
        try:
            for name, value, unit in rows:
                tree.addTopLevelItem(QTreeWidgetItem([name, value, unit]))
        finally:
            tree.setUpdatesEnabled(True)

    def _set_grouped_detail_rows(self, tree: QTreeWidget, groups: dict[str, list[tuple[str, str, str]]]) -> None:
        self._clear_detail_tree(tree)
        tree.setUpdatesEnabled(False)
        try:
            for group_name, rows in groups.items():
                group_item = QTreeWidgetItem([group_name, "", ""])
                group_item.setFirstColumnSpanned(False)
                tree.addTopLevelItem(group_item)
                for name, value, unit in rows:
                    child = QTreeWidgetItem([name, value, unit])
                    group_item.addChild(child)
                group_item.setExpanded(True)
        finally:
            tree.setUpdatesEnabled(True)

    def _populate_structure_details(self, entity_id: int, payload: dict[str, object] | None = None) -> None:
        index = self._structure_index
        if index is None and not payload:
            self._clear_structure_details()
            return

        self._current_structure_entity = entity_id
        payload = payload or {}
        payload_entity_id = payload.get("localId")
        try:
            payload_entity_id = int(payload_entity_id) if payload_entity_id is not None else None
        except (TypeError, ValueError):
            payload_entity_id = None
        if payload_entity_id != entity_id:
            payload = {}
        title = str(payload.get("label") or (index._display_name(entity_id) if index is not None else f"#{entity_id}"))
        type_label = str(payload.get("ifcClass") or (index._type_label(index.node_kind(entity_id)) if index is not None else "IFC"))
        model_name = self._selected_mode_label()
        self.selected_element_title.setText(title)
        self.selected_element_meta.setText(f"{type_label} - {model_name} - #{entity_id}")
        storey_label = str(payload.get("storey") or "")
        if not storey_label and index is not None:
            storey_label = index._first_spatial_storey(entity_id)
        storey_text = storey_label or "-"
        storey_entity_id = self._first_spatial_storey_id(entity_id)
        if index is not None and storey_entity_id is not None:
            checked_count = self._checked_descendant_count(storey_entity_id)
            if checked_count:
                storey_text = f"{storey_text} · {checked_count:,} selected"
        self.selected_storey_label.setText(f"Storey: {storey_text}")

        _prop_groups: dict[str, list[tuple[str, str, str]]] = {}
        if index is not None:
            _prop_groups.update(index.selected_properties(entity_id))

        properties = payload.get("properties")
        psets = payload.get("psets")
        if isinstance(properties, list) and properties:
            sel_rows = [(str(i.get("label", "")), str(i.get("value", "")), "") for i in properties if isinstance(i, dict)]
            sel_rows = [(n, v, u) for n, v, u in sel_rows if n or v]
            if sel_rows:
                _prop_groups["Selection"] = sel_rows
        if isinstance(psets, list):
            for _pset in psets:
                if not isinstance(_pset, dict):
                    continue
                _pname = str(_pset.get("name", "Properties"))
                _pprops = _pset.get("props", [])
                if not isinstance(_pprops, list):
                    continue
                _prows = [(str(p.get("label", "")), str(p.get("value", "")), str(p.get("unit", ""))) for p in _pprops if isinstance(p, dict)]
                _prows = [(n, v, u) for n, v, u in _prows if n or v]
                if _prows:
                    _prop_groups[_pname] = _prows
        if _prop_groups:
            self._set_grouped_detail_rows(self.properties_tree, _prop_groups)
        else:
            self._clear_detail_tree(self.properties_tree)

        location_rows = []
        for label in ("project", "building", "storey"):
            value = str(payload.get(label) or "")
            if value:
                location_rows.append((label.title(), value, ""))
        if location_rows:
            self._set_detail_rows(self.location_tree, location_rows)
        elif index is not None:
            self._set_detail_rows(self.location_tree, index.location_rows(entity_id))
        else:
            self._clear_detail_tree(self.location_tree)

        classification_rows = [
            ("Entity ID", f"#{entity_id}", ""),
            ("IFC Class", type_label, ""),
            ("Name", title, ""),
            ("GlobalId", str(payload.get("globalId") or ""), ""),
        ]
        if classification_rows:
            self._set_detail_rows(self.classification_tree, classification_rows)
        elif index is not None:
            self._set_detail_rows(self.classification_tree, index.classification_rows(entity_id))
        else:
            self._clear_detail_tree(self.classification_tree)

        relation_rows = [
            ("Model", str(payload.get("modelId") or ""), ""),
            ("LocalId", str(payload.get("localId") or entity_id), ""),
        ]
        hierarchy = payload.get("hierarchy")
        if isinstance(hierarchy, list) and hierarchy:
            relation_rows.append(("Hierarchy", " / ".join(str(item.get("value", "")) for item in hierarchy if isinstance(item, dict) and item.get("value")), ""))
        if relation_rows:
            self._set_detail_rows(self.relations_tree, relation_rows)
        elif index is not None:
            self._set_detail_rows(self.relations_tree, index.relation_rows(entity_id))
        else:
            self._clear_detail_tree(self.relations_tree)
