from __future__ import annotations

import json
import zipfile
from xml.sax.saxutils import escape
from pathlib import Path

import pytest

from scripts.export_ifc_elements_to_xlsx import IfcReportData, build_rows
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


def _write_contract_xlsx(path: Path, headers: list[str], rows: list[list[str]]) -> None:
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>"""
    root_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>"""
    workbook = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="Elements" sheetId="1" r:id="rId1"/>
</sheets>
</workbook>"""
    workbook_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""

    def col_letter(idx: int) -> str:
        letters = ""
        while idx:
            idx, rem = divmod(idx - 1, 26)
            letters = chr(65 + rem) + letters
        return letters

    def cell_xml(col_idx: int, row_idx: int, value: str) -> str:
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

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)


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


class FakeIfcProcessor:
    last_instance: "FakeIfcProcessor | None" = None

    def __init__(self, source: Path) -> None:
        FakeIfcProcessor.last_instance = self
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


def _patch_fake_processor(monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.import_ifc_elements_from_xlsx as importer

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
    assert sheet_name == "sheet2"


def test_build_rows_uses_current_export_headers() -> None:
    data = IfcReportData(
        source=Path("sample.ifc"),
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


def test_blank_cell_should_mean_no_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "blank-no-change.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name", "Pset_Common.Description"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "", ""]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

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
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name", "Pset_Common.Description"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "<CLEAR>", "<CLEAR>"]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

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
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "General Attributes.IFC Class", "Product.Product Name"],
        [["#1", "CHANGED", "Changed Storey", "IFCBEAM", "IFCWINDOW", "Updated"]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_updated"] == 1
    assert stats["values_updated"] == 1
    assert stats["read_only_cells_skipped"] >= 1
    assert fake.raw_args[1].split(",")[0] == "'GID-1'"
    assert fake.raw_args[1].split(",")[2] == "'Updated'"
    assert fake.raw_args[1].split(",")[4] == "'ObjectType One'"
    assert fake.written_to == out_ifc


def test_unknown_step_id_is_skipped_and_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "unknown-step.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#999", "missing", "Level 01", "IFCWALL", "Updated"]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)
    fake = FakeIfcProcessor.last_instance

    assert fake is not None
    assert stats["rows_updated"] == 0
    assert stats["values_skipped"] == 1
    assert stats["unknown_step_ids"] == 1
    assert fake.modify_calls == []
    assert fake.written_to == out_ifc


def test_missing_pset_groups_are_not_created_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "missing-pset.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Manufacturer Information Properties.ProductName"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "New manufacturer value"]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 1
    assert stats["rows_updated"] == 0
    assert stats["values_updated"] == 0
    assert stats["groups_created"] == 0
    assert stats["groups_skipped_missing"] >= 1
    assert fake.add_calls == []
    assert fake.modify_calls == []
    assert fake.written_to == out_ifc


def test_import_matches_by_step_id_not_row_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "row-order.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#2", "GID-2", "Level 02", "IFCWALL", "Second"], ["#1", "GID-1", "Level 01", "IFCWALL", "First"]],
    )

    out_ifc = tmp_path / "out.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

    fake = FakeIfcProcessor.last_instance
    assert fake is not None
    assert stats["rows_read"] == 2
    assert stats["rows_updated"] == 2
    assert stats["values_updated"] == 2
    assert stats["rows_skipped"] == 0
    assert fake.raw_args[1].split(",")[2] == "'First'"
    assert fake.raw_args[2].split(",")[2] == "'Second'"
    assert fake.written_to == out_ifc


def test_import_writes_json_and_md_reports_next_to_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fake_processor(monkeypatch)
    from scripts.import_ifc_elements_from_xlsx import import_elements_from_xlsx

    workbook = tmp_path / "report.xlsx"
    _write_contract_xlsx(
        workbook,
        ["STEP ID", "GlobalId", "Storey", "Actual IFC Class", "Product.Product Name"],
        [["#1", "GID-1", "Level 01", "IFCWALL", "Updated"]],
    )

    out_ifc = tmp_path / "nested" / "output.ifc"
    stats = import_elements_from_xlsx(Path("source.ifc"), workbook, out_ifc)

    report_json = out_ifc.with_name(f"{out_ifc.stem}_import_report.json")
    report_md = out_ifc.with_name(f"{out_ifc.stem}_import_report.md")

    assert report_json.exists()
    assert report_md.exists()

    report = json.loads(report_json.read_text(encoding="utf-8"))
    assert report["source_ifc"] == "source.ifc"
    assert report["xlsx_path"] == str(workbook)
    assert report["output_ifc"] == str(out_ifc)
    assert report["sheet_used"] == "sheet1"
    assert report["create_missing_psets"] is False
    assert report["rows_read"] == 1
    assert report["rows_updated"] == 1
    assert report["values_updated"] == 1
    assert report["read_only_cells_skipped"] >= 1
    assert stats["report_json"] == str(report_json)
    assert stats["report_md"] == str(report_md)
    assert "create_missing_psets: False" in report_md.read_text(encoding="utf-8")
    assert "rows_updated: 1" in report_md.read_text(encoding="utf-8")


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
    assert "Product.Product Name" in report["editable_headers"]
    assert "Product" in report["selected_groups"]
    assert "Rows exported" in {item["metric"] for item in report["summary_entries"]}
    md_text = report_md.read_text(encoding="utf-8")
    assert "rows_exported: 1" in md_text
    assert "editable_columns:" in md_text
