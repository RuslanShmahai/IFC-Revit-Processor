from __future__ import annotations

import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha1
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
EXCEL_CONTRACT_VERSION = "ifc-manager-excel-v2"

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
TEXT_WRAPPERS = {"IFCTEXT", "IFCLABEL", "IFCIDENTIFIER"}
BOOLEAN_WRAPPERS = {"IFCBOOLEAN", "IFCLOGICAL"}


@dataclass(frozen=True)
class CellValue:
    text: str
    has_formula: bool = False


@dataclass(frozen=True)
class WorkbookMetadata:
    contract_version: str
    source_fingerprint: str
    source_schema: str
    export_timestamp: str


def source_fingerprint(path: Path) -> str:
    digest = sha1()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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


def _cell_value(cell: ET.Element, shared: list[str]) -> CellValue:
    kind = cell.attrib.get("t", "")
    has_formula = cell.find("a:f", NS) is not None
    if kind == "inlineStr":
        return CellValue("".join(node.text or "" for node in cell.iterfind(".//a:t", NS)), has_formula)
    value_node = cell.find("a:v", NS)
    raw = value_node.text if value_node is not None and value_node.text is not None else ""
    if kind == "s":
        try:
            return CellValue(shared[int(raw)], has_formula)
        except Exception:
            return CellValue("", has_formula)
    if kind == "b":
        return CellValue("TRUE" if raw == "1" else "FALSE", has_formula)
    if raw:
        return CellValue(raw, has_formula)
    return CellValue("".join(node.text or "" for node in cell.iterfind(".//a:t", NS)), has_formula)


def _sheet_rows(sheet: ET.Element, shared: list[str]) -> list[list[CellValue]]:
    rows: list[list[CellValue]] = []
    for row_el in sheet.findall(".//a:sheetData/a:row", NS):
        values: dict[int, CellValue] = {}
        for cell in row_el.findall("a:c", NS):
            idx = _col_to_index(cell.attrib.get("r", ""))
            if idx:
                values[idx] = _cell_value(cell, shared)
        if values:
            rows.append([values.get(i, CellValue("")) for i in range(1, max(values) + 1)])
    return rows


def _normalize_header(header: str) -> str:
    compact = " ".join(header.split())
    compact = re.sub(r"\s*\.\s*", ".", compact)
    return compact.casefold()


def _validate_headers(headers: list[str], sheet_name: str) -> None:
    if "STEP ID" not in headers:
        raise RuntimeError(f"Sheet '{sheet_name}' is missing STEP ID column")

    normalized: dict[str, str] = {}
    duplicates: list[str] = []
    for header in headers:
        key = _normalize_header(header)
        if key in normalized:
            duplicates.append(header)
        else:
            normalized[key] = header
    if duplicates:
        raise RuntimeError(
            f"Sheet '{sheet_name}' has duplicate headers after normalization: {', '.join(sorted(set(duplicates)))}"
        )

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


def _read_workbook_sheet_map(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    workbook = ET.fromstring(zf.read("xl/workbook.xml"))
    rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
    rel_map = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in rels.findall("{http://schemas.openxmlformats.org/package/2006/relationships}Relationship")
    }
    result: list[tuple[str, str]] = []
    for sheet in workbook.findall("a:sheets/a:sheet", NS):
        rel_id = sheet.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", "")
        target = rel_map.get(rel_id, "")
        if target:
            result.append((sheet.attrib.get("name", Path(target).stem), f"xl/{target}"))
    return result


def _summary_metadata(zf: zipfile.ZipFile, summary_sheet_path: str, shared: list[str]) -> WorkbookMetadata | None:
    sheet = ET.fromstring(zf.read(summary_sheet_path))
    rows = _sheet_rows(sheet, shared)
    metadata: dict[str, str] = {}
    for row in rows[1:]:
        if len(row) >= 2:
            metadata[row[0].text.strip()] = row[1].text.strip()
    contract_version = metadata.get("Contract Version", "")
    source_fingerprint_value = metadata.get("Source Fingerprint", "")
    source_schema = metadata.get("IFC Schema", "")
    export_timestamp = metadata.get("Export Timestamp", "")
    if not any((contract_version, source_fingerprint_value, source_schema, export_timestamp)):
        return None
    return WorkbookMetadata(
        contract_version=contract_version,
        source_fingerprint=source_fingerprint_value,
        source_schema=source_schema,
        export_timestamp=export_timestamp,
    )


