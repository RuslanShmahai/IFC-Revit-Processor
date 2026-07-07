from __future__ import annotations

import importlib

import pytest


pytest.importorskip("PySide6")

process_ifc_qt = importlib.import_module("process_ifc_qt")


def test_structure_index_keeps_storey_assemblies_separate_from_loose_elements() -> None:
    snapshot = {
        "source": "sample.ifc",
        "root_projects": [1],
        "nodes": {
            "1": {"type": "IFCPROJECT", "typeLabel": "Project", "name": "Project", "description": "", "globalId": "g1"},
            "2": {"type": "IFCSITE", "typeLabel": "Site", "name": "Site", "description": "", "globalId": "g2"},
            "3": {"type": "IFCBUILDING", "typeLabel": "Building", "name": "Building", "description": "", "globalId": "g3"},
            "4": {"type": "IFCBUILDINGSTOREY", "typeLabel": "Storey", "name": "Level 01", "description": "", "globalId": "g4"},
            "10": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Assembly A", "description": "", "globalId": "g10"},
            "11": {"type": "IFCBEAM", "typeLabel": "Beam", "name": "Beam 1", "description": "", "globalId": "g11"},
            "12": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Nested Assembly", "description": "", "globalId": "g12"},
            "13": {"type": "IFCCOLUMN", "typeLabel": "Column", "name": "Column 1", "description": "", "globalId": "g13"},
            "14": {"type": "IFCSLAB", "typeLabel": "Slab", "name": "Slab 1", "description": "", "globalId": "g14"},
        },
        "parent_by_child": {
            "2": 1,
            "3": 2,
            "4": 3,
            "10": 4,
            "11": 10,
            "12": 10,
            "13": 12,
            "14": 4,
        },
        "children_by_parent": {
            "1": [2],
            "2": [3],
            "3": [4],
            "4": [10, 14],
            "10": [11, 12],
            "12": [13],
        },
        "contained_by_storey": {
            "4": [10, 14],
        },
        "psets_by_entity": {},
        "element_count": 6,
        "entity_count": 9,
    }

    index = process_ifc_qt.IfcStructureIndex.from_snapshot(snapshot)

    assert index._is_assembly(10) is True
    assert index._is_assembly(11) is False
    assert index._assembly_child_ids(10) == [11, 12]
    assert index._assembly_descendant_ids(10) == [11, 12, 13]
    assert index._assembly_selection_ids(10) == [10, 11, 12, 13]
    assert index.storey_assemblies(4) == [10]
    assert index.storey_loose_elements(4) == [14]
    assert index.storey_loose_groups(4) == {"Slabs": [14]}


def test_visibility_target_ids_prefer_checked_items_and_follow_row_resolution() -> None:
    snapshot = {
        "source": "sample.ifc",
        "root_projects": [1],
        "nodes": {
            "1": {"type": "IFCPROJECT", "typeLabel": "Project", "name": "Project", "description": "", "globalId": "g1"},
            "2": {"type": "IFCSITE", "typeLabel": "Site", "name": "Site", "description": "", "globalId": "g2"},
            "3": {"type": "IFCBUILDING", "typeLabel": "Building", "name": "Building", "description": "", "globalId": "g3"},
            "4": {"type": "IFCBUILDINGSTOREY", "typeLabel": "Storey", "name": "Level 01", "description": "", "globalId": "g4"},
            "10": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Assembly A", "description": "", "globalId": "g10"},
            "11": {"type": "IFCBEAM", "typeLabel": "Beam", "name": "Beam 1", "description": "", "globalId": "g11"},
            "12": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Nested Assembly", "description": "", "globalId": "g12"},
            "13": {"type": "IFCCOLUMN", "typeLabel": "Column", "name": "Column 1", "description": "", "globalId": "g13"},
            "14": {"type": "IFCSLAB", "typeLabel": "Slab", "name": "Slab 1", "description": "", "globalId": "g14"},
        },
        "parent_by_child": {
            "2": 1,
            "3": 2,
            "4": 3,
            "10": 4,
            "11": 10,
            "12": 10,
            "13": 12,
            "14": 4,
        },
        "children_by_parent": {
            "1": [2],
            "2": [3],
            "3": [4],
            "4": [10, 14],
            "10": [11, 12],
            "12": [13],
        },
        "contained_by_storey": {
            "4": [10, 14],
        },
        "psets_by_entity": {},
        "element_count": 6,
        "entity_count": 9,
    }

    index = process_ifc_qt.IfcStructureIndex.from_snapshot(snapshot)

    assert process_ifc_qt.collect_structure_selection_ids(index, 10) == [10, 11, 12, 13]
    assert process_ifc_qt.collect_structure_selection_ids(index, 4) == [10, 11, 12, 13, 14]
    assert process_ifc_qt.resolve_visibility_target_ids(index, 10, checked_ids=[14], selection_ids=[10, 11, 12, 13]) == [14]
    assert process_ifc_qt.resolve_visibility_target_ids(index, 10, selection_ids=[10, 11, 12, 13]) == [10, 11, 12, 13]
    assert process_ifc_qt.resolve_visibility_target_ids(index, 4, selection_ids=None, checked_ids=None) == [10, 11, 12, 13, 14]


