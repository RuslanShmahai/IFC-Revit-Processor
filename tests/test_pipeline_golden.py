"""Golden test for the 15-step process_ifc.py pipeline.

Builds a small, hand-rolled IFC STEP fixture that exercises every documented
pipeline step (see CLAUDE.md / ARCHITECTURE.md §4), runs the full pipeline in
the same order as process_ifc.main(), and asserts on both the per-step stats
and the final written IFC structure.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from process_ifc import IfcProcessor, decoded_strings

BAD_NAME = "Не верны данные ввода"


class _StepBuilder:
    """Helper for assembling numbered IFC STEP entity lines."""

    def __init__(self) -> None:
        self._next_id = 1
        self.lines: list[str] = []
        self.ids: dict[str, int] = {}

    def add(self, typ: str, args: str, name: str | None = None) -> int:
        eid = self._next_id
        self._next_id += 1
        self.lines.append(f"#{eid}={typ}({args});")
        if name:
            self.ids[name] = eid
        return eid


def build_fixture() -> tuple[str, dict[str, int]]:
    b = _StepBuilder()

    owner = b.add("IFCOWNERHISTORY", "$,$,$,.ADDED.,$,$,$,0")
    project = b.add(
        "IFCPROJECT", f"'G0000000000000000001',#{owner},'1707_K',$,$,$,$,$,$", name="project"
    )
    site = b.add(
        "IFCSITE",
        f"'G0000000000000000002',#{owner},'Site',$,$,$,$,$,.ELEMENT.,$,$,$,$,$",
        name="site",
    )
    building = b.add(
        "IFCBUILDING",
        f"'G0000000000000000003',#{owner},'Building',$,$,$,$,$,.ELEMENT.,$,$,$",
        name="building",
    )
    storey1 = b.add(
        "IFCBUILDINGSTOREY",
        f"'G0000000000000000004',#{owner},'Level 1',$,$,$,$,$,.ELEMENT.,0.0",
        name="storey1",
    )
    storey2 = b.add(
        "IFCBUILDINGSTOREY",
        f"'G0000000000000000005',#{owner},'Level 2',$,$,$,$,$,.ELEMENT.,3000.0",
        name="storey2",
    )

    b.add("IFCRELAGGREGATES", f"'G0000000000000000006',#{owner},$,$,#{project},(#{site})")
    b.add("IFCRELAGGREGATES", f"'G0000000000000000007',#{owner},$,$,#{site},(#{building})")
    b.add(
        "IFCRELAGGREGATES",
        f"'G0000000000000000008',#{owner},$,$,#{building},(#{storey1},#{storey2})",
    )

    beam1 = b.add(
        "IFCBEAM",
        f"'G0000000000000000009',#{owner},'Beam1',$,'BeamType',$,$,$,$",
        name="beam1",
    )
    column1 = b.add(
        "IFCCOLUMN",
        f"'G0000000000000000010',#{owner},'Column1',$,'ColumnType',$,$,$,$",
        name="column1",
    )
    halfen = b.add(
        "IFCMECHANICALFASTENER",
        f"'G0000000000000000011',#{owner},'HALFEN',$,$,$,$,$,$,$",
        name="halfen",
    )
    rebar = b.add(
        "IFCREINFORCINGBAR",
        f"'G0000000000000000012',#{owner},'{BAD_NAME}',$,'Rebar Bar:B500 Ø10',$,$,$,$",
        name="rebar",
    )

    # Spatial containment: everything starts on storey 1, storey 2 starts empty
    # (Revit-style export - every storey already has a containment relation).
    b.add(
        "IFCRELCONTAINEDINSPATIALSTRUCTURE",
        f"'G0000000000000000013',#{owner},$,$,(#{beam1},#{column1},#{halfen},#{rebar}),#{storey1}",
        name="containment1",
    )
    b.add(
        "IFCRELCONTAINEDINSPATIALSTRUCTURE",
        f"'G0000000000000000014',#{owner},$,$,(),#{storey2}",
        name="containment2",
    )

    # -- General Attributes psets --
    ga_beam_objtype = b.add("IFCPROPERTYSINGLEVALUE", "'ObjectType',$,$,$")
    ga_beam = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000015',#{owner},'General Attributes',$,(#{ga_beam_objtype})",
        name="ga_beam",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES", f"'G0000000000000000016',#{owner},$,$,(#{beam1}),#{ga_beam}"
    )

    ga_column_objtype = b.add(
        "IFCPROPERTYSINGLEVALUE", "'ObjectType',$,IFCTEXT('ColumnType'),$"
    )
    ga_column = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000017',#{owner},'General Attributes',$,(#{ga_column_objtype})",
        name="ga_column",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000018',#{owner},$,$,(#{column1}),#{ga_column}",
    )

    ga_rebar_desc = b.add(
        "IFCPROPERTYSINGLEVALUE",
        f"'Description',$,IFCTEXT('{BAD_NAME}'),$",
        name="ga_rebar_desc",
    )
    ga_rebar = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000019',#{owner},'General Attributes',$,(#{ga_rebar_desc})",
        name="ga_rebar",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES", f"'G0000000000000000020',#{owner},$,$,(#{rebar}),#{ga_rebar}"
    )

    rb_common_ref = b.add(
        "IFCPROPERTYSINGLEVALUE",
        "'Reference',$,IFCTEXT('B500 Ø10'),$",
    )
    rb_common_length = b.add(
        "IFCPROPERTYSINGLEVALUE",
        "'BarLength',$,IFCPOSITIVELENGTHMEASURE(4568.5398163397449),$",
    )
    rb_common = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000020',#{owner},'Pset_ReinforcingBarCommon',$,(#{rb_common_ref},#{rb_common_length})",
        name="rb_common",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000021',#{owner},$,$,(#{rebar}),#{rb_common}",
    )

    # -- Pset_Common --
    pc_beam_isexternal = b.add("IFCPROPERTYSINGLEVALUE", "'IsExternal',$,$,$")
    pc_beam_combustible = b.add(
        "IFCPROPERTYSINGLEVALUE", "'Combustible',$,IFCBOOLEAN(.T.),$", name="pc_beam_combustible"
    )
    pc_beam_custom = b.add("IFCPROPERTYSINGLEVALUE", "'CustomProp',$,IFCTEXT('noise'),$")
    pc_beam = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000021',#{owner},'Pset_Common',$,"
        f"(#{pc_beam_isexternal},#{pc_beam_combustible},#{pc_beam_custom})",
        name="pc_beam",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES", f"'G0000000000000000022',#{owner},$,$,(#{beam1}),#{pc_beam}"
    )

    pc_column_loadbearing = b.add(
        "IFCPROPERTYSINGLEVALUE", "'LoadBearing',$,IFCBOOLEAN(.T.),$"
    )
    pc_column_fire = b.add("IFCPROPERTYSINGLEVALUE", "'FireRating',$,$,$")
    pc_column = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000023',#{owner},'Pset_Common',$,"
        f"(#{pc_column_loadbearing},#{pc_column_fire})",
        name="pc_column",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000024',#{owner},$,$,(#{column1}),#{pc_column}",
    )

    pc_rebar_status = b.add("IFCPROPERTYSINGLEVALUE", "'Status',$,IFCTEXT('New'),$")
    pc_rebar = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000025',#{owner},'Pset_Common',$,(#{pc_rebar_status})",
        name="pc_rebar",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000026',#{owner},$,$,(#{rebar}),#{pc_rebar}",
    )

    # -- Manufacturer Information Properties --
    # (each pset needs at least one *allowed* property already present, or
    # filter_pset_properties() deletes it outright as an empty pset before
    # fill_product_name()/apply_catalog() ever get to run on it)
    mfr_beam_desc = b.add("IFCPROPERTYSINGLEVALUE", "'Description',$,$,$")
    mfr_beam = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000027',#{owner},'Manufacturer Information Properties',$,(#{mfr_beam_desc})",
        name="mfr_beam",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES", f"'G0000000000000000028',#{owner},$,$,(#{beam1}),#{mfr_beam}"
    )

    mfr_halfen_desc = b.add("IFCPROPERTYSINGLEVALUE", "'Description',$,$,$")
    mfr_halfen = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000029',#{owner},'Manufacturer Information Properties',$,(#{mfr_halfen_desc})",
        name="mfr_halfen",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000030',#{owner},$,$,(#{halfen}),#{mfr_halfen}",
    )

    # -- Non-allowed custom pset on Column1 (dropped by filter_pset_relations) --
    vendor_prop = b.add("IFCPROPERTYSINGLEVALUE", "'VendorField',$,IFCTEXT('x'),$")
    vendor_pset = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000031',#{owner},'VendorNoise',$,(#{vendor_prop})",
        name="vendor_pset",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000032',#{owner},$,$,(#{column1}),#{vendor_pset}",
        name="vendor_rel",
    )

    # -- IfcSpatialContainer helper pset: Level + Assembly for Beam1, Assembly-only
    # for Column1 (drives reassign_storeys + create_assemblies) --
    sc_beam_level = b.add("IFCPROPERTYSINGLEVALUE", "'Level',$,IFCTEXT('Level 2'),$")
    sc_beam_assembly = b.add(
        "IFCPROPERTYSINGLEVALUE", "'Assembly',$,IFCTEXT('AssemblyDup-1'),$"
    )
    sc_beam = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000033',#{owner},'IfcSpatialContainer',$,"
        f"(#{sc_beam_level},#{sc_beam_assembly})",
        name="sc_beam",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES", f"'G0000000000000000034',#{owner},$,$,(#{beam1}),#{sc_beam}"
    )

    sc_column_assembly = b.add(
        "IFCPROPERTYSINGLEVALUE", "'Assembly',$,IFCTEXT('AssemblyDup-1'),$"
    )
    sc_column = b.add(
        "IFCPROPERTYSET",
        f"'G0000000000000000035',#{owner},'IfcSpatialContainer',$,(#{sc_column_assembly})",
        name="sc_column",
    )
    b.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'G0000000000000000036',#{owner},$,$,(#{column1}),#{sc_column}",
    )

    # -- Pre-existing Revit duplicate assembly (aggregates beam1+column1, same as
    # what create_assemblies() will build from the Assembly property above) --
    revit_asm = b.add(
        "IFCELEMENTASSEMBLY",
        f"'G0000000000000000037',#{owner},'RevitAsmDup',$,$,$,$,$,.NOTDEFINED.,.RIGID_FRAME.",
        name="revit_asm",
    )
    b.add(
        "IFCRELAGGREGATES",
        f"'G0000000000000000038',#{owner},$,$,#{revit_asm},(#{beam1},#{column1})",
        name="revit_agg",
    )

    # -- IFCGROUP safely referenced only from IFCRELASSIGNSTOGROUP --
    group = b.add("IFCGROUP", f"'G0000000000000000039',#{owner},'RebarGroup',$,$", name="group")
    b.add(
        "IFCRELASSIGNSTOGROUP",
        f"'G0000000000000000040',#{owner},$,$,(#{beam1}),$,#{group}",
        name="group_rel",
    )

    # -- Trimble extra system groups (unconditionally hidden by step 11.5) --
    b.add("IFCRELDEFINESBYTYPE", f"'G0000000000000000039',#{owner},$,$,(#{beam1}),$")
    b.add("IFCPRESENTATIONLAYERASSIGNMENT", "'TrimbleLayer',$,(),$")
    b.add(
        "IFCRELASSOCIATESMATERIAL", f"'G0000000000000000040',#{owner},$,$,(#{column1}),$"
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


@pytest.fixture()
def fixture_ifc(tmp_path: Path) -> tuple[Path, dict[str, int]]:
    text, ids = build_fixture()
    path = tmp_path / "fixture.ifc"
    path.write_text(text, encoding="utf-8")
    return path, ids


def run_pipeline(proc: IfcProcessor) -> dict[str, dict[str, int]]:
    """Mirror process_ifc.main()'s step order exactly (see CLAUDE.md pipeline list)."""
    steps = [
        ("remove_groups", proc.remove_groups),
        ("reassign_storeys", proc.reassign_storeys),
        ("rename_spatial", proc.rename_spatial),
        ("filter_pset_relations", proc.filter_pset_relations),
        ("filter_pset_properties", proc.filter_pset_properties),
        ("create_assemblies", proc.create_assemblies),
        ("fix_invalid_input_names", proc.fix_invalid_input_names),
        ("remove_duplicate_assemblies", proc.remove_duplicate_assemblies),
        ("remove_assembly_children_from_storey_containment", proc.remove_assembly_children_from_storey_containment),
        ("remove_duplicate_aggregate_parents", proc.remove_duplicate_aggregate_parents),
        ("hide_internal_psets", proc.hide_internal_psets),
        ("normalize_reinforcing_bar_properties", proc.normalize_reinforcing_bar_properties),
        ("normalize_pset_common", proc.normalize_pset_common),
        ("fill_object_type", proc.fill_object_type),
        ("fill_product_name", proc.fill_product_name),
        ("apply_catalog", proc.apply_catalog),
        ("fill_boolean_false", proc.fill_boolean_false),
        ("remove_empty_properties", proc.remove_empty_properties),
        ("hide_trimble_extra_groups", proc.hide_trimble_extra_groups),
    ]
    results: dict[str, dict[str, int]] = {}
    for label, fn in steps:
        results[label] = fn()
    return results


