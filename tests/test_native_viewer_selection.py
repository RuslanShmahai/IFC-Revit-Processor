from __future__ import annotations

import os
import tempfile
import time
from collections import deque
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

import native_viewer_app


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeGeometryPreview:
    def __init__(self) -> None:
        self.selections: list[list[int]] = []
        self.visibility: list[tuple[str, list[int]]] = []
        self.focus_calls = 0

    def set_selection(self, ids: list[int]) -> None:
        self.selections.append(list(ids))

    def set_visibility(self, action: str, ids: list[int]) -> None:
        self.visibility.append((action, list(ids)))

    def focus_selected(self, ids: list[int] | None = None) -> None:
        self.focus_calls += 1
        self.focus_ids = list(ids) if ids is not None else None


class _FakeLabel:
    def __init__(self) -> None:
        self.values: list[str] = []

    def setText(self, text: str) -> None:
        self.values.append(text)


class _FakeSignal:
    def emit(self, *args, **kwargs) -> None:
        return None


class _FakeToggle:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.tooltips: list[str] = []

    def setText(self, text: str) -> None:
        self.texts.append(text)

    def setToolTip(self, text: str) -> None:
        self.tooltips.append(text)


class _FakePage:
    def __init__(self, visible: bool = True) -> None:
        self._visible = visible

    def isVisible(self) -> bool:
        return self._visible

    def setVisible(self, visible: bool) -> None:
        self._visible = visible


class _FakeSplitter:
    def __init__(self, sizes: list[int]) -> None:
        self._sizes = list(sizes)

    def sizes(self) -> list[int]:
        return list(self._sizes)

    def setSizes(self, sizes: list[int]) -> None:
        self._sizes = list(sizes)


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


class _SpyTable:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.rows: dict[tuple[int, int], str] = {}

    def blockSignals(self, enabled: bool) -> None:
        self.calls.append(("blockSignals", enabled))

    def setUpdatesEnabled(self, enabled: bool) -> None:
        self.calls.append(("setUpdatesEnabled", enabled))

    def setRowCount(self, count: int) -> None:
        self.calls.append(("setRowCount", count))

    def setItem(self, row: int, column: int, item) -> None:
        self.rows[(row, column)] = item.text()
        self.calls.append(("setItem", row, column, item.text()))

    def resizeRowsToContents(self) -> None:
        self.calls.append(("resizeRowsToContents",))


class _LazyTreeIndex:
    def __init__(self) -> None:
        self.parent_by_child = {2: 1, 3: 1, 4: 2}
        self.children_by_parent = {1: [2, 3], 2: [4]}
        self.root_projects = [1]
        self._types = {1: "IFCPROJECT", 2: "IFCBUILDING", 3: "IFCSITE", 4: "IFCBUILDINGSTOREY"}
        self._names = {1: "Project", 2: "Building", 3: "Site", 4: "Storey"}

    def iter_spatial_roots(self) -> list[int]:
        return [1]

    def node_kind(self, entity_id: int) -> str:
        return self._types[entity_id]

    def _display_name(self, entity_id: int) -> str:
        return self._names[entity_id]

    def _type_label(self, entity_type: str) -> str:
        return entity_type.removeprefix("IFC")

    def element_row(self, entity_id: int) -> tuple[str, str, str]:
        return self._type_label(self.node_kind(entity_id)), self._display_name(entity_id), ""


class _StoreyTreeIndex:
    def __init__(self) -> None:
        self.parent_by_child = {}
        self.children_by_parent = {}
        self.contained_by_storey = {4: [5, 6]}
        self.root_projects = [4]
        self._types = {4: "IFCBUILDINGSTOREY", 5: "IFCWALL", 6: "IFCBEAM"}
        self._names = {4: "Level 01", 5: "Wall 1", 6: "Beam 1"}

    def iter_spatial_roots(self) -> list[int]:
        return [4]

    def node_kind(self, entity_id: int) -> str:
        return self._types[entity_id]

    def _display_name(self, entity_id: int) -> str:
        return self._names[entity_id]

    def _type_label(self, entity_type: str) -> str:
        return entity_type.removeprefix("IFC")

    def element_row(self, entity_id: int) -> tuple[str, str, str]:
        return self._type_label(self.node_kind(entity_id)), self._display_name(entity_id), ""


