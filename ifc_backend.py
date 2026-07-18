from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from ifc_structure_index import (
    display_name,
    entity_description,
    property_display_value,
    resolve_classification_target,
    type_label,
)
from process_ifc import NON_ELEMENT, IfcProcessor, decoded_strings

# Bump this whenever the snapshot payload shape or any shared display helper
# in ifc_structure_index.py changes, so stale caches are regenerated.
SNAPSHOT_SCHEMA = "ifc-structure-snapshot-v4"


def _cache_file_for(source: Path, cache_dir: Path) -> Path:
    stat = source.stat()
    fingerprint = hashlib.sha1(
        f"{source.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()
    ).hexdigest()
    return cache_dir / f"{fingerprint}.json"


def snapshot_cache_path(source: Path, cache_dir: Path) -> Path:
    """Return the deterministic cache path used for structure snapshots."""
    return _cache_file_for(source, cache_dir)


def _snapshot_matches_source(snapshot: dict[str, object], source: Path) -> bool:
    stat = source.stat()
    return (
        snapshot.get("schema") == SNAPSHOT_SCHEMA
        and snapshot.get("source") == str(source.resolve())
        and snapshot.get("source_size") == stat.st_size
        and snapshot.get("source_mtime_ns") == stat.st_mtime_ns
    )


def load_cached_snapshot(source: Path, cache_dir: Path) -> tuple[Path, dict[str, object]] | None:
    """Return a validated cached snapshot if the file still matches the IFC source."""
    cache_file = snapshot_cache_path(source, cache_dir)
    if not cache_file.is_file():
        return None
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(cached, dict):
        return None
    if not _snapshot_matches_source(cached, source):
        return None
    return cache_file, cached


def build_snapshot(source: Path) -> dict:
    proc = IfcProcessor(source)
    parent_by_child: dict[int, int] = {}
    children_by_parent: dict[int, list[int]] = defaultdict(list)
    contained_by_storey: dict[int, list[int]] = defaultdict(list)
    psets_by_entity: dict[int, list[dict[str, object]]] = defaultdict(list)
    classifications_by_entity: dict[int, list[dict[str, str]]] = defaultdict(list)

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

    related_objects = proc._pset_related_objects()
    for pset_id, objects in related_objects.items():
        if pset_id in proc.deleted:
            continue
        pset_name = proc.pset_name(pset_id) or f"#{pset_id}"
        props: list[dict[str, str]] = []
        for prop_id in proc.prop_refs_of(pset_id):
            prop_name = proc.prop_name(prop_id)
            prop_val = property_display_value(proc, prop_id)
            if prop_name or prop_val:
                props.append({"label": prop_name or f"#{prop_id}", "value": prop_val, "unit": ""})
        if not props:
            continue
        for obj in objects:
            if obj in proc.deleted:
                continue
            psets_by_entity[obj].append({"name": pset_name, "props": props})

    classification_related = proc._classification_related_objects()
    for target_id, objects in classification_related.items():
        if target_id in proc.deleted:
            continue
        info = resolve_classification_target(proc, target_id)
        if not (info["system"] or info["code"] or info["name"]):
            continue
        for obj in objects:
            if obj in proc.deleted:
                continue
            classifications_by_entity[obj].append(info)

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
            "typeLabel": type_label(typ),
            "name": display_name(proc, eid),
            "description": entity_description(proc, eid),
            "globalId": ds[0] if ds else "",
        }

    element_count = sum(
        1
        for eid, typ in proc.types.items()
        if eid not in proc.deleted and typ not in NON_ELEMENT
    )

    return {
        "schema": SNAPSHOT_SCHEMA,
        "source": str(source.resolve()),
        "source_size": source.stat().st_size,
        "source_mtime_ns": source.stat().st_mtime_ns,
        "root_projects": root_projects,
        "nodes": {str(eid): data for eid, data in nodes.items()},
        "parent_by_child": {str(k): v for k, v in parent_by_child.items()},
        "children_by_parent": {str(k): v for k, v in children_by_parent.items()},
        "contained_by_storey": {str(k): v for k, v in contained_by_storey.items()},
        "psets_by_entity": {
            str(entity_id): value
            for entity_id, value in psets_by_entity.items()
        },
        "classifications_by_entity": {
            str(entity_id): value
            for entity_id, value in classifications_by_entity.items()
        },
        "element_count": element_count,
        "entity_count": len(nodes),
    }


def snapshot_command(source: Path, cache_dir: Path) -> int:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = load_cached_snapshot(source, cache_dir)
    if cached is not None:
        cache_file, _snapshot = cached
        print(str(cache_file))
        return 0
    cache_file = snapshot_cache_path(source, cache_dir)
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
