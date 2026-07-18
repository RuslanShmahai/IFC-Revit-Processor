"""IFC structure index: builds a navigable graph of an IFC model's spatial/assembly hierarchy."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from process_ifc import IfcProcessor, decoded_strings

SPATIAL_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}

_GROUP_LABELS = {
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


# These display helpers are the single authoritative implementation shared by
# the live-processor path (this module) and the snapshot writer (ifc_backend.py).
# Snapshots persist their output, so a change here must be paired with a bump
# of the snapshot schema version in ifc_backend.py.

def type_label(entity_type: str) -> str:
    if entity_type == "IFCBUILDINGSTOREY":
        return "Storey"
    if entity_type == "IFCELEMENTASSEMBLY":
        return "Element Assembly"
    label = entity_type.removeprefix("IFC")
    label = label.replace("STANDARDCASE", "Standard Case")
    label = label.replace("_", " ")
    label = label.title()
    return label.replace("Ifc", "IFC")


def group_label(entity_type: str) -> str:
    return _GROUP_LABELS.get(entity_type, type_label(entity_type))


def display_name(processor, entity_id: int) -> str:
    typ = processor.types.get(entity_id, "")
    ds = decoded_strings(processor.raw_args.get(entity_id, ""))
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


def entity_description(processor, entity_id: int) -> str:
    typ = processor.types.get(entity_id, "")
    ds = decoded_strings(processor.raw_args.get(entity_id, ""))
    if typ in SPATIAL_TYPES:
        if len(ds) >= 3 and ds[2]:
            return ds[2]
        return ""
    if len(ds) >= 4 and ds[3]:
        return ds[3]
    if len(ds) >= 3 and ds[2]:
        return ds[2]
    return ""


def unwrap_property_value(raw: str) -> str:
    return format_property_value(raw)


_IFC_WRAPPED_VALUE_RE = re.compile(r"^IFC[A-Z0-9_]+\((.*)\)$", re.DOTALL)
_NUMERIC_TEXT_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def _format_numeric_text(value: str) -> str:
    if not _NUMERIC_TEXT_RE.match(value):
        return value
    try:
        number = Decimal(value)
    except InvalidOperation:
        return value
    if not number.is_finite():
        return value
    if number == number.to_integral():
        return format(number.to_integral(), "f")
    rounded = number.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    text = format(rounded, "f").rstrip("0").rstrip(".")
    return text or "0"


def format_property_value(raw: str) -> str:
    """Render IFC-encoded property values for UI display.

    Examples:
    - IFCBOOLEAN(.T.) -> TRUE
    - IFCINTEGER(12) -> 12
    - IFCVOLUMEMEASURE(0.123) -> 0.123
    - IFCTEXT('Foo') -> Foo
    """
    value = raw.strip()
    if value in {"$", ""}:
        return ""
    while True:
        if value.startswith("'") and value.endswith("'"):
            return value[1:-1].replace("''", "'")
        match = _IFC_WRAPPED_VALUE_RE.match(value)
        if match is None:
            break
        inner = match.group(1).strip()
        wrapper = value[: value.find("(")]
        if wrapper == "IFCBOOLEAN":
            boolean = inner.upper()
            if boolean == ".T.":
                return "TRUE"
            if boolean == ".F.":
                return "FALSE"
            if boolean == ".U.":
                return "UNKNOWN"
            return inner
        if inner in {"$", ""}:
            return ""
        value = inner
    if value.startswith(".") and value.endswith(".") and len(value) == 3:
        if value.upper() == ".T.":
            return "TRUE"
        if value.upper() == ".F.":
            return "FALSE"
    return _format_numeric_text(value)


def property_display_value(processor, prop_id: int) -> str:
    typ = processor.types.get(prop_id, "")
    args = processor.raw_args.get(prop_id, "")
    parts = args.split(",")
    if typ == "IFCPROPERTYSINGLEVALUE" and len(parts) >= 3:
        return unwrap_property_value(parts[2])
    if typ.startswith("IFCQUANTITY") and len(parts) >= 4:
        return unwrap_property_value(parts[3])
    return ""


def resolve_classification_target(processor, target_id: int, *, _depth: int = 0) -> dict[str, str]:
    """Resolve an IfcRelAssociatesClassification's RelatingClassification (an
    IfcClassificationSelect: IfcClassificationReference or IfcClassification)
    into a display-friendly {system, code, name} dict.

    Real-world BIM exporters (Revit included) overwhelmingly use
    IfcClassificationReference (Location, Identification, Name, ...) with a
    ReferencedSource pointing at the root IfcClassification (e.g. "Uniclass
    2015", "OmniClass") - that shape is walked one hop to recover the system
    name. IFC2X3's IfcClassificationReference has the same first-three-field
    layout (Location, ItemReference, Name) so no schema branch is needed.
    Anything else (rel points directly at an IfcClassification, or an
    unexpected/empty target) degrades gracefully to whatever plain strings
    are present instead of raising - this is best-effort informational
    display (docs/MVP_SCOPE.md #10 "classifications where available"), not
    validation."""
    typ = processor.types.get(target_id, "")
    strings = decoded_strings(processor.raw_args.get(target_id, ""))
    if typ == "IFCCLASSIFICATIONREFERENCE":
        code = strings[1] if len(strings) > 1 else ""
        name = strings[2] if len(strings) > 2 else ""
        system = ""
        if _depth < 2:
            for ref in processor.refs_by.get(target_id, []):
                if processor.types.get(ref, "") in ("IFCCLASSIFICATION", "IFCCLASSIFICATIONREFERENCE"):
                    parent = resolve_classification_target(processor, ref, _depth=_depth + 1)
                    system = parent.get("system") or parent.get("name") or parent.get("code") or ""
                    break
        return {"system": system, "code": code, "name": name}
    if typ == "IFCCLASSIFICATION":
        # Source (the system's own display name, e.g. "Uniclass2015") is
        # position 0 in both IFC2X3 and IFC4 and is the most reliable single
        # field to grab across schema variants - later fields (Edition,
        # EditionDate, Name) shift position depending on which are strings
        # vs. typed values in a given export.
        return {"system": strings[0] if strings else "", "code": "", "name": ""}
    return {"system": "", "code": "", "name": ""}


def classification_associations(processor, entity_id: int) -> list[dict[str, str]]:
    """All IfcRelAssociatesClassification associations for entity_id, resolved
    to display-friendly {system, code, name} dicts. Shared by the live-
    processor path (this module) and the snapshot writer (ifc_backend.py) -
    same sharing convention as display_name/entity_description/
    property_display_value above."""
    related = processor._classification_related_objects()
    target_ids = [target_id for target_id, objects in related.items() if entity_id in objects]
    results: list[dict[str, str]] = []
    for target_id in target_ids:
        info = resolve_classification_target(processor, target_id)
        if info["system"] or info["code"] or info["name"]:
            results.append(info)
    return results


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
        self.assembly_children_by_parent: dict[int, list[int]] = defaultdict(list)
        self.assembly_parent_by_child: dict[int, int] = {}
        self.psets_by_entity: dict[int, list[dict[str, object]]] = defaultdict(list)
        self.classifications_by_entity: dict[int, list[dict[str, str]]] = defaultdict(list)
        self.related_objects: set[int] = set()
        self.root_projects: list[int] = []
        if self.processor is not None:
            self._build()
        elif self.snapshot:
            self._load_snapshot()

    @classmethod
    def from_path(cls, source: Path) -> IfcStructureIndex:
        return cls(source)

    @classmethod
    def from_snapshot(cls, snapshot: dict[str, object]) -> IfcStructureIndex:
        source_value = snapshot.get("source")
        source = Path(str(source_value)) if isinstance(source_value, str) and source_value else None
        return cls(source, snapshot)

    def _type_label(self, entity_type: str) -> str:
        return type_label(entity_type)

    def _group_label(self, entity_type: str) -> str:
        return group_label(entity_type)

    def _display_name(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("name") or f"#{entity_id}")
        return display_name(self.processor, entity_id)

    def _description(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("description") or "")
        return entity_description(self.processor, entity_id)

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
        classifications_by_entity = self.snapshot.get("classifications_by_entity", {})
        if isinstance(classifications_by_entity, dict):
            for key, value in classifications_by_entity.items():
                try:
                    entity_id = int(key)
                except (TypeError, ValueError):
                    continue
                if not isinstance(value, list):
                    continue
                normalized_classifications: list[dict[str, str]] = []
                for info in value:
                    if not isinstance(info, dict):
                        continue
                    system = str(info.get("system") or "")
                    code = str(info.get("code") or "")
                    name = str(info.get("name") or "")
                    if system or code or name:
                        normalized_classifications.append({"system": system, "code": code, "name": name})
                if normalized_classifications:
                    self.classifications_by_entity[entity_id] = normalized_classifications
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

    def _unwrap_value(self, raw: str) -> str:
        return unwrap_property_value(raw)

    def selected_properties(self, entity_id: int) -> dict[str, list[tuple[str, str, str]]]:
        props: dict[str, list[tuple[str, str, str]]] = {}
        typ = self.node_kind(entity_id)
        props["General Attributes"] = [
            ("IFC Class", self._type_label(typ), ""),
            ("Name", self._display_name(entity_id), ""),
            ("Description", self._description(entity_id), ""),
            ("ObjectType", self._first_string(entity_id, "ObjectType"), ""),
            ("Tag", self._first_string(entity_id, "Tag"), ""),
            ("GlobalId", self._global_id(entity_id), ""),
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
                    value = format_property_value(str(prop.get("value") or ""))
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
        return property_display_value(self.processor, prop_id)

    def _collect_classifications(self, entity_id: int) -> list[dict[str, str]]:
        if self.processor is None:
            return list(self.classifications_by_entity.get(entity_id, []))
        return classification_associations(self.processor, entity_id)

    def classification_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        associations = self._collect_classifications(entity_id)
        if not associations:
            return [("Classification", "No classification data associated with this element.", "")]
        rows: list[tuple[str, str, str]] = []
        for position, info in enumerate(associations):
            if position:
                rows.append(("", "", ""))
            system = str(info.get("system") or "")
            code = str(info.get("code") or "")
            name = str(info.get("name") or "")
            if system:
                rows.append(("System", system, ""))
            if code:
                rows.append(("Code", code, ""))
            if name:
                rows.append(("Name", name, ""))
        return rows

    def _global_id(self, entity_id: int) -> str:
        if self.processor is None:
            node = self._snapshot_node(entity_id)
            return str(node.get("globalId") or "")
        args = decoded_strings(self.processor.raw_args.get(entity_id, ""))
        return args[0] if args else ""

    def location_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = []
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

    def relation_rows(self, entity_id: int) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = []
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
