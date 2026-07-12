from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTreeWidget, QTreeWidgetItem

import native_viewer_app


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeGeometryPreview:
    def __init__(self) -> None:
        self.selections: list[list[int]] = []
        self.visibility: list[tuple[str, list[int]]] = []

    def set_selection(self, ids: list[int]) -> None:
        self.selections.append(list(ids))

    def set_visibility(self, action: str, ids: list[int]) -> None:
        self.visibility.append((action, list(ids)))


class _FakeIndex:
    """Stands in for IfcStructureIndex - only what _apply_selection/collect_structure_selection_ids need."""

    def __init__(self, assembly_members: dict[int, list[int]] | None = None) -> None:
        self._assembly_members = assembly_members or {}

    def node_kind(self, entity_id: int) -> str:
        return "IFCELEMENTASSEMBLY" if entity_id in self._assembly_members else "IFCWALL"

    def _assembly_selection_ids(self, entity_id: int) -> list[int]:
        return [entity_id, *self._assembly_members.get(entity_id, [])]

    def selected_properties(self, entity_id: int) -> dict[str, object]:
        return {"entity_id": entity_id}


def _make_stub(entity_ids: list[int], index: _FakeIndex | None = None) -> native_viewer_app.NativeViewerWindow:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win.structure_tree = QTreeWidget()
    win._item_by_entity = {}
    win._index = index or _FakeIndex()
    win._selected_entity_id = None
    win._checked_entity_ids = []
    win._checkbox_updating = False
    win.geometry_preview = _FakeGeometryPreview()
    win._show_entity = lambda entity_id: None  # type: ignore[assignment]
    win._clear_details = lambda: None  # type: ignore[assignment]
    for eid in entity_ids:
        item = QTreeWidgetItem(["IfcWall", f"Wall {eid}", ""])
        item.setData(0, Qt.ItemDataRole.UserRole, eid)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        win.structure_tree.addTopLevelItem(item)
        win._item_by_entity[eid] = item
    return win


def test_apply_selection_multi_id_highlights_tree_and_scene() -> None:
    win = _make_stub([1, 2, 3])

    win._apply_selection([2, 3])

    assert win._selected_entity_id == 2
    assert {item.text(1) for item in win.structure_tree.selectedItems()} == {"Wall 2", "Wall 3"}
    assert win.geometry_preview.selections == [[2, 3]]


def test_apply_selection_empty_clears_tree_and_scene() -> None:
    win = _make_stub([1, 2])
    win._apply_selection([1])
    win.geometry_preview.selections.clear()

    win._apply_selection([])

    assert win._selected_entity_id is None
    assert win.structure_tree.selectedItems() == []
    assert win.geometry_preview.selections == [[]]


def test_checkbox_cascade_propagates_to_children_and_parent() -> None:
    win = _make_stub([])
    parent = QTreeWidgetItem(["IfcWall", "Parent", ""])
    parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    parent.setCheckState(0, Qt.CheckState.Unchecked)
    win.structure_tree.addTopLevelItem(parent)
    child_a = QTreeWidgetItem(["IfcWall", "Child A", ""])
    child_a.setData(0, Qt.ItemDataRole.UserRole, 10)
    child_a.setFlags(child_a.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    child_a.setCheckState(0, Qt.CheckState.Unchecked)
    parent.addChild(child_a)
    child_b = QTreeWidgetItem(["IfcWall", "Child B", ""])
    child_b.setData(0, Qt.ItemDataRole.UserRole, 11)
    child_b.setFlags(child_b.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    child_b.setCheckState(0, Qt.CheckState.Unchecked)
    parent.addChild(child_b)

    # Checking the parent must cascade Checked down to both children (mirrors
    # _set_structure_subtree_state's ported pattern, viewer_panel_tree_mixin.py).
    parent.setCheckState(0, Qt.CheckState.Checked)
    win._on_tree_item_changed(parent, 0)

    assert child_a.checkState(0) == Qt.CheckState.Checked
    assert child_b.checkState(0) == Qt.CheckState.Checked
    assert set(win._checked_entity_ids) == {10, 11}

    # Unchecking one child must pull the parent back to PartiallyChecked
    # (mirrors _update_structure_parent_check_state's ported pattern).
    child_a.setCheckState(0, Qt.CheckState.Unchecked)
    win._on_tree_item_changed(child_a, 0)

    assert parent.checkState(0) == Qt.CheckState.PartiallyChecked
    assert win._checked_entity_ids == [11]


def test_checkbox_does_not_steal_active_row_but_does_highlight_in_3d() -> None:
    win = _make_stub([1, 2])
    win._apply_selection([1])
    win.geometry_preview.selections.clear()

    item = win._item_by_entity[2]
    item.setCheckState(0, Qt.CheckState.Checked)
    win._on_tree_item_changed(item, 0)

    # Active row/Details must not change - only 3D highlight is affected.
    assert win._selected_entity_id == 1
    assert win._checked_entity_ids == [2]
    # 3D highlight is the active row merged with the checkbox basket, so
    # checking a box actually shows up in the viewport (mirrors legacy's
    # _merge_selection_ids pattern) instead of being silently inert.
    assert win.geometry_preview.selections == [[1, 2]]


def test_set_selection_ipc_applies_full_id_list_not_just_first() -> None:
    win = _make_stub([1, 2, 3])
    applied: list[list[int]] = []
    win._apply_selection = lambda ids: applied.append(list(ids))  # type: ignore[assignment]
    win._emit_response = lambda *args, **kwargs: None  # type: ignore[assignment]

    win.handle_command({"command": "set_selection", "id": 1, "payload": {"ids": [1, 2, 3]}})

    assert applied == [[1, 2, 3]]


def test_set_visibility_ipc_reaches_geometry_preview() -> None:
    win = _make_stub([1, 2])
    win.subtitle = type("Label", (), {"setText": lambda self, text: None})()
    win._emit_response = lambda *args, **kwargs: None  # type: ignore[assignment]

    win.handle_command({"command": "set_visibility", "id": 1, "payload": {"action": "hide", "ids": [1, 2]}})

    assert win.geometry_preview.visibility == [("hide", [1, 2])]


def test_geometry_element_clicked_expands_assembly_membership() -> None:
    index = _FakeIndex(assembly_members={100: [101, 102]})
    win = _make_stub([100, 101, 102], index=index)
    events: list[dict[str, object]] = []
    win._emit_event = lambda event, payload: events.append({"event": event, **payload})  # type: ignore[assignment]

    # A click resolving to an IFCELEMENTASSEMBLY node must expand to the whole
    # assembly (collect_structure_selection_ids, reused unchanged from
    # ifc_visibility.py - not re-tested here, only the plumbing to it).
    win._on_geometry_element_clicked('{"localId": 100, "cleared": false}')

    assert win.geometry_preview.selections == [[100, 101, 102]]
    assert events[-1]["localId"] == 100


def test_geometry_element_clicked_handles_cleared() -> None:
    win = _make_stub([1])
    win._apply_selection([1])
    win.geometry_preview.selections.clear()
    events: list[dict[str, object]] = []
    win._emit_event = lambda event, payload: events.append({"event": event, **payload})  # type: ignore[assignment]

    win._on_geometry_element_clicked('{"localId": null, "cleared": true}')

    assert win.geometry_preview.selections == [[]]
    assert events[-1]["cleared"] is True
