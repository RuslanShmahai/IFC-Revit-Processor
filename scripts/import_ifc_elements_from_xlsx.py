from __future__ import annotations

import json
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from process_ifc import (
    IfcProcessor,
    encode_ifc,
    rewrite_last_list,
    set_value_field,
    split_args,
)


NS = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
CLEAR_TOKEN = "<CLEAR>"

READ_ONLY_HEADERS = {"STEP ID", "GlobalId", "Storey", "Actual IFC Class", "General Attributes.IFC Class"}

PSET_GROUPS = {
    "General Attributes",
    "Pset_Common",
    "Qto_BaseQuantities",
    "Manufacturer Information Properties",
    "IfcMaterial",
}

PRODUCT_FIELD_INDEX = {
    "Product Name": 2,
    "Description": 3,
    "Object Type": 4,
    "Tag": 7,
}

IMPORTABLE_GROUPS = PSET_GROUPS | {"Product"}


def _col_to_index(cell_ref: str) -> int:
    match = re.match(r"([A-Z]+)", cell_ref)
    if not match:
        return 0
    value = 0
    for ch in match.group(1):
        value = value * 26 + (ord(ch) - 64)
    return value


def _read_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        data = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(data)
    values: list[str] = []
    for si in root.findall("a:si", NS):
        parts = [node.text or "" for node in si.iterfind(".//a:t", NS)]
        values.append("".join(parts))
    return values


def _cell_text(cell: ET.Element, shared: list[str]) -> str:
    kind = cell.attrib.get("t", "")
    if kind == "inlineStr":
        return "".join(node.text or "" for node in cell.iterfind(".//a:t", NS))
    value_node = cell.find("a:v", NS)
    raw = value_node.text if value_node is not None and value_node.text is not None else ""
    if kind == "s":
        try:
            return shared[int(raw)]
        except Exception:
            return ""
    if kind == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if raw:
        return raw
    return "".join(node.text or "" for node in cell.iterfind(".//a:t", NS))


def _sheet_rows(sheet: ET.Element, shared: list[str]) -> list[list[str]]:
    rows: list[list[str]] = []
    for row_el in sheet.findall(".//a:sheetData/a:row", NS):
        values: dict[int, str] = {}
        for cell in row_el.findall("a:c", NS):
            idx = _col_to_index(cell.attrib.get("r", ""))
            if idx:
                values[idx] = _cell_text(cell, shared)
        if values:
            rows.append([values.get(i, "") for i in range(1, max(values) + 1)])
    return rows


def _validate_headers(headers: list[str], sheet_name: str) -> None:
    if "STEP ID" not in headers:
        raise RuntimeError(f"Sheet '{sheet_name}' is missing STEP ID column")

    importable = []
    for header in headers:
        if header in READ_ONLY_HEADERS or "." not in header:
            continue
        group, prop = header.split(".", 1)
        if group in IMPORTABLE_GROUPS and prop.strip():
            importable.append(header)

    if not importable:
        raise RuntimeError(
            f"Sheet '{sheet_name}' has STEP ID but no editable columns for import"
        )


def read_xlsx_table(path: Path) -> tuple[list[str], list[list[str]], str]:
    with zipfile.ZipFile(path) as zf:
        shared = _read_shared_strings(zf)
        sheet_names = sorted(
            name for name in zf.namelist()
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
        )
        checked: list[str] = []
        for sheet_name in sheet_names:
            sheet = ET.fromstring(zf.read(sheet_name))
            rows = _sheet_rows(sheet, shared)
            if not rows:
                continue
            headers = rows[0]
            if "STEP ID" in headers:
                _validate_headers(headers, sheet_name)
                return headers, rows[1:], Path(sheet_name).stem
            checked.append(f"{Path(sheet_name).stem}: {', '.join(headers[:8])}")

    if checked:
        details = "; ".join(checked)
        raise RuntimeError(f"XLSX is missing STEP ID column. Sheets checked: {details}")
    raise RuntimeError("XLSX contains no readable worksheets")


