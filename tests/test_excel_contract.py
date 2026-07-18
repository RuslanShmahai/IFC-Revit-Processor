from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from scripts.export_ifc_elements_to_xlsx import (
    EXCEL_CONTRACT_VERSION,
    IfcReportData,
    build_rows,
    source_fingerprint,
)
from scripts.import_ifc_elements_from_xlsx import _validate_headers, read_xlsx_table


def _write_minimal_xlsx(path: Path, sheets: list[list[str]]) -> None:
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""
    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
    workbook = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="Sheet1" sheetId="1" r:id="rId1"/>
<sheet name="Sheet2" sheetId="2" r:id="rId2"/>
</sheets>
</workbook>"""
    workbook_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
</Relationships>"""

    def sheet_xml(headers: list[str]) -> str:
        def col_letter(idx: int) -> str:
            letters = ""
            while idx:
                idx, rem = divmod(idx - 1, 26)
                letters = chr(65 + rem) + letters
            return letters

        cells = [
            f'<c r="{col_letter(idx)}1" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
            for idx, value in enumerate(headers, start=1)
        ]
        row = f'<row r="1">{"".join(cells)}</row>'
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetData>{row}</sheetData>
</worksheet>"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml(sheets[0]))
        zf.writestr("xl/worksheets/sheet2.xml", sheet_xml(sheets[1]))


def _write_contract_xlsx(
    path: Path,
    headers: list[str],
    rows: list[list[str]],
    *,
    metadata: dict[str, str] | None = None,
    formulas: dict[tuple[int, int], str] | None = None,
    extra_step_sheet: tuple[str, list[str], list[list[str]]] | None = None,
) -> None:
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""
    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
    workbook = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="Elements" sheetId="1" r:id="rId1"/>
<sheet name="Summary" sheetId="2" r:id="rId2"/>
<sheet name="OtherElements" sheetId="3" r:id="rId3"/>
</sheets>
</workbook>"""
    workbook_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>
</Relationships>"""

    def col_letter(idx: int) -> str:
        letters = ""
        while idx:
            idx, rem = divmod(idx - 1, 26)
            letters = chr(65 + rem) + letters
        return letters

    formulas = formulas or {}

    def cell_xml(col_idx: int, row_idx: int, value: str) -> str:
        formula = formulas.get((row_idx, col_idx))
        if formula is not None:
            return (
                f'<c r="{col_letter(col_idx)}{row_idx}">'
                f"<f>{escape(formula)}</f>"
                f"<v>{escape(value)}</v>"
                "</c>"
            )
        return f'<c r="{col_letter(col_idx)}{row_idx}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    rows_xml = [
        "<row r=\"1\">"
        + "".join(cell_xml(idx, 1, value) for idx, value in enumerate(headers, start=1))
        + "</row>"
    ]
    for r_idx, row in enumerate(rows, start=2):
        rows_xml.append(
            f"<row r=\"{r_idx}\">"
            + "".join(cell_xml(idx, r_idx, value) for idx, value in enumerate(row, start=1))
            + "</row>"
        )

    sheet_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetData>{''.join(rows_xml)}</sheetData>
</worksheet>"""

    summary_metadata = metadata or {}
    summary_rows = [
        ["Metric", "Value"],
        ["Contract Version", summary_metadata.get("Contract Version", "")],
        ["Source Fingerprint", summary_metadata.get("Source Fingerprint", "")],
        ["IFC Schema", summary_metadata.get("IFC Schema", "")],
        ["Export Timestamp", summary_metadata.get("Export Timestamp", "")],
    ]
    summary_xml_rows = []
    for r_idx, row in enumerate(summary_rows, start=1):
        summary_xml_rows.append(
            f"<row r=\"{r_idx}\">"
            + "".join(
                f'<c r="{col_letter(idx)}{r_idx}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
                for idx, value in enumerate(row, start=1)
            )
            + "</row>"
        )
    summary_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetData>{''.join(summary_xml_rows)}</sheetData>
</worksheet>"""

    extra_headers, extra_rows = (extra_step_sheet[1], extra_step_sheet[2]) if extra_step_sheet else (["Note"], [["No extra import sheet"]])
    extra_xml_rows = [
        "<row r=\"1\">"
        + "".join(
            f'<c r="{col_letter(idx)}1" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
            for idx, value in enumerate(extra_headers, start=1)
        )
        + "</row>"
    ]
    for r_idx, row in enumerate(extra_rows, start=2):
        extra_xml_rows.append(
            f"<row r=\"{r_idx}\">"
            + "".join(
                f'<c r="{col_letter(idx)}{r_idx}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
                for idx, value in enumerate(row, start=1)
            )
            + "</row>"
        )
    extra_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<sheetData>{''.join(extra_xml_rows)}</sheetData>
