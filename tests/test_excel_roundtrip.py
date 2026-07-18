"""End-to-end Excel round-trip regression: IFC -> XLSX export -> edited XLSX ->
import through the REAL IfcProcessor -> output IFC.

The contract tests in test_excel_contract.py exercise the importer against a
FakeIfcProcessor; this module protects the actual IFC mutation path, the
blank-vs-<CLEAR> semantics, and identity-field preservation on real STEP text.
"""
from __future__ import annotations

from pathlib import Path

from test_excel_contract import _write_contract_xlsx

from process_ifc import IfcProcessor, decoded_strings
from scripts.export_ifc_elements_to_xlsx import (
    export_elements_to_xlsx,
    source_fingerprint,
)
from scripts.import_ifc_elements_from_xlsx import (
    import_elements_from_xlsx,
    read_xlsx_table,
)


def _write_source_ifc(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
                "FILE_NAME('sample.ifc','2026-07-12T00:00:00',('QA'),('QA'),'','','');",
                "FILE_SCHEMA(('IFC2X3'));",
                "ENDSEC;",
                "DATA;",
                "#18=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
                "#1=IFCWALL('GID-1',#18,'Wall One','Wall desc','ObjectType One',$,$,'TAG-1');",
                "#4=IFCBUILDINGSTOREY('S1',#18,'Level 01',$,$,$,$,$,.ELEMENT.,$);",
                "#6=IFCRELCONTAINEDINSPATIALSTRUCTURE('R1',#18,$,$,(#1),#4);",
                "#10=IFCPROPERTYSINGLEVALUE('Reference',$,IFCTEXT('REF-01'),$);",
                "#11=IFCPROPERTYSINGLEVALUE('FireRating',$,IFCTEXT('R60'),$);",
                "#14=IFCPROPERTYSINGLEVALUE('IsExternal',$,IFCBOOLEAN(.F.),$);",
                "#15=IFCPROPERTYSINGLEVALUE('GrossWeight',$,IFCMASSMEASURE(12.5),$);",
                "#16=IFCQUANTITYLENGTH('Length',$,$,1200.0,$);",
                "#12=IFCPROPERTYSET('GID-PSET',#18,'Pset_Common',$,(#10,#11,#14,#15));",
                "#13=IFCRELDEFINESBYPROPERTIES('R2',#18,$,$,(#1),#12);",
                "#19=IFCELEMENTQUANTITY('GID-QTO',#18,'Qto_BaseQuantities',$,(#16));",
                "#20=IFCRELDEFINESBYPROPERTIES('R4',#18,$,$,(#1),#19);",
                "ENDSEC;",
                "END-ISO-10303-21;",
            ]
        ),
        encoding="utf-8",
    )


def _write_rebar_source_ifc(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
                "FILE_NAME('sample.ifc','2026-07-12T00:00:00',('QA'),('QA'),'','','');",
                "FILE_SCHEMA(('IFC2X3'));",
                "ENDSEC;",
                "DATA;",
                "#18=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
                "#1=IFCREINFORCINGBAR('GID-RB',#18,'Rebar One','Rebar desc','Schedule A',$,$,'RB-01');",
                "#4=IFCBUILDINGSTOREY('S1',#18,'Level 01',$,$,$,$,$,.ELEMENT.,$);",
                "#6=IFCRELCONTAINEDINSPATIALSTRUCTURE('R1',#18,$,$,(#1),#4);",
                "#10=IFCPROPERTYSINGLEVALUE('RebarScheduleNumber',$,IFCTEXT('SCHED-01'),$);",
                "#11=IFCPROPERTYSINGLEVALUE('RebarLength',$,IFCREAL(1250.0),$);",
                "#12=IFCPROPERTYSINGLEVALUE('RebarDiameter',$,IFCREAL(16.0),$);",
                "#13=IFCPROPERTYSET('GID-GA',#18,'General Attributes',$,(#10));",
                "#14=IFCRELDEFINESBYPROPERTIES('R2',#18,$,$,(#1),#13);",
                "#15=IFCPROPERTYSET('GID-PSET',#18,'Pset_Common',$,(#11,#12));",
                "#16=IFCRELDEFINESBYPROPERTIES('R3',#18,$,$,(#1),#15);",
                "#17=IFCQUANTITYWEIGHT('RebarWeight',$,$,12.5,$);",
                "#19=IFCQUANTITYLENGTH('RebarWeihtPerMeter',$,$,0.85,$);",
                "#20=IFCELEMENTQUANTITY('GID-QTO',#18,'Qto_BaseQuantities',$,(#17,#19));",
                "#21=IFCRELDEFINESBYPROPERTIES('R4',#18,$,$,(#1),#20);",
                "ENDSEC;",
                "END-ISO-10303-21;",
            ]
        ),
        encoding="utf-8",
    )