def _find_related_psets(proc: IfcProcessor) -> dict[int, dict[str, int]]:
    related = proc._pset_related_objects()
    object_to_psets: dict[int, dict[str, int]] = defaultdict(dict)
    for pset_id, objects in related.items():
        name = proc.pset_name(pset_id)
        for obj in objects:
            object_to_psets[obj][name] = pset_id
    return object_to_psets


def _first_owner_history_id(proc: IfcProcessor) -> int:
    for eid in proc._by_type.get("IFCOWNERHISTORY", []):
        if eid not in proc.deleted:
            return eid
    return 18


def _make_guid(proc: IfcProcessor) -> str:
    if hasattr(proc, "_make_guid"):
        return proc._make_guid(proc.max_id + 1)  # type: ignore[attr-defined]
    seed = proc.max_id + 1
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = seed + 0x123456789ABCDEF
    result = []
    for _ in range(22):
        result.append(chars[n & 0x3F])
        n >>= 6
    return "".join(result)


def _set_single_value(proc: IfcProcessor, pset_id: int, prop_name: str, value: str) -> bool:
    token = value.strip()
    if token == "":
        return False
    prop_refs = proc.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
    for prop_id in prop_refs:
        if proc.prop_name(prop_id) == prop_name:
            if token == CLEAR_TOKEN:
                proc.modify(prop_id, set_value_field(proc.raw_args[prop_id], "$"))
            else:
                proc.modify(prop_id, set_value_field(proc.raw_args[prop_id], f"IFCTEXT('{encode_ifc(value)}')"))
            return True
    if token == CLEAR_TOKEN:
        return False
    new_id = proc.add(
        "IFCPROPERTYSINGLEVALUE",
        f"'{encode_ifc(prop_name)}',$,IFCTEXT('{encode_ifc(value)}'),$",
    )
    prop_refs.append(new_id)
    proc.modify(pset_id, rewrite_last_list(proc.raw_args[pset_id], prop_refs))
    return True


def _set_quantity_value(proc: IfcProcessor, pset_id: int, prop_name: str, value: str) -> bool:
    token = value.strip()
    if token == "":
        return False
    if token == CLEAR_TOKEN:
        token = "$"
    else:
        m = re.match(r"^[+-]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?", token)
        if not m:
            return False
        token = m.group(0).replace(",", ".")

    for accepted_prefix in ("IFCQUANTITY", "IFCPROPERTYSINGLEVALUE"):
        prop_refs = proc.prop_refs_of(pset_id, accepted_prefix)
        for prop_id in prop_refs:
            if proc.prop_name(prop_id) != prop_name:
                continue
            if accepted_prefix == "IFCQUANTITY":
                parts = split_args(proc.raw_args[prop_id])
                while len(parts) < 4:
                    parts.append("$")
                parts[3] = token
                proc.modify(prop_id, ",".join(parts))
            else:
                proc.modify(
                    prop_id,
                    set_value_field(
                        proc.raw_args[prop_id],
                        f"IFCTEXT('{encode_ifc(token)}')" if token != "$" else "$",
                    ),
                )
            return True
    if token == "$":
        return False
    return _set_single_value(proc, pset_id, prop_name, token)


def _create_property_set(
    proc: IfcProcessor,
    object_eid: int,
    group_name: str,
    prop_specs: list[tuple[str, str]],
) -> int | None:
    clean_specs = [(name, value) for name, value in prop_specs if value.strip() not in {"", CLEAR_TOKEN}]
    if not clean_specs:
        return None

    prop_ids: list[int] = []
    for prop_name, value in clean_specs:
        prop_ids.append(
            proc.add(
                "IFCPROPERTYSINGLEVALUE",
                f"'{encode_ifc(prop_name)}',$,IFCTEXT('{encode_ifc(value)}'),$",
            )
        )

    owner_id = _first_owner_history_id(proc)
    pset_id = proc.add(
        "IFCPROPERTYSET",
        f"'{_make_guid(proc)}',#{owner_id},'{encode_ifc(group_name)}',$,({','.join(f'#{pid}' for pid in prop_ids)})",
    )
    proc.add(
        "IFCRELDEFINESBYPROPERTIES",
        f"'{_make_guid(proc)}',#{owner_id},$,$,(#{object_eid}),#{pset_id}",
    )
    return pset_id


