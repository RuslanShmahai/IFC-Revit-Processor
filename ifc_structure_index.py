"""IFC structure index: builds a navigable graph of an IFC model's spatial/assembly hierarchy."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from process_ifc import IfcProcessor, NON_ELEMENT, decoded_strings


SPATIAL_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}
SPATIAL_TYPE_LABELS = {
    "IFCPROJECT": "Project",
    "IFCSITE": "Site",
    "IFCBUILDING": "Building",
    "IFCBUILDINGSTOREY": "Storey",
}


@dataclass(slots=True)
class IfcStructureEntry:
    entity_id: int | None
    type_label: str
    name: str
    description: str = ""
    unit: str = ""
    children: list[int] = field(default_factory=list)


class IfcStructureIndex:
    def __init__(self, source: Path | None = None, snapshot: dict[str, object] | None = None) -> None:
        self.source = source if source is not None else Path(".")
        self.processor = IfcProcessor(source) if source is not None and snapshot is None else None
        self.snapshot = snapshot or {}
        self.entries: dict[int, IfcStructureEntry] = {}
        self.parent_by_child: dict[int, int] = {}
        self.children_by_parent: dict[int, list[int]] = defaultdict(list)
        self.contained_by_storey: dict[int, list[int]] = defaultdict(list)
        self.group_members_by_storey: dict[int, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
        self.assembly_children_by_parent: dict[int, list[int]] = defaultdict(list)
        self.assembly_parent_by_child: dict[int, int] = {}
        self.psets_by_entity: dict[int, list[dict[str, object]]] = defaultdict(list)
        self.related_objects: set[int] = set()
        self.root_projects: list[int] = []
        if self.processor is not None:
            self._build()
        elif self.snapshot:
            self._load_snapshot()

    @classmethod
    def from_path(cls, source: Path) -> "IfcStructureIndex":
        return cls(source)

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, object]) -> "IfcStructureIndex":
        source_value = snapshot.get("source")
        source = Path(str(source_value)) if isinstance(source_value, str) and source_value else None
        return cls(source, snapshot)

    def _type_label(self, entity_type: str) -> str:
        if entity_type == "IFCBUILDINGSTOREY":
            return "Storey"
        if entity_type == "IFCELEMENTASSEMBLY":
            return "Element Assembly"
        label = entity_type.removeprefix("IFC")
        label = label.replace("STANDARDCASE", "Standard Case")
        label = label.replace("_", " ")
        label = label.title()
        label = label.replace("Ifc", "IFC")
        return label

    def _group_label(self, entity_type: str) -> str:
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
            "IFCELEMENTASSEMBLY": "Element Assemblies",
        }
        return mapping.get(entity_type, self._type_label(entity_type))

    def _display_name(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("name") or f"#{entity_id}")
        typ = self.processor.types.get(entity_id, "")
        ds = decoded_strings(self.processor.raw_args.get(entity_id, ""))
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

    def _description(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("description") or "")
        typ = self.processor.types.get(entity_id, "")
        ds = decoded_strings(self.processor.raw_args.get(entity_id, ""))
        if typ in SPATIAL_TYPES:
            if len(ds) >= 3 and ds[2]:
                return ds[2]
            return ""
        if len(ds) >= 4 and ds[3]:
            return ds[3]
        if len(ds) >= 3 and ds[2]:
            return ds[2]
        return ""

    def _ensure_entry(self, entity_id: int) -> IfcStructureEntry:
        entry = self.entries.get(entity_id)
        if entry is not None:
            return entry
        if self.processor is not None:
            typ = self.processor.types.get(entity_id, "")
            entry = IfcStructureEntry(
                entity_id=entity_id,
                type_label=self._type_label(typ),
                name=self._display_name(entity_id),
                description=self._description(entity_id),
            )
        else:
            node = self._snapshot_node(entity_id)
            entry = IfcStructureEntry(
                entity_id=entity_id,
                type_label=str(node.get("typeLabel") or self._type_label(str(node.get("type", "")))),
                name=str(node.get("name") or f"#{entity_id}"),
                description=str(node.get("description") or ""),
            )
        self.entries[entity_id] = entry
        return entry

    def _snapshot_node(self, entity_id: int) -> dict[str, object]:
        nodes = self.snapshot.get("nodes")
        if isinstance(nodes, dict):
            raw = nodes.get(str(entity_id))
            if isinstance(raw, dict):
                return raw
        return {}

    def _load_snapshot(self) -> None:
        self.root_projects = [int(v) for v in self.snapshot.get("root_projects", []) if isinstance(v, int)]
        for key, value in self.snapshot.get("parent_by_child", {}).items():
            try:
                self.parent_by_child[int(key)] = int(value)
            except (TypeError, ValueError):
                continue
        for key, value in self.snapshot.get("children_by_parent", {}).items():
            try:
                parent = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, list):
                self.children_by_parent[parent] = [int(v) for v in value if isinstance(v, int)]
        for key, value in self.snapshot.get("contained_by_storey", {}).items():
            try:
                storey = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, list):
                self.contained_by_storey[storey] = [int(v) for v in value if isinstance(v, int)]
        group_members = self.snapshot.get("group_members_by_storey", {})
        if isinstance(group_members, dict):
            for key, groups in group_members.items():
                try:
                    storey = int(key)
                except (TypeError, ValueError):
                    continue
                if not isinstance(groups, dict):
                    continue
                storey_groups = self.group_members_by_storey[storey]
                for group_name, members in groups.items():
                    if isinstance(members, list):
                        storey_groups[str(group_name)] = [int(v) for v in members if isinstance(v, int)]
        psets_by_entity = self.snapshot.get("psets_by_entity", {})
        if isinstance(psets_by_entity, dict):
            for key, value in psets_by_entity.items():
                try:
                    entity_id = int(key)
                except (TypeError, ValueError):
                    continue
                if not isinstance(value, list):
                    continue
                normalized: list[dict[str, object]] = []
                for pset in value:
                    if not isinstance(pset, dict):
                        continue
                    name = str(pset.get("name") or "")
                    props = pset.get("props")
                    if not name or not isinstance(props, list):
                        continue
                    prop_rows: list[dict[str, str]] = []
                    for prop in props:
                        if not isinstance(prop, dict):
                            continue
                        label = str(prop.get("label") or "")
                        val = str(prop.get("value") or "")
                        unit = str(prop.get("unit") or "")
                        if label or val:
                            prop_rows.append({"label": label, "value": val, "unit": unit})
                    if prop_rows:
                        normalized.append({"name": name, "props": prop_rows})
                if normalized:
                    self.psets_by_entity[entity_id] = normalized
        nodes = self.snapshot.get("nodes", {})
        if isinstance(nodes, dict):
            for key, node in nodes.items():
                try:
                    entity_id = int(key)
                except (TypeError, ValueError):
                    continue
                if isinstance(node, dict):
                    entry = IfcStructureEntry(
                        entity_id=entity_id,
                        type_label=str(node.get("typeLabel") or self._type_label(str(node.get("type", "")))),
                        name=str(node.get("name") or f"#{entity_id}"),
                        description=str(node.get("description") or ""),
                    )
                    self.entries[entity_id] = entry
        self._refresh_assembly_indexes()

    def _build(self) -> None:
        agg_children: dict[int, list[int]] = defaultdict(list)
        for rel_eid in self.processor._by_type.get("IFCRELAGGREGATES", []):
            if rel_eid in self.processor.deleted:
                continue
            refs = self.processor.refs_by.get(rel_eid, [])
            if len(refs) >= 3:
                parent = refs[1]
                children = refs[2:]
                agg_children[parent].extend(children)
                for child in children:
                    self.parent_by_child[child] = parent
        self.children_by_parent = agg_children

        for project_id in self.processor._by_type.get("IFCPROJECT", []):
            if project_id not in self.processor.deleted:
                self.root_projects.append(project_id)

        if not self.root_projects:
            fallback = [eid for eid, typ in self.processor.types.items() if typ == "IFCSITE"]
            self.root_projects = fallback or sorted(self.processor._by_type.get("IFCBUILDINGSTOREY", []))

        for rel_eid in self.processor._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if rel_eid in self.processor.deleted:
                continue
            refs = self.processor.refs_by.get(rel_eid, [])
            if len(refs) < 3:
                continue
            storey_id = refs[-1]
            objects = refs[1:-1]
            for obj in objects:
                self.contained_by_storey[storey_id].append(obj)
                self.parent_by_child.setdefault(obj, storey_id)
                self.related_objects.add(obj)
        self._refresh_assembly_indexes()

    def _refresh_assembly_indexes(self) -> None:
        assembly_children: dict[int, list[int]] = defaultdict(list)
        assembly_parent: dict[int, int] = {}
        for parent, children in self.children_by_parent.items():
            if self.node_kind(parent) != "IFCELEMENTASSEMBLY":
                continue
            filtered = [child for child in children if isinstance(child, int)]
            if not filtered:
                continue
            assembly_children[parent] = filtered
            for child in filtered:
                assembly_parent[child] = parent
        self.assembly_children_by_parent = assembly_children
        self.assembly_parent_by_child = assembly_parent

    def _is_assembly(self, entity_id: int) -> bool:
        return self.node_kind(entity_id) == "IFCELEMENTASSEMBLY"

    def _assembly_child_ids(self, entity_id: int) -> list[int]:
        return [child for child in self.assembly_children_by_parent.get(entity_id, []) if isinstance(child, int)]

    def _assembly_descendant_ids(self, entity_id: int) -> list[int]:
        result: list[int] = []
        seen: set[int] = set()

        def visit(parent_id: int) -> None:
            for child_id in self._assembly_child_ids(parent_id):
                if child_id in seen:
                    continue
                seen.add(child_id)
                result.append(child_id)
                if self._is_assembly(child_id):
                    visit(child_id)

        visit(entity_id)
        return result

    def _assembly_selection_ids(self, entity_id: int) -> list[int]:
        selection: list[int] = [entity_id]
        seen: set[int] = {entity_id}
        for child_id in self._assembly_descendant_ids(entity_id):
            if child_id in seen:
                continue
            seen.add(child_id)
            selection.append(child_id)
        return selection

    def storey_assemblies(self, storey_id: int) -> list[int]:
        assemblies: list[int] = []
        seen: set[int] = set()
        for child_id in self.contained_by_storey.get(storey_id, []):
            if child_id in seen or not self._is_assembly(child_id):
                continue
            seen.add(child_id)
            assemblies.append(child_id)
        return assemblies

    def storey_loose_elements(self, storey_id: int) -> list[int]:
        excluded: set[int] = set(self.storey_assemblies(storey_id))
        for assembly_id in list(excluded):
            excluded.update(self._assembly_descendant_ids(assembly_id))
        loose: list[int] = []
        seen: set[int] = set()
        for child_id in self.contained_by_storey.get(storey_id, []):
            if child_id in seen or child_id in excluded:
                continue
            child_type = self.node_kind(child_id)
            if not child_type or child_type in {"IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES"}:
                continue
            if child_type in SPATIAL_TYPES:
                continue
            seen.add(child_id)
            loose.append(child_id)
        return loose

    def storey_loose_groups(self, storey_id: int) -> dict[str, list[int]]:
        groups: dict[str, list[int]] = defaultdict(list)
        for child_id in self.storey_loose_elements(storey_id):
            groups[self._group_label(self.node_kind(child_id))].append(child_id)
        return {
            group_name: sorted(ids, key=lambda eid: self._display_name(eid).lower())
            for group_name, ids in groups.items()
        }

    def spatial_path(self, entity_id: int) -> list[int]:
        path = [entity_id]
        current = entity_id
        visited: set[int] = set()
        while current in self.parent_by_child and current not in visited:
            visited.add(current)
            current = self.parent_by_child[current]
            path.append(current)
        path.reverse()
        return path

    def node_kind(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("type") or "")
        return self.processor.types.get(entity_id, "")

    def element_row(self, entity_id: int) -> tuple[str, str, str]:
        typ = self.node_kind(entity_id)
        return self._type_label(typ), self._display_name(entity_id), self._description(entity_id)

    def group_name(self, entity_id: int) -> str:
        return self._group_label(self.node_kind(entity_id))

    def property_value(self, entity_id: int, prop_id: int) -> str:
        if self.processor is None:
            return ""
        args = self.processor.raw_args.get(prop_id, "")
        parts = args.split(",")
        if not parts:
            return ""
        typ = self.processor.types.get(prop_id, "")
        if typ == "IFCPROPERTYSINGLEVALUE" and len(parts) >= 3:
            return self._unwrap_value(parts[2].strip())
        if typ.startswith("IFCQUANTITY") and len(parts) >= 4:
            return self._unwrap_value(parts[3].strip())
        return ""

    def _unwrap_value(self, raw: str) -> str:
        value = raw.strip()
        if value in {"$", ""}:
            return ""
        if value.startswith("IFCTEXT(") or value.startswith("IFCLABEL(") or value.startswith("IFCIDENTIFIER("):
            value = value[value.find("(") + 1 : value.rfind(")")]
        if value.startswith("'") and value.endswith("'"):
            value = value[1:-1].replace("''", "'")
        return value

    def selected_properties(self, entity_id: int) -> dict[str, list[tuple[str, str, str]]]:
        props: dict[str, list[tuple[str, str, str]]] = {}
        typ = self.node_kind(entity_id)
        props["General Attributes"] = [
            ("IFC Class", self._type_label(typ), ""),
            ("Name", self._display_name(entity_id), ""),
            ("Description", self._description(entity_id), ""),
            ("ObjectType", self._first_string(entity_id, "ObjectType"), ""),
            ("Tag", self._first_string(entity_id, "Tag"), ""),
        ]

        spatial_storey = self._first_spatial_storey(entity_id)
        if spatial_storey:
            props["IfcSpatialContainer"] = [("Level", spatial_storey, "")]

        psets = self._collect_psets(entity_id)
        for pset_name, rows in psets.items():
            props[pset_name] = rows
        return props

    def _first_string(self, entity_id: int, key: str) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            if key == "Name":
                return str(node.get("name") or "")
            if key == "Description":
                return str(node.get("description") or "")
            if key == "GlobalId":
                return str(node.get("globalId") or "")
            return ""
        ds = decoded_strings(self.processor.raw_args.get(entity_id, ""))
        positions = {
            "Name": 1,
            "Description": 2,
            "ObjectType": 3,
            "Tag": 4,
            "PredefinedType": 5,
        }
        idx = positions.get(key)
        if idx is not None and len(ds) > idx and ds[idx]:
            return ds[idx]
        if key == "Name" and ds:
            return ds[1] if len(ds) > 1 and ds[1] else ds[0]
        return ""

    def _first_spatial_storey(self, entity_id: int) -> str:
        if self.processor is None:
            storey_id = self.parent_by_child.get(entity_id)
            if storey_id is not None and self.node_kind(storey_id) == "IFCBUILDINGSTOREY":
                return self._display_name(storey_id)
            if entity_id in self.contained_by_storey:
                return self._display_name(entity_id)
            return ""
        storey_id = self.parent_by_child.get(entity_id)
        if storey_id is not None and self.processor.types.get(storey_id) == "IFCBUILDINGSTOREY":
            return self._display_name(storey_id)
        if entity_id in self.contained_by_storey:
            return self._display_name(entity_id)
        return ""

    def _collect_psets(self, entity_id: int) -> dict[str, list[tuple[str, str, str]]]:
        if self.processor is None:
            result: dict[str, list[tuple[str, str, str]]] = {}
            for pset in self.psets_by_entity.get(entity_id, []):
                name = str(pset.get("name") or "")
                rows: list[tuple[str, str, str]] = []
                props = pset.get("props")
                if not isinstance(props, list):
                    continue
                for prop in props:
                    if not isinstance(prop, dict):
                        continue
                    label = str(prop.get("label") or "")
                    value = str(prop.get("value") or "")
                    unit = str(prop.get("unit") or "")
                    if label or value:
                        rows.append((label, value, unit))
                if rows:
                    result[name or f"#{entity_id}"] = rows
            return result
        result: dict[str, list[tuple[str, str, str]]] = {}
        related = self.processor._pset_related_objects()
        pset_related_ids = [pset_id for pset_id, objects in related.items() if entity_id in objects]
        for pset_id in pset_related_ids:
            pset_name = self.processor.pset_name(pset_id)
            rows: list[tuple[str, str, str]] = []
            for prop_id in self.processor.prop_refs_of(pset_id):
                prop_name = self.processor.prop_name(prop_id)
                prop_value = self._property_value(prop_id)
                if prop_name or prop_value:
                    rows.append((prop_name or f"#{prop_id}", prop_value, ""))
            if rows:
                result[pset_name or f"#{pset_id}"] = rows
        return result

    def _property_value(self, prop_id: int) -> str:
        typ = self.processor.types.get(prop_id, "")
        args = self.processor.raw_args.get(prop_id, "")
        parts = args.split(",")
        if typ == "IFCPROPERTYSINGLEVALUE" and len(parts) >= 3:
            return self._unwrap_value(parts[2].strip())
        if typ.startswith("IFCQUANTITY") and len(parts) >= 4:
            return self._unwrap_value(parts[3].strip())
        return ""

    def classification_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        typ = self.node_kind(entity_id)
        return [
            ("Entity ID", f"#{entity_id}", ""),
            ("IFC Class", self._type_label(typ), ""),
            ("Name", self._display_name(entity_id), ""),
            ("ObjectType", self._first_string(entity_id, "ObjectType"), ""),
            ("PredefinedType", self._first_string(entity_id, "PredefinedType"), ""),
            ("Tag", self._first_string(entity_id, "Tag"), ""),
            ("GlobalId", self._global_id(entity_id), ""),
            ("Description", self._description(entity_id), ""),
        ]

    def _global_id(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("globalId") or "")
        args = decoded_strings(self.processor.raw_args.get(entity_id, ""))
        return args[0] if args else ""

    def location_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = []
        if self.processor is None:
            storey = self.parent_by_child.get(entity_id)
            if storey is not None and self.node_kind(storey) == "IFCBUILDINGSTOREY":
                rows.append(("Storey", self._display_name(storey), ""))
            current = storey
            while current is not None:
                parent = self.parent_by_child.get(current)
                if parent is None:
                    break
                parent_type = self.node_kind(parent)
                if parent_type == "IFCBUILDING":
                    rows.append(("Building", self._display_name(parent), ""))
                elif parent_type == "IFCSITE":
                    rows.append(("Site", self._display_name(parent), ""))
                elif parent_type == "IFCPROJECT":
                    rows.append(("Project", self._display_name(parent), ""))
                current = parent
            rows.reverse()
            if not rows:
                rows.append(("Storey", self._first_spatial_storey(entity_id) or "-", ""))
            return rows
        storey = self.parent_by_child.get(entity_id)
        if storey is not None and self.processor.types.get(storey) == "IFCBUILDINGSTOREY":
            rows.append(("Storey", self._display_name(storey), ""))
        current = storey
        while current is not None:
            parent = self.parent_by_child.get(current)
            if parent is None:
                break
            parent_type = self.processor.types.get(parent, "")
            if parent_type == "IFCBUILDING":
                rows.append(("Building", self._display_name(parent), ""))
            elif parent_type == "IFCSITE":
                rows.append(("Site", self._display_name(parent), ""))
            elif parent_type == "IFCPROJECT":
                rows.append(("Project", self._display_name(parent), ""))
            current = parent
        rows.reverse()
        if not rows:
            rows.append(("Storey", self._first_spatial_storey(entity_id) or "-", ""))
        return rows

    def relation_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = []
        if self.processor is None:
            parent = self.parent_by_child.get(entity_id)
            if parent is not None:
                rows.append(("Parent", f"#{parent} {self._display_name(parent)}", self._type_label(self.node_kind(parent))))
            children = self.children_by_parent.get(entity_id, [])
            if children:
                rows.append(("Children", f"{len(children):,}", ""))
            storey_children = self.contained_by_storey.get(entity_id, [])
            if storey_children:
                rows.append(("Contained elements", f"{len(storey_children):,}", ""))
            psets = self._collect_psets(entity_id)
            if psets:
                rows.append(("Property sets", ", ".join(psets.keys()), ""))
            return rows
        parent = self.parent_by_child.get(entity_id)
        if parent is not None:
            rows.append(("Parent", f"#{parent} {self._display_name(parent)}", self._type_label(self.node_kind(parent))))
        children = self.children_by_parent.get(entity_id, [])
        if children:
            rows.append(("Children", f"{len(children):,}", ""))
        storey_children = self.contained_by_storey.get(entity_id, [])
        if storey_children:
            rows.append(("Contained elements", f"{len(storey_children):,}", ""))
        psets = self._collect_psets(entity_id)
        if psets:
            rows.append(("Property sets", ", ".join(psets.keys()), ""))
        return rows

    def iter_spatial_roots(self) -> list[int]:
        return self.root_projects