def test_full_pipeline_golden(fixture_ifc: tuple[Path, dict[str, int]], tmp_path: Path) -> None:
    source, ids = fixture_ifc
    proc = IfcProcessor(source)
    results = run_pipeline(proc)

    # 1. remove_groups
    assert results["remove_groups"] == {
        "removed_IFCGROUP": 1,
        "removed_IFCRELASSIGNSTOGROUP": 1,
    }

    # 2. reassign_storeys: Beam1 moves storey1 -> storey2 via its Level property;
    # Column1 has no Level property and stays put.
    assert results["reassign_storeys"]["objects_with_Level_property"] == 1
    assert results["reassign_storeys"]["objects_moved_by_Level"] == 1
    assert results["reassign_storeys"]["duplicate_containment_removed"] == 0

    # 3. rename_spatial: project name "1707_K" is a known NAME_RENAMES key.
    assert results["rename_spatial"] == {
        "'1707_K' -> 'Reconstruction of the former warehouse'": 1
    }

    # 4. filter_pset_relations: only the VendorNoise relation on Column1 is dropped.
    assert results["filter_pset_relations"]["pset_relations_removed"] == 1

    # 5. filter_pset_properties: Beam1's disallowed "CustomProp" is dropped from
    # Pset_Common, while IfcSpatialContainer keeps both Level and Assembly so the
    # helper data remains visible in the output.
    assert results["filter_pset_properties"]["props_removed_inside_psets"] == 1

    # 5.5 create_assemblies: Beam1 + Column1 share Assembly="AssemblyDup-1".
    assert results["create_assemblies"] == {
        "assemblies_created": 1,
        "parents_created": 0,
        "elements_grouped": 2,
    }

    # 5.6 fix_invalid_input_names: bad rebar name + its General Attributes prop.
    assert results["fix_invalid_input_names"] == {"bars_renamed": 1, "props_fixed": 1}

    # 5.7 remove_duplicate_assemblies: the pre-existing Revit assembly duplicates
    # the one create_assemblies() just built.
    assert results["remove_duplicate_assemblies"] == {
        "revit_assemblies_removed": 1,
        "aggregates_removed": 1,
    }
    assert results["remove_assembly_children_from_storey_containment"] == {
        "containments_updated": 1,
        "direct_assembly_children_removed": 1,
    }

    # 5.8 hide_internal_psets: no helper psets are hidden now.
    assert results["hide_internal_psets"] == {
        "internal_pset_relations_hidden": 0,
        "internal_psets_deleted": 0,
    }

    # 6. normalize_reinforcing_bar_properties: the rebar gets length/diameter
    # + weight-per-meter derived from BarLength and object type.
    assert results["normalize_reinforcing_bar_properties"]["rebar_length_filled"] == 1
    assert results["normalize_reinforcing_bar_properties"]["rebar_diameter_filled"] == 1
    assert results["normalize_reinforcing_bar_properties"]["rebar_weight_per_meter_filled"] == 1

    # 7. normalize_pset_common: Column1's Pset_Common is missing most of
    # PSET_COMMON_ORDER and gets blank slots added; Beam1's already has
    # IsExternal/Combustible present (Reference/OverallHeight/... still missing).
    assert results["normalize_pset_common"]["props_added_blank"] > 0

    # 8. fill_object_type: Beam1's empty ObjectType prop is filled from its own
    # ObjectType attribute ("BeamType"); Column1's is already filled and untouched.
    assert results["fill_object_type"]["objecttype_filled"] == 1

    # 9. fill_product_name: Beam1 and HALFEN both get ProductName filled from
    # their own element Name.
    assert results["fill_product_name"]["product_name_added"] == 2

    # 10. apply_catalog: only the HALFEN-named element matches CATALOG.
    assert results["apply_catalog"]["catalog_psets_updated"] == 1

    # 11. fill_boolean_false: normalize_pset_common (step 7) backfilled blank
    # slots for every BOOLEAN_FALSE_PROPS field missing on Beam1, Column1 and
    # the rebar's Pset_Common, then defaulted them to False.
    assert results["fill_boolean_false"]["boolean_false_filled"] == 7
    # Beam1's pre-set Combustible=.T. must remain untouched throughout.
    assert "IFCBOOLEAN(.T.)" in proc.raw_args[ids["pc_beam_combustible"]]

    # 12. remove_empty_properties: Column1's empty FireRating prop is dropped.
    assert results["remove_empty_properties"]["prop_entities_deleted"] >= 1

    # 12.5 hide_trimble_extra_groups: one of each Trimble-extra relation type.
    assert results["hide_trimble_extra_groups"] == {
        "type_relations_hidden": 1,
        "presentation_layers_hidden": 1,
        "material_associations_hidden": 1,
    }

    validation = proc.validate()
    assert all(not line.startswith("FAIL") for line in validation), validation

    output = tmp_path / "output.ifc"
    proc.write(output)

    # Re-parse the written output as an independent check that write() didn't
    # corrupt anything and that the pipeline's effects actually landed on disk.
    written = IfcProcessor(output)

    beam1_still_present = ids["beam1"] in written.types
    column1_still_present = ids["column1"] in written.types
    assert beam1_still_present and column1_still_present

    # A fresh IFCELEMENTASSEMBLY grouping Beam1 and Column1 must exist (the
    # pre-existing Revit duplicate was deleted by remove_duplicate_assemblies).
    new_assemblies = [
        eid
        for eid in written.types
        if written.types[eid] == "IFCELEMENTASSEMBLY" and eid != ids["revit_asm"]
    ]
    assert len(new_assemblies) == 1
    new_assembly_id = new_assemblies[0]

    aggregates_from_new_assembly = [
        eid
        for eid in written._by_type.get("IFCRELAGGREGATES", [])
        if written.refs_by.get(eid, [None, None])[1] == new_assembly_id
    ]
    assert len(aggregates_from_new_assembly) == 1
    aggregated_children = set(written.refs_by[aggregates_from_new_assembly[0]][2:])
    assert aggregated_children == {ids["beam1"], ids["column1"]}

    # Once an element is folded into an IFCELEMENTASSEMBLY, the storey should
    # contain the assembly only. Children must not also remain direct storey
    # members, or viewers show them twice in the spatial tree.
    storey2_containment = written.raw_args[ids["containment2"]]
    storey1_containment = written.raw_args[ids["containment1"]]
    assert f"#{new_assembly_id}" in storey2_containment
    assert f"#{ids['beam1']}" not in storey2_containment
    assert f"#{ids['beam1']}" not in storey1_containment
    assert f"#{ids['column1']}" not in storey2_containment
    assert f"#{ids['column1']}" not in storey1_containment

    # The duplicate Revit assembly and its aggregation relation must be gone.
    assert ids["revit_asm"] not in written.types or ids["revit_asm"] in written.deleted
    assert ids["revit_agg"] not in written.refs_by or ids["revit_agg"] in written.deleted

    # The IfcSpatialContainer helper psets must survive to the output with Level.
    helper_psets = [
        eid
        for eid, typ in written.types.items()
        if typ == "IFCPROPERTYSET" and decoded_strings(written.raw_args[eid])[1:2] == ["IfcSpatialContainer"]
    ]
    assert helper_psets

    rebar_psets: dict[str, int] = {}
    for pset_id, objs in written._pset_related_objects().items():
        if ids["rebar"] in objs:
            rebar_psets[written.pset_name(pset_id)] = pset_id
    assert "Pset_Common" in rebar_psets
    assert "Qto_BaseQuantities" in rebar_psets
    assert any(written.prop_name(pid) == "RebarLength" for pid in written.prop_refs_of(rebar_psets["Pset_Common"]))
    assert any(written.prop_name(pid) == "RebarDiameter" for pid in written.prop_refs_of(rebar_psets["Pset_Common"]))
    assert any(written.prop_name(pid) == "RebarWeight" for pid in written.prop_refs_of(rebar_psets["Qto_BaseQuantities"]))
    assert any(written.prop_name(pid) == "RebarWeightPerMeter" for pid in written.prop_refs_of(rebar_psets["Qto_BaseQuantities"]))

    # Rebar's bad name is gone from both the entity and its General Attributes prop.
    rebar_args = written.raw_args[ids["rebar"]]
    assert BAD_NAME not in decoded_strings(rebar_args)
    assert BAD_NAME not in decoded_strings(written.raw_args[ids["ga_rebar_desc"]])

    end_markers = sum(1 for line in written.lines if line.strip() == "END-ISO-10303-21;")
    assert end_markers == 1


