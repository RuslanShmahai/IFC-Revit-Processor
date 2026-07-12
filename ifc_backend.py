from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

from process_ifc import IfcProcessor, NON_ELEMENT, decoded_strings


SPATIAL_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}


def _type_label(entity_type: str) -> str:
    if entity_type == "IFCBUILDINGSTOREY":
        return "Storey"
    label = entity_type.removeprefix("IFC")
    label = label.replace("STANDARDCASE", "Standard Case")
    label = label.replace("_", " ")
    label = label.title()
    return label.replace("Ifc", "IFC")


def _group_label(entity_type: str) -> str:
    mapping = {
        "IFCWALL": "Walls",
        "IFCWALLSTANDARDCASE": "Walls",
        "IFCCOLUMN": "Columns",
        "IFCBEAM": "Beams",
        "IFCSLAB": "Slabs",
        "IFCSTAIR": "Stairs",
        "IFCSTAIRFLIGHT": "Stairs",
        "IFCDOOR": "Doors",
        "IFCWINDOW": "Windows",
        "IFCRAILING": "Railings",
        "IFCPLATE": "Plates",
        "IFCSPACE": "Spaces",
        "IFCMEMBER": "Members",
        "IFCFLOWSEGMENT": "Flow Segments",
        "IFCFLOWTERMINAL": "Flow Terminals",
        "IFCFLOWFITTING": "Flow Fittings",
        "IFCCURTAINWALL": "Curtain Walls",
    }
    return mapping.get(entity_type, _type_label(entity_type))


def _display_name(proc: IfcProcessor, entity_id: int) -> str:
    typ = proc.types.get(entity_id, "")
    ds = decoded_strings(proc.raw_args.get(entity_id, ""))
    if typ in SPATIAL_TYPES:
        if len(ds) >= 2 and ds[1]:
            return ds[1]
        if ds:
            return ds[0]
    for value in ds[1:3]:
        if value:
            return value
    for value in ds[:3]:
        if value:
            return value
    return f"#{entity_id}"


def _description(proc: IfcProcessor, entity_id: int) -> str:
    typ = proc.types.get(entity_id, "")
    ds = decoded_strings(proc.raw_args.get(entity_id, ""))
    if typ in SPATIAL_TYPES:
        if len(ds) >= 3 and ds[2]:
            return ds[2]
        return ""
    if len(ds) >= 4 and ds[3]:
        return ds[3]
    if len(ds) >= 3 and ds[2]:
        return ds[2]
    return ""


def _cache_file_for(source: Path, cache_dir: Path) -> Path:
    stat = source.stat()
    fingerprint = hashlib.sha1(
        f"{source.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8")
    ).hexdigest()
    return cache_dir / f"{fingerprint}.json"


def snapshot_cache_path(source: Path, cache_dir: Path) -> Path:
    """Return the deterministic cache path used for structure snapshots."""
    return _cache_file_for(source, cache_dir)