class _AssemblyTreeIndex:
    """Storey containing one IfcElementAssembly whose real members (a beam and
    a column, aggregated via IfcRelAggregates, not nested sub-assemblies) must
    appear when the assembly row is expanded."""

    def __init__(self) -> None:
        self.parent_by_child = {}
        self.children_by_parent = {10: [11, 12]}
        self.contained_by_storey = {4: [10]}
        self.root_projects = [4]
        self._types = {4: "IFCBUILDINGSTOREY", 10: "IFCELEMENTASSEMBLY", 11: "IFCBEAM", 12: "IFCCOLUMN"}
        self._names = {4: "Level 01", 10: "Assembly A", 11: "Beam 1", 12: "Column 1"}

    def iter_spatial_roots(self) -> list[int]:
        return [4]

    def node_kind(self, entity_id: int) -> str:
        return self._types[entity_id]

    def _display_name(self, entity_id: int) -> str:
        return self._names[entity_id]

    def _type_label(self, entity_type: str) -> str:
        return entity_type.removeprefix("IFC")

    def element_row(self, entity_id: int) -> tuple[str, str, str]:
        return self._type_label(self.node_kind(entity_id)), self._display_name(entity_id), ""


class _LazyDetailIndex:
    def __init__(self) -> None:
        self.calls = {"selected_properties": 0, "location_rows": 0, "classification_rows": 0, "relation_rows": 0}

    def node_kind(self, entity_id: int) -> str:
        return "IFCWALL"

    def selected_properties(self, entity_id: int) -> dict[str, list[tuple[str, str, str]]]:
        self.calls["selected_properties"] += 1
        return {"General": [("Entity ID", f"#{entity_id}", "")]}

    def location_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        self.calls["location_rows"] += 1
        return [("Storey", f"Storey {entity_id}", "")]

    def classification_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        self.calls["classification_rows"] += 1
        return [("IFC Class", "IfcWall", "")]

    def relation_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        self.calls["relation_rows"] += 1
        return [("Model", "model-a", "")]


def _make_stub(entity_ids: list[int], index: _FakeIndex | None = None) -> native_viewer_app.NativeViewerWindow:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win.structure_tree = QTreeWidget()
    win._item_by_entity = {}
    win._index = index or _FakeIndex()
    win._selected_entity_id = None
    win._detail_cache = {}
    win._current_detail_entity_id = None
    win._detail_request_token = 0
    win._detail_worker_thread = None
    win._detail_worker = None
    win._pending_detail_request = None
    win._detail_refresh_token = 0
    win._pending_detail_refresh = None
    win._selection_expansion_cache = {}
    win._last_tree_selection_signature = None
    win._selection_mode = "element"
    win._checked_entity_ids = []
    win._checked_entity_id_counts = {}
    win._checked_entity_item_cache = {}
    win._checked_entity_signature = None
    win._current_selection_ids = []
    win._reverse_selection_generation = 0
    win._reverse_selection_worker_thread = None
    win._reverse_selection_worker = None
    win._pending_reverse_selection_job = None
    win._reverse_tree_reveal_generation = 0
    win._reverse_tree_reveal_signature = None
    win._reverse_tree_reveal_ids = deque()
    win._reverse_tree_reveal_timer = type("TimerStub", (), {"start": lambda self, ms=0: None, "stop": lambda self: None, "isActive": lambda self: False})()
    win._checkbox_updating = False
    win.geometry_preview = _FakeGeometryPreview()
    win.details_button = QPushButton()
    win.zoom_button = QPushButton()
    win.hide_button = QPushButton()
    win.isolate_button = QPushButton()
    win.unhide_button = QPushButton()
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


def _make_preview_stub() -> native_viewer_app.GeometryPreviewWidget:
    widget = native_viewer_app.GeometryPreviewWidget.__new__(native_viewer_app.GeometryPreviewWidget)
    widget._web_ready = False
    widget._page_ready = False
    widget._loading_active = False
    widget._pending_view_action = None
    widget._selected_ids = [7, 9]
    widget._mesh_count = 0
    widget._geometry_first_chunk_ms = None
    widget.geometry_status = _FakeLabel()
    widget.loadStatus = _FakeSignal()
    widget.loadFailed = _FakeSignal()
    widget._run_js_calls: list[str] = []
    widget._run_js = lambda script: widget._run_js_calls.append(script)  # type: ignore[method-assign]
    return widget