def test_remove_groups_raises_on_unsafe_reference(tmp_path: Path) -> None:
    text = "\n".join(
        [
            "ISO-10303-21;",
            "HEADER;",
            "ENDSEC;",
            "DATA;",
            "#1=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
            "#2=IFCGROUP('G1',#1,'Group',$,$);",
            "#3=IFCRELASSIGNSTOGROUP('G2',#1,$,$,(#4),$,#2);",
            "#4=IFCBEAM('G3',#1,'Beam',$,$,$,$,$,$);",
            # Beam #4 is *also* referenced directly from an unrelated relation
            # pointing at the group - this must be rejected, not silently removed.
            "#5=IFCRELAGGREGATES('G4',#1,$,$,#2,(#4));",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ]
    )
    path = tmp_path / "unsafe.ifc"
    path.write_text(text, encoding="utf-8")
    proc = IfcProcessor(path)

    with pytest.raises(RuntimeError, match="IFCGROUP"):
        proc.remove_groups()


def test_remove_duplicate_aggregate_parents_prefers_specific_assembly(tmp_path: Path) -> None:
    text = "\n".join(
        [
            "ISO-10303-21;",
            "HEADER;",
            "ENDSEC;",
            "DATA;",
            "#1=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
            "#2=IFCREINFORCINGBAR('GID-RB',#1,'8 B500',$,'Rebar Bar:B500 \\X\\D88',$,$,'RB-1',$,$,$,$,$,$);",
            "#3=IFCELEMENTASSEMBLY('GID-A1',#1,'Structural Rebar Assembly:EP-1:3',$,'Structural Rebar Assembly:EP-1',$,$,'3',.NOTDEFINED.,.RIGID_FRAME.);",
            "#4=IFCELEMENTASSEMBLY('GID-A2',#1,'Structural Framing Assembly:Beam-1:4',$,'Structural Framing Assembly:Beam-1',$,$,'4',.NOTDEFINED.,.RIGID_FRAME.);",
            "#5=IFCRELAGGREGATES('GID-R1',#1,$,$,#3,(#2));",
            "#6=IFCRELAGGREGATES('GID-R2',#1,$,$,#4,(#2));",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ]
    )
    path = tmp_path / "duplicate_aggregate_parents.ifc"
    path.write_text(text, encoding="utf-8")
    proc = IfcProcessor(path)

    result = proc.remove_duplicate_aggregate_parents()

    assert result == {
        "duplicate_aggregate_children_resolved": 1,
        "aggregate_child_refs_removed": 1,
        "aggregate_rels_updated": 0,
        "empty_aggregate_rels_deleted": 1,
    }
    assert 5 not in proc.deleted
    assert 6 in proc.deleted


def test_fill_boolean_false_only_fills_empty_values(tmp_path: Path) -> None:
    text = "\n".join(
        [
            "ISO-10303-21;",
            "HEADER;",
            "ENDSEC;",
            "DATA;",
            "#1=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
            "#2=IFCPROPERTYSINGLEVALUE('IsExternal',$,$,$);",
            "#3=IFCPROPERTYSINGLEVALUE('Combustible',$,IFCBOOLEAN(.T.),$);",
            "#4=IFCPROPERTYSET('G1',#1,'Pset_Common',$,(#2,#3));",
            "ENDSEC;",
            "END-ISO-10303-21;",
        ]
    )
    path = tmp_path / "bool.ifc"
    path.write_text(text, encoding="utf-8")
    proc = IfcProcessor(path)

    result = proc.fill_boolean_false()

    assert result == {"boolean_false_filled": 1}
    assert "IFCBOOLEAN(.F.)" in proc.raw_args[2]
    assert "IFCBOOLEAN(.T.)" in proc.raw_args[3]