def test_full_roundtrip_update_blank_and_clear(tmp_path: Path) -> None:
    source = tmp_path / "source.ifc"
    _write_source_ifc(source)

    exported = tmp_path / "export.xlsx"
    rows_count, _columns = export_elements_to_xlsx(source, exported)
    assert rows_count == 1

    headers, rows, _sheet = read_xlsx_table(exported)
    header_map = {name: idx for idx, name in enumerate(headers)}
    assert "Product.Product Name" in header_map
    assert "Pset_Common.Reference" in header_map
    assert "Pset_Common.FireRating" in header_map
    assert "Pset_Common.IsExternal" in header_map
    assert "Qto_BaseQuantities.Length" in header_map

    (wall_row,) = rows
    assert wall_row[header_map["STEP ID"]] == "#1"
    assert wall_row[header_map["GlobalId"]] == "GID-1"
    assert wall_row[header_map["Pset_Common.Reference"]] == "REF-01"
    assert wall_row[header_map["Pset_Common.FireRating"]] == "R60"

    # Edit: rename via Product group, clear Reference explicitly, and blank
    # out FireRating (blank must mean "no change" per docs/EXCEL_CONTRACT.md).
    edited = list(wall_row)
    edited[header_map["Product.Product Name"]] = "Renamed Wall"
    edited[header_map["Pset_Common.Reference"]] = "<CLEAR>"
    edited[header_map["Pset_Common.FireRating"]] = ""
    edited[header_map["Pset_Common.IsExternal"]] = "TRUE"
    edited[header_map["Qto_BaseQuantities.Length"]] = "1500.5"

    edited_xlsx = tmp_path / "edited.xlsx"
    _write_contract_xlsx(
        edited_xlsx,
        headers,
        [edited],
        metadata={
            "Contract Version": "ifc-manager-excel-v2",
            "Source Fingerprint": source_fingerprint(source),
            "IFC Schema": "IFC2X3",
            "Export Timestamp": "2026-07-12T00:00:00+00:00",
        },
    )

    output = tmp_path / "output.ifc"
    stats = import_elements_from_xlsx(source, edited_xlsx, output)

    assert stats["rows_read"] == 1
    assert stats["rows_updated"] == 1
    assert stats["clear_operations"] == 1
    assert stats["unknown_step_ids"] == 0

    written = IfcProcessor(output)

    # Identity and structure preserved.
    wall_ds = decoded_strings(written.raw_args[1])
    assert wall_ds[0] == "GID-1"
    assert written.types[1] == "IFCWALL"
    assert "#1" in written.raw_args[6]  # containment untouched

    # Product Name updated on the entity itself.
    assert wall_ds[1] == "Renamed Wall"
    # ObjectType and Tag were not edited and must survive byte-identical.
    assert wall_ds[3] == "ObjectType One"
    assert wall_ds[4] == "TAG-1"

    # <CLEAR> emptied the Reference property value.
    reference_parts = written.raw_args[10].split(",")
    assert reference_parts[2] == "$"

    # Blank cell left FireRating untouched.
    assert "IFCTEXT('R60')" in written.raw_args[11]
    # Boolean type preserved.
    assert "IFCBOOLEAN(.T.)" in written.raw_args[14]
    # Quantity stayed numeric, not text-wrapped.
    assert ",1500.5,$" in written.raw_args[16]


def test_rebar_fields_roundtrip_through_export_and_import(tmp_path: Path) -> None:
    source = tmp_path / "rebar.ifc"
    _write_rebar_source_ifc(source)

    exported = tmp_path / "rebar.xlsx"
    rows_count, _columns = export_elements_to_xlsx(source, exported)
    assert rows_count == 1

    headers, rows, _sheet = read_xlsx_table(exported)
    header_map = {name: idx for idx, name in enumerate(headers)}
    assert "General Attributes.RebarScheduleNumber" in header_map
    assert "Pset_Common.RebarLength" in header_map
    assert "Pset_Common.RebarDiameter" in header_map
    assert "Qto_BaseQuantities.RebarWeight" in header_map
    assert "Qto_BaseQuantities.RebarWeihtPerMeter" in header_map

    (row,) = rows
    assert row[header_map["General Attributes.RebarScheduleNumber"]] == "SCHED-01"
    assert row[header_map["Pset_Common.RebarLength"]] == "1250.0"
    assert row[header_map["Pset_Common.RebarDiameter"]] == "16.0"
    assert row[header_map["Qto_BaseQuantities.RebarWeight"]] == "12.5"
    assert row[header_map["Qto_BaseQuantities.RebarWeihtPerMeter"]] == "0.85"

    edited = list(row)
    edited[header_map["General Attributes.RebarScheduleNumber"]] = "SCHED-02"
    edited[header_map["Pset_Common.RebarLength"]] = "1400"
    edited[header_map["Pset_Common.RebarDiameter"]] = "20"
    edited[header_map["Qto_BaseQuantities.RebarWeight"]] = "14.25"
    edited[header_map["Qto_BaseQuantities.RebarWeihtPerMeter"]] = "0.9"

    edited_xlsx = tmp_path / "rebar-edited.xlsx"
    _write_contract_xlsx(
        edited_xlsx,
        headers,
        [edited],
        metadata={
            "Contract Version": "ifc-manager-excel-v2",
            "Source Fingerprint": source_fingerprint(source),
            "IFC Schema": "IFC2X3",
            "Export Timestamp": "2026-07-12T00:00:00+00:00",
        },
    )

    output = tmp_path / "rebar-output.ifc"
    stats = import_elements_from_xlsx(source, edited_xlsx, output)
    assert stats["rows_updated"] == 1

    written = IfcProcessor(output)
    assert "SCHED-02" in written.raw_args[10]
    assert "IFCREAL(1400)" in written.raw_args[11]
    assert "IFCREAL(20)" in written.raw_args[12]
    assert ",14.25,$" in written.raw_args[17]
    assert ",0.9,$" in written.raw_args[19]


