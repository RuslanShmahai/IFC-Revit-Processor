"""Tests for real IFC classification association display (docs/MVP_SCOPE.md
#10 "classifications where available") - covers the shared resolver
(ifc_structure_index.resolve_classification_target/classification_associations),
the live-processor path, and the snapshot writer/reader roundtrip (ifc_backend).
"""
from __future__ import annotations

from pathlib import Path

from test_pipeline_golden import _StepBuilder

from ifc_backend import build_snapshot
from ifc_structure_index import IfcStructureIndex


def _build_classification_fixture() -> tuple[str, dict[str, int]]:
    b = _StepBuilder()
    owner = b.add("IFCOWNERHISTORY", "$,$,$,.ADDED.,$,$,$,0")
    project = b.add("IFCPROJECT", f"'G0000000000000000001',#{owner},'Project',$,$,$,$,$,$", name="project")
    site = b.add("IFCSITE", f"'G0000000000000000002',#{owner},'Site',$,$,$,$,$,$,$,$,$,$,$", name="site")
    building = b.add("IFCBUILDING", f"'G0000000000000000003',#{owner},'Building',$,$,$,$,$,$,$,$,$", name="building")
    storey = b.add(
        "IFCBUILDINGSTOREY", f"'G0000000000000000004',#{owner},'Level 1',$,$,$,$,$,$,0.0", name="storey"
    )
    b.add("IFCRELAGGREGATES", f"'G0000000000000000005',#{owner},$,$,#{project},(#{site})")
    b.add("IFCRELAGGREGATES", f"'G0000000000000000006',#{owner},$,$,#{site},(#{building})")
    b.add("IFCRELAGGREGATES", f"'G0000000000000000007',#{owner},$,$,#{building},(#{storey})")

    # Real-world shape: IfcRelAssociatesClassification -> IfcClassificationReference
    # (code + name) -> ReferencedSource -> IfcClassification (system name).
    system = b.add("IFCCLASSIFICATION", "'Uniclass2015','2015',$,'Uniclass2015'", name="system")
    reference = b.add(
        "IFCCLASSIFICATIONREFERENCE", f"'','Ss_25_10_30','Cleaning and treatment systems',#{system}", name="reference"
    )
    wall = b.add(
        "IFCWALL",
        f"'G0000000000000000010',#{owner},'Wall 1',$,$,$,$,$",
        name="wall",
    )
    b.add(
        "IFCRELCONTAINEDINSPATIALSTRUCTURE",
        f"'G0000000000000000011',#{owner},$,$,(#{wall}),#{storey}",
    )
    b.add(
        "IFCRELASSOCIATESCLASSIFICATION",
        f"'G0000000000000000012',#{owner},$,$,(#{wall}),#{reference}",
        name="rel_classification",
    )

    # A second, classification-less wall - covers the "no data" fallback path.
    bare_wall = b.add(
        "IFCWALL", f"'G0000000000000000020',#{owner},'Wall 2',$,$,$,$,$", name="bare_wall"
    )
    b.add(
        "IFCRELCONTAINEDINSPATIALSTRUCTURE",
        f"'G0000000000000000021',#{owner},$,$,(#{bare_wall}),#{storey}",
    )

    # A wall carrying two independent classification systems - covers the
    # multi-association grouping/separator path.
    system2 = b.add("IFCCLASSIFICATION", "'OmniClass','2012',$,'OmniClass'", name="system2")
    reference2 = b.add(
        "IFCCLASSIFICATIONREFERENCE", f"'','23-13 13 13','Cast-in-Place Concrete',#{system2}", name="reference2"
    )
    dual_wall = b.add(
        "IFCWALL", f"'G0000000000000000030',#{owner},'Wall 3',$,$,$,$,$", name="dual_wall"
    )
    b.add(
        "IFCRELCONTAINEDINSPATIALSTRUCTURE",
        f"'G0000000000000000031',#{owner},$,$,(#{dual_wall}),#{storey}",
    )
    b.add(
        "IFCRELASSOCIATESCLASSIFICATION",
        f"'G0000000000000000032',#{owner},$,$,(#{dual_wall}),#{reference}",
    )
    b.add(
        "IFCRELASSOCIATESCLASSIFICATION",
        f"'G0000000000000000033',#{owner},$,$,(#{dual_wall}),#{reference2}",
    )

    header = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION((''),'2;1');",
        "FILE_NAME('test.ifc','',(''),(''),'','','');",
        "FILE_SCHEMA(('IFC4'));",
        "ENDSEC;",
        "",
        "DATA;",
    ]
    footer = ["ENDSEC;", "", "END-ISO-10303-21;", ""]
    text = "\n".join(header + b.lines + footer)
    return text, b.ids


def test_processor_path_resolves_classification_reference_and_system(tmp_path: Path) -> None:
    text, ids = _build_classification_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    index = IfcStructureIndex.from_path(source)

    rows = index.classification_rows(ids["wall"])
    assert rows == [
        ("System", "Uniclass2015", ""),
        ("Code", "Ss_25_10_30", ""),
        ("Name", "Cleaning and treatment systems", ""),
    ]


def test_processor_path_no_classification_falls_back_to_placeholder_row(tmp_path: Path) -> None:
    text, ids = _build_classification_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    index = IfcStructureIndex.from_path(source)

    rows = index.classification_rows(ids["bare_wall"])
    assert rows == [("Classification", "No classification data associated with this element.", "")]


def test_processor_path_multiple_classifications_are_separated(tmp_path: Path) -> None:
    text, ids = _build_classification_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    index = IfcStructureIndex.from_path(source)

    rows = index.classification_rows(ids["dual_wall"])
    separator_indices = [i for i, row in enumerate(rows) if row == ("", "", "")]
    assert len(separator_indices) == 1, "two associations must be separated by exactly one spacer row"
    systems = [row[1] for row in rows if row[0] == "System"]
    assert set(systems) == {"Uniclass2015", "OmniClass"}


def test_snapshot_roundtrip_preserves_classification_rows(tmp_path: Path) -> None:
    """The snapshot writer (ifc_backend.build_snapshot) and the live-processor
    path must agree - same sharing convention as
    test_structure_index_rows.test_snapshot_and_processor_paths_agree_on_labels."""
    text, ids = _build_classification_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    live = IfcStructureIndex.from_path(source)
    cached = IfcStructureIndex.from_snapshot(build_snapshot(source))

    for name in ("wall", "bare_wall", "dual_wall"):
        entity_id = ids[name]
        assert cached.classification_rows(entity_id) == live.classification_rows(entity_id), name


def test_global_id_is_shown_in_general_attributes(tmp_path: Path) -> None:
    """GlobalId moved from the old Classification-tab identity duplicate into
    Properties > General Attributes - docs/MVP_SCOPE.md #10 requires it to be
    visible somewhere in the Details panel."""
    text, ids = _build_classification_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    index = IfcStructureIndex.from_path(source)
    rows = index.selected_properties(ids["wall"])["General Attributes"]
    assert ("GlobalId", "G0000000000000000010", "") in rows
