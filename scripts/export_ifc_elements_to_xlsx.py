from __future__ import annotations

import json
import re
import sys
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha1
from pathlib import Path
from xml.sax.saxutils import escape

EXCEL_CONTRACT_VERSION = "ifc-manager-excel-v2"

PARAM_GROUPS = [
    ("General Attributes", ["IFC Class", "Name", "Description", "ObjectType", "Tag", "RebarScheduleNumber"]),
    ("Product", ["Product Name", "Description", "Object Type", "Tag"]),
    (
        "Pset_Common",
        [
            "LoadBearing",
            "OverallHeight",
            "FireRating",
            "ThermalTransmittance",
            "Reference",
            "IsExternal",
            "AcousticRating",
            "Status",
            "SurfaceSpreadOfFlame",
            "Combustible",
            "RebarLength",
            "RebarDiameter",
        ],
    ),
    (
        "Qto_BaseQuantities",
        [
            "NetVolume",
            "GrossVolume",
            "Length",
            "Width",
            "Height",
            "Area",
            "CrossSectionArea",
            "Perimeter",
            "GrossFootprintArea",
            "NetFootprintArea",
            "GrossSideArea",
            "NetSideArea",
            "OuterSurfaceArea",
            "GrossWeight",
            "NetWeight",
            "RebarWeight",
            "RebarWeihtPerMeter",
        ],
    ),
    (
        "Manufacturer Information Properties",
        ["Manufacturer", "ProductName", "ReferenceLink", "Description", "Article"],
    ),
    ("IfcMaterial", ["Material", "Description"]),
]


@dataclass
class IfcReportData:
    source: Path
    schema: str
    entity_class: dict[str, str]
    entity_args: dict[str, list[str]]
    pset_defs: dict[str, tuple[str, dict[str, str]]]
    qto_defs: dict[str, tuple[str, dict[str, str]]]
    rel_defines: list[tuple[list[str], str]]
    related_objects: set[str]
    object_storey: dict[str, str]


def split_args(s: str) -> list[str]:
    args: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(s):
        ch = s[i]
        if in_str:
            cur.append(ch)
            if ch == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    cur.append(s[i + 1])
                    i += 1
                else:
                    in_str = False
        else:
            if ch == "'":
                in_str = True
                cur.append(ch)
            elif ch == "(":
                depth += 1
                cur.append(ch)
            elif ch == ")":
                depth -= 1
                cur.append(ch)
            elif ch == "," and depth == 0:
                args.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        i += 1
    args.append("".join(cur).strip())
    return args


def refs(value: str) -> list[str]:
    return re.findall(r"#(\d+)", value)


def decode_ifc_text(value: str) -> str:
    def repl_x2(match: re.Match[str]) -> str:
        hex_text = match.group(1).replace("\\", "")
        chars = []
        for i in range(0, len(hex_text), 4):
            chunk = hex_text[i : i + 4]
            if len(chunk) == 4:
                chars.append(chr(int(chunk, 16)))
        return "".join(chars)

    def repl_x(match: re.Match[str]) -> str:
        return chr(int(match.group(1), 16))

    value = re.sub(r"\\X2\\(.*?)\\X0\\", repl_x2, value)
    value = re.sub(r"\\X\\([0-9A-Fa-f]{2})", repl_x, value)
    return value


def unquote(value: str) -> str:
    value = value.strip()
    if value == "$" or value == "*":
        return ""
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return decode_ifc_text(value[1:-1].replace("''", "'"))
    return decode_ifc_text(value)


def unwrap_value(value: str) -> str:
    value = value.strip()
    if value in {"$", "*"}:
        return ""
    m = re.match(r"^([A-Z][A-Z0-9_]*)\((.*)\)$", value)
    if m:
        typ = m.group(1)
        inner = m.group(2).strip()
        if typ == "IFCBOOLEAN":
            if inner == ".T.":
                return "True"
            if inner == ".F.":
                return "False"
        return unwrap_value(inner)
    if value.startswith(".") and value.endswith("."):
        return value.strip(".")
    return unquote(value)


def product_values(args: list[str]) -> dict[str, str]:
    values = {
        "Product Name": unquote(args[2]) if len(args) > 2 else "",
        "Description": unquote(args[3]) if len(args) > 3 else "",
        "Object Type": unquote(args[4]) if len(args) > 4 else "",
        "Tag": unquote(args[7]) if len(args) > 7 else "",
    }
    return values


def col_letter(n: int) -> str:
    result = ""
    while n:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def cell_xml(row: int, col: int, value: object, style: int | None = None) -> str:
    ref = f"{col_letter(col)}{row}"
    style_attr = f' s="{style}"' if style is not None else ""
    if value is None or value == "":
        return f'<c r="{ref}"{style_attr}/>'
    text = str(value)
    return f'<c r="{ref}" t="inlineStr"{style_attr}><is><t>{escape(text)}</t></is></c>'