def test_invalid_typed_values_are_skipped_and_reported(tmp_path: Path) -> None:
    source = tmp_path / "source.ifc"
    _write_source_ifc(source)

    exported = tmp_path / "export.xlsx"
    export_elements_to_xlsx(source, exported)
    headers, rows, _sheet = read_xlsx_table(exported)
    header_map = {name: idx for idx, name in enumerate(headers)}
    (wall_row,) = rows
    edited = list(wall_row)
    edited[header_map["Pset_Common.IsExternal"]] = "not-a-bool"
    edited[header_map["Qto_BaseQuantities.Length"]] = "12m"

    edited_xlsx = tmp_path / "edited.xlsx"
    _write_contract_xlsx(edited_xlsx, headers, [edited], metadata={
        "Contract Version": "ifc-manager-excel-v2",
        "Source Fingerprint": source_fingerprint(source),
        "IFC Schema": "IFC2X3",
        "Export Timestamp": "2026-07-12T00:00:00+00:00",
    })

    output = tmp_path / "output.ifc"
    stats = import_elements_from_xlsx(source, edited_xlsx, output)
    written = IfcProcessor(output)

    assert stats["values_skipped"] >= 2
    assert any("Pset_Common.IsExternal" in warning for warning in stats["warnings"])
    assert any("Qto_BaseQuantities.Length" in warning for warning in stats["warnings"])
    assert "IFCBOOLEAN(.F.)" in written.raw_args[14]
    assert ",1200.0,$" in written.raw_args[16]


def test_export_content_is_deterministic(tmp_path: Path) -> None:
    source = tmp_path / "source.ifc"
    _write_source_ifc(source)

    first = tmp_path / "first.xlsx"
    second = tmp_path / "second.xlsx"
    export_elements_to_xlsx(source, first)
    export_elements_to_xlsx(source, second)

    assert read_xlsx_table(first) == read_xlsx_table(second)


def test_reimport_of_unedited_export_changes_nothing(tmp_path: Path) -> None:
    """Exporting and importing back without edits must be a no-op on the IFC
    data (a pure identity round trip)."""
    source = tmp_path / "source.ifc"
    _write_source_ifc(source)

    exported = tmp_path / "export.xlsx"
    export_elements_to_xlsx(source, exported)

    output = tmp_path / "output.ifc"
    stats = import_elements_from_xlsx(source, exported, output)

    before = IfcProcessor(source)
    after = IfcProcessor(output)

    assert stats["clear_operations"] == 0
    assert stats["unknown_step_ids"] == 0
    assert after.types == before.types
    for eid, args in before.raw_args.items():
        assert after.raw_args[eid] == args, f"#{eid} changed on identity round trip"


