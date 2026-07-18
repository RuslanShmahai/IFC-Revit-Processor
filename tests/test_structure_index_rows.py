"""Characterization tests for IfcStructureIndex row builders.

The index serves two data paths - a live IfcProcessor parse and a cached JSON
snapshot - and location_rows/relation_rows must behave identically on both.
These tests pin the current behavior of each path so the shared implementation
can be refactored safely.
"""
from __future__ import annotations

from pathlib import Path

from test_pipeline_golden import build_fixture

from ifc_structure_index import IfcStructureIndex, format_property_value


def _snapshot() -> dict[str, object]:
    return {
        "source": "sample.ifc",
        "root_projects": [1],
        "nodes": {
            "1": {"type": "IFCPROJECT", "typeLabel": "Project", "name": "Project", "description": "", "globalId": "g1"},
            "2": {"type": "IFCSITE", "typeLabel": "Site", "name": "Site", "description": "", "globalId": "g2"},
            "3": {"type": "IFCBUILDING", "typeLabel": "Building", "name": "Building", "description": "", "globalId": "g3"},
            "4": {"type": "IFCBUILDINGSTOREY", "typeLabel": "Storey", "name": "Level 01", "description": "", "globalId": "g4"},
            "10": {"type": "IFCELEMENTASSEMBLY", "typeLabel": "Element Assembly", "name": "Assembly A", "description": "", "globalId": "g10"},
            "11": {"type": "IFCBEAM", "typeLabel": "Beam", "name": "Beam 1", "description": "", "globalId": "g11"},
            "14": {"type": "IFCSLAB", "typeLabel": "Slab", "name": "Slab 1", "description": "", "globalId": "g14"},
        },
        "parent_by_child": {"2": 1, "3": 2, "4": 3, "10": 4, "11": 10, "14": 4},
        "children_by_parent": {"1": [2], "2": [3], "3": [4], "4": [10, 14], "10": [11]},
        "contained_by_storey": {"4": [10, 14]},
        "psets_by_entity": {
            "11": [
                {
                    "name": "Pset_Common",
                    "props": [
                        {"label": "IsExternal", "value": "IFCBOOLEAN(.T.)", "unit": ""},
                        {"label": "LoadBearing", "value": "IFCBOOLEAN(.F.)", "unit": ""},
                        {"label": "NetVolume", "value": "IFCVOLUMEMEASURE(0.00123557901622)", "unit": "m3"},
                        {"label": "Count", "value": "IFCINTEGER(12)", "unit": ""},
                        {"label": "Name", "value": "IFCTEXT('Steel')", "unit": ""},
                    ],
                }
            ]
        },
        "element_count": 3,
        "entity_count": 7,
    }


def test_snapshot_path_location_rows_walk_spatial_chain() -> None:
    index = IfcStructureIndex.from_snapshot(_snapshot())

    # Slab is contained directly in the storey.
    assert index.location_rows(14) == [
        ("Project", "Project", ""),
        ("Site", "Site", ""),
        ("Building", "Building", ""),
        ("Storey", "Level 01", ""),
    ]

    # Beam sits inside an assembly, so the direct parent is not a storey and
    # the "Storey" row is skipped - only the upper spatial chain is reported.
    assert index.location_rows(11) == [
        ("Project", "Project", ""),
        ("Site", "Site", ""),
        ("Building", "Building", ""),
    ]


def test_snapshot_path_relation_rows() -> None:
    index = IfcStructureIndex.from_snapshot(_snapshot())

    rows = index.relation_rows(4)
    assert rows[0] == ("Parent", "#3 Building", "Building")
    assert ("Children", "2", "") in rows
    assert ("Contained elements", "2", "") in rows


def test_processor_path_location_and_relation_rows(tmp_path: Path) -> None:
    text, ids = build_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    index = IfcStructureIndex.from_path(source)

    # HALFEN is contained directly in storey1 and belongs to no assembly, so
    # the full spatial chain is reported.
    assert index.location_rows(ids["halfen"]) == [
        ("Project", "1707_K", ""),
        ("Site", "Site", ""),
        ("Building", "Building", ""),
        ("Storey", "Level 1", ""),
    ]

    # Beam1 is aggregated into the (uncontained) Revit assembly, so its parent
    # chain never reaches a storey and location falls back to the placeholder.
    assert index.location_rows(ids["beam1"]) == [("Storey", "-", "")]

    rows = index.relation_rows(ids["halfen"])
    assert rows[0] == ("Parent", f"#{ids['storey1']} Level 1", "Storey")

    rows = index.relation_rows(ids["beam1"])
    assert rows[0] == ("Parent", f"#{ids['revit_asm']} RevitAsmDup", "Element Assembly")
    pset_rows = [row for row in rows if row[0] == "Property sets"]
    assert len(pset_rows) == 1
    assert "Pset_Common" in pset_rows[0][1]
    assert "General Attributes" in pset_rows[0][1]


def test_snapshot_and_processor_paths_agree_on_labels(tmp_path: Path) -> None:
    """The snapshot writer (ifc_backend) and the live-processor path must
    produce identical display labels - they share one implementation now.
    Historically they diverged (assembly typeLabel was "Elementassembly" in
    snapshots but "Element Assembly" live)."""
    from ifc_backend import build_snapshot

    text, ids = build_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    live = IfcStructureIndex.from_path(source)
    cached = IfcStructureIndex.from_snapshot(build_snapshot(source))

    for name in ("beam1", "halfen", "revit_asm", "storey1", "project"):
        entity_id = ids[name]
        assert cached.element_row(entity_id) == live.element_row(entity_id), name
        assert cached.location_rows(entity_id) == live.location_rows(entity_id), name

    assert cached.element_row(ids["revit_asm"])[0] == "Element Assembly"


def test_property_value_formatting_normalizes_boolean_and_numeric_values() -> None:
    assert format_property_value("IFCBOOLEAN(.T.)") == "TRUE"
    assert format_property_value("IFCBOOLEAN(.F.)") == "FALSE"
    assert format_property_value("IFCINTEGER(12)") == "12"
    assert format_property_value("IFCREAL(3.14)") == "3.14"
    assert format_property_value("IFCVOLUMEMEASURE(0.00123557901622)") == "0.001236"
    assert format_property_value("IFCTEXT('Steel')") == "Steel"


def test_snapshot_path_formats_property_values_for_display() -> None:
    index = IfcStructureIndex.from_snapshot(_snapshot())

    props = index.selected_properties(11)
    rows = {row[0]: row[1:] for row in props["Pset_Common"]}

    assert rows["IsExternal"] == ("TRUE", "")
    assert rows["LoadBearing"] == ("FALSE", "")
    assert rows["NetVolume"] == ("0.001236", "m3")
    assert rows["Count"] == ("12", "")
    assert rows["Name"] == ("Steel", "")
