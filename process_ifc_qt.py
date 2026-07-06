#!/usr/bin/env python3
"""
Qt front-end for the IFC post-processing pipeline.
"""
from __future__ import annotations

import html
import importlib.util
import json
import mimetypes
import subprocess
import os
import sys
import traceback
import time
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot, QUrl
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStyle,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEngineView = None

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebEnginePage = None
    QWebEngineSettings = None

try:
    from PySide6.QtWebChannel import QWebChannel
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebChannel = None

from process_ifc_ui import (  # reuse pipeline helpers and step definitions
    OUTPUT_DIR,
    ROOT,
    SOURCE_DIR,
    STEP_DEFS,
    XLSX_EXPORTER,
    load_processor_class,
    load_xlsx_exporter,
)
from process_ifc import IfcProcessor, NON_ELEMENT, decoded_strings
from processing_report import build_processing_report_payload, write_processing_report_files


APP_NAME = "REVIT-IFC Processor"
ASSETS_DIR = ROOT / "assets"
APP_ICON_PNG = ASSETS_DIR / "app_icon.png"
APP_ICON_ICO = ASSETS_DIR / "app_icon.ico"
XLSX_IMPORTER = ROOT / "scripts" / "import_ifc_elements_from_xlsx.py"
SPATIAL_TEMPLATES_FILE = ROOT / "spatial_templates.json"
IFC_BACKEND = ROOT / "ifc_backend.py"
IFC_CACHE_DIR = ROOT / ".cache" / "ifc"
THATOPEN_COMPONENTS_CDN = "https://unpkg.com/@thatopen/components@3.4.0/dist/index.mjs"
THATOPEN_FRAGMENTS_CDN = "https://unpkg.com/@thatopen/fragments@3.4.5/dist/index.mjs"
WEB_IFC_WASM_CDN = "https://unpkg.com/web-ifc@0.0.77/"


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


def _normalize_visibility_ids(ids: list[int] | None) -> list[int]:
    if not ids:
        return []
    result: list[int] = []
    seen: set[int] = set()
    for entity_id in ids:
        if not isinstance(entity_id, int) or entity_id in seen:
            continue
        seen.add(entity_id)
        result.append(entity_id)
    return result


def collect_structure_selection_ids(
    index: IfcStructureIndex | None,
    entity_id: int,
    *,
    selection_mode: str = "element",
) -> list[int]:
    if index is None:
        return [entity_id]
    kind = index.node_kind(entity_id)
    if kind == "IFCELEMENTASSEMBLY":
        result = index._assembly_selection_ids(entity_id)
        return result or [entity_id]
    if kind == "IFCGROUP":
        result: list[int] = []
        seen: set[int] = set()

        def add_children(current_id: int) -> None:
            for child_id in index.children_by_parent.get(current_id, []):
                if child_id in seen:
                    continue
                seen.add(child_id)
                result.append(child_id)
                add_children(child_id)
            for child_id in index.contained_by_storey.get(current_id, []):
                if child_id in seen:
                    continue
                seen.add(child_id)
                result.append(child_id)
                add_children(child_id)

        add_children(entity_id)
        return result or [entity_id]
    if selection_mode == "element" and kind not in SPATIAL_TYPES:
        return [entity_id]

    result: list[int] = []
    seen: set[int] = set()

    def add_children(current_id: int) -> None:
        for child_id in index.children_by_parent.get(current_id, []):
            if child_id in seen:
                continue
            seen.add(child_id)
            result.append(child_id)
            add_children(child_id)
        for child_id in index.contained_by_storey.get(current_id, []):
            if child_id in seen:
                continue
            seen.add(child_id)
            result.append(child_id)
            add_children(child_id)

    add_children(entity_id)
    if not result:
        result.append(entity_id)
    return result


def resolve_visibility_target_ids(
    index: IfcStructureIndex | None,
    entity_id: int | None,
    *,
    selection_ids: list[int] | None = None,
    checked_ids: list[int] | None = None,
    selection_mode: str = "element",
) -> list[int]:
    if checked_ids:
        return _normalize_visibility_ids(checked_ids)
    if selection_ids is not None:
        return _normalize_visibility_ids(selection_ids)
    if entity_id is None:
        return []
    return _normalize_visibility_ids(collect_structure_selection_ids(index, entity_id, selection_mode=selection_mode))


class ViewerBridge(QObject):
    """Qt bridge for viewer events that will be expanded with element picking later."""

    elementClicked = Signal(str)
    toolbarAction = Signal(str)
    visibilityAction = Signal(str)

    @Slot(str)
    def reportElementClick(self, payload: str) -> None:
        self.elementClicked.emit(payload)

    @Slot(str)
    def reportToolbarAction(self, action: str) -> None:
        self.toolbarAction.emit(action)

    @Slot(str)
    def reportVisibilityAction(self, payload: str) -> None:
        self.visibilityAction.emit(payload)


class WorkspaceFileServer:
    """Small local file server for WebEngine-based viewers."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str = ""

    def start(self) -> None:
        if self._server is not None:
            return

        root = self.root
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/__file__":
                    params = urllib.parse.parse_qs(parsed.query)
                    raw_path = params.get("path", [""])[0]
                    if not raw_path:
                        self.send_error(400, "Missing path")
                        return
                    try:
                        file_path = Path(raw_path).resolve()
                        file_path.relative_to(root)
                    except Exception:
                        self.send_error(403, "Forbidden")
                        return
                    if not file_path.is_file():
                        self.send_error(404, "Not Found")
                        return
                    mime, _ = mimetypes.guess_type(str(file_path))
                    self.send_response(200)
                    self.send_header("Content-Type", mime or "application/octet-stream")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    with file_path.open("rb") as fh:
                        while True:
                            chunk = fh.read(1024 * 1024)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    return

                self.send_error(404, "Not Found")

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}/"
        thread = threading.Thread(target=self._server.serve_forever, name="WorkspaceFileServer", daemon=True)
        thread.start()
        self._thread = thread

    def stop(self) -> None:
        if self._server is None:
            return
        try:
            self._server.shutdown()
            self._server.server_close()
        finally:
            self._server = None
            self._thread = None
            self.base_url = ""

    def file_url(self, path: Path) -> str:
        self.start()
        safe_chars = ":/"
        return f"{self.base_url}__file__?path={urllib.parse.quote(str(path.resolve()), safe=safe_chars)}"

WORKSPACE_SERVER = WorkspaceFileServer(ROOT)

QSS = """
QMainWindow, QWidget {
    background: #f6f8fb;
    color: #0f172a;
    font-family: "Segoe UI";
    font-size: 12px;
}

QFrame#Header {
    background: #0f172a;
    border-bottom: 1px solid #1e293b;
}

QFrame#Header QLabel {
    background: transparent;
}

QLabel#HeaderTitle {
    color: white;
    font-size: 14px;
    font-weight: 700;
}

QLabel#HeaderBadge {
    color: #d7e3f1;
    background: #1f3344;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
}

QGroupBox {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    margin-top: 8px;
    background: white;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 4px;
}

QGroupBox:disabled {
    background: #f8fafc;
    border: 1px dashed #cbd5e1;
}

QGroupBox[activeState="enabled"] {
    border-color: #cbd5e1;
}

QGroupBox[activeState="disabled"] {
    background: #f8fafc;
    border: 1px dashed #cbd5e1;
}

QGroupBox:disabled::title {
    color: #94a3b8;
}

QGroupBox[activeState="disabled"]::title {
    color: #64748b;
}

QGroupBox:disabled QLabel#SectionNote {
    color: #94a3b8;
}

QFrame#SectionCard {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
}

QLabel#SectionTitle {
    color: #0f172a;
    font-weight: 700;
}

QLabel#SectionNote {
    color: #94a3b8;
    font-size: 11px;
    font-weight: 500;
}

QLabel#SectionStatusBadge {
    border: 1px solid transparent;
    border-radius: 999px;
    padding: 2px 9px;
    font-size: 10px;
    font-weight: 700;
}

QLabel#SectionStatusBadge[state="enabled"] {
    color: #166534;
    background: #dcfce7;
    border-color: #86efac;
}

QLabel#SectionStatusBadge[state="disabled"] {
    color: #475569;
    background: #e2e8f0;
    border-color: #cbd5e1;
}

QLabel#SectionCounter {
    color: #64748b;
    font-size: 11px;
    font-weight: 600;
}

QLabel#SectionCounter:disabled,
QLabel#SectionStatusBadge:disabled {
    color: inherit;
}

QFrame#SectionAccent {
    background: #cbd5e1;
    border-radius: 2px;
}

QFrame#SectionAccent[state="enabled"] {
    background: #2563eb;
}

QFrame#SectionAccent[state="disabled"] {
    background: #cbd5e1;
}

QLineEdit, QComboBox {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 28px;
}

QComboBox::drop-down {
    border: 0;
    width: 24px;
}

QPushButton, QToolButton {
    background: white;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    padding: 6px 12px;
    color: #475569;
}

QPushButton:hover, QToolButton:hover {
    background: #eef4ff;
    border-color: #93c5fd;
    color: #0f172a;
}

QPushButton[role="primary"] {
    background: #059669;
    border-color: #059669;
    color: white;
    font-weight: 700;
}

QPushButton[role="primary"]:hover {
    background: #047857;
    border-color: #047857;
    color: white;
}

QPushButton:disabled, QToolButton:disabled {
    color: #94a3b8;
    background: #f8fafc;
}

QPushButton[role="primary"]:disabled {
    background: #d1d5db;
    border-color: #cbd5e1;
    color: #94a3b8;
}

QPushButton[role="primary"][kind="run"]:disabled {
    background: #e5e7eb;
    border-color: #cbd5e1;
    color: #94a3b8;
}

QPushButton[role="primary"][kind="run"]:enabled {
    background: #059669;
    border-color: #059669;
    color: white;
}

QToolButton[disclosure="true"] {
    border: none;
    background: transparent;
    padding: 0;
    margin: 0;
    min-width: 16px;
    min-height: 16px;
    color: #64748b;
    font-size: 14px;
    font-weight: 700;
}

QToolButton[disclosure="true"]:hover {
    background: transparent;
    color: #0f172a;
}

QTabWidget::pane {
    border: 1px solid #e2e8f0;
    border-top: 0;
    background: white;
}

QTabBar::tab {
    background: white;
    border: 1px solid #e2e8f0;
    border-bottom: 0;
    padding: 7px 14px;
    margin-right: 4px;
    color: #64748b;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}

QTabBar::tab:selected {
    color: white;
    background: #13202c;
    border-color: #13202c;
    font-weight: 700;
    padding-bottom: 8px;
}

QTabBar::tab:hover:!selected {
    background: #f8fafc;
}

QSplitter::handle:vertical {
    background: #dbe4f0;
    height: 10px;
    margin: 3px 0;
    border-radius: 4px;
}

QSplitter::handle:vertical:hover {
    background: #94a3b8;
}

QSplitter::handle:horizontal {
    background: transparent;
    width: 6px;
    margin: 0 2px;
}

QSplitter::handle:horizontal:hover {
    background: #cbd5e1;
    width: 8px;
}

QScrollArea {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
}

QScrollBar:vertical {
    background: transparent;
    width: 12px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background: #cbd5e1;
    border-radius: 5px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background: #94a3b8;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
    width: 0;
    background: transparent;
    border: none;
}

QScrollBar::add-page:vertical,
QScrollBar::sub-page:vertical {
    background: transparent;
}

QTreeWidget {
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    background: white;
    alternate-background-color: #f8fafc;
}

QTreeWidget::item {
    height: 22px;
}

QTreeWidget::item:hover {
    background: #e0f2fe;
}

QTreeWidget::item:selected {
    background: #bfdbfe;
    color: #0f172a;
}

QTreeWidget::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
}

QTreeWidget::indicator:checked {
    border-color: #18a84a;
    background: #18a84a;
}

QTreeWidget::indicator:indeterminate {
    border-color: #3b82f6;
    background: #dbeafe;
}

QHeaderView::section {
    background: #f8fafc;
    color: #64748b;
    padding: 6px 8px;
    border: 0;
    border-bottom: 1px solid #e2e8f0;
    font-weight: 700;
}

QTextEdit {
    background: #0f172a;
    color: #94a3b8;
    border: 1px solid #1e293b;
    border-radius: 10px;
    font-family: Consolas;
    font-size: 10pt;
}

QProgressBar {
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    background: #f1f5f9;
    text-align: center;
    color: #475569;
    font-weight: 700;
    height: 20px;
}

QProgressBar::chunk {
    background: #18a84a;
    border-radius: 3px;
}

QCheckBox {
    spacing: 8px;
}

QCheckBox::indicator {
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
}

QCheckBox::indicator:checked {
    border-color: #18a84a;
    background: #18a84a;
}

QCheckBox::indicator:checked {
    image: none;
}

QWidget#StepRow {
    background: white;
    border-bottom: 1px solid #e2e8f0;
}

QWidget#StepRow:hover {
    background: #f8fafc;
}

QWidget#StepRow:disabled {
    background: #f8fafc;
    color: #94a3b8;
}

QWidget#StepRow:disabled QLabel {
    color: #94a3b8;
}

QWidget#StepRow:disabled QToolButton,
QWidget#StepRow:disabled QCheckBox {
    color: #94a3b8;
}

QWidget#StepRow:enabled QLabel {
    color: #0f172a;
}

QWidget#StepRow:enabled QToolButton,
QWidget#StepRow:enabled QCheckBox {
    color: #0f172a;
}

QWidget#StepRow[linkedSection="true"] {
    background: #f8fafc;
    border-left: 3px solid #0f172a;
}

QWidget#StepRow[linkedSection="true"] QLabel {
    color: #0f172a;
}