def source_fingerprint(path: Path) -> str:
    digest = sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_xlsx(
    path: Path,
    headers: list[str],
    rows: list[list[str]],
    summary: list[tuple[str, str]],
    editable_headers: set[str] | None = None,
) -> None:
    sheet_dim = f"A1:{col_letter(len(headers))}{len(rows) + 1}"
    widths = []
    for idx, header in enumerate(headers):
        max_len = len(header)
        for row in rows[:2000]:
            max_len = max(max_len, len(str(row[idx] or "")))
        widths.append(min(max(max_len + 2, 10), 38))

    editable_headers = editable_headers or set()
    header_styles = [2 if header in editable_headers else 1 for header in headers]
    data_styles = [3 if header in editable_headers else None for header in headers]

    sheet_rows = []
    sheet_rows.append(
        '<row r="1">'
        + "".join(cell_xml(1, i + 1, header, header_styles[i]) for i, header in enumerate(headers))
        + "</row>"
    )
    for r_idx, row in enumerate(rows, start=2):
        sheet_rows.append(
            f'<row r="{r_idx}">'
            + "".join(cell_xml(r_idx, c_idx + 1, value, data_styles[c_idx]) for c_idx, value in enumerate(row))
            + "</row>"
        )

    sheet_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<dimension ref="{sheet_dim}"/>