def read_xlsx_workbook(path: Path) -> tuple[list[str], list[list[str]], str, WorkbookMetadata | None]:
    with zipfile.ZipFile(path) as zf:
        shared = _read_shared_strings(zf)
        sheet_names = _read_workbook_sheet_map(zf)
        checked: list[str] = []
        matches: list[tuple[str, list[str], list[list[str]]]] = []
        metadata: WorkbookMetadata | None = None
        for display_name, sheet_name in sheet_names:
            if display_name == "Summary":
                metadata = _summary_metadata(zf, sheet_name, shared)
            sheet = ET.fromstring(zf.read(sheet_name))
            rows = _sheet_rows(sheet, shared)
            if not rows:
                continue
            headers = [cell.text for cell in rows[0]]
            if "STEP ID" in headers:
                _validate_headers(headers, sheet_name)
                editable_formula_headers: set[str] = set()
                for row in rows[1:]:
                    for idx, cell in enumerate(row):
                        if idx >= len(headers):
                            continue
                        header = headers[idx]
                        if cell.has_formula and header not in READ_ONLY_HEADERS and "." in header:
                            editable_formula_headers.add(header)
                if editable_formula_headers:
                    raise RuntimeError(
                        f"Sheet '{display_name}' contains formulas in editable columns: {', '.join(sorted(editable_formula_headers))}"
                    )
                matches.append((display_name, headers, [[cell.text for cell in row] for row in rows[1:]]))
                continue
            checked.append(f"{display_name}: {', '.join(headers[:8])}")

    if len(matches) > 1:
        names = ", ".join(name for name, _headers, _rows in matches)
        raise RuntimeError(
            f"Workbook has multiple editable sheets with STEP ID. Keep exactly one import sheet. Found: {names}"
        )
    if len(matches) == 1:
        sheet_name, headers, rows = matches[0]
        return headers, rows, sheet_name, metadata

    if checked:
        details = "; ".join(checked)
        raise RuntimeError(f"XLSX is missing STEP ID column. Sheets checked: {details}")
    raise RuntimeError("XLSX contains no readable worksheets")


def read_xlsx_table(path: Path) -> tuple[list[str], list[list[str]], str]:
    headers, rows, sheet_name, _metadata = read_xlsx_workbook(path)
    return headers, rows, sheet_name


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


def _parse_single_value_wrapper(raw_value: str) -> tuple[str | None, str | None]:
    raw_value = raw_value.strip()
    match = re.match(r"^([A-Z][A-Z0-9_]*)\((.*)\)$", raw_value)
    if not match:
        return None, None
    return match.group(1), match.group(2).strip()


def _parse_boolean_token(token: str, *, logical: bool) -> str | None:
    normalized = token.strip().upper()
    if normalized in {"TRUE", ".T.", "1"}:
        return ".T."
    if normalized in {"FALSE", ".F.", "0"}:
        return ".F."
    if logical and normalized in {"UNKNOWN", ".U.", "U"}:
        return ".U."
    return None


def _numeric_wrapper_kind(wrapper: str) -> str | None:
    if wrapper.endswith("INTEGER"):
        return "integer"
    if wrapper in {
        "IFCREAL",
        "IFCNUMERICMEASURE",
        "IFCCOUNTMEASURE",
        "IFCRATIOMEASURE",
        "IFCPOSITIVERATIOMEASURE",
        "IFCNORMALISEDRATIOMEASURE",
    }:
        return "real"
    if wrapper.endswith("MEASURE"):
        return "real"
    return None


def _parse_numeric_token(token: str, *, integer_only: bool) -> str | None:
    normalized = token.strip().replace(",", ".")
    if integer_only:
        if not re.fullmatch(r"[+-]?\d+", normalized):
            return None
        return str(int(normalized))
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?", normalized):
        return None
    return normalized


