from __future__ import annotations

from viewer_panel_bridge_mixin import ViewerPanelBridgeMixin
from viewer_panel_selection_mixin import ViewerPanelSelectionMixin


class _FakeController:
    def __init__(self) -> None:
        self.selections: list[list[int]] = []
        self.visibility: list[tuple[str, list[int]]] = []

    def set_selection(self, ids: list[int]) -> int:
        self.selections.append(list(ids))
        return len(self.selections)

    def set_visibility(self, action: str, ids: list[int] | None = None) -> int:
        self.visibility.append((action, list(ids or [])))
        return len(self.visibility)


class _FakeIndex:
    def _global_id(self, entity_id: int) -> str | None:
        return f"GID-{entity_id}"


class _NativeBridgeStub(ViewerPanelSelectionMixin, ViewerPanelBridgeMixin):
    def __init__(self) -> None:
        self._structure_index = _FakeIndex()
        self._current_selection_ids: list[int] = []
        self._last_viewer_sync_entity: int | None = None
        self._last_viewer_sync_ids: list[int] = []
        self._selection_expansion_cache: dict[tuple[int, str], list[int]] = {}
        self._selection_mode = "element"
        self._viewer_model_id = "model-a"
        self.native_viewer_controller = _FakeController()
        self.visibility_status: list[str] = []
        self.viewer_js_calls: list[str] = []

    def _selected_viewer_mode(self) -> str:
        return "native-viewer"

    def _run_viewer_js(self, script: str) -> None:
        self.viewer_js_calls.append(script)

    def _set_visibility_status(self, text: str) -> None:
        self.visibility_status.append(text)

    def _selected_visibility_ids(self) -> tuple[int | None, list[int], str]:
        return 99, [10, 11], "active"


def test_native_viewer_selection_uses_ipc_controller() -> None:
    stub = _NativeBridgeStub()

    stub._sync_viewer_selection(7, selection_ids=[1, 2], silent=True)
    stub._sync_viewer_selection(7, selection_ids=[], silent=False)

    assert stub.native_viewer_controller.selections == [[1, 2], []]
    assert stub.viewer_js_calls == []


def test_native_viewer_visibility_uses_ipc_controller() -> None:
    stub = _NativeBridgeStub()

    stub._dispatch_visibility_action("hide")
    stub._dispatch_visibility_action("showAll")

    assert stub.native_viewer_controller.visibility == [("hide", [10, 11]), ("showAll", [])]
    assert stub.viewer_js_calls == []
    assert stub.visibility_status[-1] == "showAll sent"


def test_selection_ids_are_cached_per_entity_and_mode(monkeypatch) -> None:
    stub = _NativeBridgeStub()
    calls: list[tuple[int, str]] = []

    def fake_collect(index, entity_id: int, *, selection_mode: str = "element") -> list[int]:
        calls.append((entity_id, selection_mode))
        return [entity_id, entity_id + 1]

    monkeypatch.setattr("viewer_panel_selection_mixin.collect_structure_selection_ids", fake_collect)

    first = stub._collect_selection_ids(7)
    second = stub._collect_selection_ids(7)
    third = stub._expanded_selection_ids(7, selection_mode="assembly")

    assert first == [7, 8]
    assert second == [7, 8]
    assert third == [7, 8]
    assert calls == [(7, "element"), (7, "assembly")]