def test_normalize_rebar_weight_uses_existing_rebar_length(tmp_path: Path) -> None:
    source = tmp_path / "rebar_length_only.ifc"
    source.write_text(
        "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
                "FILE_NAME('sample.ifc','2026-07-12T00:00:00',('QA'),('QA'),'','','');",
                "FILE_SCHEMA(('IFC2X3'));",
                "ENDSEC;",
                "DATA;",
                "#18=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
                "#19=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);",
                "#20=IFCSIUNIT(*,.MASSUNIT.,.KILO.,.GRAM.);",
                "#21=IFCUNITASSIGNMENT((#19));",
                "#1=IFCREINFORCINGBAR('GID-RB',#18,'10 B500',$,'Rebar Bar:B500 \\X\\D810',$,$,'RB-01');",
                "#2=IFCREINFORCINGBAR('GID-RB2',#18,'8 B500',$,'IFC_1_B500=500.1 not by ADSK',$,$,'RB-02');",
                "#3=IFCREINFORCINGMESH('GID-MESH',#18,'16 \\X2\\0412\\X0\\500',$,'Mesh:B500 \\X\\D816',$,$,'MESH-01',$,$,$,$,$,$,$,$,$,.NOTDEFINED.);",
                "#4=IFCBUILDINGSTOREY('S1',#18,'Level 01',$,$,$,$,$,.ELEMENT.,$);",
                "#6=IFCRELCONTAINEDINSPATIALSTRUCTURE('R1',#18,$,$,(#1,#2,#3),#4);",
                "#10=IFCPROPERTYSINGLEVALUE('RebarLength',$,IFCLENGTHMEASURE(5825.0),$);",
                "#11=IFCPROPERTYSINGLEVALUE('Status',$,IFCTEXT('New'),$);",
                "#12=IFCPROPERTYSET('GID-PSET',#18,'Pset_Common',$,(#10,#11));",
                "#13=IFCRELDEFINESBYPROPERTIES('R2',#18,$,$,(#1),#12);",
                "#14=IFCPROPERTYSINGLEVALUE('RebarLength',$,IFCLENGTHMEASURE(255.0),$);",
                "#15=IFCPROPERTYSET('GID-PSET2',#18,'Pset_Common',$,(#14));",
                "#16=IFCRELDEFINESBYPROPERTIES('R3',#18,$,$,(#2),#15);",
                "#17=IFCPROPERTYSINGLEVALUE('RebarWeightPerMeter',$,IFCREAL(0.395),$);",
                "#22=IFCPROPERTYSET('GID-QTO2',#18,'Qto_BaseQuantities',$,(#17));",
                "#23=IFCRELDEFINESBYPROPERTIES('R4',#18,$,$,(#2),#22);",
                "#24=IFCPROPERTYSINGLEVALUE('RebarLength',$,IFCLENGTHMEASURE(1680.0),$);",
                "#25=IFCPROPERTYSET('GID-PSET3',#18,'Pset_Common',$,(#24));",
                "#26=IFCRELDEFINESBYPROPERTIES('R5',#18,$,$,(#3),#25);",
                "#27=IFCPROPERTYSINGLEVALUE('RebarWeightPerMeter',$,IFCREAL(1.578),$);",
                "#28=IFCPROPERTYSET('GID-QTO3',#18,'Qto_BaseQuantities',$,(#27));",
                "#29=IFCRELDEFINESBYPROPERTIES('R6',#18,$,$,(#3),#28);",
                "ENDSEC;",
                "END-ISO-10303-21;",
            ]
        ),
        encoding="utf-8",
    )

    proc = IfcProcessor(source)
    result = proc.normalize_reinforcing_bar_properties()

    assert result["rebar_weight_filled"] == 3
    assert result["rebar_length_filled"] == 0
    assert result["rebar_diameter_filled"] == 3
    assert result["unit_assignments_updated"] == 1

    output = tmp_path / "rebar_length_only.output.ifc"
    proc.write(output)
    written = IfcProcessor(output)

    qto_ids = [
        pset_id
        for pset_id, objs in written._pset_related_objects().items()
        if 1 in objs and written.pset_name(pset_id) == "Qto_BaseQuantities"
    ]
    assert qto_ids
    qto_props = {written.prop_name(pid): pid for pid in written.prop_refs_of(qto_ids[0])}
    assert "RebarWeight" in qto_props
    assert "RebarWeightPerMeter" in qto_props

    second_qto_ids = [
        pset_id
        for pset_id, objs in written._pset_related_objects().items()
        if 2 in objs and written.pset_name(pset_id) == "Qto_BaseQuantities"
    ]
    assert second_qto_ids
    second_qto_props = {
        written.prop_name(pid): pid for pid in written.prop_refs_of(second_qto_ids[0])
    }
    assert "RebarWeight" in second_qto_props
    assert "IFCMASSMEASURE(0.101)" in written.raw_args[second_qto_props["RebarWeight"]]

    mesh_qto_ids = [
        pset_id
        for pset_id, objs in written._pset_related_objects().items()
        if 3 in objs and written.pset_name(pset_id) == "Qto_BaseQuantities"
    ]
    assert mesh_qto_ids
    mesh_qto_props = {
        written.prop_name(pid): pid for pid in written.prop_refs_of(mesh_qto_ids[0])
    }
    assert "RebarWeight" in mesh_qto_props
    assert "IFCMASSMEASURE(2.651)" in written.raw_args[mesh_qto_props["RebarWeight"]]
    assert 20 in written.refs_by[21]