def _set_product_field(proc: IfcProcessor, eid: int, field_name: str, value: str) -> bool:
    idx = PRODUCT_FIELD_INDEX.get(field_name)
    if idx is None:
        return False
    token = value.strip()
    if token == "":
        return False
    parts = split_args(proc.raw_args[eid])
    while len(parts) <= idx:
        parts.append("$")
    if token == CLEAR_TOKEN:
        parts[idx] = "$"
    else:
        parts[idx] = f"'{encode_ifc(value)}'"
    proc.modify(eid, ",".join(parts))
    return True


def _report_paths(output_ifc: Path) -> tuple[Path, Path]:
    base = output_ifc.with_name(f"{output_ifc.stem}_import_report")
    return base.with_suffix(".json"), base.with_suffix(".md")


def _build_import_report(
    source_ifc: Path,
    xlsx_path: Path,
    output_ifc: Path,
    stats: dict[str, object],
    *,
    create_missing_psets: bool,
) -> dict[str, object]:
    report: dict[str, object] = {
        "source_ifc": str(source_ifc),
        "xlsx_path": str(xlsx_path),
        "output_ifc": str(output_ifc),
        "sheet_used": stats.get("sheet_used", ""),
        "rows_read": stats.get("rows_read", 0),
        "rows_updated": stats.get("rows_updated", 0),
        "rows_skipped": stats.get("rows_skipped", 0),
        "values_updated": stats.get("values_updated", 0),
        "values_skipped": stats.get("values_skipped", 0),
        "clear_operations": stats.get("clear_operations", 0),
        "unknown_step_ids": stats.get("unknown_step_ids", 0),
        "read_only_cells_skipped": stats.get("read_only_cells_skipped", 0),
        "groups_created": stats.get("groups_created", 0),
        "groups_skipped_missing": stats.get("groups_skipped_missing", 0),
        "create_missing_psets": create_missing_psets,
    }
    return report


def _write_import_report_files(output_ifc: Path, report: dict[str, object]) -> tuple[Path, Path]:
    report_json, report_md = _report_paths(output_ifc)
    report_json.write_text(
        json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# Excel Import Report",
        "",
        f"- Source IFC: {report['source_ifc']}",
        f"- Input XLSX: {report['xlsx_path']}",
        f"- Output IFC: {report['output_ifc']}",
        f"- Sheet used: {report['sheet_used']}",
        f"- create_missing_psets: {report['create_missing_psets']}",
        "",
        "## Stats",
    ]
    for key in (
        "rows_read",
        "rows_updated",
        "rows_skipped",
        "values_updated",
        "values_skipped",
        "clear_operations",
        "unknown_step_ids",
        "read_only_cells_skipped",
        "groups_created",
        "groups_skipped_missing",
    ):
        lines.append(f"- {key}: {report[key]}")
    report_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_json, report_md