def test_assembly_selection_mode_walks_to_topmost_assembly_for_nested_member() -> None:
    snapshot = {
        "source": "sample.ifc",
        "root_projects": [1],
        "nodes": {
            "1": {"type": "IFCPROJECT", "typeLabel": "Project", "name": "Project", "description": "", "globalId": "g1"},
            "2": {"type": "IFCSITE", "typeLabel": "Site", "name": "Site", "description": "", "globalId": "g2"},
            "3": {"type": "IFCBUILDING", "typeLabel": "Building", "name": "Building", "description": "", "globalId": "g3"},
            "4": {"type": "IFCBUILDINGSTOREY", "typeLabel": "Storey", "name": "Level 01", "description": "", "globalId": "g4"},
            "10": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Assembly A", "description": "", "globalId": "g10"},
            "11": {"type": "IFCBEAM", "typeLabel": "Beam", "name": "Beam 1", "description": "", "globalId": "g11"},
            "12": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Nested Assembly", "description": "", "globalId": "g12"},
            "13": {"type": "IFCCOLUMN", "typeLabel": "Column", "name": "Column 1", "description": "", "globalId": "g13"},
            "14": {"type": "IFCSLAB", "typeLabel": "Slab", "name": "Slab 1", "description": "", "globalId": "g14"},
        },
        "parent_by_child": {
            "2": 1,
            "3": 2,
            "4": 3,
            "10": 4,
            "11": 10,
            "12": 10,
            "13": 12,
            "14": 4,
        },
        "children_by_parent": {
            "1": [2],
            "2": [3],
            "3": [4],
            "4": [10, 14],
            "10": [11, 12],
            "12": [13],
        },
        "contained_by_storey": {
            "4": [10, 14],
        },
        "psets_by_entity": {},
        "element_count": 6,
        "entity_count": 9,
    }

    index = process_ifc_qt.IfcStructureIndex.from_snapshot(snapshot)

    # Clicking the doubly-nested column in Assembly mode must select the whole
    # top-level assembly (10, 11, 12, 13), not just the inner nested assembly
    # (12, 13) it happens to be a direct child of.
    assert (
        process_ifc_qt.collect_structure_selection_ids(index, 13, selection_mode="assembly")
        == [10, 11, 12, 13]
    )
    # A direct (non-nested) assembly member behaves the same way.
    assert (
        process_ifc_qt.collect_structure_selection_ids(index, 11, selection_mode="assembly")
        == [10, 11, 12, 13]
    )
    # Element mode is unaffected: only the clicked entity itself is returned.
    assert process_ifc_qt.collect_structure_selection_ids(index, 13, selection_mode="element") == [13]
