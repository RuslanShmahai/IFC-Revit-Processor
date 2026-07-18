"""IfcViewerPanel mixin: IFC structure tree (QTreeWidget build/style/lazy-load)."""
from __future__ import annotations

from collections import defaultdict

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStyle,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ifc_structure_index import SPATIAL_TYPES


class ViewerPanelTreeMixin:
    def _structure_check_mark(self, state: Qt.CheckState) -> str:
        if state == Qt.Checked:
            return "☑"
        if state == Qt.PartiallyChecked:
            return "◪"
        return "☐"

    def _refresh_structure_item_label(self, item: QTreeWidgetItem) -> None:
        item.setText(0, self._structure_check_mark(item.checkState(0)))
        item.setTextAlignment(0, Qt.AlignCenter)

    def _structure_item_kind(self, item: QTreeWidgetItem) -> str:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            return "group"
        entity_id = raw if isinstance(raw, int) else None
        index = self._structure_index
        if entity_id is None or index is None:
            return "element"
        typ = index.node_kind(entity_id)
        if typ == "IFCBUILDINGSTOREY":
            return "storey"
        if typ == "IFCELEMENTASSEMBLY":
            return "assembly"
        if typ in SPATIAL_TYPES:
            return "spatial"
        return "element"

    def _apply_structure_item_style(self, item: QTreeWidgetItem, *, selected: bool = False) -> None:
        kind = self._structure_item_kind(item)
        if selected:
            bg = QColor("#dbeafe")
            fg = QColor("#0f172a")
            bold = True
        elif kind == "storey":
            bg = QColor("#eff6ff")
            fg = QColor("#1e3a8a")
            bold = True
        elif kind == "group":
            bg = QColor("#f0fdf4")
            fg = QColor("#166534")
            bold = True
        elif kind == "assembly":
            bg = QColor("#fff7ed")
            fg = QColor("#9a3412")
            bold = True
        elif kind == "spatial":
            bg = QColor("#f8fafc")
            fg = QColor("#0f172a")
            bold = True
        else:
            bg = QColor()
            fg = QColor("#0f172a")
            bold = False
        for column in range(4):
            if bg.isValid():
                item.setBackground(column, QBrush(bg))
            else:
                item.setBackground(column, QBrush())
            if fg.isValid():
                item.setForeground(column, QBrush(fg))
            else:
                item.setForeground(column, QBrush())
        font = item.font(1)
        font.setBold(bold)
        for column in range(1, 4):
            item.setFont(column, font)

    def _make_structure_box(self) -> QGroupBox:
        box = QFrame()
        box.setObjectName("SectionCard")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(12, 12, 12, 12)
        box_layout.setSpacing(10)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        title = QLabel("IFC structure")
        title.setObjectName("SectionTitle")
        badge = QLabel("tree")
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "enabled")
        self.structure_toggle = QToolButton()
        self.structure_toggle.setProperty("disclosure", True)
        self.structure_toggle.setText("▾")
        self.structure_toggle.setToolTip("Collapse IFC structure tree")
        self.structure_toggle.setCursor(Qt.PointingHandCursor)
        self.structure_toggle.clicked.connect(self.toggle_structure_tree)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(badge)
        self.selection_mode_button = QToolButton()
        self.selection_mode_button.setCheckable(True)
        self.selection_mode_button.setChecked(False)
        self.selection_mode_button.setText("Element")
        self.selection_mode_button.setToolTip("Switch viewer selection mode to assembly")
        self.selection_mode_button.clicked.connect(self.toggle_selection_mode)
        header_layout.addWidget(self.selection_mode_button)
        header_layout.addWidget(self.structure_toggle)
        box_layout.addWidget(header)

        self.structure_body = QWidget()
        body_layout = QVBoxLayout(self.structure_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(8)

        self.selected_element_title = QLabel("No element selected")
        self.selected_element_title.setWordWrap(True)
        self.selected_element_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #0f172a;")
        body_layout.addWidget(self.selected_element_title)

        self.selected_element_meta = QLabel("Select a node in the tree or click an element in the viewer.")
        self.selected_element_meta.setWordWrap(True)
        self.selected_element_meta.setStyleSheet("color: #475569; line-height: 1.4;")
        body_layout.addWidget(self.selected_element_meta)

        self.selected_storey_label = QLabel("Storey: -")
        self.selected_storey_label.setWordWrap(True)
        self.selected_storey_label.setStyleSheet("color: #0f172a; font-weight: 600;")
        body_layout.addWidget(self.selected_storey_label)

        self.structure_state_label = QLabel("Tree visible")
        self.structure_state_label.setObjectName("SectionNote")
        self.structure_state_label.setWordWrap(True)
        self.structure_state_label.setStyleSheet("color: #64748b; font-weight: 600;")
        body_layout.addWidget(self.structure_state_label)

        visibility_bar = QWidget()
        visibility_layout = QHBoxLayout(visibility_bar)
        visibility_layout.setContentsMargins(0, 0, 0, 0)
        visibility_layout.setSpacing(6)
        visibility_caption = QLabel("Visibility")
        visibility_caption.setObjectName("SectionNote")
        visibility_layout.addWidget(visibility_caption)
        self.visibility_hide_button = QPushButton("Hide")
        self.visibility_hide_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("hide"))
        visibility_layout.addWidget(self.visibility_hide_button)
        self.visibility_isolate_button = QPushButton("Isolate")
        self.visibility_isolate_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("isolate"))
        visibility_layout.addWidget(self.visibility_isolate_button)
        self.visibility_show_all_button = QPushButton("Show All")
        self.visibility_show_all_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("showAll"))
        visibility_layout.addWidget(self.visibility_show_all_button)
        self.visibility_transparent_button = QPushButton("Transparent")
        self.visibility_transparent_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("transparent"))
        visibility_layout.addWidget(self.visibility_transparent_button)
        visibility_layout.addStretch(1)
        body_layout.addWidget(visibility_bar)

        self.visibility_state_label = QLabel("Visibility: ready")
        self.visibility_state_label.setObjectName("SectionNote")
        self.visibility_state_label.setWordWrap(True)
        self.visibility_state_label.setStyleSheet("color: #475569; font-weight: 600;")
        body_layout.addWidget(self.visibility_state_label)

        self.structure_splitter = QSplitter(Qt.Vertical)
        self.structure_splitter.setChildrenCollapsible(False)

        tree_panel = QFrame()
        tree_layout = QVBoxLayout(tree_panel)
        tree_layout.setContentsMargins(0, 0, 0, 0)
        tree_layout.setSpacing(6)
        tree_caption = QLabel("Hierarchy")
        tree_caption.setObjectName("SectionNote")
        tree_layout.addWidget(tree_caption)

        self.structure_tree = QTreeWidget()
        self.structure_tree.setHeaderLabels(["Sel", "Type", "Name", "Description"])
        self.structure_tree.setAlternatingRowColors(True)
        self.structure_tree.setRootIsDecorated(True)
        self.structure_tree.setIndentation(16)
        self.structure_tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.structure_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.structure_tree.setMinimumHeight(280)
        self.structure_tree.setColumnWidth(0, 160)
        self.structure_tree.setColumnWidth(1, 132)
        self.structure_tree.setColumnWidth(2, 220)
        self.structure_tree.setStyleSheet(
            "QTreeWidget::indicator, QTreeView::indicator {"
            " width: 16px;"
            " height: 16px;"
            " margin-left: 4px;"
            " margin-right: 4px;"
            " border-radius: 3px;"
            " border: 1px solid #64748b;"
            " background: #ffffff;"
            "}"
            "QTreeWidget::indicator:checked, QTreeView::indicator:checked {"
            " border-color: #18a84a;"
            " background: #18a84a;"
            "}"
            "QTreeWidget::indicator:indeterminate, QTreeView::indicator:indeterminate {"
            " border-color: #3b82f6;"
            " background: #dbeafe;"
            "}"
            "QTreeWidget::item {"
            " padding-top: 1px;"
            " padding-bottom: 1px;"
            "}"
        )
        self.structure_tree.itemClicked.connect(self._on_structure_item_clicked)
        self.structure_tree.itemPressed.connect(self._on_structure_item_pressed)
        self.structure_tree.itemChanged.connect(self._on_structure_item_changed)
        self.structure_tree.itemDoubleClicked.connect(self._on_structure_item_double_clicked)
        self.structure_tree.itemActivated.connect(self._on_structure_item_double_clicked)
        self.structure_tree.itemExpanded.connect(self._on_structure_item_expanded)
        tree_layout.addWidget(self.structure_tree, 1)
        self.structure_tree_panel = tree_panel

        detail_panel = QFrame()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)
        detail_caption = QLabel("Details")
        detail_caption.setObjectName("SectionNote")
        detail_layout.addWidget(detail_caption)

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        self.detail_tabs = tabs
        self.properties_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.location_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.classification_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.relations_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        tabs.addTab(self.properties_tree, "Properties")
        tabs.addTab(self.location_tree, "Location")
        tabs.addTab(self.classification_tree, "Classification")
        tabs.addTab(self.relations_tree, "Relations")
        detail_layout.addWidget(tabs, 1)

        self.structure_splitter.addWidget(tree_panel)
        self.structure_splitter.addWidget(detail_panel)
        self.structure_splitter.setStretchFactor(0, 3)
        self.structure_splitter.setStretchFactor(1, 2)
        self.structure_splitter.setSizes([520, 260])
        body_layout.addWidget(self.structure_splitter, 1)

        box_layout.addWidget(self.structure_body)
        return box

    def _clear_structure_tree(self) -> None:
        self._structure_item_by_entity.clear()
        self._selected_structure_item = None
        self._current_structure_entity = None
        self._current_selection_ids = []
        self._checked_structure_ids = []
        if hasattr(self, "_clear_checked_structure_cache"):
            self._clear_checked_structure_cache()
        if hasattr(self, "_schedule_checked_structure_reconcile"):
            self._schedule_checked_structure_reconcile()
        self.structure_tree.blockSignals(True)
        self.structure_tree.clear()
        self.structure_tree.blockSignals(False)
        self.structure_tree.addTopLevelItem(QTreeWidgetItem(["", "IFC structure", "Loading or no model", ""]))
        self._set_visibility_status("Visibility: ready")
        self._update_structure_state_label()

    def _update_structure_state_label(self) -> None:
        if not hasattr(self, "structure_state_label") or self.structure_state_label is None:
            return
        visible = self.structure_tree_panel is None or self.structure_tree_panel.isVisible()
        text = "Tree visible" if visible else "Tree hidden, details visible"
        checked_count = len(self._checked_structure_ids)
        if checked_count:
            text = f"{text} · {checked_count:,} checked"
        self.structure_state_label.setText(text)

    def _set_structure_item_highlight(self, item: QTreeWidgetItem | None) -> None:
        if self._selected_structure_item is item:
            return
        for target, selected in ((self._selected_structure_item, False), (item, True)):
            if target is None:
                continue
            self._apply_structure_item_style(target, selected=selected)
        self._selected_structure_item = item

    def _structure_item_icon(self, entity_type: str, label: str = "", *, group_mode: bool = False) -> QIcon:
        style = QApplication.style()
        if style is None:
            return QIcon()
        normalized = entity_type.upper()
        label_norm = label.lower()
        if normalized == "IFCPROJECT" or label_norm == "project":
            return style.standardIcon(QStyle.SP_ComputerIcon)
        if normalized == "IFCSITE" or label_norm == "site":
            return style.standardIcon(QStyle.SP_DirHomeIcon)
        if normalized == "IFCBUILDING" or label_norm == "building":
            return style.standardIcon(QStyle.SP_DirIcon)
        if normalized == "IFCBUILDINGSTOREY" or label_norm in {"storey", "building storey"}:
            return style.standardIcon(QStyle.SP_FileDialogListView)
        if normalized == "IFCELEMENTASSEMBLY" or label_norm in {"element assembly", "element assemblies", "assemblies"}:
            return style.standardIcon(QStyle.SP_DirClosedIcon)
        if label_norm in {"walls", "columns", "beams", "slabs", "stairs", "doors", "windows", "railings", "plates", "spaces", "members", "flow segments", "flow terminals", "flow fittings", "curtain walls", "element assemblies", "element assembly", "assemblies"}:
            return style.standardIcon(QStyle.SP_FileIcon if not group_mode else QStyle.SP_DirOpenIcon)
        if group_mode:
            return style.standardIcon(QStyle.SP_DirOpenIcon)
        return style.standardIcon(QStyle.SP_FileIcon)

    def _structure_expandable_children(self, entity_id: int) -> list[int]:
        index = self._structure_index
        if index is None:
            return []
        children = [
            child
            for child in index.children_by_parent.get(entity_id, [])
            if isinstance(child, int)
        ]
        if not children:
            return []
        seen: set[int] = set()
        result: list[int] = []
        for child in children:
            if child in seen:
                continue
            seen.add(child)
            result.append(child)
        return sorted(result, key=lambda eid: index._display_name(eid).lower())

    def _structure_grouped_children(self, entity_id: int) -> dict[str, list[int]]:
        index = self._structure_index
        if index is None:
            return {}
        groups: dict[str, list[int]] = defaultdict(list)
        for child_id in self._structure_expandable_children(entity_id):
            child_type = index.node_kind(child_id)
            if not child_type or child_type in {"IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES"}:
                continue
            groups[index._group_label(child_type)].append(child_id)
        return {name: sorted(ids, key=lambda eid: index._display_name(eid).lower()) for name, ids in groups.items()}

    def _structure_group_sort_key(self, group_name: str) -> tuple[int, str]:
        order = [
            "Columns",
            "Beams",
            "Slabs",
            "Walls",
            "Stairs",
            "Doors",
            "Windows",
            "Railings",
            "Plates",
            "Spaces",
            "Members",
            "Flow Segments",
            "Flow Terminals",
            "Flow Fittings",
            "Curtain Walls",
            "Element Assemblies",
        ]
        try:
            return (order.index(group_name), group_name.lower())
        except ValueError:
            return (len(order), group_name.lower())

    def _structure_item_is_expandable(self, entity_id: int) -> bool:
        index = self._structure_index
        if index is None:
            return False
        if index.node_kind(entity_id) == "IFCBUILDINGSTOREY":
            return bool(index.storey_assemblies(entity_id) or index.storey_loose_groups(entity_id) or self._structure_expandable_children(entity_id))
        return bool(self._structure_expandable_children(entity_id))

    def toggle_structure_tree(self) -> None:
        if self.structure_tree_panel is None or self.structure_toggle is None or self.structure_splitter is None:
            return
        collapsed = self.structure_tree_panel.isVisible()
        if collapsed:
            self._structure_splitter_saved_sizes = self.structure_splitter.sizes()
            self.structure_tree_panel.setVisible(False)
            self.structure_toggle.setText("▸")
            self.structure_toggle.setToolTip("Expand IFC structure tree")
            self._update_structure_state_label()
            current = self.structure_splitter.sizes()
            detail_size = current[1] if len(current) > 1 else 1
            self.structure_splitter.setSizes([0, max(1, detail_size)])
        else:
            self.structure_tree_panel.setVisible(True)
            self.structure_toggle.setText("▾")
            self.structure_toggle.setToolTip("Collapse IFC structure tree")
            self._update_structure_state_label()
            if hasattr(self, "_schedule_checked_structure_reconcile"):
                self._schedule_checked_structure_reconcile()
            if self._structure_splitter_saved_sizes:
                self.structure_splitter.setSizes(self._structure_splitter_saved_sizes)
            else:
                self.structure_splitter.setSizes([520, 260])

    def _build_structure_tree(self) -> None:
        self._structure_tree_updating = True
        self.structure_tree.blockSignals(True)
        try:
            self._clear_structure_tree()
            index = self._structure_index
            if index is None:
                placeholder = QTreeWidgetItem(["", "IFC structure", "No model loaded", ""])
                self.structure_tree.addTopLevelItem(placeholder)
                return

            def add_node(parent: QTreeWidgetItem | QTreeWidget, entity_id: int, group_mode: bool = False) -> QTreeWidgetItem:
                typ = index.node_kind(entity_id)
                type_label = index._group_label(typ) if group_mode else index._type_label(typ)
                name = index._display_name(entity_id) if not group_mode else ""
                description = index._description(entity_id) if not group_mode else ""
                item = QTreeWidgetItem(["", type_label, name, description])
                item.setData(0, Qt.UserRole, entity_id)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                item.setCheckState(0, Qt.Unchecked)
                self._refresh_structure_item_label(item)
                item.setIcon(1, self._structure_item_icon(typ, type_label, group_mode=group_mode))
                self._apply_structure_item_style(item)
                if isinstance(parent, QTreeWidget):
                    parent.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                self._structure_item_by_entity[entity_id] = item
                if group_mode:
                    item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                return item

            def add_spatial_branch(parent_item: QTreeWidgetItem | QTreeWidget, entity_id: int) -> QTreeWidgetItem:
                item = add_node(parent_item, entity_id)
                typ = index.node_kind(entity_id)
                if typ == "IFCBUILDINGSTOREY":
                    assemblies = index.storey_assemblies(entity_id)
                    if assemblies:
                        assembly_group = QTreeWidgetItem(["", "Group", "Assemblies", f"{len(assemblies)}"])
                        assembly_group.setFlags(assembly_group.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        assembly_group.setCheckState(0, Qt.Unchecked)
                        self._refresh_structure_item_label(assembly_group)
                        assembly_group.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                        assembly_group.setIcon(1, self._structure_item_icon("IFCELEMENTASSEMBLY", "Assemblies", group_mode=True))
                        assembly_group.setData(0, Qt.UserRole, {
                            "kind": "group",
                            "parent": entity_id,
                            "group": "Assemblies",
                            "members": assemblies,
                        })
                        self._apply_structure_item_style(assembly_group)
                        placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                        placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                        assembly_group.addChild(placeholder)
                        item.addChild(assembly_group)

                    groups = index.storey_loose_groups(entity_id)
                    for group_name in sorted(groups, key=self._structure_group_sort_key):
                        members = groups[group_name]
                        group_item = QTreeWidgetItem(["", "Group", group_name, f"{len(members)}"])
                        group_item.setFlags(group_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        group_item.setCheckState(0, Qt.Unchecked)
                        self._refresh_structure_item_label(group_item)
                        group_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                        group_item.setIcon(1, self._structure_item_icon(index.node_kind(entity_id), group_name, group_mode=True))
                        group_item.setData(0, Qt.UserRole, {
                            "kind": "group",
                            "parent": entity_id,
                            "group": group_name,
                            "members": members,
                        })
                        self._apply_structure_item_style(group_item)
                        placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                        placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                        group_item.addChild(placeholder)
                        item.addChild(group_item)
                else:
                    for child_id in sorted(index.children_by_parent.get(entity_id, []), key=lambda eid: index._display_name(eid).lower()):
                        if index.node_kind(child_id) in SPATIAL_TYPES:
                            add_spatial_branch(item, child_id)
                item.setExpanded(True)
                return item

            roots = index.iter_spatial_roots()
            if not roots:
                roots = sorted(index.processor._by_type.get("IFCPROJECT", []))
            for root_id in roots:
                if index.node_kind(root_id) in SPATIAL_TYPES:
                    add_spatial_branch(self.structure_tree, root_id)
            self.structure_tree.expandToDepth(1)
        finally:
            self.structure_tree.blockSignals(False)
            self._structure_tree_updating = False

    def _on_structure_item_expanded(self, item: QTreeWidgetItem) -> None:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
                self._structure_tree_updating = True
                self.structure_tree.blockSignals(True)
                try:
                    item.takeChildren()
                    index = self._structure_index
                    members = raw.get("members") if isinstance(raw.get("members"), list) else []
                    if index is None or not isinstance(members, list):
                        return
                    parent_state = item.checkState(0)
                    for child_id in sorted((member for member in members if isinstance(member, int)), key=lambda eid: index._display_name(eid).lower()):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                    self._update_structure_parent_check_state(item)
                finally:
                    self.structure_tree.blockSignals(False)
                    self._structure_tree_updating = False
                if hasattr(self, "_refresh_checked_structure_cache_for_branch"):
                    self._refresh_checked_structure_cache_for_branch(item)
            return

        entity_id = self._structure_item_entity_id(item)
        if entity_id is None or not self._structure_item_is_expandable(entity_id):
            return
        if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
            self._structure_tree_updating = True
            self.structure_tree.blockSignals(True)
            try:
                item.takeChildren()
                index = self._structure_index
                if index is None:
                    return
                parent_state = item.checkState(0)
                typ = index.node_kind(entity_id)
                if typ == "IFCELEMENTASSEMBLY":
                    for child_id in self._structure_expandable_children(entity_id):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                else:
                    for child_id in self._structure_expandable_children(entity_id):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                self._update_structure_parent_check_state(item)
            finally:
                self.structure_tree.blockSignals(False)
                self._structure_tree_updating = False
            if hasattr(self, "_refresh_checked_structure_cache_for_branch"):
                self._refresh_checked_structure_cache_for_branch(item)

    def _structure_item_entity_id(self, item: QTreeWidgetItem) -> int | None:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, int):
            return raw
        if isinstance(raw, dict) and raw.get("kind") == "group":
            parent = raw.get("parent")
            return parent if isinstance(parent, int) else None
        return None

    def _structure_item_member_ids(self, item: QTreeWidgetItem) -> list[int]:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            members = raw.get("members")
            if isinstance(members, list):
                return [member for member in members if isinstance(member, int)]
        entity_id = self._structure_item_entity_id(item)
        if entity_id is None or self._structure_index is None:
            return []
        index = self._structure_index
        typ = index.node_kind(entity_id)
        if typ == "IFCELEMENTASSEMBLY":
            return [member for member in index._assembly_descendant_ids(entity_id) if isinstance(member, int)]
        if typ == "IFCBUILDINGSTOREY":
            return [member for member in index.storey_loose_elements(entity_id) if isinstance(member, int)]
        return [member for member in index.children_by_parent.get(entity_id, []) if isinstance(member, int)]

    def _structure_item_has_loaded_children(self, item: QTreeWidgetItem) -> bool:
        if item.childCount() == 0:
            return False
        if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
            return False
        return True

    def _set_structure_item_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        if item.checkState(0) != state:
            item.setCheckState(0, state)
        self._refresh_structure_item_label(item)
        self._apply_structure_item_style(item, selected=item is self._selected_structure_item)

    def _set_structure_subtree_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        self._set_structure_item_state(item, state)
        if state == Qt.PartiallyChecked:
            return
        if self._structure_item_has_loaded_children(item):
            for i in range(item.childCount()):
                self._set_structure_subtree_state(item.child(i), state)

    def _update_structure_parent_check_state(self, item: QTreeWidgetItem | None) -> None:
        parent = item.parent() if item is not None else None
        while parent is not None:
            child_states = [parent.child(i).checkState(0) for i in range(parent.childCount())]
            if all(state == Qt.Checked for state in child_states):
                new_state = Qt.Checked
            elif all(state == Qt.Unchecked for state in child_states):
                new_state = Qt.Unchecked
            else:
                new_state = Qt.PartiallyChecked
            self._set_structure_item_state(parent, new_state)
            parent = parent.parent()

    def _find_structure_group_item(self, parent_item: QTreeWidgetItem, group_name: str) -> QTreeWidgetItem | None:
        for i in range(parent_item.childCount()):
            child = parent_item.child(i)
            raw = child.data(0, Qt.UserRole)
            if isinstance(raw, dict) and raw.get("kind") == "group" and raw.get("group") == group_name:
                return child
        return None