</worksheet>"""

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        zf.writestr("xl/worksheets/sheet2.xml", summary_xml)
        zf.writestr("xl/worksheets/sheet3.xml", extra_xml)


def _write_minimal_ifc_for_export(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "ISO-10303-21;",
                "HEADER;",
                "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
                "FILE_NAME('sample.ifc','2026-07-06T00:00:00',('Codex'),('Codex'),'Codex','Codex','');",
                "FILE_SCHEMA(('IFC2X3'));",
                "ENDSEC;",
                "DATA;",
                "#18=IFCOWNERHISTORY($,$,$,.ADDED.,$,$,$,0);",
                "#1=IFCWALL('GID-1',$,'Wall One','Wall desc','ObjectType One',$,$,'TAG-1');",
                "#4=IFCBUILDINGSTOREY('S1',#18,'Level 01',$,$,$,$,$,.ELEMENT.,$);",
                "#6=IFCRELCONTAINEDINSPATIALSTRUCTURE('R1',$,$,$,(#1),#4);",
                "ENDSEC;",
                "END-ISO-10303-21;",
            ]
        ),
        encoding="utf-8",
    )


def _metadata_for_source(path: Path, schema: str = "IFC2X3") -> dict[str, str]:
    return {
        "Contract Version": EXCEL_CONTRACT_VERSION,
        "Source Fingerprint": source_fingerprint(path),
        "IFC Schema": schema,
        "Export Timestamp": "2026-07-12T00:00:00+00:00",
    }


class FakeIfcProcessor:
    last_instance: FakeIfcProcessor | None = None
    validation_instances: list[FakeIfcProcessor] = []

    def __init__(self, source: Path) -> None:
        self.source = source
        self.deleted: set[int] = set()
        self.max_id = 100
        self.raw_args = {
            1: "'GID-1',$,'Wall One','Wall desc','ObjectType One',$,$,'TAG-1'",
            2: "'GID-2',$,'Wall Two','Wall desc','ObjectType Two',$,$,'TAG-2'",
            10: "'GID-PSET',#18,'Pset_Common',$,(#20)",
            20: "'Description',$,'Keep me',$",
        }
        self.types = {
            1: "IFCWALL",
            2: "IFCWALL",
            10: "IFCPROPERTYSET",
            20: "IFCPROPERTYSINGLEVALUE",
        }
        self._by_type = {
            "IFCOWNERHISTORY": [18],
            "IFCPROPERTYSET": [10],
            "IFCPROPERTYSINGLEVALUE": [20],
        }
        self._related = {10: [1, 2]}
        self._props_by_pset = {10: [20]}
        self.modify_calls: list[tuple[int, str]] = []
        self.add_calls: list[tuple[str, str]] = []
        self.written_to: Path | None = None
        if ".tmp.ifc" in source.name:
            FakeIfcProcessor.validation_instances.append(self)
        else:
            FakeIfcProcessor.last_instance = self

    def _pset_related_objects(self) -> dict[int, list[int]]:
        return self._related

    def pset_name(self, pset_id: int) -> str:
        return self.raw_args[pset_id].split(",", 4)[2].strip("'")

    def prop_refs_of(self, pset_id: int, accepted_type_prefix: str = "IFCPROPERTYSINGLEVALUE") -> list[int]:
        return list(self._props_by_pset.get(pset_id, []))

    def prop_name(self, prop_id: int) -> str:
        return self.raw_args[prop_id].split(",", 1)[0].strip("'")

    def modify(self, eid: int, new_args: str) -> None:
        self.modify_calls.append((eid, new_args))
        self.raw_args[eid] = new_args

    def add(self, typ: str, args: str) -> int:
        self.max_id += 1
        self.add_calls.append((typ, args))
        self.types[self.max_id] = typ
        self.raw_args[self.max_id] = args
        return self.max_id

    def write(self, output: Path) -> None:
        self.written_to = output
        output.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")


def _patch_fake_processor(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.import_ifc_elements_from_xlsx as importer

    FakeIfcProcessor.last_instance = None
    FakeIfcProcessor.validation_instances = []
    monkeypatch.setattr(importer, "IfcProcessor", FakeIfcProcessor)


def test_validate_headers_accepts_current_export_shape() -> None:
    headers = ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Name"]

    _validate_headers(headers, "Elements")


def test_validate_headers_requires_step_id() -> None:
    headers = ["GlobalId", "Storey", "Actual IFC Class", "Product.Name"]

    with pytest.raises(RuntimeError, match="missing STEP ID"):
        _validate_headers(headers, "Elements")


def test_read_xlsx_table_prefers_sheet_with_step_id(tmp_path: Path) -> None:
    workbook = tmp_path / "sample.xlsx"
    _write_minimal_xlsx(
        workbook,
        [
            ["Title", "Value"],
            ["STEP ID", "GlobalId", "Product.Name"],
        ],
    )

    headers, rows, sheet_name = read_xlsx_table(workbook)

    assert headers == ["STEP ID", "GlobalId", "Product.Name"]
    assert rows == []
    assert sheet_name == "Sheet2"


def test_build_rows_uses_current_export_headers(tmp_path: Path) -> None:
    source = tmp_path / "sample.ifc"
    source.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    data = IfcReportData(
        source=source,
        schema="IFC2X3",
        entity_class={"1": "IFCWALL"},
        entity_args={"1": ["GID", "Owner", "Wall 01", "Wall desc", "ObjectType", "$", "$", "WT-01"]},
        pset_defs={},
        qto_defs={},
        rel_defines=[],
        related_objects={"1"},
        object_storey={"1": "Level 01"},
    )

    headers, rows, summary, editable_headers = build_rows(
        data,
        [("Product", ["Product Name", "Tag"])],
    )

    assert headers[:4] == ["STEP ID", "GlobalId", "Storey", "Actual IFC Class"]
    assert rows == [["#1", "GID", "Level 01", "IFCWALL", "Wall 01", "WT-01"]]
    assert ("Rows exported", "1") in summary
    assert "Product.Product Name" in editable_headers


def test_default_param_groups_include_rebar_fields() -> None:
    from scripts.export_ifc_elements_to_xlsx import PARAM_GROUPS

    group_map = {group: names for group, names in PARAM_GROUPS}
    assert "RebarScheduleNumber" in group_map["General Attributes"]
    assert "RebarLength" in group_map["Pset_Common"]
    assert "RebarDiameter" in group_map["Pset_Common"]
    assert "RebarWeight" in group_map["Qto_BaseQuantities"]
    assert "RebarWeihtPerMeter" in group_map["Qto_BaseQuantities"]


def test_blank_cell_should_mean_no_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "blank-no-change.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name", "Pset_Common.Description"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "", ""]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 1
    assert stats["rows_updated"] == 0
    assert stats["values_updated"] == 0
    assert stats["values_skipped"] >= 0
    assert stats["clear_operations"] == 0
    assert fake.raw_args[1] == "'GID-1',$,'Wall One','Wall desc','ObjectType One',$,$,'TAG-1'"
    assert fake.raw_args[10] == "'GID-PSET',#18,'Pset_Common',$,(#20)"


def test_clear_token_should_clear_existing_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "clear-token.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name", "Pset_Common.Description"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "<CLEAR>", "<CLEAR>"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 1
    assert stats["rows_updated"] == 1
    assert stats["values_updated"] == 2
    assert stats["values_skipped"] == 0
    assert stats["clear_operations"] == 2
    assert fake.raw_args[1].split(",")[2] == "$"
    assert fake.raw_args[20].split(",")[2] == "$"


def test_read_only_columns_are_ignored_even_if_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "readonly.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "General Attributes.IFC Class", "Product.Product Name"],
        [["#1", "CHANGED", "Changed Storey", "IFCBEAM", "IFCWINDOW", "Updated"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="row identity does not match"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert fake.raw_args[1].split(",")[0] == "'GID-1'"
    assert fake.raw_args[1].split(",")[2] == "'Wall One'"
    assert fake.raw_args[1].split(",")[4] == "'ObjectType One'"
    assert fake.written_to is None


def test_unknown_step_id_is_skipped_and_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "unknown-step.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#999", "missing", "Level 01", "IFCWALL", "Updated"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)
    fake = FakeIfcProcessor.last_instance

    assert fake is not None
    assert stats["rows_updated"] == 0
    assert stats["values_skipped"] == 1
    assert stats["unknown_step_ids"] == 1
    assert fake.modify_calls == []
    assert fake.written_to is not None
    assert out_ifc.exists()


def test_missing_pset_groups_are_not_created_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "missing-pset.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Manufacturer Information Properties.ProductName"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "New manufacturer value"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 1
    assert stats["rows_updated"] == 0
    assert stats["values_updated"] == 0
    assert stats["groups_created"] == 0
    assert stats["groups_skipped_missing"] >= 1
    assert fake.add_calls == []
    assert fake.modify_calls == []
    assert fake.written_to is not None
    assert out_ifc.exists()


def test_import_matches_by_step_id_not_row_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "row-order.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#2", "GID-2", "Level 02", "IFCWALL", "Second"], ["#1", "GID-1", "Level 01", "IFCWALL", "First"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 2
    assert stats["rows_updated"] == 2
    assert stats["values_updated"] == 2
    assert stats["rows_skipped"] == 0
    assert fake.raw_args[1].split(",")[2] == "'First'"
    assert fake.raw_args[2].split(",")[2] == "'Second'"
    assert fake.written_to is not None
    assert out_ifc.exists()


def test_import_writes_json_and_md_reports_next_to_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "report.xlsx"
    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "Updated"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "nested" / "output.ifc"
    stats = import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    report_json = out_ifc.with_name(f"{out_ifc.stem}_import_report.json")
    report_md = out_ifc.with_name(f"{out_ifc.stem}_import_report.md")

    assert report_json.exists()
    assert report_md.exists()

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["source_ifc"] == str(source_ifc)
    assert report["xlsx_path"] == str(workbook)
    assert report["output_ifc"] == str(out_ifc)
    assert report["sheet_used"] == "Elements"
    assert report["output_status"] == "written"
    assert report["contract_version"] == EXCEL_CONTRACT_VERSION
    assert report["create_missing_psets"] is False
    assert report["rows_read"] == 1
    assert report["rows_updated"] == 1
    assert report["values_updated"] == 1
    assert report["read_only_cells_skipped"] >= 1
    assert stats["report_json"] == str(report_json)
    assert stats["report_md"] == str(report_md)
    md_text = report_md.read_text(encoding="utf-8")
    assert "create_missing_psets: False" in md_text
    assert "rows_updated: 1" in md_text
    assert "Output status: written" in md_text


def test_export_writes_json_and_md_reports_next_to_output(tmp_path: Path) -> None:
    from scripts.export_ifc_elements_to_xlsx import export_elements_to_xlsx

    source = tmp_path / "sample.ifc"
    output = tmp_path / "export.xlsx"
    _write_minimal_ifc_for_export(source)

    rows_count, columns_count = export_elements_to_xlsx(source, output)

    report_json = output.with_name(f"{output.stem}_export_report.json")
    report_md = output.with_name(f"{output.stem}_export_report.md")

    assert rows_count == 1
    assert columns_count >= 4
    assert report_json.exists()
    assert report_md.exists()

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["source_ifc"] == str(source)
    assert report["output_xlsx"] == str(output)
    assert report["rows_exported"] == 1
    assert report["editable_columns"] >= 1
    assert report["contract_version"] == EXCEL_CONTRACT_VERSION
    assert report["source_schema"] == "IFC2X3"
    assert report["source_fingerprint"] == source_fingerprint(source)
    assert "Product.Product Name" in report["editable_headers"]
    assert "Product" in report["selected_groups"]
    assert "Rows exported" in {item["metric"] for item in report["summary_entries"]}
    md_text = report_md.read_text(encoding="utf-8")
    assert "rows_exported: 1" in md_text
    assert "editable_columns:" in md_text


def test_import_rejects_duplicate_step_id_rows_before_mutation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    workbook = tmp_path / "duplicate-step-id.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "One"], ["#1", "GID-1", "Level 01", "IFCWALL", "Two"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="duplicate STEP ID"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)

    report_json = out_ifc.with_name(f"{out_ifc.stem}_import_report.json")
    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["duplicate_step_id_rows"] == 1


def test_import_rejects_duplicate_headers_before_mutation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    workbook = tmp_path / "duplicate-headers.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name", "Product. Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "One", "Two"]],
        metadata=_metadata_for_source(source_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="duplicate headers"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)


def test_import_rejects_formula_cells_in_editable_columns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    workbook = tmp_path / "formula.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "Updated"]],
        metadata=_metadata_for_source(source_ifc),
        formulas={(2, 5): "CONCAT(\"A\",\"B\")"},
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="contains formulas"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)


def test_import_rejects_workbook_from_different_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    other_ifc = tmp_path / "other.ifc"
    other_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\n#1=IFCWALL('DIFF',$,$,$,$,$,$,$);\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    workbook = tmp_path / "wrong-source.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "Updated"]],
        metadata=_metadata_for_source(other_ifc),
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="does not belong to the current IFC file version"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)


def test_import_rejects_ambiguous_step_id_sheet_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    source_ifc = tmp_path / "source.ifc"
    source_ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC2X3'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", encoding="utf-8")
    workbook = tmp_path / "ambiguous.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "Updated"]],
        metadata=_metadata_for_source(source_ifc),
        extra_step_sheet=(
            "OtherElements",
            ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
            [["#1", "GID-1", "Level 01", "IFCWALL", "Updated Again"]],
        ),
    )

    out_ifc = tmp_path / "out.ifc"
    with pytest.raises(RuntimeError, match="multiple editable sheets"):
        import_elements_from_xlsx(source_ifc, workbook, out_ifc)
