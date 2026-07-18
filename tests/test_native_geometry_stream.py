from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

ifcopenshell = pytest.importorskip("ifcopenshell")
pytest.importorskip("ifcopenshell.api.root")

import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit

from native_geometry_stream import (
    EntityRange,
    GeometryChunk,
    GeometryGroup,
    bucket_ifc_type,
    concat_chunks_into_full_groups,
    deserialize_chunk,
    serialize_chunk,
    stream_geometry,
)


def _totals_by_ifc_type(merged: dict[str, GeometryGroup]) -> dict[str, dict[str, object]]:
    """Aggregate per-material bucket groups ("IFCWALL|#rrggbb|a.aa") back to
    per-IFC-type totals, since stream v2 keys groups by material bucket."""
    totals: dict[str, dict[str, object]] = {}
    for name, group in merged.items():
        agg = totals.setdefault(
            bucket_ifc_type(name), {"vertex_count": 0, "index_count": 0, "range_count": 0, "entity_ids": set()}
        )
        agg["vertex_count"] += group.vertex_count
        agg["index_count"] += group.index_count
        agg["range_count"] += len(group.entity_ranges)
        agg["entity_ids"].update(rng.entity_id for rng in group.entity_ranges)
    return totals


def _build_fixture(path: Path, *, with_member: bool = False) -> dict[str, int]:
    """Build a minimal real IFC4 file with tessellatable geometry: two walls and
    one column, so grouping (2 IFCWALL + 1 IFCCOLUMN) and multi-chunk merging can
    be exercised meaningfully. with_member=True adds one IfcMember - a class
    outside PRIORITY_TYPES - for priority-order tests.
    Returns {ifc_class: expected_element_count}."""
    f = ifcopenshell.file(schema="IFC4")
    project = ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="Test")
    ifcopenshell.api.unit.assign_unit(f)
    context = ifcopenshell.api.context.add_context(f, context_type="Model")
    body = ifcopenshell.api.context.add_context(
        f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=context
    )

    site = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuilding", name="Building")
    storey = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuildingStorey", name="Storey")
    ifcopenshell.api.aggregate.assign_object(f, products=[site], relating_object=project)
    ifcopenshell.api.aggregate.assign_object(f, products=[building], relating_object=site)
    ifcopenshell.api.aggregate.assign_object(f, products=[storey], relating_object=building)

    wall1 = ifcopenshell.api.root.create_entity(f, ifc_class="IfcWall", name="Wall1")
    wall2 = ifcopenshell.api.root.create_entity(f, ifc_class="IfcWall", name="Wall2")
    column = ifcopenshell.api.root.create_entity(f, ifc_class="IfcColumn", name="Column1")
    for product in (wall1, wall2, column):
        ifcopenshell.api.spatial.assign_container(f, products=[product], relating_structure=storey)

    for wall in (wall1, wall2):
        rep = ifcopenshell.api.geometry.add_wall_representation(f, context=body, length=2.0, height=3.0, thickness=0.2)
        ifcopenshell.api.geometry.assign_representation(f, product=wall, representation=rep)

    column_rep = ifcopenshell.api.geometry.add_profile_representation(
        f,
        context=body,
        profile=f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=0.3, YDim=0.3
        ),
        depth=3.0,
    )
    ifcopenshell.api.geometry.assign_representation(f, product=column, representation=column_rep)

    counts = {"IFCWALL": 2, "IFCCOLUMN": 1}
    if with_member:
        member = ifcopenshell.api.root.create_entity(f, ifc_class="IfcMember", name="Member1")
        ifcopenshell.api.spatial.assign_container(f, products=[member], relating_structure=storey)
        member_rep = ifcopenshell.api.geometry.add_profile_representation(
            f,
            context=body,
            profile=f.create_entity(
                "IfcRectangleProfileDef", ProfileType="AREA", XDim=0.1, YDim=0.1
            ),
            depth=2.0,
        )
        ifcopenshell.api.geometry.assign_representation(f, product=member, representation=member_rep)
        counts["IFCMEMBER"] = 1

    f.write(str(path))
    return counts


