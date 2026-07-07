"""Helpers for resolving which IFC entity ids should become visible/highlighted in the viewer."""
from __future__ import annotations

from ifc_structure_index import IfcStructureIndex, SPATIAL_TYPES


def _normalize_visibility_ids(ids: list[int] | None) -> list[int]:
    if not ids:
        return []
    result: list[int] = []
    seen: set[int] = set()
    for entity_id in ids:
        if not isinstance(entity_id, int) or entity_id in seen:
            continue
        seen.add(entity_id)
        result.append(entity_id)
    return result


def collect_structure_selection_ids(
    index: IfcStructureIndex | None,
    entity_id: int,
    *,
    selection_mode: str = "element",
) -> list[int]:
    if index is None:
        return [entity_id]
    kind = index.node_kind(entity_id)
    if kind == "IFCELEMENTASSEMBLY":
        result = index._assembly_selection_ids(entity_id)
        return result or [entity_id]
    if kind == "IFCGROUP":
        result: list[int] = []
        seen: set[int] = set()

        def add_children(current_id: int) -> None:
            for child_id in index.children_by_parent.get(current_id, []):
                if child_id in seen:
                    continue
                seen.add(child_id)
                result.append(child_id)
                add_children(child_id)
            for child_id in index.contained_by_storey.get(current_id, []):
                if child_id in seen:
                    continue
                seen.add(child_id)
                result.append(child_id)
                add_children(child_id)

        add_children(entity_id)
        return result or [entity_id]
    if selection_mode != "element":
        assembly_parent = index.assembly_parent_by_child.get(entity_id)
        if assembly_parent is not None:
            seen_parents: set[int] = {assembly_parent}
            next_parent = index.assembly_parent_by_child.get(assembly_parent)
            while next_parent is not None and next_parent not in seen_parents:
                assembly_parent = next_parent
                seen_parents.add(assembly_parent)
                next_parent = index.assembly_parent_by_child.get(assembly_parent)
            result = index._assembly_selection_ids(assembly_parent)
            return result or [entity_id]
    if selection_mode == "element" and kind not in SPATIAL_TYPES:
        return [entity_id]

    result: list[int] = []
    seen: set[int] = set()

    def add_children(current_id: int) -> None:
        for child_id in index.children_by_parent.get(current_id, []):
            if child_id in seen:
                continue
            seen.add(child_id)
            result.append(child_id)
            add_children(child_id)
        for child_id in index.contained_by_storey.get(current_id, []):
            if child_id in seen:
                continue
            seen.add(child_id)
            result.append(child_id)
            add_children(child_id)

    add_children(entity_id)
    if not result:
        result.append(entity_id)
    return result


def resolve_visibility_target_ids(
    index: IfcStructureIndex | None,
    entity_id: int | None,
    *,
    selection_ids: list[int] | None = None,
    checked_ids: list[int] | None = None,
    selection_mode: str = "element",
) -> list[int]:
    if checked_ids:
        return _normalize_visibility_ids(checked_ids)
    if selection_ids is not None:
        return _normalize_visibility_ids(selection_ids)
    if entity_id is None:
        return []
    return _normalize_visibility_ids(collect_structure_selection_ids(index, entity_id, selection_mode=selection_mode))