<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>
<sheetFormatPr defaultRowHeight="15"/>
<cols>{''.join(f'<col min="{i+1}" max="{i+1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))}</cols>
<sheetData>{''.join(sheet_rows)}</sheetData>
<autoFilter ref="{sheet_dim}"/>
</worksheet>'''

    summary_rows = [
        '<row r="1"><c r="A1" t="inlineStr" s="1"><is><t>Metric</t></is></c><c r="B1" t="inlineStr" s="1"><is><t>Value</t></is></c></row>'
    ]
    for idx, (name, value) in enumerate(summary, start=2):
        summary_rows.append(
            f'<row r="{idx}">{cell_xml(idx, 1, name)}{cell_xml(idx, 2, value)}</row>'
        )
    summary_xml = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<dimension ref="A1:B{len(summary_rows)}"/>
<sheetViews><sheetView workbookViewId="0"/></sheetViews>
<cols><col min="1" max="1" width="34" customWidth="1"/><col min="2" max="2" width="55" customWidth="1"/></cols>
<sheetData>{''.join(summary_rows)}</sheetData>
</worksheet>'''

    workbook_xml = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="Elements" sheetId="1" r:id="rId1"/>
<sheet name="Summary" sheetId="2" r:id="rId2"/>
</sheets>
</workbook>'''
    rels_xml = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>'''
    styles_xml = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFD9E2F3"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFDFF7E8"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFEFFAF1"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="1" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/><xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1"/></cellXfs>
</styleSheet>'''
    content_types = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>
</Types>'''

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        zf.writestr("xl/worksheets/sheet2.xml", summary_xml)


def _report_paths(output: Path) -> tuple[Path, Path]:
    base = output.with_name(f"{output.stem}_export_report")
    return base.with_suffix(".json"), base.with_suffix(".md")


def _build_export_report(
    source: Path,
    output: Path,
    rows: list[list[str]],
    summary: list[tuple[str, str]],
    editable_headers: set[str],
    param_groups: list[tuple[str, list[str]]],
    *,
    source_schema: str,
    source_fingerprint_value: str,
) -> dict[str, object]:
    selected_groups = [group for group, _names in param_groups]
    exported_groups = [
        group
        for group, names in param_groups
        if any(f"{group}.{name}" in editable_headers for name in names)
    ]
    return {
        "source_ifc": str(source),
        "output_xlsx": str(output),
        "rows_exported": len(rows),
        "editable_columns": len(editable_headers),
        "editable_headers": sorted(editable_headers),
        "selected_groups": selected_groups,
        "exported_groups": exported_groups,
        "source_schema": source_schema,
        "source_fingerprint": source_fingerprint_value,
        "contract_version": EXCEL_CONTRACT_VERSION,
        "summary_entries": [{"metric": key, "value": value} for key, value in summary],
    }


def _write_export_report_files(output: Path, report: dict[str, object]) -> tuple[Path, Path]:
    report_json, report_md = _report_paths(output)
    report_json.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Excel Export Report",
        "",
        f"- Source IFC: {report['source_ifc']}",
        f"- Output XLSX: {report['output_xlsx']}",
        f"- rows_exported: {report['rows_exported']}",
        f"- editable_columns: {report['editable_columns']}",
        f"- source_schema: {report['source_schema']}",
        f"- source_fingerprint: {report['source_fingerprint']}",
        f"- contract_version: {report['contract_version']}",
        "",
        "## Editable Headers",
    ]
    for header in report["editable_headers"]:  # type: ignore[index]
        lines.append(f"- {header}")
    lines.extend(["", "## Summary"])
    for item in report["summary_entries"]:  # type: ignore[index]
        lines.append(f"- {item['metric']}: {item['value']}")
    report_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_json, report_md


def read_ifc_report_data(source: Path) -> IfcReportData:
    entity_class: dict[str, str] = {}
    entity_args: dict[str, list[str]] = {}
    property_values: dict[str, tuple[str, str]] = {}
    pset_raw: dict[str, tuple[str, list[str]]] = {}
    qto_raw: dict[str, tuple[str, list[str]]] = {}
    pset_defs: dict[str, tuple[str, dict[str, str]]] = {}
    qto_defs: dict[str, tuple[str, dict[str, str]]] = {}
    object_values: dict[str, dict[tuple[str, str], str]] = defaultdict(dict)
    related_objects: set[str] = set()
    storey_names: dict[str, str] = {}
    object_storey: dict[str, str] = {}

    line_re = re.compile(r"^#(\d+)=([A-Z0-9_]+)\((.*)\);$")
    rel_defines: list[tuple[list[str], str]] = []
    containment: list[tuple[list[str], str]] = []
    schema = ""

    for raw in source.read_text(encoding="utf-8", errors="replace").splitlines():
        schema_match = re.search(r"FILE_SCHEMA\(\('([^']+)'\)\)", raw)
        if schema_match and not schema:
            schema = schema_match.group(1)
        m = line_re.match(raw.strip())
        if not m:
            continue
        eid, cls, body = m.groups()
        args = split_args(body)
        entity_class[eid] = cls
        if cls not in {"IFCPROPERTYSINGLEVALUE", "IFCPROPERTYSET", "IFCELEMENTQUANTITY"}:
            entity_args[eid] = args

        if cls == "IFCPROPERTYSINGLEVALUE" and len(args) >= 3:
            property_values[eid] = (unquote(args[0]), unwrap_value(args[2]))
        elif cls.startswith("IFCQUANTITY") and len(args) >= 4:
            property_values[eid] = (unquote(args[0]), unwrap_value(args[3]))
        elif cls == "IFCPROPERTYSET" and len(args) >= 5:
            pset_raw[eid] = (unquote(args[2]), refs(args[4]))
        elif cls == "IFCELEMENTQUANTITY" and len(args) >= 5:
            qto_raw[eid] = (unquote(args[2]), refs(args[4]))
        elif cls == "IFCRELDEFINESBYPROPERTIES" and len(args) >= 6:
            rel_defines.append((refs(args[4]), args[5].strip().lstrip("#")))
        elif cls == "IFCBUILDINGSTOREY" and len(args) >= 3:
            storey_names[eid] = unquote(args[2])
        elif cls == "IFCRELCONTAINEDINSPATIALSTRUCTURE" and len(args) >= 6:
            containment.append((refs(args[4]), args[5].strip().lstrip("#")))

    for eid, (group, prop_refs) in pset_raw.items():
        vals = {}
        for rid in prop_refs:
            if rid in property_values:
                name, value = property_values[rid]
                vals[name] = value
        pset_defs[eid] = (group, vals)

    for eid, (group, quantity_refs) in qto_raw.items():
        vals = {}
        for rid in quantity_refs:
            if rid in property_values:
                name, value = property_values[rid]
                vals[name] = value
        qto_defs[eid] = (group, vals)

    for object_ids, def_id in rel_defines:
        if def_id in pset_defs:
            group, vals = pset_defs[def_id]
        elif def_id in qto_defs:
            group, vals = qto_defs[def_id]
        else:
            continue
        for oid in object_ids:
            related_objects.add(oid)
            for key, value in vals.items():
                if value != "":
                    object_values[oid][(group, key)] = value

    for object_ids, storey_id in containment:
        storey = storey_names.get(storey_id, storey_id)
        for oid in object_ids:
            object_storey[oid] = storey
            related_objects.add(oid)

    return IfcReportData(
        source=source,
        schema=schema,
        entity_class=entity_class,
        entity_args=entity_args,
        pset_defs=pset_defs,
        qto_defs=qto_defs,
        rel_defines=rel_defines,
        related_objects=related_objects,
        object_storey=object_storey,
    )


def scan_parameter_groups(source: Path) -> list[tuple[str, list[tuple[str, int, int]]]]:
    data = read_ifc_report_data(source)
    stats: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for object_ids, def_id in data.rel_defines:
        if def_id in data.pset_defs:
            group, vals = data.pset_defs[def_id]
        elif def_id in data.qto_defs:
            group, vals = data.qto_defs[def_id]
        else:
            continue
        for key, value in vals.items():
            stats[group][key][1] += len(object_ids)
            if value != "":
                stats[group][key][0] += len(object_ids)

    for oid in data.related_objects:
        args = data.entity_args.get(oid, [])
        values = product_values(args)
        for key, value in values.items():
            stats["Product"][key][1] += 1
            if value != "":
                stats["Product"][key][0] += 1

    result: list[tuple[str, list[tuple[str, int, int]]]] = []
    preferred = {group: index for index, (group, _names) in enumerate(PARAM_GROUPS)}
    for group in sorted(stats, key=lambda name: (preferred.get(name, 999), name.lower())):
        params = [
            (name, counts[0], counts[1])
            for name, counts in sorted(stats[group].items(), key=lambda item: item[0].lower())
        ]
        result.append((group, params))
    return result


def build_rows(
    data: IfcReportData,
    param_groups: list[tuple[str, list[str]]],
) -> tuple[list[str], list[list[str]], list[tuple[str, str]], set[str]]:
    object_values: dict[str, dict[tuple[str, str], str]] = defaultdict(dict)
    allowed_groups = {group for group, _ in param_groups}
    allowed_params = {
        group: set(names)
        for group, names in param_groups
    }
    for object_ids, def_id in data.rel_defines:
        if def_id in data.pset_defs:
            group, vals = data.pset_defs[def_id]
        elif def_id in data.qto_defs:
            group, vals = data.qto_defs[def_id]
        else:
            continue
        if group not in allowed_groups:
            continue
        for oid in object_ids:
            data.related_objects.add(oid)
            for key, value in vals.items():
                if key in allowed_params[group] and value != "":
                    object_values[oid][(group, key)] = value

    for oid in data.related_objects:
        args = data.entity_args.get(oid, [])
        vals = product_values(args)
        if "Product" not in allowed_groups:
            continue
        for key, value in vals.items():
            if key in allowed_params.get("Product", set()) and value != "":
                object_values[oid][("Product", key)] = value

    headers = ["STEP ID", "GlobalId", "Storey", "Actual IFC Class"]
    for group, names in param_groups:
        headers.extend(f"{group}.{name}" for name in names)

    rows: list[list[str]] = []
    for oid in sorted(data.related_objects, key=lambda x: int(x)):
        cls = data.entity_class.get(oid, "")
        args = data.entity_args.get(oid, [])
        global_id = unquote(args[0]) if args else ""
        row = [f"#{oid}", global_id, data.object_storey.get(oid, ""), cls]
        vals = object_values.get(oid, {})
        for group, names in param_groups:
            row.extend(vals.get((group, name), "") for name in names)
        rows.append(row)

    class_counts = defaultdict(int)
    for row in rows:
        class_counts[row[3]] += 1
    summary = [
        ("Source IFC", data.source.name),
        ("Contract Version", EXCEL_CONTRACT_VERSION),
        ("Source Fingerprint", source_fingerprint(data.source)),
        ("IFC Schema", data.schema or "Unknown"),
        ("Export Timestamp", datetime.now(UTC).replace(microsecond=0).isoformat()),
        ("Rows exported", str(len(rows))),
        ("Columns", str(len(headers))),
        ("Unique actual IFC classes", str(len(class_counts))),
    ]
    summary.extend((f"Class {name}", str(count)) for name, count in sorted(class_counts.items()))

    editable_headers = {
        f"{group}.{name}"
        for group, names in param_groups
        for name in names
    }
    editable_headers.discard("General Attributes.IFC Class")
    return headers, rows, summary, editable_headers


def export_elements_to_xlsx(
    source: Path,
    output: Path,
    param_groups: list[tuple[str, list[str]]] | None = None,
) -> tuple[int, int]:
    data = read_ifc_report_data(source)
    if param_groups is None:
        param_groups = PARAM_GROUPS
    headers, rows, summary, editable_headers = build_rows(data, param_groups)
    write_xlsx(output, headers, rows, summary, editable_headers)
    report = _build_export_report(
        source,
        output,
        rows,
        summary,
        editable_headers,
        param_groups,
        source_schema=data.schema or "Unknown",
        source_fingerprint_value=source_fingerprint(source),
    )
    report_json, report_md = _write_export_report_files(output, report)
    return len(rows), len(headers)


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: export_ifc_elements_to_xlsx.py input.ifc output.xlsx")

    source = Path(sys.argv[1])
    output = Path(sys.argv[2])
    rows_count, columns_count = export_elements_to_xlsx(source, output)
    print(f"Created: {output}")
    print(f"rows: {rows_count}")
    print(f"columns: {columns_count}")


if __name__ == "__main__":
    main()