def build_snapshot(source: Path) -> dict:
    proc = IfcProcessor(source)
    parent_by_child: dict[int, int] = {}
    children_by_parent: dict[int, list[int]] = defaultdict(list)
    contained_by_storey: dict[int, list[int]] = defaultdict(list)
    group_members_by_storey: dict[int, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    psets_by_entity: dict[int, list[dict[str, object]]] = defaultdict(list)

    root_projects = [eid for eid in proc._by_type.get("IFCPROJECT", []) if eid not in proc.deleted]
    if not root_projects:
        fallback = [eid for eid, typ in proc.types.items() if typ == "IFCSITE"]
        root_projects = fallback or sorted(proc._by_type.get("IFCBUILDINGSTOREY", []))

    for rel_eid in proc._by_type.get("IFCRELAGGREGATES", []):
        if rel_eid in proc.deleted:
            continue
        refs = proc.refs_by.get(rel_eid, [])
        if len(refs) >= 3:
            parent = refs[1]
            children = refs[2:]
            children_by_parent[parent].extend(children)
            for child in children:
                parent_by_child[child] = parent

    for rel_eid in proc._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
        if rel_eid in proc.deleted:
            continue
        refs = proc.refs_by.get(rel_eid, [])
        if len(refs) < 3:
            continue
        storey_id = refs[-1]
        objects = refs[1:-1]
        for obj in objects:
            contained_by_storey[storey_id].append(obj)
            parent_by_child.setdefault(obj, storey_id)
            typ = proc.types.get(obj, "")
            if typ and typ not in {"IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES"}:
                group_members_by_storey[storey_id][_group_label(typ)].append(obj)

    def property_value(prop_id: int) -> str:
        typ = proc.types.get(prop_id, "")
        args = proc.raw_args.get(prop_id, "")
        parts = args.split(",")
        if typ == "IFCPROPERTYSINGLEVALUE" and len(parts) >= 3:
            raw = parts[2].strip()
        elif typ.startswith("IFCQUANTITY") and len(parts) >= 4:
            raw = parts[3].strip()
        else:
            return ""
        if raw in {"$", ""}:
            return ""
        if raw.startswith("IFCTEXT(") or raw.startswith("IFCLABEL(") or raw.startswith("IFCIDENTIFIER("):
            raw = raw[raw.find("(") + 1 : raw.rfind(")")]
        if raw.startswith("'") and raw.endswith("'"):
            raw = raw[1:-1].replace("''", "'")
        return raw

    related_objects = proc._pset_related_objects()
    for pset_id, objects in related_objects.items():
        if pset_id in proc.deleted:
            continue
        pset_name = proc.pset_name(pset_id) or f"#{pset_id}"
        props: list[dict[str, str]] = []
        for prop_id in proc.prop_refs_of(pset_id):
            prop_name = proc.prop_name(prop_id)
            prop_val = property_value(prop_id)
            if prop_name or prop_val:
                props.append({"label": prop_name or f"#{prop_id}", "value": prop_val, "unit": ""})
        if not props:
            continue
        for obj in objects:
            if obj in proc.deleted:
                continue
            psets_by_entity[obj].append({"name": pset_name, "props": props})

    relevant_ids: set[int] = set(root_projects)
    relevant_ids.update(parent_by_child.keys())
    relevant_ids.update(parent_by_child.values())
    for parent, children in children_by_parent.items():
        relevant_ids.add(parent)
        relevant_ids.update(children)
    for storey, children in contained_by_storey.items():
        relevant_ids.add(storey)
        relevant_ids.update(children)

    nodes: dict[int, dict[str, str]] = {}
    for eid in relevant_ids:
        if eid in proc.deleted:
            continue
        typ = proc.types.get(eid, "")
        if not typ:
            continue
        ds = decoded_strings(proc.raw_args.get(eid, ""))
        nodes[eid] = {
            "type": typ,
            "typeLabel": _type_label(typ),
            "name": _display_name(proc, eid),
            "description": _description(proc, eid),
            "globalId": ds[0] if ds else "",
        }

    element_count = sum(
        1
        for eid, typ in proc.types.items()
        if eid not in proc.deleted and typ not in NON_ELEMENT
    )

    return {
        "schema": "ifc-structure-snapshot-v2",
        "source": str(source.resolve()),
        "source_size": source.stat().st_size,
        "source_mtime_ns": source.stat().st_mtime_ns,
        "root_projects": root_projects,
        "nodes": {str(eid): data for eid, data in nodes.items()},
        "parent_by_child": {str(k): v for k, v in parent_by_child.items()},
        "children_by_parent": {str(k): v for k, v in children_by_parent.items()},
        "contained_by_storey": {str(k): v for k, v in contained_by_storey.items()},
        "group_members_by_storey": {
            str(storey): {group: members for group, members in groups.items()}
            for storey, groups in group_members_by_storey.items()
        },
        "psets_by_entity": {
            str(entity_id): value
            for entity_id, value in psets_by_entity.items()
        },
        "element_count": element_count,
        "entity_count": len(nodes),
    }


def snapshot_command(source: Path, cache_dir: Path) -> int:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = snapshot_cache_path(source, cache_dir)
    if cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if (
                cached.get("schema") == "ifc-structure-snapshot-v2"
                and cached.get("source_size") == source.stat().st_size
                and cached.get("source_mtime_ns") == source.stat().st_mtime_ns
            ):
                print(str(cache_file))
                return 0
        except Exception:
            pass
    snapshot = build_snapshot(source)
    cache_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    print(str(cache_file))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="IFC backend helpers.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    snap = sub.add_parser("snapshot", help="Build or reuse a structure snapshot cache.")
    snap.add_argument("source", type=Path)
    snap.add_argument("cache_dir", type=Path)
    args = parser.parse_args()

    if args.cmd == "snapshot":
        return snapshot_command(args.source.resolve(), args.cache_dir.resolve())
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
