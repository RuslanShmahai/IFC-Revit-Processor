from __future__ import annotations

import argparse
import re
from pathlib import Path


ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE = re.compile(r"#(\d+)")
STRING_RE = re.compile(r"'((?:[^']|'')*)'")

HALFEN_URL = (
    "https://downloads.halfen.com/catalogues/de/media/catalogues/fixingsystems/"
    "PB_Halfen_Cast-in_Channels_B_2025-01-EN.pdf"
)

CATALOG = {
    "HKZ - GU 50/30 - 300": {
        "ProductName": "HKZ - GU 50/30",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HKZ - GU 50/30 - 300 - A4",
    },
    "HST3 M12x95 20/-": {
        "ProductName": "HST3 M12x95 20",
        "Manufacturer": "Hilti",
        "ReferenceLink": "www.hilti.de/r3987939",
        "Description": "HST3 M12x95 20",
    },
    r"HST3 M12\X2\0445\X0\95 20/-": {
        "ProductName": "HST3 M12x95 20",
        "Manufacturer": "Hilti",
        "ReferenceLink": "www.hilti.de/r3987939",
        "Description": "HST3 M12x95 20",
    },
    "HTA-CE 50/30P-FV-150-KF": {
        "ProductName": "HTA-CE 50/30",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HTA-CE 50/30P-FV-150-KF",
    },
    "HZA29/20-FV-150-KF": {
        "ProductName": "HZA 29/20",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HZA29/20-FV-150-KF",
    },
    "HZA29_20-FV-150-Vf_X90Y0": {
        "ProductName": "HZA29_20-FV-150-Vf",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HZA29/20-FV-150-KF",
    },
    "HZA29_20-FV-150-Vf_X90Y0 ": {
        "ProductName": "HZA29_20-FV-150-Vf",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HZA29/20-FV-150-KF",
    },
    "HALFEN": {
        "ProductName": "HZS 29/20",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "HZS 29/20-FV-150-KF",
    },
    "I-Washer (14%) M16": {
        "ProductName": "I-Washer DIN 435 17.5 (M16)",
        "Manufacturer": "Fabory",
        "ReferenceLink": "https://www.fabory.com/en-GB/p/38540160001",
        "Description": "I-Washer DIN 435 17.5 (M16)",
    },
    "I-Washer (1.4%) M16": {
        "ProductName": "I-Washer DIN 435 17.5 (M16)",
        "Manufacturer": "Fabory",
        "ReferenceLink": "https://www.fabory.com/en-GB/p/38540160001",
        "Description": "I-Washer DIN 435 17.5 (M16)",
    },
    "Isokorb XT type Z-EI120-X120-H190-L100-5.2": {
        "ProductName": "Isokorb XT type Z",
        "Manufacturer": "Schock",
        "ReferenceLink": "https://www.schoeck.com/en/isokorb-xt-k",
        "Description": "Isokorb XT type Z-EI120-X120-H190-L100-5.2",
    },
    r"Isokorb\X\AE XT type Z-EI120-X120-H190-L100-5.2": {
        "ProductName": "Isokorb XT type Z",
        "Manufacturer": "Schock",
        "ReferenceLink": "https://www.schoeck.com/en/isokorb-xt-k",
        "Description": "Isokorb XT type Z-EI120-X120-H190-L100-5.2",
    },
    "MU M12 GV DIN EN ISO 4032": {
        "ProductName": "MU M12",
        "Manufacturer": "Halfen",
        "ReferenceLink": HALFEN_URL,
        "Description": "MU M12 GV DIN EN ISO 4032",
    },
    "XT Typ K-M3-V2-REI120-CV35-X120-H190-6.0 L=500": {
        "ProductName": "Isokorb XT type K",
        "Manufacturer": "Schock",
        "ReferenceLink": "https://www.schoeck.com/en/isokorb-xt-k",
        "Description": "Isokorb XT Typ K-M3-V2-REI120-CV35-X120-H190-6.0 L=500",
    },
    "XT Typ K-M3-V2-REI120-CV35-X120-H190-6.0 L=1000": {
        "ProductName": "Isokorb XT type K",
        "Manufacturer": "Schock",
        "ReferenceLink": "https://www.schoeck.com/en/isokorb-xt-k",
        "Description": "Isokorb XT Typ K-M3-V2-REI120-CV35-X120-H190-6.0 L=1000",
    },
}


PROPERTY_ORDER = ["Manufacturer", "ProductName", "ReferenceLink", "Description", "Article"]


def strings(args: str) -> list[str]:
    return STRING_RE.findall(args)


def escape(value: str) -> str:
    return value.replace("'", "''")