QWidget#StepRow[linkedSection="true"] QToolButton {
    background: #eff6ff;
}
"""


def available_scripts() -> list[Path]:
    excluded = {"process_ifc_ui.py", "process_ifc_qt.py"}
    scripts = [
        p for p in ROOT.glob("process_ifc*.py")
        if p.name not in excluded and not p.name.endswith("_run.py")
    ]
    preferred = ROOT / "process_ifc.py"
    return sorted(scripts, key=lambda p: (p != preferred, p.name.lower()))


def load_xlsx_importer():
    spec = importlib.util.spec_from_file_location("ifc_xlsx_importer", XLSX_IMPORTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load Excel importer: {XLSX_IMPORTER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProcessingWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        script: Path,
        source: Path,
        output: Path,
        steps: list[tuple[str, str]],
        visible_psets: set[str] | None = None,
        visible_pset_props: dict[str, set[str]] | None = None,
        spatial_name_overrides: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.script = script
        self.source = source
        self.output = output
        self.steps = steps
        self.visible_psets = visible_psets
        self.visible_pset_props = visible_pset_props
        self.spatial_name_overrides = spatial_name_overrides or {}

    def run(self) -> None:
        report_lines: list[str] = []
        step_stats: dict[str, object] = {}
        validation_messages: list[str] = []
        errors: list[str] = []
        t_total = time.perf_counter()

        def log(line: str = "") -> None:
            report_lines.append(line)
            self.log.emit(line + "\n")

        def progress(value: float, step_text: str) -> None:
            self.progress.emit(value, step_text)

        def write_reports(total_seconds: float) -> None:
            payload = build_processing_report_payload(
                source_ifc=self.source,
                output_ifc=self.output,
                selected_script=str(self.script),
                enabled_steps=[method for _label, method in self.steps],
                step_stats=step_stats,
                validation_messages=validation_messages,
                errors=errors,
                total_seconds=total_seconds,
            )
            report_json, report_md = write_processing_report_files(self.output, payload)
            log(f"Processing report JSON: {report_json}")
            log(f"Processing report MD: {report_md}")
            report_path = self.output.with_suffix(".report.txt")
            report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
            log(f"Report saved: {report_path}")

        try:
            progress(0.0, "0 / 0")
            log(f"Script: {self.script}")
            log(f"Source: {self.source}")
            log(f"Output: {self.output}")
            log(f"Size: {self.source.stat().st_size / 1_048_576:.1f} MB")
            log("Enabled functions:")
            for label, method in self.steps:
                log(f"  {label}  ({method})")
            log("")

            processor_cls = load_processor_class(self.script)
            proc = processor_cls(self.source)
            if self.visible_psets is not None and hasattr(proc, "visible_psets"):
                proc.visible_psets = set(self.visible_psets)
            if self.visible_pset_props is not None and hasattr(proc, "visible_pset_props"):
                proc.visible_pset_props = {k: set(v) for k, v in self.visible_pset_props.items()}
            if hasattr(proc, "spatial_name_overrides"):
                proc.spatial_name_overrides = dict(self.spatial_name_overrides)
            log(f"Parsed entities: {len(proc.types):,}")
            log(f"Max STEP id: #{proc.max_id:,}")
            log("")
            progress(5.0, "Read")

            total_units = len(self.steps) + 3
            completed_units = 1

            for index, (label, method) in enumerate(self.steps, start=1):
                fn = getattr(proc, method, None)
                if fn is None:
                    raise RuntimeError(f"Selected script has no method: {method}")
                t = time.perf_counter()
                result = fn()
                dt = time.perf_counter() - t
                log(f"{label} [{dt:.1f}s]")
                step_stats[method] = result
                if isinstance(result, dict):
                    for key, value in result.items():
                        if isinstance(value, (int, float)):
                            log(f"  {key}: {value:,}")
                        else:
                            log(f"  {key}: {value}")
                else:
                    log(f"  result: {result}")
                log("")
                completed_units += 1
                progress(completed_units / total_units * 100.0, f"{index} / {len(self.steps)}")

            if hasattr(proc, "validate"):
                log("-- Validation --")
                for line in proc.validate():
                    validation_messages.append(line)
                    log(f"  {line}")
                log("")
            else:
                skipped_message = "-- Validation skipped: selected script has no validate() --"
                validation_messages.append(skipped_message)
                log(skipped_message)
                log("")
            completed_units += 1
            progress(completed_units / total_units * 100.0, "Validate")

            t = time.perf_counter()
            if hasattr(proc, "write"):
                proc.write(self.output)
            else:
                raise RuntimeError("Selected script has no write(output) method.")
            write_dt = time.perf_counter() - t
            total_dt = time.perf_counter() - t_total
            log(f"Written: {self.output}")
            log(f"Output size: {self.output.stat().st_size / 1_048_576:.1f} MB")
            log(f"Write time: {write_dt:.1f}s")
            log(f"Total time: {total_dt:.1f}s")

            write_reports(total_dt)
            progress(100.0, "Done")
            self.finished.emit(f"Готово. IFC и отчет сохранены.\n{self.output}")
        except Exception:
            log("-- ERROR --")
            errors.append(traceback.format_exc())
            log(errors[-1])
            try:
                write_reports(time.perf_counter() - t_total)
            except Exception:
                log("-- REPORT ERROR --")
                log(traceback.format_exc())
            progress(0.0, "Error")
            self.failed.emit("Ошибка обработки. Подробности в отчете.")


class ExcelScanWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            self.log.emit(f"Scan parameters: {self.source}\n")
            self.progress.emit(5.0, "Scan")
            exporter = load_xlsx_exporter()
            groups = exporter.scan_parameter_groups(self.source)
            total_params = sum(len(params) for _group, params in groups)
            self.log.emit(f"Psets found: {len(groups):,}\n")
            self.log.emit(f"Parameters found: {total_params:,}\n")
            self.progress.emit(100.0, "Scanned")
            self.finished.emit(groups)
        except Exception:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit("Ошибка сканирования параметров. Подробности в отчете.")


class ExcelExportWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, source: Path, output: Path, selected: list[tuple[str, list[str]]]) -> None:
        super().__init__()
        self.source = source
        self.output = output
        self.selected = selected

    def run(self) -> None:
        try:
            self.log.emit(f"Excel export source: {self.source}\n")
            self.log.emit(f"Excel output: {self.output}\n")
            self.log.emit("Selected parameters:\n")
            for group, params in self.selected:
                self.log.emit(f"  {group}: {len(params)}\n")
            self.progress.emit(10.0, "Export")
            exporter = load_xlsx_exporter()
            rows_count, columns_count = exporter.export_elements_to_xlsx(self.source, self.output, self.selected)
            self.log.emit(f"Rows exported: {rows_count:,}\n")
            self.log.emit(f"Columns: {columns_count:,}\n")
            self.log.emit(f"Created: {self.output}\n")
            self.progress.emit(100.0, "Done")
            self.finished.emit(f"Готово. Excel-отчет сохранен: {self.output.name}")
        except Exception:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit("Ошибка выгрузки Excel. Подробности в отчете.")


class ExcelImportWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, source: Path, xlsx_path: Path, output: Path) -> None:
        super().__init__()
        self.source = source
        self.xlsx_path = xlsx_path
        self.output = output

    def run(self) -> None:
        try:
            self.log.emit(f"Excel import source IFC: {self.source}\n")
            self.log.emit(f"Excel import XLSX: {self.xlsx_path}\n")
            self.log.emit(f"Output IFC: {self.output}\n")
            self.progress.emit(10.0, "Import")
            importer = load_xlsx_importer()
            stats = importer.import_elements_from_xlsx(self.source, self.xlsx_path, self.output)
            for key, value in stats.items():
                self.log.emit(f"{key}: {value}\n")
            self.log.emit(f"Created: {self.output}\n")
            self.progress.emit(100.0, "Done")
            self.finished.emit(f"Готово. IFC обновлен: {self.output.name}")
        except Exception as exc:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit(f"Ошибка импорта Excel: {exc}")


class ViewerWebPage(QWebEnginePage if QWebEnginePage is not None else object):
    def __init__(self, console_sink: Callable[[str], None], parent: QObject | None = None) -> None:
        if QWebEnginePage is not None:
            super().__init__(parent)
        self._console_sink = console_sink

    if QWebEnginePage is not None:
        def javaScriptConsoleMessage(self, level, message, line_number, source_id):  # type: ignore[override]
            self._console_sink(f"{level}: {message} ({source_id}:{line_number})")
            return super().javaScriptConsoleMessage(level, message, line_number, source_id)


class StructureIndexWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            IFC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [sys.executable, str(IFC_BACKEND), "snapshot", str(self.source), str(IFC_CACHE_DIR)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                message = proc.stderr.strip() or proc.stdout.strip() or f"Backend exited with code {proc.returncode}"
                raise RuntimeError(message)
            cache_path = Path(proc.stdout.strip().splitlines()[-1])
            snapshot = json.loads(cache_path.read_text(encoding="utf-8"))
            self.finished.emit(snapshot)
        except Exception as exc:
            self.failed.emit(str(exc))


class IfcViewerPanel(QWidget):
    """Embedded viewer shell for IFC preview and That Open / Fragments integration."""

    def __init__(
        self,
        source_getter: Callable[[], str],
        output_getter: Callable[[], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._source_getter = source_getter
        self._output_getter = output_getter
        self._current_mode = "source"
        self._current_path = ""
        self._web_channel: QWebChannel | None = None
        self._viewer_bridge: ViewerBridge | None = None
        self._selected_element_payload: dict[str, object] = {}
        self._structure_index: IfcStructureIndex | None = None
        self._structure_item_by_entity: dict[int, QTreeWidgetItem] = {}
        self._selected_structure_item: QTreeWidgetItem | None = None
        self._current_structure_entity: int | None = None
        self._current_selection_ids: list[int] = []
        self._viewer_selection_echo_ids: set[int] = set()
        self._viewer_selection_echo_until = 0.0
        self._checked_structure_ids: list[int] = []
        self._selection_mode = "element"
        self._viewer_model_id: str | None = None
        self._structure_tree_updating = False
        self._structure_selection_sync_timer = QTimer(self)
        self._structure_selection_sync_timer.setSingleShot(True)
        self._structure_selection_sync_timer.timeout.connect(self._flush_pending_structure_selection_sync)
        self._pending_structure_selection_sync: tuple[int, bool, list[int] | None, bool] | None = None
        self._pending_structure_selection_focus = False
        self._structure_worker_thread: QThread | None = None
        self._structure_worker: StructureIndexWorker | None = None
        self._structure_load_path: Path | None = None
        self._pending_structure_path: Path | None = None
        self._structure_load_token = 0
        self._preview_loaded_key: tuple[object, ...] | None = None
        self._pending_preview_key: tuple[object, ...] | None = None
        self._viewer_page_loaded = False
        self._viewer_sanity_retry_key: tuple[object, ...] | None = None
        self._refresh_preview_force = False
        self._refresh_preview_timer = QTimer(self)
        self._refresh_preview_timer.setSingleShot(True)
        self._refresh_preview_timer.timeout.connect(self.refresh_preview)
        self.viewer_controls_body: QWidget | None = None
        self.viewer_controls_toggle: QToolButton | None = None
        self.selection_mode_button: QToolButton | None = None
        self.visibility_hide_button: QPushButton | None = None
        self.visibility_isolate_button: QPushButton | None = None
        self.visibility_show_all_button: QPushButton | None = None
        self.structure_body: QWidget | None = None
        self.structure_toggle: QToolButton | None = None
        self.structure_tree_panel: QWidget | None = None
        self.structure_splitter: QSplitter | None = None
        self._structure_splitter_saved_sizes: list[int] | None = None
        self._build_ui()
        self._install_bridge()
        self.refresh_preview()

    def _structure_check_mark(self, state: Qt.CheckState) -> str:
        if state == Qt.Checked:
            return "☑"
        if state == Qt.PartiallyChecked:
            return "◪"
        return "☐"

    def _refresh_structure_item_label(self, item: QTreeWidgetItem) -> None:
        item.setText(0, self._structure_check_mark(item.checkState(0)))
        item.setTextAlignment(0, Qt.AlignCenter)

    def _structure_item_kind(self, item: QTreeWidgetItem) -> str:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            return "group"
        entity_id = raw if isinstance(raw, int) else None
        index = self._structure_index
        if entity_id is None or index is None:
            return "element"
        typ = index.node_kind(entity_id)
        if typ == "IFCBUILDINGSTOREY":
            return "storey"
        if typ == "IFCELEMENTASSEMBLY":
            return "assembly"
        if typ in SPATIAL_TYPES:
            return "spatial"
        return "element"

    def _apply_structure_item_style(self, item: QTreeWidgetItem, *, selected: bool = False) -> None:
        kind = self._structure_item_kind(item)
        if selected:
            bg = QColor("#dbeafe")
            fg = QColor("#0f172a")
            bold = True
        elif kind == "storey":
            bg = QColor("#eff6ff")
            fg = QColor("#1e3a8a")
            bold = True
        elif kind == "group":
            bg = QColor("#f0fdf4")
            fg = QColor("#166534")
            bold = True
        elif kind == "assembly":
            bg = QColor("#fff7ed")
            fg = QColor("#9a3412")
            bold = True
        elif kind == "spatial":
            bg = QColor("#f8fafc")
            fg = QColor("#0f172a")
            bold = True
        else:
            bg = QColor()
            fg = QColor("#0f172a")
            bold = False
        for column in range(4):
            if bg.isValid():
                item.setBackground(column, QBrush(bg))
            else:
                item.setBackground(column, QBrush())
            if fg.isValid():
                item.setForeground(column, QBrush(fg))
            else:
                item.setForeground(column, QBrush())
        font = item.font(1)
        font.setBold(bold)
        for column in range(1, 4):
            item.setFont(column, font)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.viewer_splitter = QSplitter(Qt.Horizontal)
        self.viewer_splitter.setChildrenCollapsible(False)

        left = QFrame()
        left.setObjectName("SectionCard")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_layout.setSpacing(10)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        title = QLabel("Viewer Controls")
        title.setObjectName("SectionTitle")
        badge = QLabel("shell")
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "enabled")
        self.viewer_controls_toggle = QToolButton()
        self.viewer_controls_toggle.setProperty("disclosure", True)
        self.viewer_controls_toggle.setText("▸")
        self.viewer_controls_toggle.setToolTip("Expand viewer controls")
        self.viewer_controls_toggle.setCursor(Qt.PointingHandCursor)
        self.viewer_controls_toggle.clicked.connect(self.toggle_viewer_controls)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(badge)
        header_layout.addWidget(self.viewer_controls_toggle)
        left_layout.addWidget(header)

        self.viewer_controls_body = QWidget()
        body_layout = QVBoxLayout(self.viewer_controls_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(10)

        note = QLabel(
            "This tab is the embedded viewer foundation. It is wired to the current IFC file "
            "selection and is ready for That Open loading, tree sync, and storey navigation."
        )
        note.setObjectName("SectionNote")
        note.setWordWrap(True)
        body_layout.addWidget(note)

        form = QWidget()
        form_layout = QGridLayout(form)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setHorizontalSpacing(8)
        form_layout.setVerticalSpacing(6)

        self.model_combo = QComboBox()
        self.model_combo.addItems(["Source IFC", "Output IFC"])
        self.model_combo.currentIndexChanged.connect(lambda _index: self.request_refresh_preview())
        form_layout.addWidget(QLabel("Model"), 0, 0)
        form_layout.addWidget(self.model_combo, 0, 1)

        self.load_button = QPushButton("Preview")
        self.load_button.clicked.connect(lambda _checked=False: self.request_refresh_preview(0, force=True))
        form_layout.addWidget(QLabel("Action"), 1, 0)
        form_layout.addWidget(self.load_button, 1, 1)

        self.reload_button = QPushButton("Reload")
        self.reload_button.clicked.connect(lambda _checked=False: self.request_refresh_preview(0, force=True))
        form_layout.addWidget(QLabel(""), 2, 0)
        form_layout.addWidget(self.reload_button, 2, 1)

        self.current_path_edit = QLineEdit()
        self.current_path_edit.setReadOnly(True)
        self.current_path_edit.setPlaceholderText("Selected IFC path")
        form_layout.addWidget(QLabel("Path"), 3, 0)
        form_layout.addWidget(self.current_path_edit, 3, 1)

        self.model_info_label = QLabel("Choose Source IFC or Output IFC to preview details here.")
        self.model_info_label.setWordWrap(True)
        self.model_info_label.setStyleSheet("color: #475569; line-height: 1.4;")
        form_layout.addWidget(QLabel("Info"), 4, 0, Qt.AlignTop)
        form_layout.addWidget(self.model_info_label, 4, 1)

        form_layout.setColumnStretch(1, 1)
        body_layout.addWidget(form)
        self.viewer_controls_body.setVisible(False)
        left_layout.addWidget(self.viewer_controls_body)

        left_layout.addWidget(self._make_structure_box(), 1)

        right = QFrame()
        right.setObjectName("SectionCard")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(12, 12, 12, 12)
        right_layout.setSpacing(8)

        right_header = QWidget()
        right_header_layout = QHBoxLayout(right_header)
        right_header_layout.setContentsMargins(0, 0, 0, 0)
        right_header_layout.setSpacing(8)
        right_title = QLabel("Embedded View")
        right_title.setObjectName("SectionTitle")
        self.viewer_state_badge = QLabel("Ready")
        self.viewer_state_badge.setObjectName("SectionStatusBadge")
        self.viewer_state_badge.setProperty("state", "enabled")
        right_header_layout.addWidget(right_title)
        right_header_layout.addStretch(1)
        right_header_layout.addWidget(self.viewer_state_badge)
        right_layout.addWidget(right_header)

        if QWebEngineView is not None:
            self.web_view: QWidget = QWebEngineView()
            self.web_view.setMinimumHeight(460)
            self.web_view.setFocusPolicy(Qt.StrongFocus)
            if QWebEnginePage is not None and isinstance(self.web_view, QWebEngineView):
                self.web_view.setPage(ViewerWebPage(self._on_viewer_console_message, self.web_view))
            self.web_view.loadFinished.connect(self._on_viewer_load_finished)
            if QWebEngineSettings is not None:
                settings = self.web_view.page().settings()
                settings.setAttribute(QWebEngineSettings.WebGLEnabled, True)
                settings.setAttribute(QWebEngineSettings.Accelerated2dCanvasEnabled, True)
                settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
                settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
                settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
            if hasattr(self.web_view.page(), "renderProcessTerminated"):
                self.web_view.page().renderProcessTerminated.connect(self._on_viewer_render_process_terminated)
            right_layout.addWidget(self.web_view, 1)
        else:  # pragma: no cover - fallback only used on reduced builds
            fallback = QLabel(
                "QtWebEngine is not available in this build.\n"
                "The viewer shell will be enabled once PySide6.QtWebEngineWidgets is packaged."
            )
            fallback.setAlignment(Qt.AlignCenter)
            fallback.setWordWrap(True)
            fallback.setMinimumHeight(460)
            fallback.setStyleSheet("color: #64748b; padding: 24px; border: 1px dashed #cbd5e1; border-radius: 10px;")
            self.web_view = fallback
            right_layout.addWidget(fallback, 1)

        self.viewer_splitter.addWidget(left)
        self.viewer_splitter.addWidget(right)
        self.viewer_splitter.setStretchFactor(0, 3)
        self.viewer_splitter.setStretchFactor(1, 2)
        self.viewer_splitter.setSizes([920, 680])
        layout.addWidget(self.viewer_splitter, 1)

    def _install_bridge(self) -> None:
        if QWebChannel is None or not hasattr(self, "web_view"):
            return
        if QWebEngineView is None or not isinstance(self.web_view, QWebEngineView):
            return

        self._web_channel = QWebChannel(self.web_view.page())
        self._viewer_bridge = ViewerBridge(self)
        self._viewer_bridge.elementClicked.connect(self._on_bridge_element_clicked)
        self._viewer_bridge.toolbarAction.connect(self._on_bridge_toolbar_action)
        self._viewer_bridge.visibilityAction.connect(self._on_bridge_visibility_action)
        self._web_channel.registerObject("viewerBridge", self._viewer_bridge)
        self.web_view.page().setWebChannel(self._web_channel)

    def _on_viewer_load_finished(self, ok: bool) -> None:
        self._viewer_page_loaded = bool(ok)
        if ok:
            self._preview_loaded_key = self._pending_preview_key
            QTimer.singleShot(700, self._check_viewer_document_ready)
        else:
            self._preview_loaded_key = None
        self._pending_preview_key = None

    def _check_viewer_document_ready(self) -> None:
        page = self._viewer_page()
        if page is None or not self._viewer_page_loaded:
            return

        def handle_ready(is_ready: object) -> None:
            if bool(is_ready):
                self._viewer_sanity_retry_key = None
                self.viewer_state_badge.setText("Viewer loaded")
                self.viewer_state_badge.setProperty("state", "enabled")
                self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
                self.viewer_state_badge.style().polish(self.viewer_state_badge)
                self.viewer_state_badge.update()
                return
            current_key = self._preview_loaded_key
            if current_key is None or self._viewer_sanity_retry_key == current_key:
                self.viewer_state_badge.setText("Viewer error")
                self.viewer_state_badge.setProperty("state", "disabled")
                self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
                self.viewer_state_badge.style().polish(self.viewer_state_badge)
                self.viewer_state_badge.update()
                return
            self._viewer_sanity_retry_key = current_key
            self._preview_loaded_key = None
            self._viewer_page_loaded = False
            self.request_refresh_preview(0, force=True)

        page.runJavaScript(
            "Boolean(document.body && document.getElementById('viewerTitle') && document.getElementById('viewport'))",
            handle_ready,
        )

    def _on_viewer_render_process_terminated(self, *args: object) -> None:
        self._viewer_page_loaded = False
        self._preview_loaded_key = None
        self._pending_preview_key = None
        self.request_refresh_preview(250, force=True)

    def _on_bridge_element_clicked(self, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            data = {"raw": payload}
        model_id = data.get("modelId")
        if isinstance(model_id, (str, int)) and model_id is not None:
            self._viewer_model_id = str(model_id)
        local_id = data.get("localId")
        try:
            entity_id = int(local_id) if local_id is not None else None
        except (TypeError, ValueError):
            entity_id = None
        if entity_id is not None and self._should_ignore_bridge_selection(entity_id):
            return
        if self._selected_element_payload and self._selection_payload_key(self._selected_element_payload) == self._selection_payload_key(data):
            return
        self._viewer_selection_echo_ids = set()
        self._viewer_selection_echo_until = 0.0
        self._selected_element_payload = data
        if entity_id is not None:
            self._queue_structure_selection_sync(
                entity_id,
                zoom=False,
                selection_ids=[entity_id],
                silent=True,
                focus=False,
            )
        self._sync_selected_element_panel()

    def _selection_payload_key(self, payload: dict[str, object] | None) -> tuple[object, object, object, object]:
        if not isinstance(payload, dict):
            return (None, None, None, None)
        return (
            payload.get("cleared"),
            payload.get("modelId"),
            payload.get("localId"),
            payload.get("globalId"),
        )

    def _should_ignore_bridge_selection(self, entity_id: int) -> bool:
        index = self._structure_index
        if index is None:
            return False
        if self._is_recent_viewer_selection_echo(entity_id):
            return True
        if index.node_kind(entity_id) not in SPATIAL_TYPES:
            return False
        current_ids = [item_id for item_id in self._current_selection_ids if isinstance(item_id, int)]
        current = self._current_structure_entity
        if current is not None and current not in current_ids:
            current_ids.append(current)
        if not current_ids or entity_id in current_ids:
            return False
        for selected_id in current_ids:
            ancestor = selected_id
            while ancestor is not None:
                ancestor = index.parent_by_child.get(ancestor)
                if ancestor == entity_id:
                    return True
        return False

    def _is_recent_viewer_selection_echo(self, entity_id: int) -> bool:
        if not self._viewer_selection_echo_ids or time.monotonic() > self._viewer_selection_echo_until:
            self._viewer_selection_echo_ids = set()
            return False
        if entity_id in self._viewer_selection_echo_ids:
            return True
        index = self._structure_index
        if index is None or index.node_kind(entity_id) not in SPATIAL_TYPES:
            return False
        for selected_id in self._viewer_selection_echo_ids:
            ancestor = selected_id
            while ancestor is not None:
                ancestor = index.parent_by_child.get(ancestor)
                if ancestor == entity_id:
                    return True
        return False

    def _on_bridge_toolbar_action(self, action: str) -> None:
        self.model_info_label.setText(f"Viewer toolbar action: {action}")

    def _on_bridge_visibility_action(self, payload: str) -> None:
        try:
            data = json.loads(payload) if payload else {}
        except json.JSONDecodeError:
            data = {"message": payload or ""}
        message = str(data.get("message") or data.get("status") or payload or "")
        if message:
            self._set_visibility_status(message)
        if not data.get("ok", True):
            self.model_info_label.setText(f"Visibility action failed: {message}")

    def _set_visibility_status(self, text: str) -> None:
        if hasattr(self, "visibility_state_label") and self.visibility_state_label is not None:
            self.visibility_state_label.setText(text)

    def _current_structure_action_item(self) -> QTreeWidgetItem | None:
        if hasattr(self, "structure_tree") and self.structure_tree is not None:
            item = self.structure_tree.currentItem()
            if item is not None and item.text(1) != "Loading members":
                return item
        if self._selected_structure_item is not None and self._selected_structure_item.text(1) != "Loading members":
            return self._selected_structure_item
        return None

    def _selected_visibility_ids(self) -> tuple[int | None, list[int], str]:
        checked_ids = self._checked_structure_selection_ids()
        if checked_ids:
            entity_id = None
            item = self._current_structure_action_item()
            if item is not None:
                entity_id, _selection_ids = self._structure_entity_from_item(item)
            if entity_id is None:
                entity_id = self._current_structure_entity
            return entity_id, checked_ids, "checked"

        item = self._current_structure_action_item()
        if item is None:
            return None, [], "No active tree row selected."
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if entity_id is None:
            return None, [], "No active tree row selected."
        active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
        return entity_id, active_ids, "active"

    def _build_visibility_payload(self, entity_id: int | None, selection_ids: list[int]) -> dict[str, object]:
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in selection_ids
            if isinstance(item_id, int) and self._structure_index is not None and self._structure_index._global_id(item_id)
        ]
        payload: dict[str, object] = {
            "entityId": entity_id,
            "localIds": selection_ids,
            "globalIds": global_ids,
            "selectionSource": "checked" if self._checked_structure_selection_ids() else "active",
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        return payload

    def _dispatch_visibility_action(self, action: str) -> None:
        if self._structure_index is None:
            self._set_visibility_status("Select an IFC model first.")
            return
        if action == "showAll":
            payload: dict[str, object] = {}
            if self._viewer_model_id:
                payload["modelId"] = self._viewer_model_id
            payload_json = json.dumps(payload)
            failure_json = json.dumps(
                {"ok": False, "action": "showAll", "message": "Visibility controller is not ready."}
            )
            self._run_viewer_js(
                "(function retryVisibility(attempts) {"
                "  const controller = window.__viewerVisibilityController;"
                "  if (controller && typeof controller.showAll === 'function') {"
                "    controller.showAll("
                + payload_json
                + ");"
                "    return;"
                "  }"
                "  if (attempts > 0) {"
                "    window.setTimeout(() => retryVisibility(attempts - 1), 100);"
                "    return;"
                "  }"
                "  if (window.__thatOpenBridge && typeof window.__thatOpenBridge.reportVisibilityAction === 'function') {"
                "    window.__thatOpenBridge.reportVisibilityAction("
                + failure_json
                + ");"
                "  }"
                "})(6);"
            )
            return

        entity_id, selection_ids, source = self._selected_visibility_ids()
        if not selection_ids:
            self._set_visibility_status(source)
            return
        payload = self._build_visibility_payload(entity_id, selection_ids)
        payload["selectionSource"] = source
        payload_json = json.dumps(payload)
        failure_json = json.dumps({"ok": False, "action": action, "message": "Visibility controller is not ready."})
        controller_name = f"controller.{action}"
        self._run_viewer_js(
            "(function retryVisibility(attempts) {"
            "  const controller = window.__viewerVisibilityController;"
            "  if (controller && typeof "
            + controller_name
            + " === 'function') {"
            + "    "
            + controller_name
            + "("
            + payload_json
            + ");"
            "    return;"
            "  }"
            "  if (attempts > 0) {"
            "    window.setTimeout(() => retryVisibility(attempts - 1), 100);"
            "    return;"
            "  }"
            "  if (window.__thatOpenBridge && typeof window.__thatOpenBridge.reportVisibilityAction === 'function') {"
            "    window.__thatOpenBridge.reportVisibilityAction("
            + failure_json
            + ");"
            "  }"
            "})(6);"
        )

    def toggle_viewer_controls(self) -> None:
        if self.viewer_controls_body is None or self.viewer_controls_toggle is None:
            return
        collapsed = self.viewer_controls_body.isVisible()
        self.viewer_controls_body.setVisible(not collapsed)
        self.viewer_controls_toggle.setText("▸" if collapsed else "▾")
        self.viewer_controls_toggle.setToolTip("Expand viewer controls" if collapsed else "Collapse viewer controls")

    def _viewer_page(self):
        if QWebEngineView is None or not hasattr(self, "web_view"):
            return None
        if not isinstance(self.web_view, QWebEngineView):
            return None
        return self.web_view.page()

    def _on_viewer_console_message(self, message: str) -> None:
        message = str(message)
        self._last_viewer_console_message = message
        is_error = message.startswith("JavaScriptConsoleMessageLevel.ErrorMessageLevel:") or message.startswith(
            "JavaScriptConsoleMessageLevel.FatalMessageLevel:"
        )
        if is_error:
            self.model_info_label.setText(message[:240])
            self.viewer_state_badge.setText("JS error")
            self.viewer_state_badge.setProperty("state", "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
        else:
            self._last_viewer_console_warning = message

    def _run_viewer_js(self, script: str) -> None:
        page = self._viewer_page()
        if page is None:
            return
        page.runJavaScript(script)

    def _focus_viewer(self) -> None:
        if QWebEngineView is not None and isinstance(getattr(self, "web_view", None), QWebEngineView):
            self.web_view.setFocus(Qt.OtherFocusReason)
        self._run_viewer_js(
                "const focusViewportEl = document.getElementById('viewport');"
                "if (focusViewportEl) { focusViewportEl.focus({ preventScroll: true }); }"
            )

    def toggle_selection_mode(self) -> None:
        self._selection_mode = "assembly" if self._selection_mode == "element" else "element"
        if self.selection_mode_button is not None:
            self.selection_mode_button.blockSignals(True)
            self.selection_mode_button.setChecked(self._selection_mode == "assembly")
            self.selection_mode_button.setText("Assembly" if self._selection_mode == "assembly" else "Element")
            self.selection_mode_button.setToolTip(
                "Switch viewer selection mode to element"
                if self._selection_mode == "assembly"
                else "Switch viewer selection mode to assembly"
            )
            self.selection_mode_button.blockSignals(False)
        if self._current_structure_entity is not None:
            self._sync_structure_selection(self._current_structure_entity, zoom=False)

    def _count_model_entities(self, index: IfcStructureIndex) -> int:
        total = 0
        for entity_id, entity_type in index.processor.types.items():
            if entity_id in index.processor.deleted:
                continue
            if entity_type in NON_ELEMENT:
                continue
            total += 1
        return total

    def _update_viewer_model_count(self, count: int | None) -> None:
        text = "-" if count is None else f"{count:,}"
        self._run_viewer_js(
            "const el = document.getElementById('viewerElementCount');"
            f"if (el) {{ el.textContent = {json.dumps(text)}; }}"
        )

    def _collect_selection_ids(self, entity_id: int) -> list[int]:
        return collect_structure_selection_ids(self._structure_index, entity_id, selection_mode=self._selection_mode)

    def _sync_viewer_selection(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = False,
    ) -> None:
        if self._structure_index is None:
            return
        ids = selection_ids if selection_ids is not None else self._collect_selection_ids(entity_id)
        if not zoom and ids == self._current_selection_ids and entity_id == self._current_structure_entity:
            return
        if not ids:
            self._current_selection_ids = []
            self._run_viewer_js(
                "(function retryClear(attempts) {"
                "  const controller = window.__viewerSelectionController;"
                "  if (controller && typeof controller.clear === 'function') {"
                "    controller.clear();"
                "    return;"
                "  }"
                "  if (attempts > 0) {"
                "    window.setTimeout(() => retryClear(attempts - 1), 100);"
                "  }"
                "})(6);"
            )
            return
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in ids
            if isinstance(item_id, int) and self._structure_index._global_id(item_id)
        ]
        self._current_selection_ids = ids
        if silent:
            self._viewer_selection_echo_ids = {item_id for item_id in ids if isinstance(item_id, int)}
            self._viewer_selection_echo_until = time.monotonic() + 1.2
        payload = {
            "entityId": entity_id,
            "localIds": ids,
            "globalIds": global_ids,
            "zoom": zoom,
            "silent": silent,
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        self._run_viewer_js(
            "(function retrySelect(attempts) {"
            "  const controller = window.__viewerSelectionController;"
            "  if (controller && typeof controller.select === 'function') {"
            "    controller.select("
            + json.dumps(payload)
            + ");"
            "    return;"
            "  }"
            "  if (attempts > 0) {"
            "    window.setTimeout(() => retrySelect(attempts - 1), 100);"
            "  }"
            "})(6);"
        )

    def _zoom_viewer_selection(
        self,
        entity_id: int,
        *,
        selection_ids: list[int] | None = None,
    ) -> None:
        if self._structure_index is None:
            return
        ids = selection_ids if selection_ids is not None else self._collect_selection_ids(entity_id)
        if not ids:
            return
        global_ids = [
            self._structure_index._global_id(item_id)
            for item_id in ids
            if isinstance(item_id, int) and self._structure_index._global_id(item_id)
        ]
        payload = {
            "entityId": entity_id,
            "localIds": ids,
            "globalIds": global_ids,
            "zoom": True,
        }
        if self._viewer_model_id:
            payload["modelId"] = self._viewer_model_id
        model_id_js = json.dumps(payload.get("modelId") or self._viewer_model_id or "")
        ids_js = json.dumps(ids)
        self._run_viewer_js(
            "(function retryFocus(attempts) {"
            "  const controller = window.__viewerSelectionController;"
            "  if (controller && typeof controller.focus === 'function') {"
            f"    controller.focus({model_id_js}, {ids_js});"
            "    return;"
            "  }"
            "  if (attempts > 0) {"
            "    window.setTimeout(() => retryFocus(attempts - 1), 100);"
            "  }"
            "})(6);"
        )

    def _sync_structure_selection(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = True,
    ) -> None:
        self._select_structure_entity(entity_id, None)
        active_ids = selection_ids if selection_ids is not None else self._active_structure_selection_ids(entity_id)
        self._sync_viewer_selection(entity_id, zoom=zoom, selection_ids=active_ids, silent=silent)

    def _queue_structure_selection_sync(
        self,
        entity_id: int,
        *,
        zoom: bool = False,
        selection_ids: list[int] | None = None,
        silent: bool = True,
        focus: bool = True,
    ) -> None:
        self._pending_structure_selection_sync = (entity_id, zoom, selection_ids, silent)
        self._pending_structure_selection_focus = focus
        self._structure_selection_sync_timer.start(80)

    def _flush_pending_structure_selection_sync(self) -> None:
        pending = self._pending_structure_selection_sync
        if pending is None:
            return
        self._pending_structure_selection_sync = None
        entity_id, zoom, selection_ids, silent = pending
        self._sync_viewer_selection(entity_id, zoom=zoom, selection_ids=selection_ids, silent=silent)
        if getattr(self, "_pending_structure_selection_focus", False):
            QTimer.singleShot(0, self._focus_viewer)
        self._pending_structure_selection_focus = False

    def _make_structure_box(self) -> QGroupBox:
        box = QFrame()
        box.setObjectName("SectionCard")
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(12, 12, 12, 12)
        box_layout.setSpacing(10)

        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        title = QLabel("IFC structure")
        title.setObjectName("SectionTitle")
        badge = QLabel("tree")
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "enabled")
        self.structure_toggle = QToolButton()
        self.structure_toggle.setProperty("disclosure", True)
        self.structure_toggle.setText("▾")
        self.structure_toggle.setToolTip("Collapse IFC structure tree")
        self.structure_toggle.setCursor(Qt.PointingHandCursor)
        self.structure_toggle.clicked.connect(self.toggle_structure_tree)
        header_layout.addWidget(title)
        header_layout.addStretch(1)
        header_layout.addWidget(badge)
        self.selection_mode_button = QToolButton()
        self.selection_mode_button.setCheckable(True)
        self.selection_mode_button.setChecked(False)
        self.selection_mode_button.setText("Element")
        self.selection_mode_button.setToolTip("Switch viewer selection mode to assembly")
        self.selection_mode_button.clicked.connect(self.toggle_selection_mode)
        header_layout.addWidget(self.selection_mode_button)
        header_layout.addWidget(self.structure_toggle)
        box_layout.addWidget(header)

        self.structure_body = QWidget()
        body_layout = QVBoxLayout(self.structure_body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(8)

        self.selected_element_title = QLabel("No element selected")
        self.selected_element_title.setWordWrap(True)
        self.selected_element_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #0f172a;")
        body_layout.addWidget(self.selected_element_title)

        self.selected_element_meta = QLabel("Select a node in the tree or click an element in the viewer.")
        self.selected_element_meta.setWordWrap(True)
        self.selected_element_meta.setStyleSheet("color: #475569; line-height: 1.4;")
        body_layout.addWidget(self.selected_element_meta)

        self.selected_storey_label = QLabel("Storey: -")
        self.selected_storey_label.setWordWrap(True)
        self.selected_storey_label.setStyleSheet("color: #0f172a; font-weight: 600;")
        body_layout.addWidget(self.selected_storey_label)

        self.structure_state_label = QLabel("Tree visible")
        self.structure_state_label.setObjectName("SectionNote")
        self.structure_state_label.setWordWrap(True)
        self.structure_state_label.setStyleSheet("color: #64748b; font-weight: 600;")
        body_layout.addWidget(self.structure_state_label)

        visibility_bar = QWidget()
        visibility_layout = QHBoxLayout(visibility_bar)
        visibility_layout.setContentsMargins(0, 0, 0, 0)
        visibility_layout.setSpacing(6)
        visibility_caption = QLabel("Visibility")
        visibility_caption.setObjectName("SectionNote")
        visibility_layout.addWidget(visibility_caption)
        self.visibility_hide_button = QPushButton("Hide")
        self.visibility_hide_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("hide"))
        visibility_layout.addWidget(self.visibility_hide_button)
        self.visibility_isolate_button = QPushButton("Isolate")
        self.visibility_isolate_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("isolate"))
        visibility_layout.addWidget(self.visibility_isolate_button)
        self.visibility_show_all_button = QPushButton("Show All")
        self.visibility_show_all_button.clicked.connect(lambda _checked=False: self._dispatch_visibility_action("showAll"))
        visibility_layout.addWidget(self.visibility_show_all_button)
        visibility_layout.addStretch(1)
        body_layout.addWidget(visibility_bar)

        self.visibility_state_label = QLabel("Visibility: ready")
        self.visibility_state_label.setObjectName("SectionNote")
        self.visibility_state_label.setWordWrap(True)
        self.visibility_state_label.setStyleSheet("color: #475569; font-weight: 600;")
        body_layout.addWidget(self.visibility_state_label)

        self.structure_splitter = QSplitter(Qt.Vertical)
        self.structure_splitter.setChildrenCollapsible(False)

        tree_panel = QFrame()
        tree_layout = QVBoxLayout(tree_panel)
        tree_layout.setContentsMargins(0, 0, 0, 0)
        tree_layout.setSpacing(6)
        tree_caption = QLabel("Hierarchy")
        tree_caption.setObjectName("SectionNote")
        tree_layout.addWidget(tree_caption)

        self.structure_tree = QTreeWidget()
        self.structure_tree.setHeaderLabels(["Sel", "Type", "Name", "Description"])
        self.structure_tree.setAlternatingRowColors(True)
        self.structure_tree.setRootIsDecorated(True)
        self.structure_tree.setIndentation(16)
        self.structure_tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.structure_tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.structure_tree.setMinimumHeight(280)
        self.structure_tree.setColumnWidth(0, 160)
        self.structure_tree.setColumnWidth(1, 132)
        self.structure_tree.setColumnWidth(2, 220)
        self.structure_tree.setStyleSheet(
            "QTreeWidget::indicator, QTreeView::indicator {"
            " width: 16px;"
            " height: 16px;"
            " margin-left: 4px;"
            " margin-right: 4px;"
            " border-radius: 3px;"
            " border: 1px solid #64748b;"
            " background: #ffffff;"
            "}"
            "QTreeWidget::indicator:checked, QTreeView::indicator:checked {"
            " border-color: #18a84a;"
            " background: #18a84a;"
            "}"
            "QTreeWidget::indicator:indeterminate, QTreeView::indicator:indeterminate {"
            " border-color: #3b82f6;"
            " background: #dbeafe;"
            "}"
            "QTreeWidget::item {"
            " padding-top: 1px;"
            " padding-bottom: 1px;"
            "}"
        )
        self.structure_tree.itemClicked.connect(self._on_structure_item_clicked)
        self.structure_tree.itemPressed.connect(self._on_structure_item_pressed)
        self.structure_tree.itemChanged.connect(self._on_structure_item_changed)
        self.structure_tree.itemDoubleClicked.connect(self._on_structure_item_double_clicked)
        self.structure_tree.itemActivated.connect(self._on_structure_item_double_clicked)
        self.structure_tree.itemExpanded.connect(self._on_structure_item_expanded)
        tree_layout.addWidget(self.structure_tree, 1)
        self.structure_tree_panel = tree_panel

        detail_panel = QFrame()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)
        detail_caption = QLabel("Details")
        detail_caption.setObjectName("SectionNote")
        detail_layout.addWidget(detail_caption)

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        self.detail_tabs = tabs
        self.properties_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.location_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.classification_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        self.relations_tree = self._make_detail_tree(["Name", "Value", "Unit"])
        tabs.addTab(self.properties_tree, "Properties")
        tabs.addTab(self.location_tree, "Location")
        tabs.addTab(self.classification_tree, "Classification")
        tabs.addTab(self.relations_tree, "Relations")
        detail_layout.addWidget(tabs, 1)

        self.structure_splitter.addWidget(tree_panel)
        self.structure_splitter.addWidget(detail_panel)
        self.structure_splitter.setStretchFactor(0, 3)
        self.structure_splitter.setStretchFactor(1, 2)
        self.structure_splitter.setSizes([520, 260])
        body_layout.addWidget(self.structure_splitter, 1)

        box_layout.addWidget(self.structure_body)
        return box

    def _make_detail_tree(self, headers: list[str]) -> QTreeWidget:
        tree = QTreeWidget()
        tree.setHeaderLabels(headers)
        tree.setAlternatingRowColors(True)
        tree.setRootIsDecorated(True)
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setSelectionMode(QAbstractItemView.SingleSelection)
        tree.setMinimumHeight(160)
        tree.setColumnWidth(0, 160)
        tree.setColumnWidth(1, 220)
        tree.setColumnWidth(2, 90)
        return tree

    def _clear_detail_tree(self, tree: QTreeWidget) -> None:
        tree.blockSignals(True)
        tree.clear()
        tree.blockSignals(False)

    def _clear_structure_details(self) -> None:
        self.selected_element_title.setText("No element selected")
        self.selected_element_meta.setText("Select a node in the tree or click an element in the viewer.")
        self.selected_storey_label.setText("Storey: -")
        for tree in (self.properties_tree, self.location_tree, self.classification_tree, self.relations_tree):
            self._clear_detail_tree(tree)

    def _set_detail_rows(self, tree: QTreeWidget, rows: list[tuple[str, str, str]]) -> None:
        self._clear_detail_tree(tree)
        for name, value, unit in rows:
            tree.addTopLevelItem(QTreeWidgetItem([name, value, unit]))
        tree.resizeColumnToContents(0)
        tree.resizeColumnToContents(1)

    def _set_grouped_detail_rows(self, tree: QTreeWidget, groups: dict[str, list[tuple[str, str, str]]]) -> None:
        self._clear_detail_tree(tree)
        for group_name, rows in groups.items():
            group_item = QTreeWidgetItem([group_name, "", ""])
            group_item.setFirstColumnSpanned(False)
            tree.addTopLevelItem(group_item)
            for name, value, unit in rows:
                child = QTreeWidgetItem([name, value, unit])
                group_item.addChild(child)
            group_item.setExpanded(True)
        tree.resizeColumnToContents(0)
        tree.resizeColumnToContents(1)

    def _clear_structure_tree(self) -> None:
        self._structure_item_by_entity.clear()
        self._selected_structure_item = None
        self._current_structure_entity = None
        self._current_selection_ids = []
        self._checked_structure_ids = []
        self.structure_tree.blockSignals(True)
        self.structure_tree.clear()
        self.structure_tree.blockSignals(False)
        self.structure_tree.addTopLevelItem(QTreeWidgetItem(["", "IFC structure", "Loading or no model", ""]))
        self._set_visibility_status("Visibility: ready")
        self._update_structure_state_label()

    def _update_structure_state_label(self) -> None:
        if not hasattr(self, "structure_state_label") or self.structure_state_label is None:
            return
        visible = self.structure_tree_panel is None or self.structure_tree_panel.isVisible()
        text = "Tree visible" if visible else "Tree hidden, details visible"
        checked_count = len(self._checked_structure_ids)
        if checked_count:
            text = f"{text} · {checked_count:,} checked"
        self.structure_state_label.setText(text)

    def _set_structure_item_highlight(self, item: QTreeWidgetItem | None) -> None:
        if self._selected_structure_item is item:
            return
        for target, selected in ((self._selected_structure_item, False), (item, True)):
            if target is None:
                continue
            self._apply_structure_item_style(target, selected=selected)
        self._selected_structure_item = item

    def _structure_item_icon(self, entity_type: str, label: str = "", *, group_mode: bool = False) -> QIcon:
        style = QApplication.style()
        if style is None:
            return QIcon()
        normalized = entity_type.upper()
        label_norm = label.lower()
        if normalized == "IFCPROJECT" or label_norm == "project":
            return style.standardIcon(QStyle.SP_ComputerIcon)
        if normalized == "IFCSITE" or label_norm == "site":
            return style.standardIcon(QStyle.SP_DirHomeIcon)
        if normalized == "IFCBUILDING" or label_norm == "building":
            return style.standardIcon(QStyle.SP_DirIcon)
        if normalized == "IFCBUILDINGSTOREY" or label_norm in {"storey", "building storey"}:
            return style.standardIcon(QStyle.SP_FileDialogListView)
        if normalized == "IFCELEMENTASSEMBLY" or label_norm in {"element assembly", "element assemblies", "assemblies"}:
            return style.standardIcon(QStyle.SP_DirClosedIcon)
        if label_norm in {"walls", "columns", "beams", "slabs", "stairs", "doors", "windows", "railings", "plates", "spaces", "members", "flow segments", "flow terminals", "flow fittings", "curtain walls", "element assemblies", "element assembly", "assemblies"}:
            return style.standardIcon(QStyle.SP_FileIcon if not group_mode else QStyle.SP_DirOpenIcon)
        if group_mode:
            return style.standardIcon(QStyle.SP_DirOpenIcon)
        return style.standardIcon(QStyle.SP_FileIcon)

    def _structure_expandable_children(self, entity_id: int) -> list[int]:
        index = self._structure_index
        if index is None:
            return []
        children = [
            child
            for child in index.children_by_parent.get(entity_id, [])
            if isinstance(child, int)
        ]
        if not children:
            return []
        seen: set[int] = set()
        result: list[int] = []
        for child in children:
            if child in seen:
                continue
            seen.add(child)
            result.append(child)
        return sorted(result, key=lambda eid: index._display_name(eid).lower())

    def _structure_grouped_children(self, entity_id: int) -> dict[str, list[int]]:
        index = self._structure_index
        if index is None:
            return {}
        groups: dict[str, list[int]] = defaultdict(list)
        for child_id in self._structure_expandable_children(entity_id):
            child_type = index.node_kind(child_id)
            if not child_type or child_type in {"IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES"}:
                continue
            groups[index._group_label(child_type)].append(child_id)
        return {name: sorted(ids, key=lambda eid: index._display_name(eid).lower()) for name, ids in groups.items()}

    def _structure_group_sort_key(self, group_name: str) -> tuple[int, str]:
        order = [
            "Columns",
            "Beams",
            "Slabs",
            "Walls",
            "Stairs",
            "Doors",
            "Windows",
            "Railings",
            "Plates",
            "Spaces",
            "Members",
            "Flow Segments",
            "Flow Terminals",
            "Flow Fittings",
            "Curtain Walls",
            "Element Assemblies",
        ]
        try:
            return (order.index(group_name), group_name.lower())
        except ValueError:
            return (len(order), group_name.lower())

    def _structure_item_is_expandable(self, entity_id: int) -> bool:
        return bool(self._structure_expandable_children(entity_id))

    def toggle_structure_tree(self) -> None:
        if self.structure_tree_panel is None or self.structure_toggle is None or self.structure_splitter is None:
            return
        collapsed = self.structure_tree_panel.isVisible()
        if collapsed:
            self._structure_splitter_saved_sizes = self.structure_splitter.sizes()
            self.structure_tree_panel.setVisible(False)
            self.structure_toggle.setText("▸")
            self.structure_toggle.setToolTip("Expand IFC structure tree")
            self._update_structure_state_label()
            current = self.structure_splitter.sizes()
            detail_size = current[1] if len(current) > 1 else 1
            self.structure_splitter.setSizes([0, max(1, detail_size)])
        else:
            self.structure_tree_panel.setVisible(True)
            self.structure_toggle.setText("▾")
            self.structure_toggle.setToolTip("Collapse IFC structure tree")
            self._update_structure_state_label()
            if self._structure_splitter_saved_sizes:
                self.structure_splitter.setSizes(self._structure_splitter_saved_sizes)
            else:
                self.structure_splitter.setSizes([520, 260])

    def _load_structure_async(self, path: Path) -> None:
        self._structure_load_token += 1
        self._structure_index = None
        self._current_structure_entity = None
        self._selected_structure_item = None
        if self.structure_tree_panel is not None and self.structure_toggle is not None and self.structure_splitter is not None:
            self.structure_tree_panel.setVisible(True)
            self.structure_toggle.setText("▾")
            self.structure_toggle.setToolTip("Collapse IFC structure tree")
            if self._structure_splitter_saved_sizes:
                self.structure_splitter.setSizes(self._structure_splitter_saved_sizes)
        self._clear_structure_tree()
        if hasattr(self, "viewer_state_badge"):
            self.viewer_state_badge.setText("Loading")
            self.viewer_state_badge.setProperty("state", "disabled")
            self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
            self.viewer_state_badge.style().polish(self.viewer_state_badge)
            self.viewer_state_badge.update()
        self.model_info_label.setText("File found. Building IFC structure tree in the background...")

        if self._structure_worker_thread is not None and self._structure_worker_thread.isRunning():
            self._pending_structure_path = path
            return
        self._pending_structure_path = None
        self._structure_load_path = path

        thread = QThread(self)
        worker = StructureIndexWorker(path)
        worker.moveToThread(thread)

        thread.started.connect(worker.run)
        worker.finished.connect(self._on_structure_worker_finished)
        worker.finished.connect(thread.quit)
        worker.failed.connect(self._on_structure_worker_failed)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._cleanup_structure_worker)
        self._structure_worker_thread = thread
        self._structure_worker = worker
        thread.start()

    def _on_structure_worker_finished(self, index: object) -> None:
        sender = self.sender()
        if sender is not self._structure_worker:
            return
        if not isinstance(index, dict):
            return
        self._structure_index = IfcStructureIndex.from_snapshot(index)
        self._build_structure_tree()
        self._update_viewer_model_count(int(index.get("element_count")) if isinstance(index.get("element_count"), int) else None)
        self.model_info_label.setText("File found. IFC structure tree is ready.")

    def _on_structure_worker_failed(self, message: str) -> None:
        sender = self.sender()
        if sender is not self._structure_worker:
            return
        self.model_info_label.setText(f"File found, but IFC structure tree could not be built: {message}")
        self._clear_structure_tree()
        self.viewer_state_badge.setText("Error")
        self.viewer_state_badge.setProperty("state", "disabled")
        self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
        self.viewer_state_badge.style().polish(self.viewer_state_badge)
        self.viewer_state_badge.update()

    def _cleanup_structure_worker(self) -> None:
        if self._structure_worker_thread is not None:
            self._structure_worker_thread = None
        self._structure_worker = None
        self._structure_load_path = None
        pending = self._pending_structure_path
        self._pending_structure_path = None
        if pending is not None:
            QTimer.singleShot(0, lambda p=pending: self._load_structure_async(p))

    def shutdown(self, timeout_ms: int = 1500) -> None:
        thread = self._structure_worker_thread
        if thread is not None and thread.isRunning():
            if not thread.wait(timeout_ms):
                thread.terminate()

    def request_refresh_preview(self, delay_ms: int = 100, *, force: bool = False) -> None:
        self._refresh_preview_force = self._refresh_preview_force or force
        self._refresh_preview_timer.start(max(0, int(delay_ms)))

    def _build_structure_tree(self) -> None:
        self._structure_tree_updating = True
        self.structure_tree.blockSignals(True)
        try:
            self._clear_structure_tree()
            index = self._structure_index
            if index is None:
                placeholder = QTreeWidgetItem(["", "IFC structure", "No model loaded", ""])
                self.structure_tree.addTopLevelItem(placeholder)
                return

            def add_node(parent: QTreeWidgetItem | QTreeWidget, entity_id: int, group_mode: bool = False) -> QTreeWidgetItem:
                typ = index.node_kind(entity_id)
                type_label = index._group_label(typ) if group_mode else index._type_label(typ)
                name = index._display_name(entity_id) if not group_mode else ""
                description = index._description(entity_id) if not group_mode else ""
                item = QTreeWidgetItem(["", type_label, name, description])
                item.setData(0, Qt.UserRole, entity_id)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                item.setCheckState(0, Qt.Unchecked)
                self._refresh_structure_item_label(item)
                item.setIcon(1, self._structure_item_icon(typ, type_label, group_mode=group_mode))
                self._apply_structure_item_style(item)
                if isinstance(parent, QTreeWidget):
                    parent.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                self._structure_item_by_entity[entity_id] = item
                if group_mode:
                    item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                elif self._structure_item_is_expandable(entity_id):
                    item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                    placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                    placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                    item.addChild(placeholder)
                return item

            def add_spatial_branch(parent_item: QTreeWidgetItem | QTreeWidget, entity_id: int) -> QTreeWidgetItem:
                item = add_node(parent_item, entity_id)
                typ = index.node_kind(entity_id)
                if typ == "IFCBUILDINGSTOREY":
                    assemblies = index.storey_assemblies(entity_id)
                    if assemblies:
                        assembly_group = QTreeWidgetItem(["", "Group", "Assemblies", f"{len(assemblies)}"])
                        assembly_group.setFlags(assembly_group.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        assembly_group.setCheckState(0, Qt.Unchecked)
                        self._refresh_structure_item_label(assembly_group)
                        assembly_group.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                        assembly_group.setIcon(1, self._structure_item_icon("IFCELEMENTASSEMBLY", "Assemblies", group_mode=True))
                        assembly_group.setData(0, Qt.UserRole, {
                            "kind": "group",
                            "parent": entity_id,
                            "group": "Assemblies",
                            "members": assemblies,
                        })
                        self._apply_structure_item_style(assembly_group)
                        placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                        placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                        assembly_group.addChild(placeholder)
                        item.addChild(assembly_group)

                    groups = index.storey_loose_groups(entity_id)
                    for group_name in sorted(groups, key=self._structure_group_sort_key):
                        members = groups[group_name]
                        group_item = QTreeWidgetItem(["", "Group", group_name, f"{len(members)}"])
                        group_item.setFlags(group_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        group_item.setCheckState(0, Qt.Unchecked)
                        self._refresh_structure_item_label(group_item)
                        group_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                        group_item.setIcon(1, self._structure_item_icon(index.node_kind(entity_id), group_name, group_mode=True))
                        group_item.setData(0, Qt.UserRole, {
                            "kind": "group",
                            "parent": entity_id,
                            "group": group_name,
                            "members": members,
                        })
                        self._apply_structure_item_style(group_item)
                        placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                        placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                        group_item.addChild(placeholder)
                        item.addChild(group_item)
                else:
                    for child_id in sorted(index.children_by_parent.get(entity_id, []), key=lambda eid: index._display_name(eid).lower()):
                        if index.node_kind(child_id) in SPATIAL_TYPES:
                            add_spatial_branch(item, child_id)
                item.setExpanded(True)
                return item

            roots = index.iter_spatial_roots()
            if not roots:
                roots = sorted(index.processor._by_type.get("IFCPROJECT", []))
            for root_id in roots:
                if index.node_kind(root_id) in SPATIAL_TYPES:
                    add_spatial_branch(self.structure_tree, root_id)
            self.structure_tree.expandToDepth(1)
        finally:
            self.structure_tree.blockSignals(False)
            self._structure_tree_updating = False

    def _on_structure_item_expanded(self, item: QTreeWidgetItem) -> None:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
                self._structure_tree_updating = True
                self.structure_tree.blockSignals(True)
                try:
                    item.takeChildren()
                    index = self._structure_index
                    members = raw.get("members") if isinstance(raw.get("members"), list) else []
                    if index is None or not isinstance(members, list):
                        return
                    parent_state = item.checkState(0)
                    for child_id in sorted((member for member in members if isinstance(member, int)), key=lambda eid: index._display_name(eid).lower()):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                    self._update_structure_parent_check_state(item)
                finally:
                    self.structure_tree.blockSignals(False)
                    self._structure_tree_updating = False
            return

        entity_id = self._structure_item_entity_id(item)
        if entity_id is None or not self._structure_item_is_expandable(entity_id):
            return
        if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
            self._structure_tree_updating = True
            self.structure_tree.blockSignals(True)
            try:
                item.takeChildren()
                index = self._structure_index
                if index is None:
                    return
                parent_state = item.checkState(0)
                typ = index.node_kind(entity_id)
                if typ == "IFCELEMENTASSEMBLY":
                    for child_id in self._structure_expandable_children(entity_id):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                else:
                    for child_id in self._structure_expandable_children(entity_id):
                        child_item = QTreeWidgetItem(["", index._type_label(index.node_kind(child_id)), index._display_name(child_id), index._description(child_id)])
                        child_item.setData(0, Qt.UserRole, child_id)
                        child_item.setFlags(child_item.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                        child_item.setCheckState(0, parent_state if parent_state in (Qt.Checked, Qt.Unchecked) else Qt.Unchecked)
                        self._refresh_structure_item_label(child_item)
                        child_item.setIcon(1, self._structure_item_icon(index.node_kind(child_id), index._type_label(index.node_kind(child_id))))
                        self._apply_structure_item_style(child_item)
                        if self._structure_item_is_expandable(child_id):
                            child_item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
                            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
                            placeholder.setFlags(placeholder.flags() & ~Qt.ItemIsSelectable)
                            child_item.addChild(placeholder)
                        item.addChild(child_item)
                        self._structure_item_by_entity[child_id] = child_item
                self._update_structure_parent_check_state(item)
            finally:
                self.structure_tree.blockSignals(False)
                self._structure_tree_updating = False

    def _structure_item_entity_id(self, item: QTreeWidgetItem) -> int | None:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, int):
            return raw
        if isinstance(raw, dict) and raw.get("kind") == "group":
            parent = raw.get("parent")
            return parent if isinstance(parent, int) else None
        return None

    def _structure_item_member_ids(self, item: QTreeWidgetItem) -> list[int]:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group":
            members = raw.get("members")
            if isinstance(members, list):
                return [member for member in members if isinstance(member, int)]
        entity_id = self._structure_item_entity_id(item)
        if entity_id is None or self._structure_index is None:
            return []
        index = self._structure_index
        typ = index.node_kind(entity_id)
        if typ == "IFCELEMENTASSEMBLY":
            return [member for member in index._assembly_descendant_ids(entity_id) if isinstance(member, int)]
        if typ == "IFCBUILDINGSTOREY":
            return [member for member in index.storey_loose_elements(entity_id) if isinstance(member, int)]
        return [member for member in index.children_by_parent.get(entity_id, []) if isinstance(member, int)]

    def _structure_item_has_loaded_children(self, item: QTreeWidgetItem) -> bool:
        if item.childCount() == 0:
            return False
        if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
            return False
        return True

    def _set_structure_item_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        if item.checkState(0) != state:
            item.setCheckState(0, state)
        self._refresh_structure_item_label(item)
        self._apply_structure_item_style(item, selected=item is self._selected_structure_item)

    def _set_structure_subtree_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        self._set_structure_item_state(item, state)
        if state == Qt.PartiallyChecked:
            return
        if self._structure_item_has_loaded_children(item):
            for i in range(item.childCount()):
                self._set_structure_subtree_state(item.child(i), state)

    def _update_structure_parent_check_state(self, item: QTreeWidgetItem | None) -> None:
        parent = item.parent() if item is not None else None
        while parent is not None:
            child_states = [parent.child(i).checkState(0) for i in range(parent.childCount())]
            if all(state == Qt.Checked for state in child_states):
                new_state = Qt.Checked
            elif all(state == Qt.Unchecked for state in child_states):
                new_state = Qt.Unchecked
            else:
                new_state = Qt.PartiallyChecked
            self._set_structure_item_state(parent, new_state)
            parent = parent.parent()

    def _checked_structure_selection_ids(self) -> list[int]:
        index = self._structure_index
        if index is None:
            return []
        result: list[int] = []
        seen: set[int] = set()

        def add_member(member_id: int) -> None:
            if member_id in seen:
                return
            seen.add(member_id)
            result.append(member_id)

        def visit(item: QTreeWidgetItem) -> None:
            state = item.checkState(0)
            if state == Qt.Unchecked:
                return
            raw = item.data(0, Qt.UserRole)
            if state == Qt.Checked and isinstance(raw, int):
                if index.node_kind(raw) == "IFCELEMENTASSEMBLY" and not self._structure_item_has_loaded_children(item):
                    for member_id in index._assembly_selection_ids(raw):
                        add_member(member_id)
                elif self._structure_item_has_loaded_children(item):
                    for i in range(item.childCount()):
                        visit(item.child(i))
                else:
                    add_member(raw)
            elif isinstance(raw, dict) and raw.get("kind") == "group":
                if self._structure_item_has_loaded_children(item):
                    for i in range(item.childCount()):
                        visit(item.child(i))
                else:
                    members = self._structure_item_member_ids(item)
                    if raw.get("group") == "Assemblies":
                        for member_id in members:
                            if index._is_assembly(member_id):
                                for descendant_id in index._assembly_selection_ids(member_id):
                                    add_member(descendant_id)
                            else:
                                add_member(member_id)
                    else:
                        for member_id in members:
                            add_member(member_id)
            else:
                for i in range(item.childCount()):
                    visit(item.child(i))

        for i in range(self.structure_tree.topLevelItemCount()):
            visit(self.structure_tree.topLevelItem(i))
        return result

    def _merge_selection_ids(self, *groups: list[int] | None) -> list[int]:
        merged: list[int] = []
        seen: set[int] = set()
        for group in groups:
            if not group:
                continue
            for entity_id in group:
                if not isinstance(entity_id, int) or entity_id in seen:
                    continue
                seen.add(entity_id)
                merged.append(entity_id)
        return merged

    def _checked_descendant_count(self, entity_id: int) -> int:
        index = self._structure_index
        if index is None:
            return 0
        checked_ids = self._checked_structure_selection_ids()
        if not checked_ids:
            return 0
        count = 0
        for checked_id in checked_ids:
            current = checked_id
            while current is not None:
                if current == entity_id:
                    count += 1
                    break
                current = index.parent_by_child.get(current)
        return count

    def _first_spatial_storey_id(self, entity_id: int) -> int | None:
        index = self._structure_index
        if index is None:
            return None
        current = index.parent_by_child.get(entity_id)
        while current is not None:
            if index.node_kind(current) == "IFCBUILDINGSTOREY":
                return current
            current = index.parent_by_child.get(current)
        return None

    def _clear_structure_check_selection(self) -> None:
        if not hasattr(self, "structure_tree"):
            return
        self.structure_tree.blockSignals(True)
        try:
            for i in range(self.structure_tree.topLevelItemCount()):
                self._set_structure_subtree_state(self.structure_tree.topLevelItem(i), Qt.Unchecked)
        finally:
            self.structure_tree.blockSignals(False)
        self._checked_structure_ids = []
        self._update_structure_state_label()

    def _active_structure_selection_ids(self, entity_id: int, selection_ids: list[int] | None = None) -> list[int]:
        if selection_ids is not None:
            return selection_ids
        return collect_structure_selection_ids(self._structure_index, entity_id, selection_mode=self._selection_mode)

    def _find_structure_group_item(self, parent_item: QTreeWidgetItem, group_name: str) -> QTreeWidgetItem | None:
        for i in range(parent_item.childCount()):
            child = parent_item.child(i)
            raw = child.data(0, Qt.UserRole)
            if isinstance(raw, dict) and raw.get("kind") == "group" and raw.get("group") == group_name:
                return child
        return None

    def _reveal_structure_entity(self, entity_id: int, *, retries: int = 4) -> QTreeWidgetItem | None:
        index = self._structure_index
        if index is None:
            return None

        direct = self._structure_item_by_entity.get(entity_id)
        if direct is not None:
            return direct

        chain: list[int] = [entity_id]
        current = index.parent_by_child.get(entity_id)
        while current is not None and current not in chain:
            chain.append(current)
            current = index.parent_by_child.get(current)
        chain.reverse()

        root_id = next((item_id for item_id in chain if index.node_kind(item_id) in SPATIAL_TYPES), None)
        if root_id is None:
            return self._fallback_structure_item_for_entity(entity_id)

        parent_item = self._structure_item_by_entity.get(root_id)
        if parent_item is None:
            parent_item = self._fallback_structure_item_for_entity(root_id)
        if parent_item is None:
            return None

        start_index = chain.index(root_id)
        for child_entity in chain[start_index + 1 :]:
            parent_item.setExpanded(True)
            child_item = self._structure_item_by_entity.get(child_entity)
            if child_item is None:
                parent_entity_id = self._structure_item_entity_id(parent_item)
                if (
                    index.node_kind(child_entity) == "IFCELEMENTASSEMBLY"
                    and parent_entity_id is not None
                    and index.node_kind(parent_entity_id) == "IFCBUILDINGSTOREY"
                ):
                    group_name = "Assemblies"
                else:
                    group_name = index._group_label(index.node_kind(child_entity))
                group_item = self._find_structure_group_item(parent_item, group_name)
                if group_item is not None:
                    group_item.setExpanded(True)
                    child_item = self._structure_item_by_entity.get(child_entity)
                    if child_item is None:
                        child_item = self._fallback_structure_item_for_entity(child_entity)
                    if child_item is None and retries > 0:
                        QTimer.singleShot(40, lambda eid=entity_id, rt=retries - 1: self._reveal_structure_entity(eid, retries=rt))
                        return None
                    if child_item is None:
                        return None
                    parent_item = child_item
                    continue
                if retries > 0:
                    QTimer.singleShot(40, lambda eid=entity_id, rt=retries - 1: self._reveal_structure_entity(eid, retries=rt))
                return None
            parent_item = child_item
        return parent_item

    def _select_structure_entity(self, entity_id: int | None, payload: dict[str, object] | None = None) -> None:
        if self._structure_index is None or entity_id is None:
            return
        item = self._reveal_structure_entity(entity_id)
        if item is None:
            return

        def finalize_selection(retries: int = 4) -> None:
            exact_item = self._structure_item_by_entity.get(entity_id)
            if exact_item is None:
                exact_item = self._reveal_structure_entity(entity_id, retries=retries)
            if exact_item is None and retries > 0:
                QTimer.singleShot(40, lambda: finalize_selection(retries - 1))
                return
            target = exact_item if exact_item is not None else item
            self.structure_tree.blockSignals(True)
            try:
                self.structure_tree.setCurrentItem(target)
                self.structure_tree.scrollToItem(target)
            finally:
                self.structure_tree.blockSignals(False)
            self._set_structure_item_highlight(target)

        QTimer.singleShot(0, finalize_selection)
        self._current_structure_entity = entity_id
        if payload is not None:
            self._populate_structure_details(entity_id, payload)

    def _structure_entity_from_item(self, item: QTreeWidgetItem) -> tuple[int | None, list[int] | None]:
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, int):
            return raw, None
        if isinstance(raw, dict) and raw.get("kind") == "group":
            members = raw.get("members")
            parent = raw.get("parent")
            if isinstance(parent, int) and isinstance(members, list):
                return parent, [member for member in members if isinstance(member, int)]
        return None, None

    def _fallback_structure_item_for_entity(self, entity_id: int) -> QTreeWidgetItem | None:
        index = self._structure_index
        if index is None:
            return None
        target_group = "Assemblies" if index.node_kind(entity_id) == "IFCELEMENTASSEMBLY" else index._group_label(index.node_kind(entity_id))

        def visit(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            raw = item.data(0, Qt.UserRole)
            if isinstance(raw, int) and raw == entity_id:
                return item
            if isinstance(raw, dict) and raw.get("kind") == "group":
                members = raw.get("members")
                if isinstance(members, list) and entity_id in members:
                    if raw.get("group") == target_group:
                        return item
            for i in range(item.childCount()):
                found = visit(item.child(i))
                if found is not None:
                    return found
            return None

        for i in range(self.structure_tree.topLevelItemCount()):
            found = visit(self.structure_tree.topLevelItem(i))
            if found is not None:
                return found
        return None

    def _populate_structure_details(self, entity_id: int, payload: dict[str, object] | None = None) -> None:
        index = self._structure_index
        if index is None and not payload:
            self._clear_structure_details()
            return

        self._current_structure_entity = entity_id
        payload = payload or {}
        payload_entity_id = payload.get("localId")
        try:
            payload_entity_id = int(payload_entity_id) if payload_entity_id is not None else None
        except (TypeError, ValueError):
            payload_entity_id = None
        if payload_entity_id != entity_id:
            payload = {}
        title = str(payload.get("label") or (index._display_name(entity_id) if index is not None else f"#{entity_id}"))
        type_label = str(payload.get("ifcClass") or (index._type_label(index.node_kind(entity_id)) if index is not None else "IFC"))
        model_name = self._selected_mode_label()
        self.selected_element_title.setText(title)
        self.selected_element_meta.setText(f"{type_label} - {model_name} - #{entity_id}")
        storey_label = str(payload.get("storey") or "")
        if not storey_label and index is not None:
            storey_label = index._first_spatial_storey(entity_id)
        storey_text = storey_label or "-"
        storey_entity_id = self._first_spatial_storey_id(entity_id)
        if index is not None and storey_entity_id is not None:
            checked_count = self._checked_descendant_count(storey_entity_id)
            if checked_count:
                storey_text = f"{storey_text} · {checked_count:,} selected"
        self.selected_storey_label.setText(f"Storey: {storey_text}")

        _prop_groups: dict[str, list[tuple[str, str, str]]] = {}
        if index is not None:
            _prop_groups.update(index.selected_properties(entity_id))

        properties = payload.get("properties")
        psets = payload.get("psets")
        if isinstance(properties, list) and properties:
            sel_rows = [(str(i.get("label", "")), str(i.get("value", "")), "") for i in properties if isinstance(i, dict)]
            sel_rows = [(n, v, u) for n, v, u in sel_rows if n or v]
            if sel_rows:
                _prop_groups["Selection"] = sel_rows
        if isinstance(psets, list):
            for _pset in psets:
                if not isinstance(_pset, dict):
                    continue
                _pname = str(_pset.get("name", "Properties"))
                _pprops = _pset.get("props", [])
                if not isinstance(_pprops, list):
                    continue
                _prows = [(str(p.get("label", "")), str(p.get("value", "")), str(p.get("unit", ""))) for p in _pprops if isinstance(p, dict)]
                _prows = [(n, v, u) for n, v, u in _prows if n or v]
                if _prows:
                    _prop_groups[_pname] = _prows
        if _prop_groups:
            self._set_grouped_detail_rows(self.properties_tree, _prop_groups)
        else:
            self._clear_detail_tree(self.properties_tree)

        location_rows = []
        for label in ("project", "building", "storey"):
            value = str(payload.get(label) or "")
            if value:
                location_rows.append((label.title(), value, ""))
        if location_rows:
            self._set_detail_rows(self.location_tree, location_rows)
        elif index is not None:
            self._set_detail_rows(self.location_tree, index.location_rows(entity_id))
        else:
            self._clear_detail_tree(self.location_tree)

        classification_rows = [
            ("Entity ID", f"#{entity_id}", ""),
            ("IFC Class", type_label, ""),
            ("Name", title, ""),
            ("GlobalId", str(payload.get("globalId") or ""), ""),
        ]
        if classification_rows:
            self._set_detail_rows(self.classification_tree, classification_rows)
        elif index is not None:
            self._set_detail_rows(self.classification_tree, index.classification_rows(entity_id))
        else:
            self._clear_detail_tree(self.classification_tree)

        relation_rows = [
            ("Model", str(payload.get("modelId") or ""), ""),
            ("LocalId", str(payload.get("localId") or entity_id), ""),
        ]
        hierarchy = payload.get("hierarchy")
        if isinstance(hierarchy, list) and hierarchy:
            relation_rows.append(("Hierarchy", " / ".join(str(item.get("value", "")) for item in hierarchy if isinstance(item, dict) and item.get("value")), ""))
        if relation_rows:
            self._set_detail_rows(self.relations_tree, relation_rows)
        elif index is not None:
            self._set_detail_rows(self.relations_tree, index.relation_rows(entity_id))
        else:
            self._clear_detail_tree(self.relations_tree)

    def _on_structure_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.text(1) == "Loading members":
            return
        if column == 0 and item.flags() & Qt.ItemIsUserCheckable:
            next_state = Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked
            self._set_structure_item_state(item, next_state)
            self._on_structure_item_changed(item, 0)
            return
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if isinstance(entity_id, int):
            index = self._structure_index
            kind = index.node_kind(entity_id) if index is not None else None
            raw = item.data(0, Qt.UserRole)
            browse_only = kind in {"IFCGROUP"} or (
                isinstance(raw, dict) and raw.get("kind") == "group"
            )
            if kind == "IFCELEMENTASSEMBLY" and not item.isExpanded():
                item.setExpanded(True)
            self._set_structure_item_highlight(item)
            previous_entity = self._current_structure_entity
            previous_ids = list(self._current_selection_ids)
            self._populate_structure_details(entity_id, None)
            if browse_only:
                self._current_structure_entity = previous_entity
                self._current_selection_ids = previous_ids
                return
            active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
            self._current_selection_ids = active_ids
            self._queue_structure_selection_sync(
                entity_id,
                zoom=False,
                selection_ids=active_ids,
                silent=True,
                focus=True,
            )

    def _on_structure_item_pressed(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0:
            return
        raw = item.data(0, Qt.UserRole)
        if isinstance(raw, dict) and raw.get("kind") == "group" and item.childCount() > 0:
            item.setExpanded(not item.isExpanded())

    def _on_structure_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        if item.text(1) == "Loading members":
            return
        if column == 0 and item.flags() & Qt.ItemIsUserCheckable:
            next_state = Qt.Unchecked if item.checkState(0) == Qt.Checked else Qt.Checked
            self._set_structure_item_state(item, next_state)
            self._on_structure_item_changed(item, 0)
            return
        entity_id, selection_ids = self._structure_entity_from_item(item)
        if isinstance(entity_id, int):
            checked_ids = self._checked_structure_selection_ids()
            active_ids = self._active_structure_selection_ids(entity_id, selection_ids)
            index = self._structure_index
            if index is not None and index.node_kind(entity_id) == "IFCELEMENTASSEMBLY" and not item.isExpanded():
                item.setExpanded(True)
            self._zoom_viewer_selection(entity_id, selection_ids=active_ids)
            if checked_ids:
                self._current_selection_ids = checked_ids
                self._queue_structure_selection_sync(
                    entity_id,
                    zoom=False,
                    selection_ids=checked_ids,
                    silent=True,
                    focus=False,
                )

    def _on_structure_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0 or self._structure_tree_updating:
            return
        if item is None:
            return
        raw = item.data(0, Qt.UserRole)
        if not isinstance(raw, int) and not (isinstance(raw, dict) and raw.get("kind") == "group"):
            return
        self._structure_tree_updating = True
        self.structure_tree.blockSignals(True)
        try:
            state = item.checkState(0)
            if state in (Qt.Checked, Qt.Unchecked) and self._structure_item_has_loaded_children(item):
                for i in range(item.childCount()):
                    self._set_structure_subtree_state(item.child(i), state)
            self._update_structure_parent_check_state(item)
        finally:
            self.structure_tree.blockSignals(False)
            self._structure_tree_updating = False

        entity_id = self._structure_item_entity_id(item)
        if entity_id is None:
            return
        checked_ids = self._checked_structure_selection_ids()
        active_ids = self._merge_selection_ids(self._current_selection_ids, checked_ids)
        self._checked_structure_ids = checked_ids
        self._update_structure_state_label()
        if self._current_structure_entity is None:
            self._select_structure_entity(entity_id, None)
            self._populate_structure_details(entity_id, None)
        if not checked_ids and not self._current_selection_ids:
            current = self._current_structure_entity
            if current is None:
                if getattr(self, '_viewer_click_sync_in_progress', False):
                    return
                self._current_selection_ids = []
                self._sync_viewer_selection(entity_id, zoom=False, selection_ids=[], silent=True)
                return
            active_ids = self._collect_selection_ids(current)
            entity_id = current
        self._current_selection_ids = active_ids
        self._queue_structure_selection_sync(
            entity_id,
            zoom=False,
            selection_ids=active_ids,
            silent=True,
            focus=True,
        )

    def _sync_selected_element_panel(self) -> None:
        payload = self._selected_element_payload
        if not payload or payload.get("cleared") or "raw" in payload:
            if hasattr(self, "structure_tree"):
                self.structure_tree.blockSignals(True)
                self.structure_tree.clearSelection()
                self.structure_tree.blockSignals(False)
            self._current_structure_entity = None
            self._current_selection_ids = []
            self._clear_structure_check_selection()
            self._set_structure_item_highlight(None)
            self._clear_structure_details()
            return
        local_id = payload.get("localId")
        entity_id = local_id if isinstance(local_id, int) else None
        if entity_id is None:
            try:
                entity_id = int(local_id) if local_id is not None else None
            except (TypeError, ValueError):
                entity_id = None
        if entity_id is None:
            self._clear_structure_details()
            return
        self._viewer_click_sync_in_progress = True
        try:
            self._select_structure_entity(entity_id, payload)
        finally:
            # Keep flag True briefly to absorb any deferred Qt signals
            QTimer.singleShot(800, self._clear_viewer_click_sync_flag)

    def _clear_viewer_click_sync_flag(self) -> None:
        self._viewer_click_sync_in_progress = False

    def _selected_path(self) -> Path | None:
        text = self._source_getter() if self.model_combo.currentIndex() == 0 else self._output_getter()
        if not text:
            return None
        return Path(text)

    def _selected_mode_label(self) -> str:
        return "Source IFC" if self.model_combo.currentIndex() == 0 else "Output IFC"

    def _format_file_info(self, path: Path) -> tuple[str, str, str]:
        stat = path.stat()
        size_mb = stat.st_size / 1_048_576
        modified = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
        return (f"{size_mb:.2f} MB", modified, str(path))

    def _render_html(self, path: Path | None) -> str:
        if path is None:
            title = "No IFC selected"
            subtitle = "Pick Source IFC or Output IFC to start previewing the model."
            status = "Waiting for file"
            path_line = "No file path selected yet."
            size_line = "Size: -"
            modified_line = "Modified: -"
            mode_line = self._selected_mode_label()
            model_src = ""
        elif not path.exists():
            title = path.stem
            subtitle = "The path is configured, but the file is not on disk yet."
            status = "Missing file"
            path_line = str(path)
            size_line = "Size: -"
            modified_line = "Modified: -"
            mode_line = self._selected_mode_label()
            model_src = ""
        else:
            size, modified, raw_path = self._format_file_info(path)
            title = path.stem
            subtitle = "That Open / Fragments is loading the IFC model directly from the selected file."
            status = "File ready"
            path_line = raw_path
            size_line = f"Size: {size}"
            modified_line = f"Modified: {modified}"
            mode_line = self._selected_mode_label()
            model_src = str(path.resolve())

        initial_model_src = json.dumps(model_src)
        initial_mode_label = json.dumps(self._selected_mode_label())
        initial_status = json.dumps(status)
        initial_title = json.dumps(title)
        initial_subtitle = json.dumps(subtitle)
        initial_path_line = json.dumps(path_line)
        initial_size_line = json.dumps(size_line)
        initial_modified_line = json.dumps(modified_line)
        display_title = html.escape(title)
        display_subtitle = html.escape(subtitle)
        display_mode = html.escape(self._selected_mode_label())
        display_status = html.escape(status)
        display_path = html.escape(path_line)
        display_size = html.escape(size_line)
        display_modified = html.escape(modified_line)
        import_map_json = json.dumps(
            {
                "imports": {
                    "@thatopen/fragments": THATOPEN_FRAGMENTS_CDN,
                    "camera-controls": "https://unpkg.com/camera-controls@3.1.2/dist/camera-controls.module.js",
                    "fast-xml-parser": "https://esm.sh/fast-xml-parser@5.3.7",
                    "jszip": "https://esm.sh/jszip@3.10.1",
                    "three": "https://unpkg.com/three@0.182.0/build/three.module.js",
                    "three/": "https://unpkg.com/three@0.182.0/",
                    "three-mesh-bvh": "https://unpkg.com/three-mesh-bvh@0.9.9/build/index.module.js",
                    "web-ifc": "https://unpkg.com/web-ifc@0.0.77/web-ifc-api.js",
                }
            },
            indent=2,
        )

        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    :root {{
      color-scheme: light;
      --bg: #f6f8fb;
      --panel: #ffffff;
      --panel-soft: #f8fafc;
      --ink: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --accent: #059669;
      --accent-soft: #dcfce7;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      min-height: 100vh;
      font-family: "Segoe UI", sans-serif;
      background:
        radial-gradient(circle at top left, rgba(37, 99, 235, 0.10), transparent 34%),
        radial-gradient(circle at bottom right, rgba(5, 150, 105, 0.09), transparent 28%),
        var(--bg);
      color: var(--ink);
    }}
    .shell {{
      height: 100vh;
      padding: 8px 12px 10px;
      display: flex;
      align-items: stretch;
      justify-content: stretch;
    }}
    .card {{
      width: 100%;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 10px;
      box-shadow: 0 8px 20px rgba(15, 23, 42, 0.05);
      overflow: hidden;
      display: flex;
      flex-direction: column;
      min-height: 0;
    }}
    .hero {{
      padding: 8px 12px;
      border-bottom: 1px solid var(--border);
      background:
        linear-gradient(180deg, rgba(255,255,255,0.96), rgba(248,250,252,0.96));
      display: grid;
      grid-template-columns: minmax(180px, auto) 1fr;
      gap: 8px 16px;
      align-items: center;
    }}
    .kicker {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 10px;
      letter-spacing: .08em;
      text-transform: uppercase;
      font-weight: 700;
      color: var(--muted);
    }}
    .kicker span {{
      width: 7px;
      height: 7px;
      border-radius: 999px;
      background: var(--accent);
      box-shadow: 0 0 0 3px var(--accent-soft);
    }}
    h1 {{
      margin: 0;
      font-size: 16px;
      line-height: 1.2;
      letter-spacing: 0;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    p {{
      margin: 0;
      color: var(--muted);
      line-height: 1.35;
      font-size: 12px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(6, minmax(0, 1fr));
      gap: 6px;
      padding: 6px 12px 0;
    }}
    .toolbar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 8px 12px 0;
    }}
    .toolbar-group {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
    }}
    .toolbar-label {{
      font-size: 10px;
      letter-spacing: .08em;
      text-transform: uppercase;
      font-weight: 700;
      color: var(--muted);
      margin-right: 4px;
    }}
    .toolbar-button {{
      appearance: none;
      border: 1px solid var(--border);
      background: linear-gradient(180deg, #ffffff, #f8fafc);
      color: var(--ink);
      border-radius: 8px;
      height: 30px;
      padding: 0 12px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: transform 120ms ease, box-shadow 120ms ease, border-color 120ms ease;
    }}
    .toolbar-button .toolbar-icon {{
      display: inline-flex;
      width: 12px;
      height: 12px;
      margin-right: 6px;
      align-items: center;
      justify-content: center;
      flex: 0 0 auto;
    }}
    .toolbar-button .toolbar-icon svg {{
      width: 12px;
      height: 12px;
      stroke: currentColor;
      fill: none;
      stroke-width: 1.8;
      stroke-linecap: round;
      stroke-linejoin: round;
    }}
    .toolbar-button:hover {{
      border-color: #94a3b8;
      box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
      transform: translateY(-1px);
    }}
    .toolbar-button:active {{
      transform: translateY(0);
      box-shadow: none;
    }}
    .toolbar-button:disabled {{
      cursor: not-allowed;
      opacity: 0.6;
      box-shadow: none;
      transform: none;
    }}
    .toolbar-tip {{
      font-size: 11px;
      color: var(--muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}
    .stat {{
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--panel-soft);
      padding: 6px 8px;
      min-width: 0;
    }}
    .label {{
      font-size: 9px;
      letter-spacing: .06em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 3px;
      font-weight: 700;
    }}
    .value {{
      font-size: 11px;
      line-height: 1.3;
      word-break: break-word;
    }}
    .stage {{
      margin: 8px 12px 12px;
      border: 1px dashed #cbd5e1;
      border-radius: 10px;
      background:
        linear-gradient(135deg, rgba(15,23,42,0.03), rgba(37,99,235,0.04));
      flex: 1;
      min-height: 560px;
      display: flex;
      align-items: center;
      justify-content: center;
      position: relative;
      overflow: hidden;
    }}
    .stage::before {{
      content: '';
      position: absolute;
      inset: 8px;
      border-radius: 8px;
      border: 1px solid rgba(148, 163, 184, 0.25);
      pointer-events: none;
    }}
    .stage-inner {{
      text-align: center;
      max-width: 620px;
      padding: 28px;
    }}
    .viewer-wrap {{
      position: absolute;
      inset: 0;
    }}
    #viewport {{
      width: 100%;
      height: 100%;
      display: block;
    }}
    .overlay {{
      position: absolute;
      inset: 18px auto auto 18px;
      max-width: 460px;
      background: rgba(15, 23, 42, 0.82);
      color: white;
      padding: 12px 14px;
      border-radius: 12px;
      font-size: 12px;
      line-height: 1.45;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.24);
      backdrop-filter: blur(8px);
      z-index: 3;
    }}
    .loading-badge {{
      position: absolute;
      top: 18px;
      left: 18px;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      max-width: min(420px, calc(100% - 36px));
      background: rgba(255, 255, 255, 0.9);
      color: var(--ink);
      border: 1px solid rgba(148, 163, 184, 0.35);
      border-radius: 999px;
      padding: 8px 12px;
      box-shadow: 0 10px 24px rgba(15, 23, 42, 0.08);
      font-size: 12px;
      font-weight: 700;
      z-index: 4;
    }}
    .loading-badge[hidden] {{
      display: none !important;
    }}
    .loading-badge i {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: #10b981;
      display: inline-block;
      flex: 0 0 auto;
    }}
    .loading-badge span {{
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }}
    .loading-panel {{
      position: absolute;
      inset: 50% auto auto 50%;
      transform: translate(-50%, -50%);
      width: min(520px, calc(100% - 48px));
      background: rgba(255, 255, 255, 0.92);
      border: 1px solid rgba(148, 163, 184, 0.35);
      border-radius: 18px;
      box-shadow: 0 18px 42px rgba(15, 23, 42, 0.14);
      padding: 22px 24px;
      text-align: left;
      z-index: 4;
    }}
    .loading-panel[hidden] {{
      display: none !important;
    }}
    .loading-top {{
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 16px;
      margin-bottom: 14px;
    }}
    .loading-title {{
      font-size: 18px;
      font-weight: 800;
      color: var(--ink);
      margin: 0;
    }}
    .loading-subtitle {{
      margin: 6px 0 0;
      color: var(--muted);
      font-size: 12px;
      line-height: 1.45;
    }}
    .loading-bar {{
      position: relative;
      height: 10px;
      background: #e2e8f0;
      border-radius: 999px;
      overflow: hidden;
      margin: 14px 0 10px;
    }}
    .loading-bar > span {{
      display: block;
      height: 100%;
      width: 0%;
      border-radius: inherit;
      background: linear-gradient(90deg, #059669, #0ea5e9);
      transition: width 220ms ease;
    }}
    .loading-meta {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      color: var(--muted);
      font-size: 11px;
      margin-top: 2px;
    }}
    .overlay strong {{
      display: block;
      margin-bottom: 4px;
      font-size: 12px;
      letter-spacing: .04em;
    }}
    .badge {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 8px 12px;
      border-radius: 999px;
      background: rgba(5, 150, 105, 0.08);
      color: #065f46;
      font-size: 12px;
      font-weight: 700;
      margin-bottom: 14px;
    }}
    .badge i {{
      width: 8px;
      height: 8px;
      border-radius: 999px;
      background: #10b981;
      display: inline-block;
    }}
    .muted {{
      color: var(--muted);
      font-size: 12px;
      margin-top: 14px;
    }}
    code {{
      font-family: Consolas, monospace;
      font-size: 12px;
      background: rgba(15, 23, 42, 0.05);
      padding: 2px 6px;
      border-radius: 6px;
    }}
    @media (max-width: 960px) {{
      .hero {{ grid-template-columns: 1fr; }}
      .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      h1 {{ font-size: 14px; }}
    }}
  </style>
</head>
<body>
  <div class="shell">
    <div class="card">
      <div class="hero">
        <div class="kicker"><span></span> IFC Viewer foundation</div>
        <h1 id="viewerTitle">{display_title}</h1>
        <p id="viewerSubtitle">{display_subtitle}</p>
      </div>
      <div class="stats">
        <div class="stat">
          <div class="label">Mode</div>
          <div class="value" id="viewerMode">{display_mode}</div>
        </div>
        <div class="stat">
          <div class="label">Status</div>
          <div class="value" id="viewerStatus">{display_status}</div>
        </div>
        <div class="stat">
          <div class="label">Path</div>
          <div class="value" id="viewerPath">{display_path}</div>
        </div>
        <div class="stat">
          <div class="label">Size</div>
          <div class="value" id="viewerSize">{display_size}</div>
        </div>
        <div class="stat">
          <div class="label">Modified</div>
          <div class="value" id="viewerModified">{display_modified}</div>
        </div>
        <div class="stat">
          <div class="label">Elements</div>
          <div class="value" id="viewerElementCount">-</div>
        </div>
      </div>
      <div class="toolbar" aria-label="Viewer toolbar">
        <div class="toolbar-group">
          <span class="toolbar-label">View</span>
          <button class="toolbar-button" data-view-action="fit" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M1.5 3V1.5H3"/><path d="M9 1.5h1.5V3"/><path d="M10.5 9v1.5H9"/><path d="M3 10.5H1.5V9"/><path d="M3 6h6"/><path d="M6 3v6"/></svg>
            </span>Fit
          </button>
          <button class="toolbar-button" data-view-action="reset" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M2.2 5.5A4.5 4.5 0 1 1 6 10.5"/><path d="M2.2 5.5H4.7"/><path d="M2.2 5.5 3.9 7.2"/></svg>
            </span>Reset
          </button>
          <button class="toolbar-button" data-view-action="iso" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M6 1.5 10.2 3.8 6 6 1.8 3.8 6 1.5Z"/><path d="M1.8 3.8v4.4L6 10.5l4.2-2.3V3.8"/><path d="M6 6v4.5"/></svg>
            </span>Iso
          </button>
          <button class="toolbar-button" data-view-action="axo" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M6 1.8 10 4.1 6 6.3 2 4.1 6 1.8Z"/><path d="M2 4.1v3.6L6 9.8l4-2.1V4.1"/><path d="M2.8 7.4 6 5.8l3.2 1.6"/></svg>
            </span>Axo
          </button>
        </div>
        <div class="toolbar-group">
          <span class="toolbar-label">Sides</span>
          <button class="toolbar-button" data-view-action="top" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M2 3.5 6 1.5l4 2-4 2-4-2Z"/><path d="M2 3.5v4l4 2 4-2v-4"/><path d="M6 5.5v4"/></svg>
            </span>Top
          </button>
          <button class="toolbar-button" data-view-action="front" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M2.2 3.5h7.6v5H2.2z"/><path d="M6 3.5v5"/><path d="M1.5 8.5h9"/></svg>
            </span>Front
          </button>
          <button class="toolbar-button" data-view-action="back" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M2.2 3.5h7.6v5H2.2z"/><path d="M6 3.5v5"/><path d="M2 3l-1.2-1.2"/><path d="M10 3l1.2-1.2"/></svg>
            </span>Back
          </button>
          <button class="toolbar-button" data-view-action="left" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M3.8 2.2v7.6h5V2.2z"/><path d="M3.8 6h5"/><path d="M3.2 1.5v9"/></svg>
            </span>Left
          </button>
          <button class="toolbar-button" data-view-action="right" type="button">
            <span class="toolbar-icon" aria-hidden="true">
              <svg viewBox="0 0 12 12"><path d="M3.2 2.2v7.6h5V2.2z"/><path d="M3.2 6h5"/><path d="M8.8 1.5v9"/></svg>
            </span>Right
          </button>
        </div>
        <div class="toolbar-tip" id="toolbarTip">Toolbar is wired for camera actions and future element picking bridge.</div>
      </div>
      <div class="stage">
        <div class="viewer-wrap">
          <div id="viewport" tabindex="-1"></div>
          <div class="loading-badge" id="loadingBadge" hidden>
            <i aria-hidden="true"></i>
            <span id="loadingBadgeText">IFC loaded</span>
          </div>
          <div class="loading-panel" id="loadingPanel">
            <div class="loading-top">
              <div>
                <div class="loading-title" id="loadingTitle">Loading IFC model</div>
                <p class="loading-subtitle" id="loadingSubtitle">Preparing viewer modules and building fragments. Large IFCs may stay here for a while.</p>
              </div>
            </div>
            <div class="loading-bar" aria-hidden="true"><span id="loadingBarFill"></span></div>
            <div class="loading-meta">
              <span id="loadingPhase">Waiting</span>
              <span id="loadingProgress">0%</span>
              <span id="loadingElapsed">0.0s</span>
            </div>
          </div>
          <div class="overlay" id="viewerOverlay">
            <strong id="overlayTitle">{display_status}</strong>
            <div id="overlayBody">{display_subtitle}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
  <script type="importmap">
{import_map_json}
  </script>
  <script src="qrc:///qtwebchannel/qwebchannel.js"></script>
  <script type="module">
    const INITIAL_MODEL_PATH = {initial_model_src};
    const INITIAL_MODE_LABEL = {initial_mode_label};
    const INITIAL_STATUS = {initial_status};
    const INITIAL_TITLE = {initial_title};
    const INITIAL_SUBTITLE = {initial_subtitle};
    const INITIAL_PATH = {initial_path_line};
    const INITIAL_SIZE = {initial_size_line};
    const INITIAL_MODIFIED = {initial_modified_line};
    const THATOPEN_COMPONENTS_URL = {json.dumps(THATOPEN_COMPONENTS_CDN)};
    const THATOPEN_FRAGMENTS_URL = {json.dumps(THATOPEN_FRAGMENTS_CDN)};
    const FILE_SERVER_BASE = {json.dumps(WORKSPACE_SERVER.base_url)};
    const WEB_IFC_WASM_PATH = {json.dumps(WEB_IFC_WASM_CDN)};
    const WEB_IFC_WASM_FALLBACK_PATHS = [
      WEB_IFC_WASM_PATH,
      "https://cdn.jsdelivr.net/npm/web-ifc@0.0.77/",
    ];
    const INITIAL_CAMERA_HOME = {{
      position: {{ x: 78, y: 20, z: -2.2 }},
      target: {{ x: 26, y: -4, z: 25 }},
    }};
    let OBC = null;
    let FRAGS = null;
    let THREE = null;
    let qtBridge = null;
    let homePose = {{ ...INITIAL_CAMERA_HOME }};
    let progressState = {{
      active: false,
      done: false,
      reported: 0,
      visible: 0,
      lastEventAt: 0,
      frameId: null,
      phase: "Idle",
      phaseStart: 0,
      phaseEnd: 100,
    }};
    let loadTimerId = null;
    let loadStartedAt = 0;
    const selectionResolveCache = new Map();
    const itemDataCache = new Map();
    let selectionOverlayGroup = null;
    let _persistedHighlight = null; // true when element is highlighted (worker holds persistent state)
    let _currentSelection = null;   // {{ modelId, ids, modelIdMap }} — last successfully highlighted selection
    let _cameraStopTimer = null;    // debounce timer to re-apply highlight after camera stops
    let _highlightKeepAliveId = null; // setInterval id for periodic highlight refresh

    const viewerTitle = document.getElementById("viewerTitle");
    const viewerSubtitle = document.getElementById("viewerSubtitle");
    const viewerMode = document.getElementById("viewerMode");
    const viewerStatus = document.getElementById("viewerStatus");
    const viewerPath = document.getElementById("viewerPath");
    const viewerSize = document.getElementById("viewerSize");
    const viewerModified = document.getElementById("viewerModified");
    const overlayTitle = document.getElementById("overlayTitle");
    const overlayBody = document.getElementById("overlayBody");
    const overlay = document.getElementById("viewerOverlay");
    const loadingBadge = document.getElementById("loadingBadge");
    const loadingBadgeText = document.getElementById("loadingBadgeText");
    const loadingPanel = document.getElementById("loadingPanel");
    const loadingTitle = document.getElementById("loadingTitle");
    const loadingSubtitle = document.getElementById("loadingSubtitle");
    const loadingPhase = document.getElementById("loadingPhase");
    const loadingProgress = document.getElementById("loadingProgress");
    const loadingElapsed = document.getElementById("loadingElapsed");
    const loadingBarFill = document.getElementById("loadingBarFill");
    const viewerViewport = document.getElementById("viewport");
    const toolbarTip = document.getElementById("toolbarTip");
    const viewButtons = Array.from(document.querySelectorAll("[data-view-action]"));

    viewerTitle.textContent = INITIAL_TITLE;
    viewerSubtitle.textContent = INITIAL_SUBTITLE;
    viewerMode.textContent = INITIAL_MODE_LABEL;
    viewerStatus.textContent = INITIAL_STATUS;
    viewerPath.textContent = INITIAL_PATH;
    viewerSize.textContent = INITIAL_SIZE;
    viewerModified.textContent = INITIAL_MODIFIED;
    overlayTitle.textContent = INITIAL_STATUS;
    overlayBody.textContent = INITIAL_SUBTITLE;
    setToolbarEnabled(false);
    setLoadingState("Loading IFC model", "Preparing viewer modules and building fragments.", "Waiting", 0);
    setLoadedBadge(false);

    function clearSelectionCaches() {{
      selectionResolveCache.clear();
      itemDataCache.clear();
      clearSelectionOverlay();
    }}

    function setToolbarEnabled(enabled) {{
      for (const button of viewButtons) {{
        button.disabled = !enabled;
      }}
      toolbarTip.textContent = enabled
        ? "Toolbar is active. Camera actions work now; element picking bridge is ready for the next step."
        : "Toolbar is waiting for IFC load.";
    }}

    function setOverlay(title, body, visible = true) {{
      overlayTitle.textContent = title;
      overlayBody.textContent = body;
      overlay.style.display = visible ? "block" : "none";
    }}

    function reportViewerFatalError(title, error) {{
      const message = String(error && error.message ? error.message : error);
      console.error(title, error);
      setToolbarEnabled(false);
      hideLoadingState();
      setLoadedBadge(false);
      setStatus(title, message);
      setOverlay(title, message, true);
    }}

    window.addEventListener("error", (event) => {{
      const error = event?.error ?? event?.message ?? "Unknown viewer error";
      reportViewerFatalError("Viewer runtime error", error);
    }});

    window.addEventListener("unhandledrejection", (event) => {{
      const reason = event?.reason ?? "Unhandled viewer promise rejection";
      reportViewerFatalError("Viewer promise rejection", reason);
    }});

    function setLoadingState(title, subtitle, phase, progress) {{
      if (loadingPanel) {{
        loadingPanel.hidden = false;
      }}
      setLoadedBadge(false);
      if (loadingTitle) {{
        loadingTitle.textContent = title;
      }}
      if (loadingSubtitle) {{
        loadingSubtitle.textContent = subtitle;
      }}
      if (loadingPhase) {{
        loadingPhase.textContent = phase;
      }}
      const pct = Math.max(0, Math.min(100, Math.round(Number(progress) || 0)));
      if (loadingProgress) {{
        loadingProgress.textContent = `${{pct}}%`;
      }}
      if (loadingBarFill) {{
        loadingBarFill.style.width = `${{pct}}%`;
      }}
      updateLoadingElapsed();
    }}

    function hideLoadingState() {{
      if (loadingPanel) {{
        loadingPanel.hidden = true;
      }}
    }}

    function finishLoadingUI(message) {{
      stopProgressAnimation();
      hideLoadingState();
      clearLoadTimer();
      const elapsed = updateLoadingElapsed();
      setLoadedBadge(true, message || `IFC loaded in ${{elapsed.toFixed(1)}}s`);
    }}

    function setLoadedBadge(visible, text) {{
      if (loadingBadge) {{
        loadingBadge.hidden = !visible;
      }}
      if (loadingBadgeText && typeof text === "string" && text) {{
        loadingBadgeText.textContent = text;
      }}
    }}

    function clearLoadTimer() {{
      if (loadTimerId !== null) {{
        window.clearInterval(loadTimerId);
        loadTimerId = null;
      }}
    }}

    function updateLoadingElapsed() {{
      const elapsed = loadStartedAt > 0 ? (performance.now() - loadStartedAt) / 1000 : 0;
      if (loadingElapsed) {{
        loadingElapsed.textContent = `${{elapsed.toFixed(1)}}s`;
      }}
      if (loadingPhase && loadingTitle && progressState.phase === "Parsing" && elapsed >= 12) {{
        loadingPhase.textContent = "Still parsing";
        loadingTitle.textContent = "Large IFC is still loading";
        if (loadingSubtitle) {{
          loadingSubtitle.textContent = "The file is being parsed. Large IFCs can take a long time here, but the app is still working.";
        }}
        setLoadedBadge(true, `Still parsing after ${{elapsed.toFixed(1)}}s`);
      }}
      return elapsed;
    }}

    function startLoadTimer() {{
      loadStartedAt = performance.now();
      updateLoadingElapsed();
      clearLoadTimer();
      loadTimerId = window.setInterval(updateLoadingElapsed, 200);
    }}

    function setStatus(status, subtitle) {{
      viewerStatus.textContent = status;
      overlayTitle.textContent = status;
      overlayBody.textContent = subtitle;
      overlay.style.display = subtitle ? "block" : "none";
      if (status === "Ready") {{
        finishLoadingUI();
      }}
    }}

    function renderProgress(value) {{
      const pct = Math.max(0, Math.min(100, Math.round(value)));
      const phase = progressState.phase || "Loading";
      viewerStatus.textContent = `${{phase}} ${{pct}}%`;
      overlayTitle.textContent = "Converting IFC";
      overlayBody.textContent = `${{phase}} · ${{pct}}%`;
      overlay.style.display = "block";
      setLoadingState("Loading IFC model", "Preparing viewer modules and building fragments.", phase, pct);
    }}

    function setProgressPhase(phase, start, end) {{
      progressState.phase = phase;
      progressState.phaseStart = Math.max(0, Math.min(100, Number(start) || 0));
      progressState.phaseEnd = Math.max(progressState.phaseStart, Math.min(100, Number(end) || 100));
      progressState.done = false;
      progressState.lastEventAt = performance.now();
      progressState.reported = Math.max(progressState.phaseStart, Math.min(progressState.phaseEnd, progressState.reported));
      progressState.visible = Math.max(progressState.phaseStart, Math.min(progressState.phaseEnd, progressState.visible));
    }}

    function mapProgressToPhase(progress) {{
      const raw = Math.max(0, Math.min(100, Number(progress) || 0));
      const span = Math.max(1, progressState.phaseEnd - progressState.phaseStart);
      return progressState.phaseStart + (raw / 100) * span;
    }}

    function stopProgressAnimation() {{
      progressState.active = false;
      if (progressState.frameId !== null) {{
        window.cancelAnimationFrame(progressState.frameId);
        progressState.frameId = null;
      }}
    }}

    function tickProgress() {{
      if (!progressState.active) {{
        progressState.frameId = null;
        return;
      }}

      const now = performance.now();
      const idleMs = Math.max(0, now - progressState.lastEventAt);
      const driftCap = progressState.done
        ? progressState.phaseEnd
        : Math.min(progressState.phaseEnd, progressState.reported + Math.min(45, idleMs / 180));
      const target = Math.max(progressState.reported, driftCap);
      const delta = target - progressState.visible;

      if (Math.abs(delta) < 0.15) {{
        progressState.visible = target;
      }} else {{
        progressState.visible += delta * 0.09 + Math.sign(delta) * 0.12;
      }}

      renderProgress(progressState.visible);

      if (progressState.done && progressState.visible >= 99.5) {{
        progressState.visible = 100;
        renderProgress(100);
        stopProgressAnimation();
        return;
      }}

      progressState.frameId = window.requestAnimationFrame(tickProgress);
    }}

    function setProgress(progress) {{
      const clamped = mapProgressToPhase(progress);
      progressState.active = true;
      progressState.lastEventAt = performance.now();
      progressState.reported = Math.max(progressState.reported, clamped);
      if (clamped >= progressState.phaseEnd) {{
        progressState.done = true;
        progressState.reported = progressState.phaseEnd;
      }}
      if (progressState.frameId === null) {{
        progressState.frameId = window.requestAnimationFrame(tickProgress);
      }}
    }}

    function fileUrl(path) {{
      return new URL(`__file__?path=${{encodeURIComponent(path)}}`, FILE_SERVER_BASE).toString();
    }}

    function withTimeout(promise, timeoutMs, label) {{
      return Promise.race([
        promise,
        new Promise((_, reject) => {{
          window.setTimeout(() => reject(new Error(`${{label}} timed out after ${{Math.round(timeoutMs / 1000)}}s`)), timeoutMs);
        }}),
      ]);
    }}

    function reportToolbarAction(action) {{
      if (qtBridge && typeof qtBridge.reportToolbarAction === "function") {{
        qtBridge.reportToolbarAction(action);
      }}
    }}

    function reportElementClick(payload) {{
      if (qtBridge && typeof qtBridge.reportElementClick === "function") {{
        qtBridge.reportElementClick(JSON.stringify(payload ?? {{}}));
      }}
    }}

    function reportVisibilityAction(payload) {{
      if (qtBridge && typeof qtBridge.reportVisibilityAction === "function") {{
        qtBridge.reportVisibilityAction(JSON.stringify(payload ?? {{}}));
      }}
    }}

    const DEFAULT_MODEL_ID = "ifc-model";

    function inferModelId(model, fragments) {{
      const candidates = [
        model?.modelId,
        model?.id,
        model?.uuid,
        model?.name,
        model?.modelID,
        window.__thatOpenModelId,
      ];
      for (const candidate of candidates) {{
        if (candidate !== null && candidate !== undefined && String(candidate).trim()) {{
          return String(candidate);
        }}
      }}
      try {{
        const list = fragments?.list;
        if (list && typeof list.keys === "function") {{
          for (const id of list.keys()) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Unable to infer model id from fragments list", error);
      }}
      return null;
    }}

    function setCurrentModelId(modelId) {{
      if (!modelId) {{
        return;
      }}
      window.__thatOpenModelId = String(modelId);
      if (window.__viewerSelectionController) {{
        window.__viewerSelectionController.currentModelId = String(modelId);
      }}
    }}

    function resolveSelectionModelId(explicitModelId = null) {{
      const candidate = explicitModelId ?? window.__thatOpenModelId ?? window.__viewerSelectionController?.currentModelId ?? null;
      return candidate ? String(candidate) : null;
    }}

    function getActiveModelId(app, explicitModelId = null) {{
      const resolved = resolveSelectionModelId(explicitModelId);
      if (resolved && app?.fragments?.list?.get && app.fragments.list.get(resolved)) {{
        return resolved;
      }}
      if (app?.fragments?.list?.get && app.fragments.list.get(DEFAULT_MODEL_ID)) {{
        return DEFAULT_MODEL_ID;
      }}
      const list = app?.fragments?.list;
      try {{
        if (list && typeof list.keys === "function") {{
          for (const id of list.keys()) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
        if (list && typeof list[Symbol.iterator] === "function") {{
          for (const [id] of list) {{
            if (id !== null && id !== undefined && String(id).trim()) {{
              return String(id);
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Unable to resolve active model id", error);
      }}
      return resolved;
    }}

    function makeSelectionMaterial() {{
      return {{
        color: new THREE.Color("#00d5ff"),
        renderedFaces: 1,  // RenderedFaces.TWO = DoubleSide — highlight visible from both sides
        opacity: 1,
        transparent: false,
      }};
    }}

    function startHighlightKeepAlive() {{
      return;
    }}

    function stopHighlightKeepAlive() {{
      if (_highlightKeepAliveId !== null) {{
        clearInterval(_highlightKeepAliveId);
        _highlightKeepAliveId = null;
      }}
    }}

    function disposeObject3D(object) {{
      object.traverse?.((child) => {{
        child.geometry?.dispose?.();
        if (Array.isArray(child.material)) {{
          for (const material of child.material) {{
            material?.dispose?.();
          }}
        }} else {{
          child.material?.dispose?.();
        }}
      }});
    }}

    function clearSelectionOverlay() {{
      if (!selectionOverlayGroup) {{
        const app = window.__thatOpen;
        const scene = app?.world?.scene?.three;
        if (scene) {{
          const stale = [];
          scene.traverse((child) => {{
            if (child?.name === "codex-selection-overlay") {{
              stale.push(child);
            }}
          }});
          for (const object of stale) {{
            object.parent?.remove(object);
            disposeObject3D(object);
          }}
        }}
        return;
      }}
      selectionOverlayGroup.parent?.remove(selectionOverlayGroup);
      disposeObject3D(selectionOverlayGroup);
      selectionOverlayGroup = null;
    }}

    function firstModelIdMapEntry(modelIdMap) {{
      if (!modelIdMap || typeof modelIdMap !== "object") {{
        return null;
      }}
      for (const [modelId, rawIds] of Object.entries(modelIdMap)) {{
        const ids = Array.from(rawIds ?? []).filter((value) => Number.isInteger(value));
        if (modelId && ids.length > 0) {{
          return {{ modelId, ids, modelIdMap: {{ [modelId]: new Set(ids) }} }};
        }}
      }}
      return null;
    }}

    function selectionCacheKey(selection) {{
      const modelId = selection?.modelId === null || selection?.modelId === undefined ? "" : String(selection.modelId);
      const localIds = Array.isArray(selection?.localIds)
        ? selection.localIds.filter((value) => Number.isInteger(value)).join(",")
        : "";
      const globalIds = Array.isArray(selection?.globalIds)
        ? selection.globalIds.filter((value) => typeof value === "string" && value.trim()).join(",")
        : "";
      return `${{modelId}}|${{localIds}}|${{globalIds}}`;
    }}

    async function getCachedItemData(model, modelId, localId) {{
      if (!model || typeof model.getItemsData !== "function" || !Number.isInteger(localId)) {{
        return null;
      }}
      const key = `${{modelId}}:${{localId}}`;
      if (itemDataCache.has(key)) {{
        return itemDataCache.get(key);
      }}
      // Request relations (IsDefinedBy gives us Psets)
      let data = null;
      try {{
        const opts = {{ includeRelations: ["IsDefinedBy", "IsGroupedBy", "HasAssociations"] }};
        [data] = await model.getItemsData([localId], opts);
      }} catch (_e) {{
        // Fallback: no relation options
        [data] = await model.getItemsData([localId]);
      }}
      const normalized = data ?? null;
      itemDataCache.set(key, normalized);
      return normalized;
    }}

    async function resolveSelectionItems(app, selection) {{
      const cacheKey = selectionCacheKey(selection);
      if (selectionResolveCache.has(cacheKey)) {{
        return selectionResolveCache.get(cacheKey);
      }}
      const globalIds = Array.isArray(selection?.globalIds)
        ? selection.globalIds.filter((value) => typeof value === "string" && value.trim())
        : [];
      if (globalIds.length > 0 && app?.fragments && typeof app.fragments.guidsToModelIdMap === "function") {{
        try {{
          const modelIdMap = await app.fragments.guidsToModelIdMap(globalIds);
          const entry = firstModelIdMapEntry(modelIdMap);
          if (entry) {{
            selectionResolveCache.set(cacheKey, entry);
            return entry;
          }}
        }} catch (error) {{
          console.warn("Unable to resolve selection by GlobalId", error);
        }}
      }}

      const modelId = getActiveModelId(app, selection?.modelId ?? null);
      const ids = Array.isArray(selection?.localIds)
        ? selection.localIds.filter((value) => Number.isInteger(value))
        : [];
      if (!modelId || ids.length === 0 || !app?.fragments?.list?.get(modelId)) {{
        return null;
      }}
      const entry = {{ modelId, ids, modelIdMap: {{ [modelId]: new Set(ids) }} }};
      selectionResolveCache.set(cacheKey, entry);
      return entry;
    }}

    function normalizeModelIdMap(modelIdMap) {{
      const normalized = {{}};
      if (!modelIdMap || typeof modelIdMap !== "object") {{
        return normalized;
      }}
      for (const [modelId, rawIds] of Object.entries(modelIdMap)) {{
        const ids = Array.from(rawIds ?? []).filter((value) => Number.isInteger(value));
        if (modelId && ids.length > 0) {{
          normalized[modelId] = ids;
        }}
      }}
      return normalized;
    }}

    function countModelIdMapItems(modelIdMap) {{
      return Object.values(normalizeModelIdMap(modelIdMap)).reduce((total, ids) => total + ids.length, 0);
    }}

    async function resetAllFragmentsVisible(app) {{
      const fragments = app?.fragments;
      if (!fragments?.list) {{
        return false;
      }}
      let handled = false;
      if (typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, model] of fragments.list) {{
          if (!model) {{
            continue;
          }}
          if (typeof model.resetVisible === "function") {{
            await model.resetVisible();
            handled = true;
            continue;
          }}
          if (typeof model.setVisible === "function") {{
            await model.setVisible(undefined, true);
            handled = true;
            continue;
          }}
          if (typeof model.setVisibility === "function") {{
            await model.setVisibility(undefined, true);
            handled = true;
            continue;
          }}
        }}
      }}
      if (!handled && typeof fragments.resetVisible === "function") {{
        await fragments.resetVisible();
        handled = true;
      }}
      if (!handled && fragments.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      return handled;
    }}

    async function setSelectionVisibility(app, resolved, visible) {{
      const fragments = app?.fragments;
      if (!fragments || !resolved) {{
        return false;
      }}
      const normalized = normalizeModelIdMap(resolved.modelIdMap);
      let handled = false;
      for (const [modelId, ids] of Object.entries(normalized)) {{
        const model = fragments.list?.get(modelId);
        if (!model) {{
          continue;
        }}
        if (typeof model.setVisible === "function") {{
          await model.setVisible(ids, visible);
          handled = true;
          continue;
        }}
        if (typeof model.setVisibility === "function") {{
          await model.setVisibility(ids, visible);
          handled = true;
          continue;
        }}
        if (visible && typeof model.show === "function") {{
          await model.show(ids);
          handled = true;
          continue;
        }}
        if (!visible && typeof model.hide === "function") {{
          await model.hide(ids);
          handled = true;
          continue;
        }}
      }}
      if (handled && fragments.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      return handled;
    }}

    async function hideSelectionWithFallback(app, resolved) {{
      const hider = app?.components?.get?.(OBC.Hider);
      const normalized = normalizeModelIdMap(resolved?.modelIdMap);
      if (hider && typeof hider.set === "function") {{
        await hider.set(false, normalized);
        return true;
      }}
      return setSelectionVisibility(app, resolved, false);
    }}

    async function isolateSelectionWithFallback(app, resolved) {{
      const hider = app?.components?.get?.(OBC.Hider);
      const normalized = normalizeModelIdMap(resolved?.modelIdMap);
      if (!Object.keys(normalized).length) {{
        return false;
      }}
      if (hider && typeof hider.isolate === "function") {{
        await hider.isolate(normalized);
        return true;
      }}
      if (hider && typeof hider.set === "function") {{
        await hider.set(false);
        await hider.set(true, normalized);
        return true;
      }}
      const fragments = app?.fragments;
      if (!fragments?.list) {{
        return false;
      }}
      if (typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, model] of fragments.list) {{
          if (!model) {{
            continue;
          }}
          if (typeof model.setVisible === "function") {{
            await model.setVisible(undefined, false);
          }} else if (typeof model.setVisibility === "function") {{
            await model.setVisibility(undefined, false);
          }} else if (typeof model.hide === "function") {{
            await model.hide();
          }}
        }}
      }}
      await setSelectionVisibility(app, resolved, true);
      return true;
    }}

    function visibilityActionLabel(action, count) {{
      if (action === "hide") {{
        return `Hidden: ${{count}} elements`;
      }}
      if (action === "isolate") {{
        return `Isolated: ${{count}} elements`;
      }}
      return "All elements visible";
    }}

    async function applyVisibilityAction(action, selection) {{
      const app = window.__thatOpen;
      if (!app) {{
        const message = "Load an IFC model before changing visibility.";
        setOverlay("Viewer is not ready", message, true);
        reportVisibilityAction({{ ok: false, action, message }});
        return false;
      }}

      if (action === "showAll") {{
        try {{
          const hider = app?.components?.get?.(OBC.Hider);
          let success = false;
          if (hider && typeof hider.set === "function") {{
            await hider.set(true);
            success = true;
          }} else {{
            success = await resetAllFragmentsVisible(app);
          }}
          if (!success) {{
            throw new Error("Visibility changes are not supported by the loaded viewer runtime.");
          }}
          const message = visibilityActionLabel(action, 0);
          if (app.fragments?.core && typeof app.fragments.core.update === "function") {{
            await app.fragments.core.update(true);
          }}
          setOverlay(message, "Visibility restored for the whole model.", true);
          reportVisibilityAction({{ ok: true, action, count: 0, message }});
          return true;
        }} catch (error) {{
          const message = String(error && error.message ? error.message : error);
          setOverlay("Visibility action failed", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
      }}

      try {{
        const resolved = await resolveSelectionItems(app, selection);
        if (!resolved) {{
          const message = "No active tree row selected.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        const count = countModelIdMapItems(resolved.modelIdMap);
        if (!count) {{
          const message = "No resolved IFC elements available for visibility.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        let success = false;
        if (action === "hide") {{
          success = await hideSelectionWithFallback(app, resolved);
        }} else if (action === "isolate") {{
          success = await isolateSelectionWithFallback(app, resolved);
        }} else {{
          throw new Error(`Unsupported visibility action: ${{action}}`);
        }}
        if (!success) {{
          const message = "Visibility changes are not supported by the loaded viewer runtime.";
          setOverlay("Visibility unavailable", message, true);
          reportVisibilityAction({{ ok: false, action, message }});
          return false;
        }}
        const message = visibilityActionLabel(action, count);
        setOverlay(message, action === "hide" ? "Selected elements are now hidden." : "Only the requested elements are visible.", true);
        reportVisibilityAction({{ ok: true, action, count, message }});
        if (app.fragments?.core && typeof app.fragments.core.update === "function") {{
          await app.fragments.core.update(true);
        }}
        return true;
      }} catch (error) {{
        const message = String(error && error.message ? error.message : error);
        setOverlay("Visibility action failed", message, true);
        reportVisibilityAction({{ ok: false, action, message }});
        return false;
      }}
    }}

    function setupQtBridge() {{
      return new Promise((resolve) => {{
        if (typeof QWebChannel === "undefined" || typeof qt === "undefined" || !qt.webChannelTransport) {{
          resolve(false);
          return;
        }}
        new QWebChannel(qt.webChannelTransport, (channel) => {{
          qtBridge = channel.objects.viewerBridge || null;
          resolve(Boolean(qtBridge));
        }});
      }});
    }}

    function getControls() {{
      return window.__thatOpen?.world?.camera?.controls ?? null;
    }}

    function getTargetVector() {{
      const controls = getControls();
      const target = new THREE.Vector3();
      if (controls && typeof controls.getTarget === "function") {{
        controls.getTarget(target);
      }} else if (controls && controls.target) {{
        target.copy(controls.target);
      }}
      return target;
    }}

    function getPositionVector() {{
      const controls = getControls();
      const position = new THREE.Vector3();
      if (controls && typeof controls.getPosition === "function") {{
        controls.getPosition(position);
      }} else if (controls && controls.position) {{
        position.copy(controls.position);
      }}
      return position;
    }}

    function readItemValue(itemData, key) {{
      const value = itemData?.[key];
      if (value && typeof value === "object" && "value" in value) {{
        return value.value;
      }}
      return value ?? null;
    }}

    function buildSelectionLabel(itemData, localId, modelId) {{
      const name = readItemValue(itemData, "Name") ?? readItemValue(itemData, "name") ?? readItemValue(itemData, "ObjectType") ?? readItemValue(itemData, "Tag");
      const ifcClass = readItemValue(itemData, "type") ?? readItemValue(itemData, "className");
      return name || ifcClass || `Element #${{localId}}`;
    }}

    function toSelectionText(value) {{
      if (value === null || value === undefined) {{
        return "";
      }}
      if (typeof value === "string") {{
        return value.trim();
      }}
      if (typeof value === "number" || typeof value === "boolean") {{
        return String(value);
      }}
      if (Array.isArray(value)) {{
        return value.map((item) => toSelectionText(item)).filter(Boolean).join(", ");
      }}
      if (typeof value === "object") {{
        if ("value" in value && Object.keys(value).length <= 4) {{
          return toSelectionText(value.value);
        }}
        if ("Name" in value) {{
          return toSelectionText(value.Name);
        }}
        if ("name" in value) {{
          return toSelectionText(value.name);
        }}
        if ("LongName" in value) {{
          return toSelectionText(value.LongName);
        }}
        if ("label" in value) {{
          return toSelectionText(value.label);
        }}
      }}
      return String(value);
    }}

    function walkSelectionData(root, visitor, seen = new Set()) {{
      if (!root || typeof root !== "object" || seen.has(root)) {{
        return false;
      }}
      seen.add(root);
      if (visitor(root) === true) {{
        return true;
      }}
      if (Array.isArray(root)) {{
        for (const item of root) {{
          if (walkSelectionData(item, visitor, seen)) {{
            return true;
          }}
        }}
        return false;
      }}
      for (const value of Object.values(root)) {{
        if (walkSelectionData(value, visitor, seen)) {{
          return true;
        }}
      }}
      return false;
    }}

    function findSelectionNodeByType(root, typeName) {{
      const needle = String(typeName || "").toLowerCase();
      let match = null;
      walkSelectionData(root, (node) => {{
        const nodeType = toSelectionText(
          readItemValue(node, "type") ??
          readItemValue(node, "className") ??
          readItemValue(node, "ifcClass")
        ).toLowerCase();
        if (nodeType && nodeType.includes(needle)) {{
          match = node;
          return true;
        }}
        return false;
      }});
      return match;
    }}

    function findSelectionValue(root, keys) {{
      const lookup = new Set(keys.map((key) => String(key).toLowerCase()));
      let match = null;
      walkSelectionData(root, (node) => {{
        if (!node || typeof node !== "object") {{
          return false;
        }}
        for (const [key, value] of Object.entries(node)) {{
          if (!lookup.has(String(key).toLowerCase())) {{
            continue;
          }}
          const text = toSelectionText(value);
          if (text) {{
            match = text;
            return true;
          }}
        }}
        return false;
      }});
      return match;
    }}

    function getSelectionDisplayName(node, fallback = "-") {{
      if (!node) {{
        return fallback;
      }}
      return (
        toSelectionText(readItemValue(node, "Name")) ||
        toSelectionText(readItemValue(node, "LongName")) ||
        toSelectionText(readItemValue(node, "name")) ||
        toSelectionText(readItemValue(node, "ObjectType")) ||
        toSelectionText(readItemValue(node, "Tag")) ||
        fallback
      );
    }}

    function buildSelectionHierarchy(itemData, label) {{
      const projectNode = findSelectionNodeByType(itemData, "IfcProject");
      const buildingNode = findSelectionNodeByType(itemData, "IfcBuilding");
      const storeyNode = findSelectionNodeByType(itemData, "IfcBuildingStorey");
      const project = getSelectionDisplayName(projectNode, findSelectionValue(itemData, ["Project"]) || "-");
      const building = getSelectionDisplayName(buildingNode, findSelectionValue(itemData, ["Building"]) || "-");
      const storey = getSelectionDisplayName(storeyNode, findSelectionValue(itemData, ["Storey", "Level", "Floor"]) || "-");
      return {{
        project,
        building,
        storey,
        hierarchy: [
          {{ level: "Project", value: project }},
          {{ level: "Building", value: building }},
          {{ level: "Storey", value: storey }},
          {{ level: "Element", value: label }},
        ],
      }};
    }}

    function collectSelectionProperties(itemData, modelId, localId, label, hierarchy) {{
      const entries = [];
      const seen = new Set();
      const add = (name, value) => {{
        const text = toSelectionText(value);
        if (!name || !text) {{
          return;
        }}
        const key = `${{name}}::${{text}}`;
        if (seen.has(key)) {{
          return;
        }}
        seen.add(key);
        entries.push({{ label: name, value: text }});
      }};

      add("Element", label);
      add("Class", readItemValue(itemData, "type") ?? readItemValue(itemData, "className") ?? readItemValue(itemData, "ifcClass"));
      add("Name", readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"));
      add("GlobalId", readItemValue(itemData, "GlobalId"));
      add("ObjectType", readItemValue(itemData, "ObjectType"));
      add("PredefinedType", readItemValue(itemData, "PredefinedType"));
      add("Tag", readItemValue(itemData, "Tag"));
      add("Description", readItemValue(itemData, "Description"));
      add("Model", modelId);
      add("LocalId", localId);
      add("Project", hierarchy.project);
      add("Building", hierarchy.building);
      add("Storey", hierarchy.storey);

      if (itemData && typeof itemData === "object") {{
        for (const [key, value] of Object.entries(itemData)) {{
          if (value && typeof value === "object" && !Array.isArray(value)) {{
            if ("label" in value && "value" in value) {{
              add(String(value.label ?? key), value.value);
            }}
            continue;
          }}
          if (["properties", "hierarchy", "psets", "propertySets", "relations"].includes(key)) {{
            continue;
          }}
          if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {{
            const normalized = String(key).trim();
            if (normalized && normalized.length <= 40) {{
              add(normalized, value);
            }}
          }}
        }}
      }}

      return entries.slice(0, 14);
    }}

    async function getPsetsViaIndexer(components, model, localId) {{
      const groups = [];
      try {{
        const indexer = components.get(OBC.IfcRelationsIndexer);
        if (!indexer) return groups;
        // IsDefinedBy: element → IfcRelDefinesByProperties → Pset
        const psetIds = indexer.getEntityRelations(model, localId, "IsDefinedBy");
        if (!psetIds || psetIds.length === 0) return groups;
        for (const psetId of psetIds) {{
          const [psetData] = await model.getItemsData([psetId]);
          if (!psetData) continue;
          const psetName = psetData.Name?.value ?? `Pset_${{psetId}}`;
          // HasProperties: Pset → individual IfcPropertySingleValue entries
          const propIds = indexer.getEntityRelations(model, psetId, "HasProperties");
          if (!propIds || propIds.length === 0) continue;
          const propItems = await model.getItemsData(propIds);
          const props = [];
          for (const propData of propItems) {{
            if (!propData) continue;
            const name = propData.Name?.value;
            const nomVal = propData.NominalValue?.value
              ?? propData.LengthValue?.value
              ?? propData.AreaValue?.value
              ?? propData.VolumeValue?.value
              ?? propData.WeightValue?.value
              ?? propData.CountValue?.value
              ?? propData.Value?.value;
            if (name != null && nomVal != null) {{
              props.push({{ label: String(name), value: String(nomVal), unit: "" }});
            }}
          }}
          if (props.length > 0) groups.push({{ name: String(psetName), props }});
        }}
      }} catch (e) {{
        console.warn("getPsetsViaIndexer failed", e);
      }}
      return groups;
    }}

    function configureCameraClipping(camera) {{
      const camera3d = camera?.three ?? camera?.camera ?? camera;
      if (!camera3d) {{
        return;
      }}
      camera3d.near = 0.01;
      camera3d.far = 1000000;
      if (typeof camera3d.updateProjectionMatrix === "function") {{
        camera3d.updateProjectionMatrix();
      }}
    }}

    async function applyCameraPreset(action) {{
      const app = window.__thatOpen;
      if (!app) {{
        setOverlay("Viewer is not ready", "Load an IFC first before using camera tools.");
        return;
      }}

      const controls = getControls();
      if (!controls) {{
        setOverlay("Viewer controls missing", "Camera controls are not ready yet.");
        return;
      }}

      if (action === "fit") {{
        viewerStatus.textContent = "Fitting view";
        setLoadingState("Viewer ready", "The IFC is loaded. Framing the model to the current view.", "Ready", 100);
        hideLoadingState();
        await app.world.camera.fitToItems();
        configureCameraClipping(app.world.camera);
        app.fragments.core.update(true);
        reportToolbarAction("fit");
        setOverlay("View fitted", "Camera framed to the loaded IFC model.", true);
        return;
      }}

      const target = getTargetVector();
      const position = getPositionVector();
      const distance = Math.max(position.distanceTo(target), 50);

      async function moveTo(x, y, z, label, message) {{
        await controls.setLookAt(x, y, z, target.x, target.y, target.z, true);
        app.fragments.core.update(true);
        reportToolbarAction(action);
        setOverlay(label, message, true);
      }}

      if (action === "reset") {{
        const pose = homePose || INITIAL_CAMERA_HOME;
        await controls.setLookAt(
          pose.position.x,
          pose.position.y,
          pose.position.z,
          pose.target.x,
          pose.target.y,
          pose.target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("reset");
        setOverlay("View reset", "Camera returned to the default shell pose.", true);
        return;
      }}

      if (action === "front") {{
        await moveTo(
          target.x,
          target.y + distance * 1.8,
          target.z + distance * 0.06,
          "Front view",
          "Camera switched to a front elevation."
        );
        return;
      }}

      if (action === "back") {{
        await moveTo(
          target.x,
          target.y - distance * 1.8,
          target.z + distance * 0.06,
          "Back view",
          "Camera switched to a back elevation."
        );
        return;
      }}

      if (action === "left") {{
        await moveTo(
          target.x - distance * 1.8,
          target.y,
          target.z + distance * 0.06,
          "Left view",
          "Camera switched to a left-side elevation."
        );
        return;
      }}

      if (action === "right") {{
        await moveTo(
          target.x + distance * 1.8,
          target.y,
          target.z + distance * 0.06,
          "Right view",
          "Camera switched to a right-side elevation."
        );
        return;
      }}

      if (action === "top") {{
        await controls.setLookAt(
          target.x,
          target.y + distance * 1.8,
          target.z + 0.01,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("top");
        setOverlay("Top view", "Camera switched to a top-focused angle.", true);
        return;
      }}

      if (action === "iso") {{
        await controls.setLookAt(
          target.x + distance * 1.25,
          target.y + distance * 1.05,
          target.z + distance * 1.25,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("iso");
        setOverlay("Isometric view", "Camera switched to an isometric angle.", true);
        return;
      }}

      if (action === "axo") {{
        await controls.setLookAt(
          target.x + distance * 1.65,
          target.y + distance * 1.65,
          target.z + distance * 0.82,
          target.x,
          target.y,
          target.z,
          true
        );
        app.fragments.core.update(true);
        reportToolbarAction("axo");
        setOverlay("Axonometric view", "Camera switched to a classic engineering axonometric angle.", true);
        return;
      }}
    }}

    function bindToolbarActions() {{
      for (const button of viewButtons) {{
        button.addEventListener("click", async () => {{
          const action = button.dataset.viewAction;
          try {{
            await applyCameraPreset(action);
          }} catch (error) {{
            console.error(error);
            setOverlay("Camera action failed", String(error && error.message ? error.message : error));
          }}
        }});
      }}
    }}

    function isUsableBox(box) {{
      return Boolean(
        box &&
        box.min &&
        box.max &&
        Number.isFinite(box.min.x) &&
        Number.isFinite(box.min.y) &&
        Number.isFinite(box.min.z) &&
        Number.isFinite(box.max.x) &&
        Number.isFinite(box.max.y) &&
        Number.isFinite(box.max.z) &&
        box.max.x >= box.min.x &&
        box.max.y >= box.min.y &&
        box.max.z >= box.min.z
      );
    }}

    async function resolveSelectionBox(app, resolved) {{
      const model = app?.fragments?.list?.get(resolved?.modelId);
      if (!app || !resolved || !model) {{
        return null;
      }}

      const exactIds = Array.isArray(resolved?.ids)
        ? resolved.ids.filter((value) => Number.isInteger(value))
        : [];

      try {{
        for (const methodName of ["getBBoxes", "getBoxes", "getBox", "getBoundingBox", "getBoundingBoxes"]) {{
          const method = model?.[methodName];
          if (typeof method !== "function") {{
            continue;
          }}
          const value = await method.call(model, exactIds.length > 0 ? exactIds : resolved.ids);
          if (isUsableBox(value)) {{
            return value;
          }}
          if (Array.isArray(value)) {{
            const box = new THREE.Box3();
            for (const item of value) {{
              if (isUsableBox(item)) {{
                box.union(item);
              }}
            }}
            if (isUsableBox(box)) {{
              return box;
            }}
          }}
        }}
      }} catch (error) {{
        console.warn("Selection exact fit failed", error);
      }}

      try {{
        const boxer = app.components.get(OBC.BoundingBoxer);
        if (boxer && typeof boxer.addFromModelIdMap === "function" && typeof boxer.get === "function") {{
          boxer.list?.clear?.();
          await boxer.addFromModelIdMap(resolved.modelIdMap);
          const box = boxer.get();
          boxer.list?.clear?.();
          if (isUsableBox(box)) {{
            return box;
          }}
        }}
      }} catch (error) {{
        console.warn("Selection BoundingBoxer fit failed", error);
      }}

      return null;
    }}

    async function fitCameraToSelectionBox(app, box) {{
      if (!isUsableBox(box)) {{
        return false;
      }}
      const controls = app.world?.camera?.controls ?? null;
      if (!controls) {{
        return false;
      }}
      const sphere = new THREE.Sphere();
      box.getBoundingSphere(sphere);
      if (!Number.isFinite(sphere.radius) || sphere.radius <= 0 || !Number.isFinite(sphere.center.x)) {{
        return false;
      }}
      const radius = Math.max(sphere.radius, 0.5);
      if (typeof controls.fitToSphere === "function") {{
        await controls.fitToSphere(new THREE.Sphere(sphere.center, radius * 1.35), true);
        return true;
      }}
      if (typeof controls.setLookAt === "function") {{
        const currentPosition = getPositionVector();
        const currentTarget = getTargetVector();
        const direction = currentPosition.clone().sub(currentTarget);
        if (!Number.isFinite(direction.length()) || direction.length() <= 0.01) {{
          direction.set(1.35, 1.15, 0.95);
        }}
        direction.normalize().multiplyScalar(Math.max(radius * 4, 12));
        const position = sphere.center.clone().add(direction);
        await controls.setLookAt(
          position.x,
          position.y,
          position.z,
          sphere.center.x,
          sphere.center.y,
          sphere.center.z,
          true
        );
        return true;
      }}
      return false;
    }}

    async function focusSelection(modelId, localIds) {{
      const app = window.__thatOpen;
      const resolved = await resolveSelectionItems(app, {{ modelId, localIds }});
      if (!app || !resolved) {{
        return false;
      }}
      const model = app.fragments.list.get(resolved.modelId);
      if (!model) {{
        return false;
      }}
      await new Promise((resolve) => window.requestAnimationFrame(() => resolve()));
      let focused = false;
      try {{
        const box = await resolveSelectionBox(app, resolved);
        focused = await fitCameraToSelectionBox(app, box);
      }} catch (error) {{
        console.warn("Selection box fit failed", error);
      }}
      if (!focused && typeof app.world?.camera?.fitToItems === "function") {{
        try {{
          await app.world.camera.fitToItems(resolved.modelIdMap);
          focused = true;
        }} catch (error) {{
          console.warn("Selection fitToItems(modelIdMap) failed", error);
        }}
      }}
      if (!focused && typeof app.world?.camera?.fitToItems === "function") {{
        console.warn("Selection fit fell back to full model fit");
        await app.world.camera.fitToItems();
        focused = true;
      }}
      configureCameraClipping(app.world.camera);
      app.fragments.core.update(true);
      return focused;
    }}

    async function resetAllHighlights(app) {{
      _persistedHighlight = null;
      _currentSelection = null;
      stopHighlightKeepAlive();
      const fragments = app?.fragments;
      if (!fragments) {{
        return;
      }}
      if (fragments.list && typeof fragments.list[Symbol.iterator] === "function") {{
        for (const [, candidate] of fragments.list) {{
          if (!candidate) {{
            continue;
          }}
          let highlightedIds = null;
          if (typeof candidate.getHighlightItemIds === "function") {{
            try {{
              highlightedIds = await candidate.getHighlightItemIds();
            }} catch (error) {{
              console.warn("Model getHighlightItemIds failed", error);
            }}
          }}
          for (const methodName of ["resetColor", "resetOpacity", "resetHighlight"]) {{
            const method = candidate[methodName];
            if (typeof method !== "function") {{
              continue;
            }}
            try {{
              if (Array.isArray(highlightedIds) && highlightedIds.length > 0) {{
                await method.call(candidate, highlightedIds);
              }}
              await method.call(candidate);
            }} catch (error) {{
              console.warn(`Model ${{methodName}} failed`, error);
            }}
          }}
        }}
        return;
      }}
      if (typeof fragments.resetHighlight === "function") {{
        await fragments.resetHighlight();
      }}
    }}

    async function applySelectionHighlight(resolved, options = {{}}) {{
      const app = window.__thatOpen;
      const model = app?.fragments?.list?.get(resolved?.modelId);
      if (!app || !resolved || !model) {{
        return false;
      }}
      const ids = Array.isArray(resolved.ids) ? resolved.ids.filter((value) => Number.isInteger(value)) : [];
      if (!ids.length) {{
        return false;
      }}
      const shouldReset = options.reset !== false;
      const shouldUpdate = options.update !== false;
      const selectionMaterial = makeSelectionMaterial();

      if (shouldReset) {{
        await resetAllHighlights(app);
        clearSelectionOverlay();
      }}

      let highlighted = false;
      if (typeof app.fragments.highlight === "function") {{
        try {{
          await app.fragments.highlight(selectionMaterial, resolved.modelIdMap);
          highlighted = true;
        }} catch (error) {{
          console.warn("FragmentsManager highlight failed", error);
        }}
      }}
      if (typeof model.highlight === "function") {{
        try {{
          await model.highlight(ids, selectionMaterial);
          highlighted = true;
        }} catch (error) {{
          console.warn("Model highlight failed", error);
        }}
      }}
      if (!highlighted) {{
        return false;
      }}
      _persistedHighlight = true; // worker holds persistent highlight state
      _currentSelection = resolved;
      startHighlightKeepAlive();
      if (shouldUpdate && app.fragments?.core && typeof app.fragments.core.update === "function") {{
        await app.fragments.core.update(true);
      }}
      return true;
    }}

    async function clearSelection() {{
      const app = window.__thatOpen;
      const fragments = app?.fragments ?? null;
      clearSelectionOverlay();
      await resetAllHighlights(app);
      if (fragments?.core && typeof fragments.core.update === "function") {{
        await fragments.core.update(true);
      }}
      reportElementClick({{ cleared: true }});
      setOverlay("Selection cleared", "Click an element in the viewer to inspect it again.", false);
    }}

    async function applySelection(selection) {{
      const app = window.__thatOpen;
      if (!app) {{
        setOverlay("Viewer is not ready", "The IFC model is still loading. Try the selection again in a moment.", true);
        return;
      }}
      const resolved = await resolveSelectionItems(app, selection);
      if (!resolved) {{
        const idsText = Array.isArray(selection?.localIds) ? selection.localIds.join(", ") : "-";
        const gidsText = Array.isArray(selection?.globalIds) ? selection.globalIds.join(", ") : "-";
        setOverlay("Selection not found", `Viewer could not match IFC ids: ${{idsText}} / ${{gidsText}}`, true);
        return;
      }}

      const modelId = resolved.modelId;
      const ids = resolved.ids;
      const model = app.fragments.list.get(modelId);
      const localId = ids[0];

      const highlighted = await applySelectionHighlight(resolved, {{ reset: true, persist: true, update: true }});
      if (!highlighted) {{
        setOverlay("Selection unavailable", "The loaded viewer runtime does not expose a highlight API.", true);
        return;
      }}

      let itemData = null;
      if (model && typeof model.getItemsData === "function") {{
        itemData = await getCachedItemData(model, modelId, localId);
      }}

      const baseLabel = buildSelectionLabel(itemData, localId, modelId);
      const label = ids.length > 1 ? `${{baseLabel}} (${{ids.length}} items)` : baseLabel;
          const hierarchy = buildSelectionHierarchy(itemData, label);
          if (!selection?.silent) {{
            reportElementClick({{
              cleared: false,
              label,
          modelId,
          localId,
          selectionIds: ids,
          ifcClass: readItemValue(itemData, "type") ?? readItemValue(itemData, "className"),
          name: readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"),
          globalId: readItemValue(itemData, "GlobalId"),
          project: hierarchy.project,
              building: hierarchy.building,
              storey: hierarchy.storey,
              hierarchy: hierarchy.hierarchy,
              properties: collectSelectionProperties(itemData, modelId, localId, label, hierarchy),
              psets: [],
            }});
          }}
      setOverlay("Selection applied", label, true);

      if (selection?.zoom) {{
        try {{
          await new Promise((resolve) => window.setTimeout(resolve, 0));
          const focused = await focusSelection(modelId, ids);
          setOverlay(
            focused ? "Zoomed to selection" : "Zoom fallback",
            focused ? label : "Selection bounds were not available; camera fitted the model.",
            true
          );
        }} catch (error) {{
          console.error(error);
          setOverlay("Zoom failed", String(error && error.message ? error.message : error), true);
        }}
      }}
    }}

    window.__viewerSelectionController = {{
      select: applySelection,
      focus: focusSelection,
      clear: clearSelection,
      currentModelId: null,
    }};

    window.__viewerVisibilityController = {{
      hide: (selection) => applyVisibilityAction("hide", selection),
      isolate: (selection) => applyVisibilityAction("isolate", selection),
      showAll: (selection) => applyVisibilityAction("showAll", selection),
    }};

    window.__thatOpenBridge = {{
      reportElementClick,
      reportToolbarAction,
      reportVisibilityAction,
      applyCameraPreset,
    }};

    function normalizeProgress(progress) {{
      if (typeof progress === "number" && Number.isFinite(progress)) {{
        return progress <= 1 ? progress * 100 : progress;
      }}
      if (progress && typeof progress === "object") {{
        const candidate = progress.progress ?? progress.value ?? progress.percentage ?? progress.percent;
        if (typeof candidate === "number" && Number.isFinite(candidate)) {{
          return candidate <= 1 ? candidate * 100 : candidate;
        }}
      }}
      return null;
    }}

    window.addEventListener("error", (event) => {{
      setOverlay("Viewer error", event.message || "Unknown error");
    }}, true);

    window.addEventListener("unhandledrejection", (event) => {{
      const reason = event.reason;
      const message = reason && reason.message ? reason.message : String(reason || "Unhandled promise rejection");
      setOverlay("Viewer error", message);
    }});

    async function loadViewerModules() {{
      if (OBC && FRAGS) {{
        return;
      }}
      if (HTMLScriptElement.supports && !HTMLScriptElement.supports("importmap")) {{
        throw new Error("Qt WebEngine does not support import maps. Use bundled viewer assets or a newer WebEngine runtime.");
      }}
      setStatus("Loading That Open", "Downloading viewer modules...");
      const modules = await Promise.all([
        import(THATOPEN_COMPONENTS_URL),
        import(THATOPEN_FRAGMENTS_URL),
        import("three"),
      ]);
      OBC = modules[0];
      FRAGS = modules[1];
      THREE = modules[2];
    }}

    async function createViewer() {{
      await loadViewerModules();
      await setupQtBridge();
      bindToolbarActions();
      const waitForViewportReady = async (attempts = 40) => {{
        for (let i = 0; i < attempts; i += 1) {{
          if (viewerViewport && viewerViewport.clientWidth > 16 && viewerViewport.clientHeight > 16) {{
            return true;
          }}
          await new Promise((resolve) => window.setTimeout(resolve, 50));
        }}
        return Boolean(viewerViewport && viewerViewport.clientWidth > 0 && viewerViewport.clientHeight > 0);
      }};
      await waitForViewportReady();
      const components = new OBC.Components();
      const worlds = components.get(OBC.Worlds);
      const world = worlds.create();
      world.scene = new OBC.SimpleScene(components);
      world.scene.setup();
      world.scene.three.background = null;
      let rendererReady = false;
      for (let attempt = 0; attempt < 3 && !rendererReady; attempt += 1) {{
        try {{
          world.renderer = new OBC.SimpleRenderer(components, viewerViewport);
          rendererReady = true;
        }} catch (error) {{
          console.warn(`SimpleRenderer creation failed (attempt ${{attempt + 1}}/3)`, error);
          if (attempt < 2) {{
            await new Promise((resolve) => window.setTimeout(resolve, 120));
          }}
        }}
      }}
      if (!rendererReady) {{
        throw new Error("Error creating WebGL context");
      }}
      world.camera = new OBC.OrthoPerspectiveCamera(components);
      configureCameraClipping(world.camera);
      await world.camera.controls.setLookAt(78, 20, -2.2, 26, -4, 25);
      components.init();
      components.get(OBC.Grids).create(world);
      const raycasters = components.get(OBC.Raycasters);
      const caster = raycasters.get(world);
      const fragments = components.get(OBC.FragmentsManager);
      const workerUrl = await FRAGS.FragmentsModels.getWorker();
      const classicWorkerUrl = await FRAGS.toClassicWorker(workerUrl);
      await fragments.init(classicWorkerUrl, {{ classicWorker: true }});
      let coreUpdateTimer = null;
      function scheduleCoreUpdate(delay = 120) {{
        if (coreUpdateTimer !== null) {{
          window.clearTimeout(coreUpdateTimer);
        }}
        coreUpdateTimer = window.setTimeout(() => {{
          coreUpdateTimer = null;
          try {{
            fragments.core.update(true);
          }} catch (_error) {{}}
        }}, delay);
      }}
      world.camera.controls.addEventListener("update", () => {{
        // Keep camera movement lightweight; selection refresh happens on explicit
        // model load / camera presets / selection actions instead of every frame.
      }});
      world.onCameraChanged.add((camera) => {{
        for (const [, model] of fragments.list) {{
          model.useCamera(camera.three);
        }}
      }});
      fragments.list.onItemSet.add(({{ value: model }}) => {{
        model.useCamera(world.camera.three);
        world.scene.three.add(model.object);
        setCurrentModelId(getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID));
        scheduleCoreUpdate(120);
      }});
      fragments.core.models.materials.list.onItemSet.add(({{ value: material }}) => {{
        if (!("isLodMaterial" in material && material.isLodMaterial)) {{
          material.polygonOffset = true;
          material.polygonOffsetUnits = 1;
          material.polygonOffsetFactor = Math.random();
        }}
      }});

      const dragPickState = {{
        startX: 0,
        startY: 0,
        tracking: false,
        moved: false,
        suppressClick: false,
      }};
      const pickDragThreshold = 5;

      viewerViewport.addEventListener("pointerdown", (event) => {{
        if (event.button !== 0) {{
          return;
        }}
        dragPickState.startX = event.clientX;
        dragPickState.startY = event.clientY;
        dragPickState.tracking = true;
        dragPickState.moved = false;
      }}, true);

      viewerViewport.addEventListener("pointermove", (event) => {{
        if (!dragPickState.tracking) {{
          return;
        }}
        const dx = event.clientX - dragPickState.startX;
        const dy = event.clientY - dragPickState.startY;
        if (Math.hypot(dx, dy) > pickDragThreshold) {{
          dragPickState.moved = true;
        }}
      }}, true);

      viewerViewport.addEventListener("pointerup", () => {{
        if (dragPickState.tracking && dragPickState.moved) {{
          dragPickState.suppressClick = true;
          window.setTimeout(() => {{
            dragPickState.suppressClick = false;
          }}, 180);
        }}
        dragPickState.tracking = false;
      }}, true);

      viewerViewport.addEventListener("pointercancel", () => {{
        dragPickState.tracking = false;
        dragPickState.moved = false;
      }}, true);

      viewerViewport.addEventListener("click", async (event) => {{
        if (dragPickState.suppressClick || dragPickState.moved) {{
          event.preventDefault();
          event.stopPropagation();
          dragPickState.suppressClick = false;
          dragPickState.moved = false;
          return;
        }}
        try {{
          const result = await caster.castRay();
          if (!result || result.localId === undefined || result.localId === null) {{
            await clearSelection();
            return;
          }}

          const modelId = result.fragments?.modelId ?? result.modelId ?? getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID);
          if (!modelId || !fragments.list.get(modelId)) {{
            await clearSelection();
            return;
          }}

          const model = fragments.list.get(modelId);
          const localId = result.localId;
          const resolved = {{
            modelId,
            ids: [localId],
            modelIdMap: {{ [modelId]: new Set([localId]) }},
          }};

          const highlighted = await applySelectionHighlight(resolved, {{ reset: true, persist: true, update: true }});
          if (!highlighted) {{
            setOverlay("Selection unavailable", "The loaded viewer runtime does not expose a highlight API.", true);
            return;
          }}

          let itemData = null;
          if (model && typeof model.getItemsData === "function") {{
            itemData = await getCachedItemData(model, modelId, localId);
          }}

          const label = buildSelectionLabel(itemData, localId, modelId);
          const hierarchy = buildSelectionHierarchy(itemData, label);
          const payload = {{
            cleared: false,
            label,
            modelId,
            localId,
            ifcClass: readItemValue(itemData, "type") ?? readItemValue(itemData, "className"),
            name: readItemValue(itemData, "Name") ?? readItemValue(itemData, "name"),
            globalId: readItemValue(itemData, "GlobalId"),
            project: hierarchy.project,
            building: hierarchy.building,
            storey: hierarchy.storey,
            hierarchy: hierarchy.hierarchy,
            properties: collectSelectionProperties(itemData, modelId, localId, label, hierarchy),
            psets: [],
          }};
          reportElementClick(payload);
          setOverlay("Element selected", label, true);
        }} catch (error) {{
          console.error(error);
          setOverlay("Selection failed", String(error && error.message ? error.message : error));
        }}
      }});

      viewerViewport.addEventListener("dblclick", async (event) => {{
        event.preventDefault();
        try {{
          const result = await caster.castRay();
          if (!result || result.localId === undefined || result.localId === null) {{
            return;
          }}

          const modelId = result.fragments?.modelId ?? result.modelId ?? getActiveModelId(window.__thatOpen, DEFAULT_MODEL_ID);
          if (!modelId || !fragments.list.get(modelId)) {{
            return;
          }}

          const localId = result.localId;
          await applySelection({{
            modelId,
            localIds: [localId],
            zoom: true,
          }});
        }} catch (error) {{
          console.error(error);
          setOverlay("Zoom failed", String(error && error.message ? error.message : error), true);
        }}
      }});

      const ifcLoader = components.get(OBC.IfcLoader);
      setStatus("Preparing IFC loader", "Loading web-ifc wasm runtime...");
      let setupError = null;
      for (const wasmPath of WEB_IFC_WASM_FALLBACK_PATHS) {{
        try {{
          setStatus("Preparing IFC loader", `Loading web-ifc wasm runtime from ${{new URL(wasmPath).hostname}}...`);
          await withTimeout(
            ifcLoader.setup({{
              autoSetWasm: false,
              wasm: {{
                path: wasmPath,
                absolute: true,
              }},
            }}),
            18000,
            "web-ifc wasm setup",
          );
          setupError = null;
          break;
        }} catch (error) {{
          console.warn("web-ifc wasm setup failed", wasmPath, error);
          setupError = error;
        }}
      }}
      if (setupError) {{
        throw setupError;
      }}

      window.__thatOpen = {{ components, world, fragments, ifcLoader }};
      return window.__thatOpen;
    }}

    async function loadModel() {{
      clearSelectionCaches();
      if (!INITIAL_MODEL_PATH) {{
        setOverlay(
          "No IFC selected",
          "Pick Source IFC or Output IFC on the left to load a model into That Open."
        );
        return;
      }}

      try {{
        stopProgressAnimation();
        startLoadTimer();
        progressState = {{
          active: true,
          done: false,
          reported: 0,
          visible: 0,
          lastEventAt: performance.now(),
          frameId: null,
        }};
        setProgressPhase("Booting", 0, 12);
        renderProgress(0);
        setStatus("Booting That Open", "Initializing Components, Worlds, and Fragments...");
        const app = await createViewer();
        const response = await fetch(fileUrl(INITIAL_MODEL_PATH));
        if (!response.ok) {{
          throw new Error(`Failed to fetch IFC file (${{response.status}})`);
        }}
        const buffer = new Uint8Array(await response.arrayBuffer());
        setProgressPhase("Parsing", 12, 82);
        setStatus("Parsing IFC", `Parsing ${{Math.round(buffer.byteLength / 1048576)}} MB IFC and building the fragment model...`);
      const model = await app.ifcLoader.load(buffer, false, DEFAULT_MODEL_ID, {{
        processData: {{
          progressCallback: (progress) => {{
            const pct = normalizeProgress(progress);
            if (pct !== null) {{
              setProgress(Math.round(Math.min(100, Math.max(0, pct))));
            }}
          }},
        }},
      }});
      window.__thatOpenModel = model;
      setCurrentModelId(getActiveModelId(app, DEFAULT_MODEL_ID));
      // Build IFC relations index for Pset queries
      void (async () => {{
        try {{
          const indexer = app.components.get(OBC.IfcRelationsIndexer);
          await indexer.process(model);
          console.log("IfcRelationsIndexer ready");
        }} catch (e) {{
          console.warn("IfcRelationsIndexer.process failed", e);
        }}
      }})();
      setProgressPhase("Building fragments", 82, 94);
      setStatus("Building fragments", "Attaching the loaded IFC model to the fragment scene...");
      setProgress(0);
      app.fragments.core.update(true);
      setProgressPhase("Finalizing", 94, 100);
      setStatus("Finalizing", "Framing the model and preparing the viewer for interaction...");
      setToolbarEnabled(true);
      viewerStatus.textContent = "Ready";
      finishLoadingUI(`IFC loaded in ${{updateLoadingElapsed().toFixed(1)}}s`);
      setOverlay("Model loaded", "That Open / Fragments is ready. Tree sync and selection are available.", false);
      setCurrentModelId(getActiveModelId(app, DEFAULT_MODEL_ID));
      void (async () => {{
        try {{
          await app.world.camera.fitToItems();
          configureCameraClipping(app.world.camera);
          app.fragments.core.update(true);
        }} catch (error) {{
          console.error(error);
        }}
      }})();
    }} catch (error) {{
        console.error(error);
        stopProgressAnimation();
        clearLoadTimer();
        hideLoadingState();
        setOverlay(
          "Failed to load IFC",
          String(error && error.message ? error.message : error)
        );
        viewerStatus.textContent = "Error";
      }}
    }}

    loadModel().catch((error) => {{
      console.error(error);
      setOverlay("Failed to load IFC", String(error && error.message ? error.message : error));
      viewerStatus.textContent = "Error";
    }});
  </script>
</body>
</html>"""

    def refresh_preview(self, *, force: bool = False) -> None:
        if hasattr(self, "_refresh_preview_timer"):
            self._refresh_preview_timer.stop()
        force = bool(force or getattr(self, "_refresh_preview_force", False))
        self._refresh_preview_force = False
        path = self._selected_path()
        self._current_mode = "source" if self.model_combo.currentIndex() == 0 else "output"
        current_path = str(path) if path is not None else ""
        self.current_path_edit.setText(current_path or "No file selected")
        stat_key: tuple[object, ...]
        try:
            viewer_build_token: object = Path(__file__).stat().st_mtime_ns
        except OSError:
            viewer_build_token = time.time_ns()
        if path is not None and path.exists():
            try:
                stat = path.stat()
                stat_key = (self._current_mode, str(path.resolve()), stat.st_size, stat.st_mtime_ns, viewer_build_token)
            except OSError:
                stat_key = (self._current_mode, str(path), "stat-error", viewer_build_token)
        else:
            stat_key = (self._current_mode, current_path, "missing", viewer_build_token)
        if not force and self._viewer_page_loaded and self._preview_loaded_key == stat_key:
            return
        self._current_path = current_path
        self._selected_element_payload = {"cleared": True}
        self._viewer_model_id = None
        self._sync_selected_element_panel()
        self._structure_index = None
        self._clear_structure_tree()
        pending_structure_path: Path | None = None
        if path is None:
            self.model_info_label.setText(
                f"{self._selected_mode_label()} is not available yet. "
                "Use the top file pickers or load a processed output file."
            )
            self.viewer_state_badge.setText("Waiting")
            self.viewer_state_badge.setProperty("state", "disabled")
        elif not path.exists():
            self.model_info_label.setText(
                f"{self._selected_mode_label()} points to a file that does not exist yet."
            )
            self.viewer_state_badge.setText("Missing")
            self.viewer_state_badge.setProperty("state", "disabled")
        else:
            self.model_info_label.setText("File found. Building IFC structure tree in the background...")
            self.viewer_state_badge.setText("Loading")
            self.viewer_state_badge.setProperty("state", "disabled")
            pending_structure_path = path

        self.viewer_state_badge.style().unpolish(self.viewer_state_badge)
        self.viewer_state_badge.style().polish(self.viewer_state_badge)
        self.viewer_state_badge.update()

        try:
            WORKSPACE_SERVER.start()
            html_text = self._render_html(path)
            self._viewer_page_loaded = False
            self._pending_preview_key = stat_key
            if QWebEngineView is not None and isinstance(self.web_view, QWebEngineView):
                self.web_view.setHtml(html_text, QUrl(WORKSPACE_SERVER.base_url))
            else:
                self.web_view.setText(html_text)
                self._viewer_page_loaded = True
                self._preview_loaded_key = stat_key
                self._pending_preview_key = None
            if pending_structure_path is not None:
                QTimer.singleShot(0, lambda p=pending_structure_path: self._load_structure_async(p))
        except Exception as exc:
            self._preview_loaded_key = None
            self._pending_preview_key = None
            self._viewer_page_loaded = False
            fallback_html = (
                "<html><body style='font-family:Segoe UI,sans-serif;padding:20px;'>"
                "<h3>Viewer unavailable</h3>"
                f"<p>{html.escape(str(exc))}</p>"
                "</body></html>"
            )
            if QWebEngineView is not None and isinstance(self.web_view, QWebEngineView):
                self.web_view.setHtml(fallback_html)
            else:
                self.web_view.setText(f"Viewer unavailable: {exc}")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1180, 760)
        self.setMinimumSize(1020, 680)

        self.source_edit = QLineEdit()
        self.source_edit.textChanged.connect(lambda _text: self._on_source_changed())
        self.output_edit = QLineEdit()
        self.output_edit.textChanged.connect(lambda _text: self._on_output_changed())
        self.xlsx_output_edit = QLineEdit()
        self.xlsx_input_edit = QLineEdit()
        self.script_combo = QComboBox()
        self.status_label = QLabel("Выберите IFC-файл и нажмите Run.")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(120)
        self.log_collapsed = False

        self.selected_steps_state: dict[str, bool] = {}
        self.step_rows: dict[str, QWidget] = {}
        self.step_name_labels: dict[str, QLabel] = {}
        self.step_checkboxes: dict[str, QCheckBox] = {}
        self.step_detail_buttons: dict[str, QToolButton] = {}
        self.step_detail_labels: dict[str, QLabel] = {}
        self.step_method_available: set[str] = set()
        self.spatial_section_card: QGroupBox | None = None
        self.spatial_section_note: QLabel | None = None
        self.spatial_section_badge: QLabel | None = None
        self.spatial_section_count: QLabel | None = None
        self.spatial_section_accent: QFrame | None = None
        self.spatial_section_layout: QVBoxLayout | None = None
        self.spatial_content_widget: QWidget | None = None
        self.spatial_model_placeholder: QLabel | None = None
        self.visible_pset_section_card: QGroupBox | None = None
        self.visible_pset_section_note: QLabel | None = None
        self.visible_pset_section_badge: QLabel | None = None
        self.visible_pset_section_count: QLabel | None = None
        self.visible_pset_section_accent: QFrame | None = None
        self.visible_pset_section_layout: QVBoxLayout | None = None
        self.visible_pset_content_widget: QWidget | None = None
        self.visible_pset_model_placeholder: QLabel | None = None
        self.visible_pset_scan_counter: QLabel | None = None
        self.visible_pset_tree: QTreeWidget | None = None
        self.visible_pset_selection: dict[tuple[str, str | None], bool] = {}
        self.visible_pset_items: dict[int, tuple[str, str | None]] = {}
        self.locked_visible_psets = {"General Attributes", "Pset_Common", "Qto_BaseQuantities", "IfcMaterial"}
        self.spatial_templates: dict[str, dict[str, str]] = {}
        self.viewer_panel: IfcViewerPanel | None = None

        self.param_selection: dict[tuple[str, str | None], bool] = {}
        self.param_tree_items: dict[int, tuple[str, str | None]] = {}
        self.param_tree_group_items: dict[str, QTreeWidgetItem] = {}

        self.worker_thread: QThread | None = None
        self.worker_obj: QObject | None = None

        self._build_ui()
        if self.viewer_panel is not None and self.viewer_panel.viewer_controls_body is not None:
            if self.viewer_panel.viewer_controls_body.isVisible():
                self.viewer_panel.toggle_viewer_controls()
        if not self.log_collapsed:
            self.toggle_log()
        self._load_spatial_templates()
        self._load_scripts()
        self._update_run_button_state()
        self._append("Готово к запуску.\n")

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        self.main_splitter = QSplitter(Qt.Vertical)
        self.main_splitter.setChildrenCollapsible(False)
        root.addWidget(self.main_splitter, 1)

        top_panel = QWidget()
        top_layout = QVBoxLayout(top_panel)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(10)

        files = QGroupBox("Файлы")
        files_layout = QGridLayout(files)
        files_layout.setContentsMargins(12, 14, 12, 12)
        files_layout.setHorizontalSpacing(8)
        files_layout.setVerticalSpacing(6)
        source_label = QLabel("Source IFC")
        source_label.setFixedWidth(82)
        files_layout.addWidget(source_label, 0, 0)
        files_layout.addWidget(self._button("Browse", self.browse_source), 0, 1)
        files_layout.addWidget(self.source_edit, 0, 2)
        output_label = QLabel("Output IFC")
        output_label.setFixedWidth(82)
        files_layout.addWidget(output_label, 1, 0)
        files_layout.addWidget(self._button("Save As", self.browse_output), 1, 1)
        files_layout.addWidget(self.output_edit, 1, 2)
        files_layout.setColumnStretch(2, 1)
        top_layout.addWidget(files)

        tabs = QTabWidget()
        tabs.addTab(self._build_ifc_tab(), "IFC processing")
        tabs.addTab(self._build_viewer_tab(), "IFC Viewer")
        tabs.addTab(self._build_excel_tab(), "Excel Export/Import")
        top_layout.addWidget(tabs, 1)
        self.main_splitter.addWidget(top_panel)

        bottom = QWidget()
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)
        controls = QHBoxLayout()
        self.run_button = self._button("Run", self.run)
        self.clear_button = self._button("Clear Log", self.clear_log)
        self.toggle_log_button = self._button("Hide Log", self.toggle_log)
        controls.addWidget(self.run_button)
        controls.addWidget(self.clear_button)
        controls.addWidget(self.toggle_log_button)
        controls.addWidget(self.progress, 1)
        self.step_label = QLabel("0 / 0")
        self.step_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        controls.addWidget(self.step_label)
        bottom_layout.addLayout(controls)
        bottom_layout.addWidget(self.status_label)
        bottom_layout.addWidget(self.log, 1)
        self.log_panel = bottom
        self.main_splitter.addWidget(bottom)
        self.main_splitter.setStretchFactor(0, 8)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([720, 180])

        self.setCentralWidget(central)

    def _icon_widget(self) -> QWidget:
        widget = QLabel()
        widget.setFixedSize(26, 26)
        widget.setStyleSheet("background: white; border-radius: 5px;")
        pixmap = self._app_icon_pixmap(18)
        if pixmap is not None:
            widget.setPixmap(pixmap)
            widget.setAlignment(Qt.AlignCenter)
        return widget

    def _app_icon_pixmap(self, size: int = 18) -> QPixmap | None:
        for icon_path in (APP_ICON_PNG, APP_ICON_ICO):
            if icon_path.is_file():
                pixmap = QPixmap(str(icon_path))
                if not pixmap.isNull():
                    return pixmap.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return None

    def _button(self, text: str, callback) -> QPushButton:
        btn = QPushButton(text)
        if text in {"Browse", "Save As", "Run"}:
            btn.setProperty("role", "primary")
        if text == "Run":
            btn.setProperty("kind", "run")
        btn.clicked.connect(callback)
        btn.style().unpolish(btn)
        btn.style().polish(btn)
        return btn

    def _update_run_button_state(self) -> None:
        if not hasattr(self, "run_button") or self.run_button is None:
            return
        source_text = self.source_edit.text().strip()
        source_selected = bool(source_text) and Path(source_text).is_file()
        busy = self.run_button.property("busy") is True
        self.run_button.setEnabled(source_selected and not busy)
        if source_selected and not busy:
            self.run_button.setCursor(Qt.PointingHandCursor)
            self.run_button.setToolTip("Run IFC processing")
        else:
            self.run_button.setCursor(Qt.ForbiddenCursor)
            self.run_button.setToolTip("Select model first")
        self.run_button.style().unpolish(self.run_button)
        self.run_button.style().polish(self.run_button)
        self.run_button.update()

    def _create_section(self, key: str, title: str, note: str) -> tuple[QGroupBox, QLabel]:
        card = QGroupBox()
        card.setObjectName("SectionCard")
        card.setProperty("sectionTitle", title)
        note_label = QLabel(note)
        note_label.setObjectName("SectionNote")
        note_label.setVisible(False)
        return card, note_label

    def _create_section_header(
        self,
        title: str,
        badge_text: str,
        count_text: str,
    ) -> tuple[QWidget, QFrame, QLabel, QLabel]:
        header = QWidget()
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)

        accent = QFrame()
        accent.setObjectName("SectionAccent")
        accent.setFixedWidth(4)
        accent.setMinimumHeight(22)

        title_label = QLabel(title)
        title_label.setObjectName("SectionTitle")

        badge = QLabel(badge_text)
        badge.setObjectName("SectionStatusBadge")
        badge.setProperty("state", "disabled")

        counter = QLabel(count_text)
        counter.setObjectName("SectionCounter")

        header_layout.addWidget(accent)
        header_layout.addWidget(title_label)
        header_layout.addWidget(badge)
        header_layout.addStretch(1)
        header_layout.addWidget(counter)
        return header, accent, badge, counter

    def _build_ifc_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.addWidget(QLabel("Script"))
        self.script_combo.currentIndexChanged.connect(self.refresh_step_availability)
        row.addWidget(self.script_combo, 1)
        row.addWidget(self._button("Refresh", self.refresh_scripts))
        row.addStretch(1)
        self.steps_all_button = self._button("All", lambda: self.set_all_steps(True))
        self.steps_none_button = self._button("None", lambda: self.set_all_steps(False))
        row.addWidget(self.steps_all_button)
        row.addWidget(self.steps_none_button)
        layout.addLayout(row)

        steps_container = QWidget()
        self.steps_layout = QVBoxLayout(steps_container)
        self.steps_layout.setContentsMargins(0, 0, 0, 0)
        self.steps_layout.setSpacing(0)
        self.steps_layout.setAlignment(Qt.AlignTop)
        layout.addWidget(steps_container)

        self.steps_hint_label = QLabel("Select Source IFC to enable step controls.")
        self.steps_hint_label.setObjectName("SectionNote")
        self.steps_hint_label.setWordWrap(True)
        layout.addWidget(self.steps_hint_label)

        spatial_box, spatial_note = self._create_section(
            "spatial",
            "Rename spatial elements",
            "Status updates automatically.",
        )
        spatial_layout = QVBoxLayout(spatial_box)
        spatial_layout.setContentsMargins(12, 28, 12, 12)
        spatial_layout.setSpacing(8)
        spatial_header, spatial_accent, spatial_badge, spatial_count = self._create_section_header(
            "Rename spatial elements",
            "Disabled",
            "Templates: 0",
        )
        spatial_layout.addWidget(spatial_header)
        spatial_layout.addWidget(spatial_note)
        self.spatial_model_placeholder = QLabel("Select model first")
        self.spatial_model_placeholder.setObjectName("SectionTitle")
        self.spatial_model_placeholder.setAlignment(Qt.AlignCenter)
        self.spatial_model_placeholder.setMinimumHeight(72)
        self.spatial_model_placeholder.setStyleSheet("color: #64748b; font-size: 13px;")
        spatial_layout.addWidget(self.spatial_model_placeholder)
        self.spatial_content_widget = QWidget()
        spatial_content_layout = QGridLayout(self.spatial_content_widget)
        spatial_content_layout.setContentsMargins(0, 0, 0, 0)
        spatial_content_layout.setHorizontalSpacing(8)
        spatial_content_layout.setVerticalSpacing(6)
        self.spatial_template_combo = QComboBox()
        self.spatial_template_combo.setMinimumWidth(220)
        self.spatial_template_combo.setToolTip("Saved spatial-name presets")
        self.spatial_template_name_edit = QLineEdit()
        self.spatial_template_name_edit.setPlaceholderText("New template name")
        self.spatial_template_load_button = self._button("Load", self.load_spatial_template)
        self.spatial_template_save_button = self._button("Save", self.save_spatial_template)
        self.spatial_template_delete_button = self._button("Delete", self.delete_spatial_template)
        template_bar = QWidget()
        template_bar_layout = QHBoxLayout(template_bar)
        template_bar_layout.setContentsMargins(0, 0, 0, 0)
        template_bar_layout.setSpacing(8)
        template_bar_layout.addWidget(QLabel("Template"))
        template_bar_layout.addWidget(self.spatial_template_combo, 1)
        template_bar_layout.addWidget(self.spatial_template_load_button)
        template_bar_layout.addWidget(self.spatial_template_delete_button)
        spatial_content_layout.addWidget(template_bar, 0, 0, 1, 2)

        save_bar = QWidget()
        save_bar_layout = QHBoxLayout(save_bar)
        save_bar_layout.setContentsMargins(0, 0, 0, 0)
        save_bar_layout.setSpacing(8)
        save_bar_layout.addWidget(QLabel("Save as"))
        save_bar_layout.addWidget(self.spatial_template_save_button)
        save_bar_layout.addWidget(self.spatial_template_name_edit, 1)
        save_bar_layout.addStretch(1)
        spatial_content_layout.addWidget(save_bar, 1, 0, 1, 2)

        spatial_divider = QFrame()
        spatial_divider.setFrameShape(QFrame.HLine)
        spatial_divider.setFrameShadow(QFrame.Sunken)
        spatial_divider.setStyleSheet("color: #e2e8f0;")
        spatial_content_layout.addWidget(spatial_divider, 2, 0, 1, 2)
        self.project_name_edit = QLineEdit()
        self.building_name_edit = QLineEdit()
        self.site_name_edit = QLineEdit()
        self.project_name_edit.setPlaceholderText("Project name override")
        self.building_name_edit.setPlaceholderText("Building name override")
        self.site_name_edit.setPlaceholderText("Site name override")
        overrides_label = QLabel("Overrides")
        overrides_label.setObjectName("SectionTitle")
        overrides_label.setStyleSheet("font-size: 11px; color: #64748b;")
        spatial_content_layout.addWidget(overrides_label, 3, 0, 1, 2)
        spatial_content_layout.addWidget(QLabel("Project"), 4, 0)
        spatial_content_layout.addWidget(self.project_name_edit, 4, 1)
        spatial_content_layout.addWidget(QLabel("Building"), 5, 0)
        spatial_content_layout.addWidget(self.building_name_edit, 5, 1)
        spatial_content_layout.addWidget(QLabel("Site"), 6, 0)
        spatial_content_layout.addWidget(self.site_name_edit, 6, 1)
        spatial_content_layout.setColumnStretch(1, 1)
        spatial_layout.addWidget(self.spatial_content_widget)
        self.spatial_section_card = spatial_box
        self.spatial_section_note = spatial_note
        self.spatial_section_accent = spatial_accent
        self.spatial_section_badge = spatial_badge
        self.spatial_section_count = spatial_count
        self.spatial_section_layout = spatial_layout

        pset_box, pset_note = self._create_section(
            "visible_psets",
            "Visible Psets in IFC",
            "Status updates automatically.",
        )
        pset_layout = QVBoxLayout(pset_box)
        pset_layout.setContentsMargins(12, 28, 12, 12)
        pset_layout.setSpacing(8)
        pset_header, pset_accent, pset_badge, pset_count = self._create_section_header(
            "Visible Psets in IFC",
            "Disabled",
            "Groups: 0",
        )
        pset_layout.addWidget(pset_header)
        pset_layout.addWidget(pset_note)
        self.visible_pset_model_placeholder = QLabel("Select model first")
        self.visible_pset_model_placeholder.setObjectName("SectionTitle")
        self.visible_pset_model_placeholder.setAlignment(Qt.AlignCenter)
        self.visible_pset_model_placeholder.setMinimumHeight(72)
        self.visible_pset_model_placeholder.setStyleSheet("color: #64748b; font-size: 13px;")
        pset_layout.addWidget(self.visible_pset_model_placeholder)
        self.visible_pset_content_widget = QWidget()
        pset_content_layout = QVBoxLayout(self.visible_pset_content_widget)
        pset_content_layout.setContentsMargins(0, 0, 0, 0)
        pset_content_layout.setSpacing(8)
        pset_toolbar = QWidget()
        pset_toolbar_layout = QHBoxLayout(pset_toolbar)
        pset_toolbar_layout.setContentsMargins(0, 0, 0, 0)
        pset_toolbar_layout.setSpacing(8)
        pset_toolbar_layout.addWidget(QLabel("Actions"))
        self.scan_visible_button = self._button("Scan", self.scan_excel_params)
        pset_toolbar_layout.addWidget(self.scan_visible_button)
        pset_toolbar_layout.addWidget(self._button("All", lambda: self.set_all_visible_psets(True)))
        pset_toolbar_layout.addWidget(self._button("None", lambda: self.set_all_visible_psets(False)))
        pset_toolbar_layout.addStretch(1)
        self.visible_pset_scan_counter = QLabel("Scanned: 0 / 0")
        self.visible_pset_scan_counter.setObjectName("SectionCounter")
        pset_toolbar_layout.addWidget(self.visible_pset_scan_counter)
        pset_content_layout.addWidget(pset_toolbar)

        pset_tree_label = QLabel("Editable tree")
        pset_tree_label.setObjectName("SectionTitle")
        pset_tree_label.setStyleSheet("font-size: 11px; color: #64748b;")
        pset_content_layout.addWidget(pset_tree_label)

        pset_tree_panel = QFrame()
        pset_tree_panel.setObjectName("SectionCard")
        pset_tree_panel_layout = QVBoxLayout(pset_tree_panel)
        pset_tree_panel_layout.setContentsMargins(8, 8, 8, 8)
        pset_tree_panel_layout.setSpacing(0)
        self.visible_pset_tree = QTreeWidget()
        self.visible_pset_tree.setHeaderLabels(["Pset / Parameter", "Filled", "Total"])
        self.visible_pset_tree.setAlternatingRowColors(True)
        self.visible_pset_tree.setRootIsDecorated(True)
        self.visible_pset_tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.MinimumExpanding)
        self.visible_pset_tree.setMinimumHeight(180)
        self.visible_pset_tree.setColumnWidth(0, 420)
        self.visible_pset_tree.setColumnWidth(1, 100)
        self.visible_pset_tree.setColumnWidth(2, 100)
        self.visible_pset_tree.itemChanged.connect(self._on_visible_pset_item_changed)
        pset_tree_panel_layout.addWidget(self.visible_pset_tree, 1)
        pset_content_layout.addWidget(pset_tree_panel, 1)
        pset_layout.addWidget(self.visible_pset_content_widget)
        self.visible_pset_section_card = pset_box
        self.visible_pset_section_note = pset_note
        self.visible_pset_section_accent = pset_accent
        self.visible_pset_section_badge = pset_badge
        self.visible_pset_section_count = pset_count
        self.visible_pset_section_layout = pset_layout

        scroll.setWidget(tab)
        return scroll

    def _build_viewer_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        intro = QLabel(
            "Embedded viewer shell for IFC preview, structure navigation, and That Open / Fragments integration."
        )
        intro.setObjectName("SectionNote")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.viewer_panel = IfcViewerPanel(
            lambda: self.source_edit.text().strip(),
            lambda: self.output_edit.text().strip(),
        )
        layout.addWidget(self.viewer_panel, 1)
        return tab

    def _build_excel_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        xlsx_box = QGroupBox("Excel files")
        xlsx_layout = QGridLayout(xlsx_box)
        xlsx_layout.setContentsMargins(12, 14, 12, 12)
        xlsx_layout.setHorizontalSpacing(8)
        xlsx_layout.setVerticalSpacing(6)
        input_label = QLabel("Input XLSX")
        input_label.setFixedWidth(82)
        xlsx_layout.addWidget(input_label, 0, 0)
        xlsx_layout.addWidget(self._button("Browse", self.browse_xlsx_input), 0, 1)
        xlsx_layout.addWidget(self.xlsx_input_edit, 0, 2)
        output_label = QLabel("Output XLSX")
        output_label.setFixedWidth(82)
        xlsx_layout.addWidget(output_label, 1, 0)
        xlsx_layout.addWidget(self._button("Save As", self.browse_xlsx_output), 1, 1)
        xlsx_layout.addWidget(self.xlsx_output_edit, 1, 2)
        xlsx_layout.addWidget(QLabel(""), 2, 0)
        xlsx_layout.addWidget(self._button("Copy Output -> Input", self.copy_xlsx_output_to_input), 2, 1, 1, 2)
        xlsx_layout.setColumnStretch(2, 1)
        layout.addWidget(xlsx_box)

        row = QHBoxLayout()
        row.addWidget(self._button("Scan parameters", self.scan_excel_params))
        self.scan_params_button = row.itemAt(0).widget()
        self.export_button = self._button("Export XLSX", self.export_xlsx)
        row.addWidget(self.export_button)
        self.import_button = self._button("Import XLSX", self.import_xlsx)
        row.addWidget(self.import_button)
        row.addWidget(self._button("IFC rules only", self.select_default_excel_params))
        row.addWidget(self._button("All", lambda: self.set_all_excel_params(True)))
        row.addWidget(self._button("None", lambda: self.set_all_excel_params(False)))
        row.addStretch(1)
        layout.addLayout(row)

        self.param_tree = QTreeWidget()
        self.param_tree.setHeaderLabels(["Pset / Parameter", "Filled", "Total"])
        self.param_tree.setAlternatingRowColors(True)
        self.param_tree.setColumnWidth(0, 560)
        self.param_tree.setColumnWidth(1, 100)
        self.param_tree.setColumnWidth(2, 100)
        self.param_tree.itemClicked.connect(self._on_param_tree_item_clicked)
        layout.addWidget(self.param_tree, 1)
        self.excel_not_scanned_label = QLabel("Нажмите Scan parameters для загрузки списка pset и параметров из IFC-файла.")
        self.excel_not_scanned_label.setAlignment(Qt.AlignCenter)
        self.excel_not_scanned_label.setStyleSheet("color:#94a3b8; padding: 24px;")
        self.excel_not_scanned_label.setVisible(True)
        layout.addWidget(self.excel_not_scanned_label)
        return tab

    def _load_scripts(self) -> None:
        self.script_combo.blockSignals(True)
        self.script_combo.clear()
        self.script_paths = available_scripts()
        self.script_combo.addItems([p.name for p in self.script_paths])
        if self.script_paths:
            self.script_combo.setCurrentIndex(0)
        self.script_combo.blockSignals(False)
        self.refresh_step_availability()

    def selected_script_path(self) -> Path | None:
        idx = self.script_combo.currentIndex()
        if 0 <= idx < len(self.script_paths):
            return self.script_paths[idx]
        return None

    def _make_step_row(self, label: str, method: str, description: str) -> QWidget:
        row = QWidget()
        row.setObjectName("StepRow")
        self.step_rows[method] = row
        layout = QVBoxLayout(row)
        layout.setContentsMargins(12, 5, 12, 5)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        detail = QToolButton()
        detail.setProperty("disclosure", True)
        detail.setText("▸")
        detail.setFont(QFont("Segoe UI", 11, QFont.Bold))
        detail.setFixedSize(16, 16)
        detail.setAutoRaise(True)
        detail.setCursor(Qt.PointingHandCursor)
        detail.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.step_detail_buttons[method] = detail
        top.addWidget(detail)

        cb = QCheckBox()
        cb.setFixedWidth(20)
        self.step_checkboxes[method] = cb
        top.addWidget(cb)
        name = QLabel(label)
        name.setStyleSheet("font-weight: 500;")
        name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.step_name_labels[method] = name
        top.addWidget(name, 1)
        if method in {"rename_spatial", "filter_pset_relations"}:
            row.setProperty("linkedSection", True)
        layout.addLayout(top)

        desc = QLabel(description)
        desc.setWordWrap(True)
        desc.setVisible(False)
        desc.setStyleSheet("color:#64748b; padding-left: 40px; font-size: 11px; line-height: 1.5;")
        self.step_detail_labels[method] = desc
        layout.addWidget(desc)

        self.selected_steps_state[method] = True
        cb.setChecked(True)

        def toggle_detail() -> None:
            visible = not desc.isVisible()
            desc.setVisible(visible)
            detail.setText("▾" if visible else "▸")

        detail.clicked.connect(toggle_detail)
        cb.toggled.connect(lambda _checked, m=method: self._sync_step_dependent_sections())
        return row

    def refresh_scripts(self) -> None:
        current = self.script_combo.currentText()
        self._load_scripts()
        idx = self.script_combo.findText(current)
        if idx >= 0:
            self.script_combo.setCurrentIndex(idx)

    def set_all_steps(self, enabled: bool) -> None:
        for method, cb in self.step_checkboxes.items():
            if cb.isEnabled():
                cb.setChecked(enabled)

    def refresh_step_availability(self) -> None:
        # rebuild the step list to keep logic simple and deterministic
        while self.steps_layout.count():
            item = self.steps_layout.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            if widget in {self.spatial_section_card, self.visible_pset_section_card}:
                widget.setParent(None)
                continue
            widget.deleteLater()
        self.step_checkboxes.clear()
        self.step_detail_buttons.clear()
        self.step_detail_labels.clear()
        self.step_rows.clear()
        self.step_name_labels.clear()
        script = self.selected_script_path()
        source_selected = bool(self.source_edit.text().strip())
        self.step_method_available = set()
        error = ""
        if script is not None:
            try:
                processor_cls = load_processor_class(script)
                self.step_method_available = {method for _label, method, _desc in STEP_DEFS if hasattr(processor_cls, method)}
            except Exception as exc:
                error = str(exc)
        for label, method, desc in STEP_DEFS:
            row = self._make_step_row(label, method, desc)
            cb = self.step_checkboxes[method]
            enabled = source_selected and method in self.step_method_available
            row.setEnabled(enabled)
            cb.setEnabled(enabled)
            self._set_step_row_text_color(method, enabled)
            detail_button = self.step_detail_buttons.get(method)
            if detail_button is not None:
                detail_button.setEnabled(enabled)
            if not enabled:
                cb.setChecked(False)
            self.steps_layout.addWidget(row)
            if method == "rename_spatial":
                self.steps_layout.addWidget(self.spatial_section_card)
            elif method == "filter_pset_relations":
                self.steps_layout.addWidget(self.visible_pset_section_card)
        self.steps_layout.addStretch(1)
        self._set_steps_interactive(source_selected)
        self._sync_step_dependent_sections()
        if hasattr(self, "steps_hint_label") and self.steps_hint_label is not None:
            self.steps_hint_label.setVisible(not source_selected)
        if error:
            self.status_label.setText(f"Ошибка загрузки скрипта: {error}")
        elif script is None:
            self.status_label.setText("Скрипты process_ifc*.py не найдены.")
        else:
            missing = len(STEP_DEFS) - len(self.step_method_available)
            suffix = f", недоступно шагов: {missing}" if missing else ""
            self.status_label.setText(f"Скрипт: {script.name}{suffix}")

    def selected_steps(self) -> list[tuple[str, str]]:
        steps = []
        for label, method, _desc in STEP_DEFS:
            cb = self.step_checkboxes.get(method)
            if cb and cb.isChecked() and cb.isEnabled():
                steps.append((label, method))
        return steps

    def _step_is_enabled_and_checked(self, method: str) -> bool:
        cb = self.step_checkboxes.get(method)
        return bool(cb and cb.isEnabled() and cb.isChecked())

    def _on_source_changed(self) -> None:
        source_selected = bool(self.source_edit.text().strip())
        self._update_run_button_state()
        for method, cb in self.step_checkboxes.items():
            enabled = source_selected and method in self.step_method_available
            row = self.step_rows.get(method)
            if row is not None:
                row.setEnabled(enabled)
            cb.setEnabled(enabled)
            self._set_step_row_text_color(method, enabled)
            detail_button = self.step_detail_buttons.get(method)
            if detail_button is not None:
                detail_button.setEnabled(enabled)
            if not enabled:
                cb.setChecked(False)
        self._set_steps_interactive(source_selected)
        if hasattr(self, "steps_hint_label") and self.steps_hint_label is not None:
            self.steps_hint_label.setVisible(not source_selected)
        self._sync_step_dependent_sections()
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview()

    def _on_output_changed(self) -> None:
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview()

    def _set_steps_interactive(self, enabled: bool) -> None:
        if hasattr(self, "steps_all_button") and self.steps_all_button is not None:
            self.steps_all_button.setEnabled(enabled)
        if hasattr(self, "steps_none_button") and self.steps_none_button is not None:
            self.steps_none_button.setEnabled(enabled)
        if not enabled:
            self._set_section_active(self.spatial_section_card, self.spatial_section_note, False)
            self._set_section_active(self.visible_pset_section_card, self.visible_pset_section_note, False)

    def _set_step_row_text_color(self, method: str, enabled: bool) -> None:
        label = self.step_name_labels.get(method)
        if label is None:
            return
        color = "#0f172a" if enabled else "#94a3b8"
        label.setStyleSheet(f"font-weight: 500; color: {color};")

    def _section_parts(
        self,
        key: str,
    ) -> tuple[QGroupBox | None, QLabel | None]:
        if key == "spatial":
            return self.spatial_section_card, self.spatial_section_note
        if key == "visible_psets":
            return self.visible_pset_section_card, self.visible_pset_section_note
        return None, None

    def _set_section_active(
        self,
        card: QGroupBox | None,
        note: QLabel | None,
        enabled: bool,
        badge: QLabel | None = None,
        count: QLabel | None = None,
        accent: QFrame | None = None,
        count_text: str | None = None,
    ) -> None:
        if card is None:
            return
        card.setEnabled(enabled)
        card.setProperty("activeState", "enabled" if enabled else "disabled")
        if note is not None:
            note.setVisible(True)
        if badge is not None:
            badge.setText("Ready" if enabled else "Disabled")
            badge.setProperty("state", "enabled" if enabled else "disabled")
        if count is not None and count_text is not None:
            count.setText(count_text)
        if accent is not None:
            accent.setProperty("state", "enabled" if enabled else "disabled")
        card.style().unpolish(card)
        card.style().polish(card)
        card.update()
        if badge is not None:
            badge.style().unpolish(badge)
            badge.style().polish(badge)
            badge.update()
        if count is not None:
            count.style().unpolish(count)
            count.style().polish(count)
            count.update()
        if accent is not None:
            accent.style().unpolish(accent)
            accent.style().polish(accent)
            accent.update()

    def _spatial_section_text(self) -> str:
        source_selected = bool(self.source_edit.text().strip())
        enabled = source_selected and self._step_is_enabled_and_checked("rename_spatial")
        template_count = len(self.spatial_templates)
        if not source_selected:
            return f"Select Source IFC to edit Project / Building / Site. Saved templates: {template_count}."
        if not enabled:
            return "Step 3/11 is off. The block stays visible, but the override fields are disabled."
        if template_count:
            return f"Step 3/11 is on. Load a template or edit overrides manually. Saved templates: {template_count}."
        return "Step 3/11 is on. Enter overrides manually or save the current values as a template."

    def _visible_psets_section_text(self) -> str:
        source_selected = bool(self.source_edit.text().strip())
        enabled = source_selected and self._step_is_enabled_and_checked("filter_pset_relations")
        if not source_selected:
            return "Select Source IFC to scan visible Psets and parameters."
        if not enabled:
            return "Step 4/11 is off. The tree stays visible, but selection controls are disabled."
        if self.visible_pset_tree is None or self.visible_pset_tree.topLevelItemCount() == 0:
            return "Click Scan to load visible Psets from IFC."
        return "Step 4/11 is on. Locked groups stay selected. Use Scan / All / None for the editable tree."

    def _spatial_section_count_text(self) -> str:
        return f"Templates: {len(self.spatial_templates)}"

    def _visible_psets_section_count_text(self) -> str:
        if self.visible_pset_tree is None:
            return "Groups: 0"
        return f"Groups: {self.visible_pset_tree.topLevelItemCount()}"

    def _visible_psets_scan_text(self) -> str:
        if self.visible_pset_tree is None:
            return "Scanned: 0 / 0"
        groups = self.visible_pset_tree.topLevelItemCount()
        params = 0
        for i in range(groups):
            item = self.visible_pset_tree.topLevelItem(i)
            if item is not None:
                params += item.childCount()
        return f"Scanned: {groups:,} / {params:,}"

    def _set_model_visibility(
        self,
        content: QWidget | None,
        placeholder: QLabel | None,
        source_selected: bool,
    ) -> None:
        if content is not None:
            content.setVisible(source_selected)
        if placeholder is not None:
            placeholder.setVisible(not source_selected)

    def _sync_step_dependent_sections(self) -> None:
        source_selected = bool(self.source_edit.text().strip())
        spatial_enabled = self._step_is_enabled_and_checked("rename_spatial")
        visible_psets_enabled = self._step_is_enabled_and_checked("filter_pset_relations")
        spatial_enabled = source_selected and spatial_enabled
        visible_psets_enabled = source_selected and visible_psets_enabled
        self._set_model_visibility(self.spatial_content_widget, self.spatial_model_placeholder, source_selected)
        self._set_model_visibility(self.visible_pset_content_widget, self.visible_pset_model_placeholder, source_selected)
        self._set_section_active(
            self.spatial_section_card,
            self.spatial_section_note,
            spatial_enabled,
            self.spatial_section_badge,
            self.spatial_section_count,
            self.spatial_section_accent,
            self._spatial_section_count_text(),
        )
        self._set_section_active(
            self.visible_pset_section_card,
            self.visible_pset_section_note,
            visible_psets_enabled,
            self.visible_pset_section_badge,
            self.visible_pset_section_count,
            self.visible_pset_section_accent,
            self._visible_psets_section_count_text(),
        )
        if self.spatial_section_note is not None:
            self.spatial_section_note.setText(self._spatial_section_text())
        if self.visible_pset_section_note is not None:
            self.visible_pset_section_note.setText(self._visible_psets_section_text())
        if self.visible_pset_scan_counter is not None:
            self.visible_pset_scan_counter.setText(self._visible_psets_scan_text())

    def _load_spatial_templates(self) -> None:
        self.spatial_templates = {}
        if SPATIAL_TEMPLATES_FILE.exists():
            try:
                data = json.loads(SPATIAL_TEMPLATES_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for name, payload in data.items():
                        if not isinstance(name, str) or not isinstance(payload, dict):
                            continue
                        self.spatial_templates[name] = {
                            "project": str(payload.get("project", "")).strip(),
                            "building": str(payload.get("building", "")).strip(),
                            "site": str(payload.get("site", "")).strip(),
                        }
            except Exception:
                self.spatial_templates = {}
        self._refresh_spatial_template_combo()
        self._sync_step_dependent_sections()

    def _refresh_spatial_template_combo(self, select_name: str | None = None) -> None:
        if not hasattr(self, "spatial_template_combo"):
            return
        self.spatial_template_combo.blockSignals(True)
        self.spatial_template_combo.clear()
        for name in sorted(self.spatial_templates):
            self.spatial_template_combo.addItem(name)
        if select_name is not None:
            idx = self.spatial_template_combo.findText(select_name)
            if idx >= 0:
                self.spatial_template_combo.setCurrentIndex(idx)
        self.spatial_template_combo.blockSignals(False)

    def _current_spatial_template_payload(self) -> dict[str, str]:
        return {
            "project": self.project_name_edit.text().strip(),
            "building": self.building_name_edit.text().strip(),
            "site": self.site_name_edit.text().strip(),
        }

    def _apply_spatial_template_payload(self, payload: dict[str, str]) -> None:
        self.project_name_edit.setText(payload.get("project", ""))
        self.building_name_edit.setText(payload.get("building", ""))
        self.site_name_edit.setText(payload.get("site", ""))

    def load_spatial_template(self) -> None:
        if self.spatial_template_combo.count() == 0:
            self.status_label.setText("Нет сохраненных шаблонов для Rename spatial elements.")
            return
        name = self.spatial_template_combo.currentText().strip()
        payload = self.spatial_templates.get(name)
        if payload is None:
            self.status_label.setText("Выберите шаблон для загрузки.")
            return
        self._apply_spatial_template_payload(payload)
        self.status_label.setText(f'Шаблон "{name}" загружен.')

    def save_spatial_template(self) -> None:
        name = self.spatial_template_name_edit.text().strip()
        if not name:
            self.status_label.setText("Укажите имя шаблона для сохранения.")
            return
        self.spatial_templates[name] = self._current_spatial_template_payload()
        try:
            SPATIAL_TEMPLATES_FILE.write_text(
                json.dumps(self.spatial_templates, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            self.status_label.setText(f"Не удалось сохранить шаблон: {exc}")
            return
        self._refresh_spatial_template_combo(select_name=name)
        self.status_label.setText(f'Шаблон "{name}" сохранен.')

    def delete_spatial_template(self) -> None:
        if self.spatial_template_combo.count() == 0:
            self.status_label.setText("Нет шаблонов для удаления.")
            return
        name = self.spatial_template_combo.currentText().strip()
        if name not in self.spatial_templates:
            self.status_label.setText("Выберите шаблон для удаления.")
            return
        del self.spatial_templates[name]
        try:
            SPATIAL_TEMPLATES_FILE.write_text(
                json.dumps(self.spatial_templates, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            self.status_label.setText(f"Не удалось обновить список шаблонов: {exc}")
            return
        self._refresh_spatial_template_combo()
        self.status_label.setText(f'Шаблон "{name}" удален.')

    def browse_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите IFC-файл", str(SOURCE_DIR if SOURCE_DIR.exists() else ROOT), "IFC files (*.ifc);;All files (*.*)")
        if not path:
            return
        source = Path(path)
        self.source_edit.setText(str(source))
        if not self.output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            self.output_edit.setText(str(OUTPUT_DIR / f"{source.stem}_processed.ifc"))
        if not self.xlsx_output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            default_xlsx = str(OUTPUT_DIR / f"{source.stem}_parameters.xlsx")
            self.xlsx_output_edit.setText(default_xlsx)
            if not self.xlsx_input_edit.text().strip():
                self.xlsx_input_edit.setText(default_xlsx)

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Куда сохранить обработанный IFC", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "IFC files (*.ifc);;All files (*.*)")
        if path:
            self.output_edit.setText(path)

    def browse_xlsx_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Куда сохранить Excel-отчет", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "Excel files (*.xlsx);;All files (*.*)")
        if path:
            self.xlsx_output_edit.setText(path)

    def browse_xlsx_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите XLSX для импорта", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "Excel files (*.xlsx);;All files (*.*)")
        if path:
            self.xlsx_input_edit.setText(path)

    def copy_xlsx_output_to_input(self) -> None:
        output = self.xlsx_output_edit.text().strip()
        if not output:
            self.status_label.setText("Сначала укажите Output XLSX.")
            return
        self.xlsx_input_edit.setText(output)
        self.status_label.setText("Input XLSX заполнен из Output XLSX.")

    def _set_busy(self, busy: bool) -> None:
        for w in [
            self.clear_button,
            getattr(self, "scan_params_button", None),
            getattr(self, "scan_visible_button", None),
            getattr(self, "export_button", None),
            getattr(self, "import_button", None),
        ]:
            if w is not None:
                w.setEnabled(not busy)
        if hasattr(self, "run_button") and self.run_button is not None:
            self.run_button.setProperty("busy", busy)
            self._update_run_button_state()

    def _set_progress(self, value: float, step_text: str) -> None:
        self.progress.setValue(int(max(0, min(100, value))))
        self.step_label.setText(step_text)

    def clear_log(self) -> None:
        self.log.clear()

    def toggle_log(self) -> None:
        self.log_collapsed = not self.log_collapsed
        self.log.setVisible(not self.log_collapsed)
        self.status_label.setVisible(not self.log_collapsed)
        self.toggle_log_button.setText("Show Log" if self.log_collapsed else "Hide Log")
        if self.log_collapsed:
            self.log_panel.setMaximumHeight(42)
            self.main_splitter.setSizes([900, 42])
        else:
            self.log_panel.setMaximumHeight(16777215)
            self.main_splitter.setSizes([720, 180])

    def _append(self, text: str) -> None:
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(text)
        self.log.moveCursor(QTextCursor.End)
        if self.log_collapsed:
            self.toggle_log_button.setText("Show Log *")

    def scan_excel_params(self) -> None:
        source = Path(self.source_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not XLSX_EXPORTER.exists():
            QMessageBox.critical(self, "Excel exporter", f"Не найден скрипт: {XLSX_EXPORTER}")
            return
        if not self.xlsx_output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            default_xlsx = str(OUTPUT_DIR / f"{source.stem}_parameters.xlsx")
            self.xlsx_output_edit.setText(default_xlsx)
            if not self.xlsx_input_edit.text().strip():
                self.xlsx_input_edit.setText(default_xlsx)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Scan")
        self.status_label.setText("Сканирование Pset и параметров IFC...")
        self._run_worker(ExcelScanWorker(source), self._on_excel_scan_done, self._on_worker_failed)

    def _on_excel_scan_done(self, groups) -> None:
        self._populate_param_tree(groups)
        self._populate_visible_pset_tree(groups)
        self.excel_not_scanned_label.setVisible(False)
        self.status_label.setText("Pset и параметры IFC отсканированы. Выберите данные для Excel и видимость Pset в IFC.")
        self._set_busy(False)
        self._set_progress(100.0, "Scanned")
        self._sync_step_dependent_sections()

    def _populate_param_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        self.param_tree.clear()
        self.param_selection.clear()
        self.param_tree_items.clear()
        self.param_tree_group_items.clear()
        for group, params in groups:
            filled = sum(item[1] for item in params)
            total = sum(item[2] for item in params)
            group_item = QTreeWidgetItem([group, f"{filled:,}", f"{total:,}"])
            group_item.setCheckState(0, Qt.Checked)
            self.param_selection[(group, None)] = True
            self.param_tree.addTopLevelItem(group_item)
            self.param_tree_group_items[group] = group_item
            self.param_tree_items[id(group_item)] = (group, None)
            for name, filled_count, total_count in params:
                child = QTreeWidgetItem([name, f"{filled_count:,}", f"{total_count:,}"])
                child.setCheckState(0, Qt.Checked)
                group_item.addChild(child)
                self.param_selection[(group, name)] = True
                self.param_tree_items[id(child)] = (group, name)
        self.select_default_excel_params()
        self.param_tree.expandAll()

    def _populate_visible_pset_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        if self.visible_pset_tree is None:
            return
        self.visible_pset_tree.blockSignals(True)
        self.visible_pset_tree.clear()
        self.visible_pset_selection.clear()
        self.visible_pset_items.clear()
        for group, params in groups:
            filled = sum(item[1] for item in params)
            total = sum(item[2] for item in params)
            item = QTreeWidgetItem([group, f"{filled:,}", f"{total:,}"])
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            is_locked = group in self.locked_visible_psets
            if is_locked:
                item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
            item.setCheckState(0, Qt.Checked)
            self.visible_pset_tree.addTopLevelItem(item)
            self.visible_pset_selection[(group, None)] = True
            self.visible_pset_items[id(item)] = (group, None)
            for name, filled_count, total_count in params:
                child = QTreeWidgetItem([name, f"{filled_count:,}", f"{total_count:,}"])
                child.setFlags(child.flags() | Qt.ItemIsUserCheckable)
                if is_locked:
                    child.setFlags(child.flags() & ~Qt.ItemIsEnabled)
                child.setCheckState(0, Qt.Checked)
                item.addChild(child)
                self.visible_pset_selection[(group, name)] = True
                self.visible_pset_items[id(child)] = (group, name)
            item.setExpanded(False)
        self.visible_pset_tree.blockSignals(False)
        self.visible_pset_tree.expandAll()
        self._resize_visible_pset_tree(groups)

    def _resize_visible_pset_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        if self.visible_pset_tree is None:
            return
        if not groups:
            self.visible_pset_tree.setMinimumHeight(180)
            self.visible_pset_tree.updateGeometry()
            return
        row_count = 1  # header
        for _group, params in groups:
            row_count += 1 + len(params)
        desired = 40 + row_count * 24
        desired = max(320, min(desired, 820))
        self.visible_pset_tree.setMinimumHeight(desired)
        self.visible_pset_tree.updateGeometry()

    def _on_visible_pset_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self.visible_pset_tree is None:
            return
        key = self.visible_pset_items.get(id(item))
        if key is None:
            return
        group, name = key
        if group in self.locked_visible_psets:
            self.visible_pset_tree.blockSignals(True)
            item.setCheckState(0, Qt.Checked)
            self.visible_pset_tree.blockSignals(False)
            self.visible_pset_selection[key] = True
            return
        state = item.checkState(0) == Qt.Checked
        self.visible_pset_selection[key] = state
        if name is None:
            self.visible_pset_tree.blockSignals(True)
            for i in range(item.childCount()):
                child = item.child(i)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is None:
                    continue
                child.setCheckState(0, Qt.Checked if state else Qt.Unchecked)
                self.visible_pset_selection[child_key] = state
            self.visible_pset_tree.blockSignals(False)
        else:
            parent = item.parent()
            if parent is not None:
                child_states = [
                    parent.child(i).checkState(0) == Qt.Checked
                    for i in range(parent.childCount())
                ]
                self.visible_pset_tree.blockSignals(True)
                parent.setCheckState(
                    0,
                    Qt.Checked if all(child_states) else Qt.PartiallyChecked if any(child_states) else Qt.Unchecked,
                )
                self.visible_pset_selection[(group, None)] = any(child_states)
                self.visible_pset_tree.blockSignals(False)

    def set_all_visible_psets(self, enabled: bool) -> None:
        if self.visible_pset_tree is None:
            return
        self.visible_pset_tree.blockSignals(True)
        for i in range(self.visible_pset_tree.topLevelItemCount()):
            item = self.visible_pset_tree.topLevelItem(i)
            key = self.visible_pset_items.get(id(item))
            if key is None:
                continue
            group, _ = key
            if group in self.locked_visible_psets:
                item.setCheckState(0, Qt.Checked)
                self.visible_pset_selection[(group, None)] = True
                for j in range(item.childCount()):
                    child = item.child(j)
                    child_key = self.visible_pset_items.get(id(child))
                    if child_key is not None:
                        child.setCheckState(0, Qt.Checked)
                        self.visible_pset_selection[child_key] = True
                continue
            item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
            self.visible_pset_selection[(group, None)] = enabled
            for j in range(item.childCount()):
                child = item.child(j)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is not None:
                    child.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
                    self.visible_pset_selection[child_key] = enabled
        self.visible_pset_tree.blockSignals(False)

    def selected_visible_pset_props(self) -> dict[str, set[str]] | None:
        if self.visible_pset_tree is None or self.visible_pset_tree.topLevelItemCount() == 0:
            return None
        selected: dict[str, set[str]] = {}
        for i in range(self.visible_pset_tree.topLevelItemCount()):
            item = self.visible_pset_tree.topLevelItem(i)
            key = self.visible_pset_items.get(id(item))
            if key is None:
                continue
            group, name = key
            if name is not None:
                continue
            child_names: set[str] = set()
            for j in range(item.childCount()):
                child = item.child(j)
                child_key = self.visible_pset_items.get(id(child))
                if child_key is None:
                    continue
                _g, child_name = child_key
                if child_name is None:
                    continue
                if child.checkState(0) == Qt.Checked:
                    child_names.add(child_name)
            if child_names:
                selected[group] = child_names
        return selected

    def selected_visible_psets(self) -> set[str] | None:
        props = self.selected_visible_pset_props()
        if props is None:
            return None
        return set(props)

    def spatial_name_overrides(self) -> dict[str, str]:
        return {
            "project": self.project_name_edit.text().strip(),
            "building": self.building_name_edit.text().strip(),
            "site": self.site_name_edit.text().strip(),
        }

    def _on_param_tree_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        key = self.param_tree_items.get(id(item))
        if key is None:
            return
        group, name = key
        if name is None:
            new_state = item.checkState(0) != Qt.Checked
            item.setCheckState(0, Qt.Checked if new_state else Qt.Unchecked)
            self.param_selection[key] = new_state
            for i in range(item.childCount()):
                child = item.child(i)
                child_key = self.param_tree_items.get(id(child))
                if child_key is not None:
                    child.setCheckState(0, Qt.Checked if new_state else Qt.Unchecked)
                    self.param_selection[child_key] = new_state
        else:
            self.param_selection[key] = item.checkState(0) == Qt.Checked
            parent = item.parent()
            if parent is not None:
                child_states = [parent.child(i).checkState(0) == Qt.Checked for i in range(parent.childCount())]
                parent.setCheckState(0, Qt.Checked if all(child_states) else Qt.PartiallyChecked if any(child_states) else Qt.Unchecked)
                self.param_selection[self.param_tree_items[id(parent)]] = all(child_states)

    def set_all_excel_params(self, enabled: bool) -> None:
        for key in list(self.param_selection):
            self.param_selection[key] = enabled
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group_item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
            for j in range(group_item.childCount()):
                group_item.child(j).setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)

    def select_default_excel_params(self) -> None:
        if self.param_tree.topLevelItemCount() == 0:
            self.status_label.setText("Сначала нажмите Scan parameters.")
            return
        try:
            exporter = load_xlsx_exporter()
            defaults = {group: set(params) for group, params in exporter.PARAM_GROUPS}
        except Exception as exc:
            self.status_label.setText(f"Не удалось загрузить IFC rules: {exc}")
            return
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group = group_item.text(0)
            g_state = group in defaults
            group_item.setCheckState(0, Qt.Checked if g_state else Qt.Unchecked)
            self.param_selection[(group, None)] = g_state
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                name = child.text(0)
                c_state = g_state and name in defaults[group]
                child.setCheckState(0, Qt.Checked if c_state else Qt.Unchecked)
                self.param_selection[(group, name)] = c_state

    def selected_excel_param_groups(self) -> list[tuple[str, list[str]]]:
        selected: list[tuple[str, list[str]]] = []
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group = group_item.text(0)
            params = []
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                if child.checkState(0) == Qt.Checked:
                    params.append(child.text(0))
            if params:
                selected.append((group, params))
        return selected

    def export_xlsx(self) -> None:
        source = Path(self.source_edit.text().strip())
        output = Path(self.xlsx_output_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not output.name:
            QMessageBox.critical(self, "Output XLSX", "Укажите путь для Excel-отчета.")
            return
        selected = self.selected_excel_param_groups()
        if not selected:
            QMessageBox.critical(self, "Excel parameters", "Выберите хотя бы один параметр для выгрузки.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Export")
        self.status_label.setText("Выгрузка Excel-отчета...")
        self._run_worker(ExcelExportWorker(source, output, selected), self._on_excel_export_done, self._on_worker_failed)

    def import_xlsx(self) -> None:
        source = Path(self.source_edit.text().strip())
        xlsx_path = Path(self.xlsx_input_edit.text().strip())
        output = Path(self.output_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not xlsx_path.exists():
            QMessageBox.critical(self, "Excel import", "Укажите существующий XLSX-файл.")
            return
        if not output.name:
            QMessageBox.critical(self, "Output IFC", "Укажите путь для выходного IFC.")
            return
        if source.resolve() == output.resolve():
            QMessageBox.critical(self, "Output IFC", "Output должен отличаться от исходного файла.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Import")
        self.status_label.setText("Импорт значений из Excel...")
        self._run_worker(ExcelImportWorker(source, xlsx_path, output), self._on_excel_import_done, self._on_worker_failed)

    def _on_excel_export_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        QMessageBox.information(self, APP_NAME, message)

    def _on_excel_import_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        if self.viewer_panel is not None:
            self.viewer_panel.refresh_preview(force=True)
        QMessageBox.information(self, APP_NAME, message)

    def run(self) -> None:
        source = Path(self.source_edit.text().strip())
        output = Path(self.output_edit.text().strip())
        script = self.selected_script_path()
        steps = self.selected_steps()
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if script is None or not script.exists():
            QMessageBox.critical(self, "Script", "Выберите существующий Python-скрипт.")
            return
        if not steps:
            QMessageBox.critical(self, "Functions", "Выберите хотя бы одну функцию.")
            return
        if source.resolve() == output.resolve():
            QMessageBox.critical(self, "Output IFC", "Output должен отличаться от исходного файла.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        visible_pset_props = self.selected_visible_pset_props()
        visible_psets = set(visible_pset_props) if visible_pset_props is not None else None
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "0 / 0")
        self.status_label.setText("Обработка выполняется...")
        self._run_worker(
            ProcessingWorker(
                script,
                source,
                output,
                steps,
                visible_psets=visible_psets,
                visible_pset_props=visible_pset_props,
                spatial_name_overrides=self.spatial_name_overrides(),
            ),
            self._on_run_done,
            self._on_worker_failed,
        )

    def _run_worker(self, worker: QObject, on_done, on_failed) -> None:
        if self.worker_thread is not None and self.worker_thread.isRunning():
            return
        thread = QThread(self)
        worker.moveToThread(thread)
        if hasattr(worker, "log"):
            worker.log.connect(self._append)
        if hasattr(worker, "progress"):
            worker.progress.connect(self._set_progress)
        worker.finished.connect(lambda msg: on_done(msg))
        worker.finished.connect(thread.quit)
        worker.failed.connect(lambda msg: on_failed(msg))
        worker.failed.connect(thread.quit)
        thread.started.connect(worker.run)
        thread.finished.connect(thread.deleteLater)
        self.worker_thread = thread
        self.worker_obj = worker
        thread.start()

    def _on_run_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        if self.viewer_panel is not None:
            self.viewer_panel.request_refresh_preview(0, force=True)
        QMessageBox.information(self, APP_NAME, message)

    def _on_worker_failed(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(0.0, "Error")
        self._set_busy(False)
        QMessageBox.critical(self, APP_NAME, message)

    def closeEvent(self, event) -> None:
        if self.viewer_panel is not None:
            self.viewer_panel.shutdown()
        WORKSPACE_SERVER.stop()
        if self.worker_thread is not None and self.worker_thread.isRunning():
            self.worker_thread.quit()
            self.worker_thread.wait(2000)
        event.accept()


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    for icon_path in (APP_ICON_PNG, APP_ICON_ICO):
        if icon_path.is_file():
            app.setWindowIcon(QIcon(str(icon_path)))
            break
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