def test_stream_geometry_groups_by_type_and_matches_single_shot(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    expected_counts = _build_fixture(source)

    chunks = []
    total = stream_geometry(source, on_chunk=chunks.append, num_threads=1, elements_per_chunk=1)

    assert total == sum(expected_counts.values())
    assert len(chunks) >= 1
    assert chunks[-1].is_final

    merged = concat_chunks_into_full_groups(chunks)
    totals = _totals_by_ifc_type(merged)
    assert set(totals.keys()) == set(expected_counts.keys())

    for type_name, expected_count in expected_counts.items():
        assert totals[type_name]["range_count"] == expected_count
    for group in merged.values():
        # Every entity's index range must be fully inside the group's own index buffer.
        for rng in group.entity_ranges:
            assert 0 <= rng.index_start
            assert rng.index_start + rng.index_count <= group.index_count
        # Every referenced vertex index must be inside the group's own vertex buffer.
        max_index = int(group.indices.max()) if group.indices.size else -1
        assert max_index < group.vertex_count

    # Re-running as a single chunk (elements_per_chunk large) must produce an
    # equivalent merged result (same vertex/index/entity_range totals) - proves
    # chunking doesn't lose or duplicate geometry relative to a non-chunked run.
    single_chunk = []
    stream_geometry(source, on_chunk=single_chunk.append, num_threads=1, elements_per_chunk=10_000)
    single_merged = concat_chunks_into_full_groups(single_chunk)
    assert set(merged.keys()) == set(single_merged.keys())
    for bucket_name in merged:
        assert merged[bucket_name].vertex_count == single_merged[bucket_name].vertex_count
        assert merged[bucket_name].index_count == single_merged[bucket_name].index_count
        assert len(merged[bucket_name].entity_ranges) == len(single_merged[bucket_name].entity_ranges)


def test_stream_geometry_entity_ranges_map_back_to_correct_entities(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    _build_fixture(source)

    chunks = []
    stream_geometry(source, on_chunk=chunks.append, num_threads=1, elements_per_chunk=1)
    totals = _totals_by_ifc_type(concat_chunks_into_full_groups(chunks))

    wall_ids = totals["IFCWALL"]["entity_ids"]
    column_ids = totals["IFCCOLUMN"]["entity_ids"]
    assert len(wall_ids) == 2
    assert len(column_ids) == 1
    assert wall_ids.isdisjoint(column_ids)


def test_serialize_deserialize_chunk_roundtrip() -> None:
    chunk = GeometryChunk(
        groups={
            "IFCWALL": GeometryGroup(
                type_name="IFCWALL",
                verts=np.array([0.0, 0.0, 0.0, 1.5, -2.25, 3.0, 4.0, 5.0, 6.0], dtype=np.float32),
                indices=np.array([0, 1, 2], dtype=np.uint32),
                entity_ranges=[EntityRange(entity_id=42, index_start=0, index_count=3)],
            ),
            "IFCCOLUMN": GeometryGroup(
                type_name="IFCCOLUMN",
                verts=np.empty(0, dtype=np.float32),
                indices=np.empty(0, dtype=np.uint32),
                entity_ranges=[],
            ),
        },
        elements_in_chunk=2,
        elements_processed_total=17,
        is_final=True,
    )

    encoded = serialize_chunk(chunk)
    assert isinstance(encoded, bytes)
    decoded = deserialize_chunk(encoded)

    assert decoded.is_final == chunk.is_final
    assert decoded.elements_in_chunk == chunk.elements_in_chunk
    assert decoded.elements_processed_total == chunk.elements_processed_total
    assert set(decoded.groups.keys()) == {"IFCWALL", "IFCCOLUMN"}

    wall = decoded.groups["IFCWALL"]
    assert wall.verts == pytest.approx([0.0, 0.0, 0.0, 1.5, -2.25, 3.0, 4.0, 5.0, 6.0])
    assert wall.indices.tolist() == [0, 1, 2]
    assert len(wall.entity_ranges) == 1
    assert wall.entity_ranges[0].entity_id == 42
    assert wall.entity_ranges[0].index_start == 0
    assert wall.entity_ranges[0].index_count == 3

    column = decoded.groups["IFCCOLUMN"]
    assert column.verts.size == 0
    assert column.indices.size == 0
    assert column.entity_ranges == []


def test_stream_geometry_priority_classes_come_before_others(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    expected = _build_fixture(source, with_member=True)

    chunks: list[GeometryChunk] = []
    total = stream_geometry(
        source, on_chunk=chunks.append, num_threads=1, elements_per_chunk=1, first_chunk_elements=1
    )
    assert total == sum(expected.values())
    assert chunks[-1].is_final

    def chunk_types(chunk: GeometryChunk) -> set[str]:
        return {bucket_ifc_type(name) for name in chunk.groups}

    member_chunks = [i for i, c in enumerate(chunks) if "IFCMEMBER" in chunk_types(c)]
    priority_chunks = [i for i, c in enumerate(chunks) if chunk_types(c) & {"IFCWALL", "IFCCOLUMN"}]
    assert member_chunks, "IfcMember must still be extracted (second pass)"
    assert priority_chunks, "priority classes must be extracted (first pass)"
    assert max(priority_chunks) < min(member_chunks), "all priority geometry must stream before non-priority"

    totals = _totals_by_ifc_type(concat_chunks_into_full_groups(chunks))
    assert {name: agg["range_count"] for name, agg in totals.items()} == expected


def test_stream_geometry_two_pass_equivalent_to_single_pass(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    expected = _build_fixture(source, with_member=True)

    two_pass: list[GeometryChunk] = []
    stream_geometry(source, on_chunk=two_pass.append, num_threads=1, elements_per_chunk=2)
    single_pass: list[GeometryChunk] = []
    stream_geometry(
        source, on_chunk=single_pass.append, num_threads=1, elements_per_chunk=2, priority_types=[]
    )

    totals_two = _totals_by_ifc_type(concat_chunks_into_full_groups(two_pass))
    totals_one = _totals_by_ifc_type(concat_chunks_into_full_groups(single_pass))
    assert set(totals_two) == set(totals_one) == set(expected)
    for type_name in expected:
        assert totals_two[type_name]["vertex_count"] == totals_one[type_name]["vertex_count"]
        assert totals_two[type_name]["index_count"] == totals_one[type_name]["index_count"]
        assert totals_two[type_name]["entity_ids"] == totals_one[type_name]["entity_ids"]


def test_stream_geometry_cancel_between_passes_stops_before_second_pass(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    _build_fixture(source, with_member=True)

    chunks: list[GeometryChunk] = []
    processed_priority = 3  # 2 walls + 1 column tessellate in pass 1

    def should_cancel() -> bool:
        return sum(c.elements_in_chunk for c in chunks) >= processed_priority

    total = stream_geometry(
        source, on_chunk=chunks.append, num_threads=1, elements_per_chunk=1, first_chunk_elements=1,
        should_cancel=should_cancel,
    )
    assert total <= processed_priority + 1
    assert all(
        "IFCMEMBER" not in {bucket_ifc_type(name) for name in c.groups} for c in chunks
    ), "cancelled run must not start the second pass"
    assert not any(c.is_final for c in chunks), "cancelled run must never emit a final chunk"


def test_stream_v2_bucket_keys_carry_material_color(tmp_path: Path) -> None:
    """Stream v2 groups are material buckets: with apply-default-materials every
    element gets a style, so every key must be "TYPE|#rrggbb|a.aa" and
    bucket_ifc_type() must recover the bare IFC class."""
    import re

    source = tmp_path / "mini.ifc"
    expected_counts = _build_fixture(source)

    chunks: list[GeometryChunk] = []
    stream_geometry(source, on_chunk=chunks.append, num_threads=1)
    merged = concat_chunks_into_full_groups(chunks)

    key_pattern = re.compile(r"^(IFC[A-Z0-9]+)\|#[0-9a-f]{6}\|[01]\.\d{2}$")
    for name in merged:
        match = key_pattern.match(name)
        assert match, f"bucket key without material color: {name!r}"
        assert bucket_ifc_type(name) == match.group(1)
    assert {bucket_ifc_type(name) for name in merged} == set(expected_counts)


def test_serialize_real_extraction_chunks_roundtrip(tmp_path: Path) -> None:
    source = tmp_path / "mini.ifc"
    _build_fixture(source)

    chunks = []
    stream_geometry(source, on_chunk=chunks.append, num_threads=1, elements_per_chunk=2)

    for chunk in chunks:
        roundtripped = deserialize_chunk(serialize_chunk(chunk))
        assert roundtripped.is_final == chunk.is_final
        assert set(roundtripped.groups.keys()) == set(chunk.groups.keys())
        for type_name, group in chunk.groups.items():
            other = roundtripped.groups[type_name]
            assert other.verts == pytest.approx(group.verts)
            assert other.indices.tolist() == group.indices.tolist()
            assert len(other.entity_ranges) == len(group.entity_ranges)