def _make_detail_stub(index: _LazyDetailIndex | None = None) -> native_viewer_app.NativeViewerWindow:
    win = _make_stub([1], index=index or _LazyDetailIndex())
    win.tabs = QTabWidget()
    win.properties_table = QTableWidget(0, 4)
    win.location_table = QTableWidget(0, 3)
    win.classification_table = QTableWidget(0, 3)
    win.relations_table = QTableWidget(0, 3)
    win.tabs.addTab(win.properties_table, "Properties")
    win.tabs.addTab(win.location_table, "Location")
    win.tabs.addTab(win.classification_table, "Classification")
    win.tabs.addTab(win.relations_table, "Relations")
    win.tabs.setCurrentIndex(0)
    win.tabs.currentChanged.connect(win._on_details_tab_changed)
    win._details_page = _FakePage(True)
    win.splitter = _FakeSplitter([360, 820, 360])
    win.details_toggle_button = _FakeToggle()
    win._launch_detail_worker = lambda token, entity_id, tab_index: win._on_detail_rows_ready(  # type: ignore[method-assign]
        token,
        entity_id,
        tab_index,
        native_viewer_app._detail_rows_for_tab(win._index, entity_id, tab_index),
    )
    return win


def _make_loading_stub() -> native_viewer_app.NativeViewerWindow:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win.structure_tree = QTreeWidget()
    win.geometry_preview = QWidget()
    win.tabs = QTabWidget()
    win.details_toggle_button = QToolButton()
    win.log = QTextEdit()
    win._content_page = QWidget()
    win._loading_overlay = QWidget()
    win._loading_opacity = QGraphicsOpacityEffect(win._loading_overlay)
    win._loading_overlay.setGraphicsEffect(win._loading_opacity)
    win._loading_phase_label = QLabel()
    win._loading_message_label = QLabel()
    win._loading_progress = QProgressBar()
    win._viewer_ready = False
    win._viewer_loading_phase = "idle"
    win._viewer_loading_progress = 0
    win._viewer_loading_message = "Native viewer ready."
    win._content_page.show()
    return win


def test_apply_selection_multi_id_highlights_tree_and_scene() -> None:
    win = _make_stub([1, 2, 3])

    win._apply_selection([2, 3])

    assert win._selected_entity_id == 2
    assert {item.text(1) for item in win.structure_tree.selectedItems()} == {"Wall 2", "Wall 3"}
    assert win.geometry_preview.selections == [[2, 3]]


def test_details_actions_drive_visibility_zoom_and_panel_toggle() -> None:
    win = _make_detail_stub()
    win._current_selection_ids = [7]
    win._selected_entity_id = 7
    win._update_selection_action_state()

    assert win.details_button.text() == "Hide Details"
    assert win.zoom_button.isEnabled() is True
    assert win.hide_button.isEnabled() is True
    assert win.isolate_button.isEnabled() is True
    assert win.unhide_button.isEnabled() is True

    win.zoom_selected()
    win.hide_selected()
    win.isolate_selected()
    win.unhide_all()

    assert win.geometry_preview.focus_calls == 1
    assert win.geometry_preview.visibility == [("hide", [7]), ("isolate", [7]), ("showAll", [])]

    win.toggle_details_panel()

    assert win._details_page.isVisible() is False
    assert win.details_button.text() == "Show Details"
    assert win.details_toggle_button.texts[-1] == "▸"


def test_apply_selection_defers_detail_refresh_until_after_selection() -> None:
    win = _make_detail_stub()
    detail_calls: list[str] = []

    def clear_details() -> None:
        detail_calls.append("clear")

    def render_detail_tab(entity_id: int, tab_index: int | None = None) -> None:
        detail_calls.append(f"render:{entity_id}:{tab_index}")

    win._clear_details = clear_details  # type: ignore[method-assign]
    win._render_detail_tab = render_detail_tab  # type: ignore[method-assign]

    win._apply_selection([1], defer_tree_reveal=True)

    assert win.geometry_preview.selections == [[1]]
    assert detail_calls == []

    QApplication.processEvents()

    assert detail_calls == ["clear", "render:1:None"]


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


def test_checkbox_toggle_updates_cache_without_full_tree_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    win = _make_stub([1, 2])
    win._apply_selection([1])
    win.geometry_preview.selections.clear()
    item = win._item_by_entity[2]
    item.setCheckState(0, Qt.CheckState.Checked)
    monkeypatch.setattr(native_viewer_app.NativeViewerWindow, "_collect_checked_entity_ids", lambda self: (_ for _ in ()).throw(AssertionError("full scan should not be used")), raising=False)

    win._on_tree_item_changed(item, 0)

    assert win._checked_entity_ids == [2]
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
    win._queue_reverse_selection_worker = lambda local_id, *, selection_mode="element": None  # type: ignore[assignment]

    # The primary row and 3D highlight should update immediately while the
    # assembly expansion arrives from the worker later.
    win._on_geometry_element_clicked('{"localId": 100, "cleared": false}')

    assert win.geometry_preview.selections == [[100]]
    assert [item.data(0, Qt.ItemDataRole.UserRole) for item in win.structure_tree.selectedItems()] == [100]
    assert events[-1]["localId"] == 100