def label_for(entity_type: str, args: str) -> str | None:
    ss = strings(args)
    if entity_type == "IFCPROPERTYSET" and len(ss) >= 2:
        return ss[1]
    if entity_type == "IFCPROPERTYSINGLEVALUE" and ss:
        return ss[0]
    if ss:
        return ss[0]
    return None


def product_name_for(entity_type: str, args: str) -> str | None:
    ss = strings(args)
    if entity_type in {
        "IFCPROPERTYSET",
        "IFCPROPERTYSINGLEVALUE",
        "IFCRELDEFINESBYPROPERTIES",
    }:
        return None
    if len(ss) >= 2:
        return ss[1]
    return None


def rewrite_pset_args(args: str, prop_refs: list[int]) -> str:
    start = args.rfind("(")
    end = args.rfind(")")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"Could not locate property list in: {args}")
    return args[:start] + "(" + ",".join(f"#{ref}" for ref in prop_refs) + ")" + args[end + 1 :]


def apply_mapping(source: Path, output: Path) -> dict[str, int]:
    lines = source.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    types: dict[int, str] = {}
    args_by_id: dict[int, str] = {}
    refs_by_id: dict[int, list[int]] = {}
    labels: dict[int, str] = {}
    product_names: dict[int, str] = {}
    line_by_id: dict[int, int] = {}
    max_id = 0

    for index, line in enumerate(lines):
        match = ENTITY_RE.match(line.strip())
        if not match:
            continue
        eid = int(match.group(1))
        typ = match.group(2)
        args = match.group(3)
        max_id = max(max_id, eid)
        types[eid] = typ
        args_by_id[eid] = args
        refs_by_id[eid] = [int(ref) for ref in REF_RE.findall(args)]
        line_by_id[eid] = index
        label = label_for(typ, args)
        if label is not None:
            labels[eid] = label
        product_name = product_name_for(typ, args)
        if product_name:
            product_names[eid] = product_name

    pset_related_objects: dict[int, list[int]] = {}
    for eid, typ in types.items():
        if typ != "IFCRELDEFINESBYPROPERTIES":
            continue
        refs = refs_by_id[eid]
        if refs:
            pset_related_objects.setdefault(refs[-1], []).extend(refs[1:-1])

    next_id = max_id + 1
    new_lines: list[str] = []
    updated_psets = 0
    matched_objects = 0
    matched_by_key: dict[str, int] = {key: 0 for key in CATALOG}

    for pset_id, typ in types.items():
        if typ != "IFCPROPERTYSET" or labels.get(pset_id) != "Manufacturer Information Properties":
            continue

        related = pset_related_objects.get(pset_id, [])
        match_key = None
        for obj_id in related:
            name = product_names.get(obj_id, "")
            if name in CATALOG:
                match_key = name
                break

        if match_key is None:
            continue

        matched_objects += len(related)
        matched_by_key[match_key] += len(related)
        catalog_values = CATALOG[match_key]

        old_props = [
            ref
            for ref in refs_by_id[pset_id]
            if types.get(ref) == "IFCPROPERTYSINGLEVALUE"
        ]
        prop_by_name = {labels.get(ref): ref for ref in old_props if labels.get(ref)}

        ordered_refs: list[int] = []
        for prop_name in PROPERTY_ORDER:
            value = catalog_values.get(prop_name, "")
            if prop_name in prop_by_name:
                prop_id = prop_by_name[prop_name]
                lines[line_by_id[prop_id]] = (
                    f"#{prop_id}=IFCPROPERTYSINGLEVALUE('{prop_name}',$,"
                    f"IFCTEXT('{escape(value)}'),$);\n"
                )
                ordered_refs.append(prop_id)
            else:
                prop_id = next_id
                next_id += 1
                new_lines.append(
                    f"#{prop_id}=IFCPROPERTYSINGLEVALUE('{prop_name}',$,"
                    f"IFCTEXT('{escape(value)}'),$);\n"
                )
                ordered_refs.append(prop_id)

        new_args = rewrite_pset_args(args_by_id[pset_id], ordered_refs)
        lines[line_by_id[pset_id]] = f"#{pset_id}=IFCPROPERTYSET({new_args});\n"
        updated_psets += 1

    endsec_indexes = [index for index, line in enumerate(lines) if line.strip() == "ENDSEC;"]
    insert_at = endsec_indexes[-1] if endsec_indexes else len(lines)
    lines[insert_at:insert_at] = new_lines
    output.write_text("".join(lines), encoding="utf-8", newline="")

    return {
        "updated_manufacturer_info_psets": updated_psets,
        "matched_related_objects": matched_objects,
        **{f"matched_{key}": count for key, count in matched_by_key.items() if count},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply manufacturer catalog mapping.")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stats = apply_mapping(args.source.resolve(), args.output.resolve())
    print(f"Created: {args.output.resolve()}")
    for key, value in stats.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