def import_elements_from_xlsx(
    source_ifc: Path,
    xlsx_path: Path,
    output_ifc: Path,
    *,
    create_missing_psets: bool = False,
) -> dict[str, object]:
    headers, rows, sheet_name = read_xlsx_table(xlsx_path)
    header_map = {name: idx for idx, name in enumerate(headers)}

    proc = IfcProcessor(source_ifc)
    object_to_psets = _find_related_psets(proc)

    rows_read = len(rows)
    rows_updated = 0
    values_updated = 0
    values_skipped = 0
    read_only_cells_skipped = 0
    unknown_step_ids = 0
    missing_group_created = 0
    missing_group_skipped = 0
    clear_operations = 0

    for row in rows:
        step_id = row[header_map["STEP ID"]].strip()
        if not step_id:
            continue
        try:
            eid = int(step_id.lstrip("#"))
        except ValueError:
            values_skipped += 1
            unknown_step_ids += 1
            continue
        if eid not in proc.types or eid in proc.deleted:
            values_skipped += 1
            unknown_step_ids += 1
            continue

        row_changed = False
        grouped_values: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for header, idx in header_map.items():
            if header in READ_ONLY_HEADERS:
                read_only_cells_skipped += 1
                continue
            if idx >= len(row):
                continue
            value = row[idx]
            if "." not in header:
                continue
            group, prop = header.split(".", 1)
            grouped_values[group].append((prop, value))

        existing_groups = object_to_psets.get(eid, {})

        for group, group_values in grouped_values.items():
            if group == "Product":
                for prop, value in group_values:
                    if value.strip() == CLEAR_TOKEN:
                        clear_operations += 1
                    elif value.strip() == "":
                        values_skipped += 1
                        continue
                    field_changed = _set_product_field(proc, eid, prop, value)
                    if field_changed:
                        row_changed = True
                        values_updated += 1
                continue

            if group not in PSET_GROUPS:
                continue

            pset_id = existing_groups.get(group)
            if pset_id is None:
                if not create_missing_psets:
                    missing_group_skipped += 1
                    values_skipped += sum(1 for _prop, value in group_values if value.strip() != "")
                    continue
                pset_id = _create_property_set(proc, eid, group, group_values)
                if pset_id is None:
                    continue
                existing_groups[group] = pset_id
                row_changed = True
                created_values = sum(1 for _prop, value in group_values if value.strip() not in {"", CLEAR_TOKEN})
                values_updated += created_values
                clear_operations += sum(1 for _prop, value in group_values if value.strip() == CLEAR_TOKEN)
                missing_group_created += 1
                continue

            for prop, value in group_values:
                token = value.strip()
                if token == "":
                    values_skipped += 1
                    continue
                if token == CLEAR_TOKEN:
                    clear_operations += 1
                if group == "Qto_BaseQuantities":
                    field_changed = _set_quantity_value(proc, pset_id, prop, value)
                else:
                    field_changed = _set_single_value(proc, pset_id, prop, value)
                if field_changed:
                    row_changed = True
                    values_updated += 1
                elif token == CLEAR_TOKEN:
                    values_skipped += 1

        if row_changed:
            rows_updated += 1

    output_ifc.parent.mkdir(parents=True, exist_ok=True)
    proc.write(output_ifc)
    stats = {
        "rows_read": rows_read,
        "sheet_used": sheet_name,
        "rows_updated": rows_updated,
        "rows_skipped": rows_read - rows_updated,
        "values_updated": values_updated,
        "values_skipped": values_skipped,
        "clear_operations": clear_operations,
        "unknown_step_ids": unknown_step_ids,
        "read_only_cells_skipped": read_only_cells_skipped,
        "groups_created": missing_group_created,
        "groups_skipped_missing": missing_group_skipped,
        "create_missing_psets": create_missing_psets,
    }
    report = _build_import_report(
        source_ifc,
        xlsx_path,
        output_ifc,
        stats,
        create_missing_psets=create_missing_psets,
    )
    report_json, report_md = _write_import_report_files(output_ifc, report)
    stats["report_json"] = str(report_json)
    stats["report_md"] = str(report_md)
    return stats


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 4:
        raise SystemExit("Usage: import_ifc_elements_from_xlsx.py input.ifc input.xlsx output.ifc")

    src = Path(sys.argv[1])
    xlsx = Path(sys.argv[2])
    out = Path(sys.argv[3])
    stats = import_elements_from_xlsx(src, xlsx, out)
    print(f"Created: {out}")
    for key, value in stats.items():
        print(f"{key}: {value}")