def test_geometry_element_clicked_updates_primary_immediately_before_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    win = _make_stub([100, 101, 102], index=_FakeIndex(assembly_members={100: [101, 102]}))
    started: list[int] = []

    def _fake_queue(local_id: int, *, selection_mode: str = "element") -> None:
        started.append(local_id)

    monkeypatch.setattr(win, "_queue_reverse_selection_worker", _fake_queue)

    win._on_geometry_element_clicked('{"localId": 100, "cleared": false}')

    assert started == [100]
    assert win.geometry_preview.selections == [[100]]
    assert win._selected_entity_id == 100
    assert [item.data(0, Qt.ItemDataRole.UserRole) for item in win.structure_tree.selectedItems()] == [100]


def test_geometry_element_clicked_worker_result_applies_full_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    win = _make_stub([100, 101, 102], index=_FakeIndex(assembly_members={100: [101, 102]}))
    revealed: list[int] = []

    def _fake_reveal(entity_id: int):
        revealed.append(entity_id)
        item = win._item_by_entity.get(entity_id)
        if item is None:
            item = QTreeWidgetItem(["IfcWall", f"Wall {entity_id}", ""])
            item.setData(0, Qt.ItemDataRole.UserRole, entity_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            win.structure_tree.addTopLevelItem(item)
            win._item_by_entity[entity_id] = item
        return item

    monkeypatch.setattr(win, "_reveal_tree_item", _fake_reveal)
    monkeypatch.setattr(win, "_queue_reverse_selection_worker", lambda local_id, *, selection_mode="element": None)

    win._on_geometry_element_clicked('{"localId": 100, "cleared": false}')
    win._on_reverse_selection_worker_finished(win._reverse_selection_generation, 100, [100, 101, 102])
    win._drain_reverse_tree_reveal()

    assert win.geometry_preview.selections[-1] == [100, 101, 102]
    assert set(win._item_by_entity) >= {100, 101, 102}
    assert revealed == [100, 101, 102]


def test_geometry_element_clicked_latest_wins_ignores_stale_worker_result(monkeypatch: pytest.MonkeyPatch) -> None:
    win = _make_stub([100, 101, 102, 200, 201], index=_FakeIndex(assembly_members={100: [101, 102], 200: [201]}))
    def _fake_queue(local_id: int, *, selection_mode: str = "element") -> None:
        win._reverse_selection_generation += 1

    monkeypatch.setattr(win, "_queue_reverse_selection_worker", _fake_queue)

    win._on_geometry_element_clicked('{"localId": 100, "cleared": false}')
    first_token = win._reverse_selection_generation
    win._on_geometry_element_clicked('{"localId": 200, "cleared": false}')
    second_token = win._reverse_selection_generation

    win._on_reverse_selection_worker_finished(first_token, 100, [100, 101, 102])
    assert win.geometry_preview.selections[-1] == [200]

    win._on_reverse_selection_worker_finished(second_token, 200, [200, 201])
    assert win.geometry_preview.selections[-1] == [200, 201]


def test_geometry_element_clicked_handles_cleared() -> None:
    win = _make_stub([1])
    win._apply_selection([1])
    win.geometry_preview.selections.clear()
    events: list[dict[str, object]] = []
    win._emit_event = lambda event, payload: events.append({"event": event, **payload})  # type: ignore[assignment]

    win._on_geometry_element_clicked('{"localId": null, "cleared": true}')

    assert win.geometry_preview.selections == [[]]
    assert events[-1]["cleared"] is True


def test_load_model_command_is_accepted_before_async_work() -> None:
    with tempfile.TemporaryDirectory(dir=str(Path.cwd())) as temp_dir:
        source = Path(temp_dir) / "model.ifc"
        source.write_text("ISO-10303-21;", encoding="utf-8")
        win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
        responses: list[tuple[int | None, str, dict[str, object] | None]] = []
        win._bring_to_front = lambda: None  # type: ignore[method-assign]
        win.load_source = lambda path: 17  # type: ignore[method-assign]
        win._emit_response = lambda request_id, status, payload=None: responses.append(  # type: ignore[method-assign]
            (request_id, status, payload)
        )

        win.handle_command({"command": "load_model", "id": 9, "payload": {"path": str(source)}})

        assert responses == [(9, "accepted", {"source": str(source.resolve()), "load_token": 17})]


def test_lazy_tree_loads_roots_first_and_children_on_expand() -> None:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win._index = _LazyTreeIndex()
    win._item_by_entity = {}
    win.structure_tree = QTreeWidget()

    win._build_tree()

    assert win.structure_tree.topLevelItemCount() == 1
    root = win.structure_tree.topLevelItem(0)
    assert root.text(1) == "Project"
    assert root.childCount() == 1
    assert root.child(0).text(1) == "Loading members"

    win._on_structure_item_expanded(root)

    assert root.childCount() == 2
    assert {root.child(i).text(1) for i in range(root.childCount())} == {"Building", "Site"}

    win._on_structure_item_expanded(root)
    assert root.childCount() == 2
    assert set(win._item_by_entity) == {1, 2, 3}


def test_lazy_tree_expands_storey_children_from_contained_members() -> None:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win._index = _StoreyTreeIndex()
    win._item_by_entity = {}
    win.structure_tree = QTreeWidget()

    win._build_tree()

    assert win.structure_tree.topLevelItemCount() == 1
    storey = win.structure_tree.topLevelItem(0)
    assert storey.text(1) == "Level 01"
    assert storey.childCount() == 1
    assert storey.child(0).text(1) == "Loading members"

    win._on_structure_item_expanded(storey)

    assert storey.childCount() == 2
    assert {storey.child(i).text(1) for i in range(storey.childCount())} == {"Wall 1", "Beam 1"}


def test_lazy_tree_expands_assembly_to_real_member_elements() -> None:
    """Regression: IfcElementAssembly rows never showed their real members
    (only nested sub-assemblies were let through a stale SPATIAL_TYPES-only
    filter), so every assembly in the tree looked permanently childless."""
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win._index = _AssemblyTreeIndex()
    win._item_by_entity = {}
    win.structure_tree = QTreeWidget()

    win._build_tree()

    storey = win.structure_tree.topLevelItem(0)
    win._on_structure_item_expanded(storey)
    assert storey.childCount() == 1
    assembly = storey.child(0)
    assert assembly.text(1) == "Assembly A"
    assert assembly.childCount() == 1
    assert assembly.child(0).text(1) == "Loading members"

    win._on_structure_item_expanded(assembly)

    assert assembly.childCount() == 2
    assert {assembly.child(i).text(1) for i in range(assembly.childCount())} == {"Beam 1", "Column 1"}


def test_detail_tabs_render_on_demand_and_reuse_cache() -> None:
    index = _LazyDetailIndex()
    win = _make_detail_stub(index=index)
    item = win._item_by_entity[1]

    win._apply_selection([1])
    QApplication.processEvents()

    assert index.calls == {
        "selected_properties": 1,
        "location_rows": 0,
        "classification_rows": 0,
        "relation_rows": 0,
    }
    assert win.properties_table.rowCount() == 1
    assert win.location_table.rowCount() == 0
    assert win.classification_table.rowCount() == 0
    assert win.relations_table.rowCount() == 0

    win.tabs.setCurrentIndex(1)

    assert index.calls == {
        "selected_properties": 1,
        "location_rows": 1,
        "classification_rows": 0,
        "relation_rows": 0,
    }
    assert win.location_table.rowCount() == 1

    win.tabs.setCurrentIndex(0)

    assert index.calls == {
        "selected_properties": 1,
        "location_rows": 1,
        "classification_rows": 0,
        "relation_rows": 0,
    }
    assert item.isSelected()


def test_tree_selection_ignores_duplicate_selection_signals() -> None:
    index = _LazyDetailIndex()
    win = _make_detail_stub(index=index)
    item = win._item_by_entity[1]
    item.setSelected(True)

    win._on_tree_selection_changed()
    QApplication.processEvents()
    first_selection = list(win.geometry_preview.selections)

    win._on_tree_selection_changed()
    QApplication.processEvents()

    assert index.calls == {
        "selected_properties": 1,
        "location_rows": 0,
        "classification_rows": 0,
        "relation_rows": 0,
    }
    assert win.geometry_preview.selections == first_selection


def test_set_table_rows_batches_updates_without_resize_pass() -> None:
    win = _make_stub([1])
    table = _SpyTable()

    win._set_table_rows(table, [("A", "B"), ("C", "D")])

    assert ("resizeRowsToContents",) not in table.calls
    assert table.rows[(0, 0)] == "A"
    assert table.rows[(1, 1)] == "D"
    assert table.calls[0] == ("blockSignals", True)
    assert table.calls[1] == ("setUpdatesEnabled", False)
    assert table.calls[-2:] == [("setUpdatesEnabled", True), ("blockSignals", False)]


def test_focus_selected_waits_for_renderer_and_flushes_later() -> None:
    widget = _make_preview_stub()

    widget.focus_selected()

    assert widget._pending_view_action == "focus"
    assert widget.geometry_status.values[-1].startswith("3D preview is still starting")

    widget._web_ready = True
    widget._page_ready = True
    widget._maybe_run_pending_view_action()

    assert widget._pending_view_action is None
    assert widget._run_js_calls and "window.__focusSelection" in widget._run_js_calls[-1]
    # Zoom now frames the WHOLE current selection, not just the first id.
    assert "[7, 9]" in widget._run_js_calls[-1]


def test_geometry_status_reports_runtime_metrics_on_final_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    widget = _make_preview_stub()
    widget._source = Path("C:/models/sample.ifc")
    widget._load_generation = 1
    widget._geometry_load_started_at = time.perf_counter() - 0.05
    monkeypatch.setattr(native_viewer_app, "_current_process_memory_mb", lambda: 123.4)
    monkeypatch.setattr(native_viewer_app, "_path_total_size_bytes", lambda _path: 2_097_152)

    widget._on_geometry_chunk(1, "file:///chunk.bin", {"elementsProcessedTotal": 12, "isFinal": True, "cacheHit": True})

    assert widget.geometry_status.values[-1].startswith("12 elements streamed")
    assert "cache hit" in widget.geometry_status.values[-1]
    assert "geometry" in widget.geometry_status.values[-1]
    assert "rss 123.4 MB" in widget.geometry_status.values[-1]
    assert "cache 2.0 MB" in widget.geometry_status.values[-1]


def test_fit_waits_for_renderer_and_flushes_later() -> None:
    widget = _make_preview_stub()

    widget.fit_scene()

    assert widget._pending_view_action == "fit"
    assert widget.geometry_status.values[-1].startswith("3D preview is still starting")

    widget._web_ready = True
    widget._page_ready = True
    widget._maybe_run_pending_view_action()

    assert widget._pending_view_action is None
    assert widget._run_js_calls and "window.__fitScene" in widget._run_js_calls[-1]


def test_details_panel_toggle_collapse_and_restore() -> None:
    win = native_viewer_app.NativeViewerWindow.__new__(native_viewer_app.NativeViewerWindow)
    win.splitter = _FakeSplitter([360, 820, 360])
    win._details_page = _FakePage(True)
    win._details_splitter_saved_sizes = None
    win.details_toggle_button = _FakeToggle()

    win.toggle_details_panel()

    assert win._details_page.isVisible() is False
    assert win._details_splitter_saved_sizes == [360, 820, 360]
    assert win.splitter.sizes() == [360, 820, 0]
    assert win.details_toggle_button.texts[-1] == "▸"

    win.toggle_details_panel()

    assert win._details_page.isVisible() is True
    assert win.splitter.sizes() == [360, 820, 360]
    assert win.details_toggle_button.texts[-1] == "▾"


def test_loading_state_blocks_viewer_until_ready() -> None:
    win = _make_loading_stub()

    win._set_viewer_loading_state(True, phase="snapshot", progress=25, message="Reading IFC structure...")

    assert win._loading_phase_label.text() == "Reading IFC"
    assert win._loading_opacity.opacity() == 1.0
    assert win.structure_tree.isEnabled() is False
    assert win.geometry_preview.isEnabled() is False
    assert win.tabs.isEnabled() is False
    assert win._loading_progress.value() == 25
    assert "Reading IFC structure" in win._loading_message_label.text()

    win._set_viewer_loading_state(False, phase="ready", progress=100, message="Viewer ready")

    assert win._loading_phase_label.text() == "Ready"
    assert win._loading_opacity.opacity() == 0.0
    assert win.structure_tree.isEnabled() is True
    assert win.geometry_preview.isEnabled() is True
    assert win.tabs.isEnabled() is True