def _rewrite_single_value_field(existing_field: str, token: str) -> tuple[str | None, str | None]:
    if token == CLEAR_TOKEN:
        return "$", None
    wrapper, _inner = _parse_single_value_wrapper(existing_field)
    if wrapper is None:
        if existing_field.strip() == "$":
            return f"IFCTEXT('{encode_ifc(token)}')", None
        if len(existing_field.strip()) >= 2 and existing_field.strip()[0] == "'" and existing_field.strip()[-1] == "'":
            return f"'{encode_ifc(token)}'", None
        return None, "unsupported existing IFC value type"
    if wrapper in TEXT_WRAPPERS:
        return f"{wrapper}('{encode_ifc(token)}')", None
    if wrapper in BOOLEAN_WRAPPERS:
        parsed = _parse_boolean_token(token, logical=wrapper == "IFCLOGICAL")
        if parsed is None:
            allowed = "TRUE/FALSE" if wrapper == "IFCBOOLEAN" else "TRUE/FALSE/UNKNOWN"
            return None, f"expected {allowed} for {wrapper}"
        return f"{wrapper}({parsed})", None
    numeric_kind = _numeric_wrapper_kind(wrapper)
    if numeric_kind is not None:
        parsed = _parse_numeric_token(token, integer_only=numeric_kind == "integer")
        if parsed is None:
            expected = "integer" if numeric_kind == "integer" else "number"
            return None, f"expected {expected} for {wrapper}"
        return f"{wrapper}({parsed})", None
    return None, f"unsupported existing IFC wrapper {wrapper}"


def _set_single_value(proc: IfcProcessor, pset_id: int, prop_name: str, value: str) -> tuple[bool, str | None]:
    token = value.strip()
    if token == "":
        return False, None
    prop_refs = proc.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
    for prop_id in prop_refs:
        if proc.prop_name(prop_id) == prop_name:
            parts = split_args(proc.raw_args[prop_id])
            while len(parts) < 3:
                parts.append("$")
            new_value, warning = _rewrite_single_value_field(parts[2], token)
            if new_value is None:
                return False, warning
            proc.modify(prop_id, set_value_field(proc.raw_args[prop_id], new_value))
            return True, None
    if token == CLEAR_TOKEN:
        return False, None
    new_id = proc.add(
        "IFCPROPERTYSINGLEVALUE",
        f"'{encode_ifc(prop_name)}',$,IFCTEXT('{encode_ifc(value)}'),$",
    )
    prop_refs.append(new_id)
    proc.modify(pset_id, rewrite_last_list(proc.raw_args[pset_id], prop_refs))
    return True, None


def _set_quantity_value(proc: IfcProcessor, pset_id: int, prop_name: str, value: str) -> tuple[bool, str | None]:
    token = value.strip()
    if token == "":
        return False, None
    if token == CLEAR_TOKEN:
        token = "$"
    else:
        parsed = _parse_numeric_token(token, integer_only=False)
        if parsed is None:
            return False, "expected a numeric quantity value"
        token = parsed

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
                updated, warning = _set_single_value(proc, pset_id, prop_name, token if token != "$" else CLEAR_TOKEN)
                return updated, warning
            return True, None
    if token == "$":
        return False, None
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
        "output_status": stats.get("output_status", "unknown"),
        "sheet_used": stats.get("sheet_used", ""),
        "source_schema": stats.get("source_schema", ""),
        "source_fingerprint": stats.get("source_fingerprint", ""),
        "contract_version": stats.get("contract_version", ""),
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
        "duplicate_step_id_rows": stats.get("duplicate_step_id_rows", 0),
        "duplicate_headers": stats.get("duplicate_headers", 0),
        "formula_cells_rejected": stats.get("formula_cells_rejected", 0),
        "identity_conflicts": stats.get("identity_conflicts", 0),
        "warnings": stats.get("warnings", []),
        "preflight_errors": stats.get("preflight_errors", []),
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
        f"- Output status: {report['output_status']}",
        f"- Sheet used: {report['sheet_used']}",
        f"- Source schema: {report['source_schema']}",
        f"- Source fingerprint: {report['source_fingerprint']}",
        f"- Contract version: {report['contract_version']}",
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
        "duplicate_step_id_rows",
        "duplicate_headers",
        "formula_cells_rejected",
        "identity_conflicts",
    ):
        lines.append(f"- {key}: {report[key]}")
    warnings = report.get("warnings", [])
    if isinstance(warnings, list) and warnings:
        lines.extend(["", "## Warnings"])
        for warning in warnings:
            lines.append(f"- {warning}")
    errors = report.get("preflight_errors", [])
    if isinstance(errors, list) and errors:
        lines.extend(["", "## Preflight Errors"])
        for error in errors:
            lines.append(f"- {error}")
    report_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_json, report_md


def _report_failure(
    source_ifc: Path,
    xlsx_path: Path,
    output_ifc: Path,
    message: str,
    *,
    metadata: WorkbookMetadata | None,
    stats: dict[str, object] | None = None,
    create_missing_psets: bool = False,
) -> tuple[Path, Path]:
    payload = dict(stats or {})
    payload.setdefault("output_status", "not_written")
    payload.setdefault("sheet_used", "")
    payload.setdefault("source_schema", metadata.source_schema if metadata is not None else "")
    payload.setdefault("source_fingerprint", metadata.source_fingerprint if metadata is not None else "")
    payload.setdefault("contract_version", metadata.contract_version if metadata is not None else "")
    errors = list(payload.get("preflight_errors", []))
    errors.append(message)
    payload["preflight_errors"] = errors
    payload.setdefault("warnings", [])
    report = _build_import_report(
        source_ifc,
        xlsx_path,
        output_ifc,
        payload,
        create_missing_psets=create_missing_psets,
    )
    return _write_import_report_files(output_ifc, report)


def _object_global_id(proc: IfcProcessor, eid: int) -> str:
    parts = split_args(proc.raw_args[eid])
    return parts[0].strip().strip("'") if parts else ""


def import_elements_from_xlsx(
    source_ifc: Path,
    xlsx_path: Path,
    output_ifc: Path,
    *,
    create_missing_psets: bool = False,
) -> dict[str, object]:
    headers, rows, sheet_name, metadata = read_xlsx_workbook(xlsx_path)
    header_map = {name: idx for idx, name in enumerate(headers)}

    duplicate_headers = 0
    formula_cells_rejected = 0
    warnings: list[str] = []
    preflight_errors: list[str] = []

    if metadata is None:
        message = (
            "Workbook is missing required export metadata. Re-export from IFC Manager before importing changes."
        )
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            message,
            metadata=None,
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(f"{message} Report: {report_md}")
    if metadata.contract_version != EXCEL_CONTRACT_VERSION:
        message = (
            f"Workbook contract version '{metadata.contract_version or 'missing'}' is not supported. "
            f"Expected {EXCEL_CONTRACT_VERSION}."
        )
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            message,
            metadata=metadata,
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(f"{message} Report: {report_md}")
    current_fingerprint = source_fingerprint(source_ifc)
    if metadata.source_fingerprint != current_fingerprint:
        message = (
            "Workbook does not belong to the current IFC file version. Re-export the workbook from the current IFC before importing."
        )
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            message,
            metadata=metadata,
            stats={
                "sheet_used": sheet_name,
                "source_schema": metadata.source_schema,
                "source_fingerprint": metadata.source_fingerprint,
                "contract_version": metadata.contract_version,
            },
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(f"{message} Report: {report_md}")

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
    duplicate_step_id_rows = 0
    identity_conflicts = 0

    seen_step_ids: set[str] = set()
    for row in rows:
        if "STEP ID" not in header_map or header_map["STEP ID"] >= len(row):
            continue
        step_id = row[header_map["STEP ID"]].strip()
        if not step_id:
            continue
        if step_id in seen_step_ids:
            duplicate_step_id_rows += 1
        else:
            seen_step_ids.add(step_id)
    if duplicate_step_id_rows:
        message = "Workbook contains duplicate STEP ID rows. Fix duplicates before importing."
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            message,
            metadata=metadata,
            stats={
                "sheet_used": sheet_name,
                "source_schema": metadata.source_schema,
                "source_fingerprint": metadata.source_fingerprint,
                "contract_version": metadata.contract_version,
                "duplicate_step_id_rows": duplicate_step_id_rows,
            },
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(f"{message} Report: {report_md}")

    conflicts: list[str] = []
    for row in rows:
        step_id = row[header_map["STEP ID"]].strip()
        if not step_id:
            continue
        try:
            eid = int(step_id.lstrip("#"))
        except ValueError:
            continue
        if eid not in proc.types or eid in proc.deleted:
            continue
        if "GlobalId" in header_map and header_map["GlobalId"] < len(row):
            workbook_global_id = row[header_map["GlobalId"]].strip()
            if workbook_global_id and workbook_global_id != _object_global_id(proc, eid):
                conflicts.append(f"{step_id}: GlobalId mismatch")
        if "Actual IFC Class" in header_map and header_map["Actual IFC Class"] < len(row):
            workbook_class = row[header_map["Actual IFC Class"]].strip()
            if workbook_class and workbook_class != proc.types[eid]:
                conflicts.append(f"{step_id}: IFC class mismatch")
    if conflicts:
        identity_conflicts = len(conflicts)
        message = (
            "Workbook row identity does not match the current IFC. Re-export the workbook from the current IFC before importing."
        )
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            message,
            metadata=metadata,
            stats={
                "sheet_used": sheet_name,
                "source_schema": metadata.source_schema,
                "source_fingerprint": metadata.source_fingerprint,
                "contract_version": metadata.contract_version,
                "identity_conflicts": identity_conflicts,
                "preflight_errors": conflicts,
            },
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(f"{message} Report: {report_md}")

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
                    field_changed, warning = _set_quantity_value(proc, pset_id, prop, value)
                else:
                    field_changed, warning = _set_single_value(proc, pset_id, prop, value)
                if field_changed:
                    row_changed = True
                    values_updated += 1
                elif warning:
                    values_skipped += 1
                    warnings.append(f"{step_id} {group}.{prop}: {warning}")
                elif token == CLEAR_TOKEN:
                    values_skipped += 1

        if row_changed:
            rows_updated += 1

    output_ifc.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path_str = tempfile.mkstemp(
        prefix=f"{output_ifc.stem}.",
        suffix=".tmp.ifc",
        dir=str(output_ifc.parent),
    )
    os.close(fd)
    temp_output = Path(temp_path_str)
    try:
        proc.write(temp_output)
        if temp_output.exists():
            IfcProcessor(temp_output)
        os.replace(temp_output, output_ifc)
        output_status = "written"
    except Exception as exc:
        if temp_output.exists():
            temp_output.unlink(missing_ok=True)
        report_json, report_md = _report_failure(
            source_ifc,
            xlsx_path,
            output_ifc,
            f"Import failed before final output was safely written: {exc}",
            metadata=metadata,
            stats={
                "sheet_used": sheet_name,
                "source_schema": metadata.source_schema,
                "source_fingerprint": metadata.source_fingerprint,
                "contract_version": metadata.contract_version,
                "rows_read": rows_read,
                "rows_updated": rows_updated,
                "rows_skipped": rows_read - rows_updated,
                "values_updated": values_updated,
                "values_skipped": values_skipped,
                "clear_operations": clear_operations,
                "unknown_step_ids": unknown_step_ids,
                "read_only_cells_skipped": read_only_cells_skipped,
                "groups_created": missing_group_created,
                "groups_skipped_missing": missing_group_skipped,
                "warnings": warnings,
                "duplicate_headers": duplicate_headers,
                "formula_cells_rejected": formula_cells_rejected,
                "identity_conflicts": identity_conflicts,
                "duplicate_step_id_rows": duplicate_step_id_rows,
            },
            create_missing_psets=create_missing_psets,
        )
        raise RuntimeError(
            f"Import failed before final output was safely written. Report: {report_md}"
        ) from exc
    stats = {
        "rows_read": rows_read,
        "sheet_used": sheet_name,
        "output_status": output_status,
        "source_schema": metadata.source_schema,
        "source_fingerprint": metadata.source_fingerprint,
        "contract_version": metadata.contract_version,
        "rows_updated": rows_updated,
        "rows_skipped": rows_read - rows_updated,
        "values_updated": values_updated,
        "values_skipped": values_skipped,
        "clear_operations": clear_operations,
        "unknown_step_ids": unknown_step_ids,
        "read_only_cells_skipped": read_only_cells_skipped,
        "groups_created": missing_group_created,
        "groups_skipped_missing": missing_group_skipped,
        "duplicate_step_id_rows": duplicate_step_id_rows,
        "duplicate_headers": duplicate_headers,
        "formula_cells_rejected": formula_cells_rejected,
        "identity_conflicts": identity_conflicts,
        "warnings": warnings,
        "preflight_errors": preflight_errors,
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
