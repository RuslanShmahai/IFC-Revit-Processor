#!/usr/bin/env python3
"""
process_ifc.py — unified IFC post-processing pipeline for Trimble Connect.

Steps:
  1.  Remove IFCGROUP / IFCRELASSIGNSTOGROUP (Trimble rebar-group cleanup)
  2.  Reassign elements to correct storeys  (reads IfcSpatialContainer.Level)
  3.  Rename spatial elements  (project / site / building overrides)
  4.  Remove relations to non-allowed property sets
  5.  Filter properties inside allowed psets to only the required subset
  5.5 Create assemblies from IfcSpatialContainer.Assembly
  5.6 Fix invalid "Не верны данные ввода" names in IFCREINFORCINGBAR
  5.7 Remove duplicate Revit assemblies
  5.8 Hide internal helper psets
  6.  Normalize rebar-specific values into Pset_Common / Qto_BaseQuantities
  7.  Normalize Pset_Common  (add missing slots as $)
  8.  Fill General Attributes.ObjectType  from the IFC entity's own ObjectType attr
  9.  Fill Manufacturer Information Properties.ProductName  from element Name
  10. Apply manufacturer catalog mapping
  11. Fill FALSE for IsExternal / Combustible / LoadBearing where empty
  12. Remove remaining empty property values  ($  or  IFCTEXT(''))
  12.5 Hide Trimble extra type/layer/material system groups
      + Validation report

Usage:
    python process_ifc.py  input.ifc  output.ifc
"""
from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from pathlib import Path

from process_ifc_ui import ROOT

# regex helpers
ENTITY_RE = re.compile(r"^#(\d+)=(\w+)\((.*)\);")
REF_RE    = re.compile(r"#(\d+)")
STR_RE    = re.compile(r"'((?:[^']|'')*)'")
X2_RE     = re.compile(r"\\X2\\([0-9A-Fa-f]+)\\X0\\")

# IFC string helpers

def decode_ifc(s: str) -> str:
    def _x2(m: re.Match) -> str:
        hex_run = m.group(1)
        return "".join(chr(int(hex_run[i:i+4], 16)) for i in range(0, len(hex_run), 4))
    return X2_RE.sub(_x2, s).replace("''", "'")


def encode_ifc(s: str) -> str:
    out = []
    run: list[str] = []
    def flush_run():
        if run:
            out.append(f"\\X2\\{''.join(f'{ord(c):04X}' for c in run)}\\X0\\")
            run.clear()
    for ch in s:
        code = ord(ch)
        if code < 128:
            flush_run()
            if ch == "'":
                out.append("''")
            else:
                out.append(ch)
        else:
            run.append(ch)
    flush_run()
    return "".join(out)


def get_strings(args: str) -> list[str]:
    return STR_RE.findall(args)


def decoded_strings(args: str) -> list[str]:
    return [decode_ifc(s) for s in get_strings(args)]


def replace_nth_string(args: str, n: int, new_value: str) -> str:
    positions = [(m.start(), m.end()) for m in STR_RE.finditer(args)]
    if n >= len(positions):
        return args
    start, end = positions[n]
    return args[:start] + f"'{encode_ifc(new_value)}'" + args[end:]


def split_args(s: str) -> list[str]:
    result: list[str] = []
    cur:    list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            cur.append(c)
            if c == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    cur.append(s[i + 1]); i += 1
                else:
                    in_str = False
        else:
            if   c == "'": in_str = True;  cur.append(c)
            elif c == "(": depth += 1;     cur.append(c)
            elif c == ")": depth -= 1;     cur.append(c)
            elif c == "," and depth == 0:
                result.append("".join(cur).strip()); cur = []
            else:
                cur.append(c)
        i += 1
    result.append("".join(cur).strip())
    return result


def rewrite_last_list(args: str, new_refs: list[int]) -> str:
    start = args.rfind("(")
    end   = args.rfind(")")
    if start == -1 or end == -1 or end < start:
        return args
    inner = ",".join(f"#{r}" for r in new_refs)
    return args[:start] + f"({inner})" + args[end + 1:]


def is_empty_value(args: str) -> bool:
    parts = split_args(args)
    if len(parts) < 3:
        return True
    v = parts[2].strip()
    return v == "$" or v == "IFCTEXT('')" or v == 'IFCTEXT("")'


def is_empty_qty(args: str) -> bool:
    parts = split_args(args)
    if len(parts) < 4:
        return True
    return parts[3].strip() == "$"


def set_value_field(args: str, new_val: str) -> str:
    parts = split_args(args)
    while len(parts) < 4:
        parts.append("$")
    parts[2] = new_val
    return ",".join(parts)


def prop_value_field(args: str) -> str:
    parts = split_args(args)
    return parts[2] if len(parts) >= 3 else "$"


def parse_numeric_measure(expr: str) -> float | None:
    text = expr.strip()
    if not text or text == "$":
        return None
    match = re.search(r"\(([-0-9.]+)\)", text)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def format_float(value: float, precision: int = 3) -> str:
    text = f"{value:.{precision}f}"
    text = text.rstrip("0").rstrip(".")
    return text if text else "0"


REBAR_DIAMETER_RE = re.compile(r"(?:Ø|⌀|D)\s*(\d+(?:[.,]\d+)?)", re.IGNORECASE)
REBAR_GRADE_DIAMETER_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*[BВ]\d{3}\b", re.IGNORECASE)


def parse_rebar_diameter_mm(*texts: str) -> float | None:
    for text in texts:
        if not text:
            continue
        m = re.search(r"\\X\\D8(\d{1,3})", text)
        if m:
            return float(m.group(1))
        m = REBAR_DIAMETER_RE.search(text)
        if m:
            return float(m.group(1).replace(",", "."))
        m = REBAR_GRADE_DIAMETER_RE.search(text)
        if m:
            return float(m.group(1).replace(",", "."))
    return None


def rebar_weight_per_meter_kg(diameter_mm: float) -> float:
    # Standard steel rebar approximation: kg/m = d^2 / 162.
    return (diameter_mm * diameter_mm) / 162.0

# configuration

NAME_RENAMES: dict[str, str] = {
    "1707_K":  "Reconstruction of the former warehouse",
    "1707_К":  "Reconstruction of the former warehouse",
    "Default": "2181",
}
STOREY_COND_RENAME = ("First floor +3.550", "First floor +3.600")

VISIBLE_PSETS: frozenset[str] = frozenset({
    "General Attributes",
    "Pset_Common",
    "Qto_BaseQuantities",
    "Manufacturer Information Properties",
    "Pset_ReinforcingBarCommon",
    "Pset_ReinforcingMeshCommon",
    "IfcMaterial",
    "IfcSpatialContainer",
})

INTERNAL_PSETS: frozenset[str] = frozenset({
})

ALLOWED_PSETS: frozenset[str] = VISIBLE_PSETS | INTERNAL_PSETS

ALLOWED_PROPS: dict[str, frozenset[str]] = {
    "General Attributes": frozenset({
        "IFC Class", "Name", "Description", "ObjectType", "Tag", "RebarScheduleNumber",
    }),
    "Pset_Common": frozenset({
        "LoadBearing", "OverallHeight", "FireRating", "ThermalTransmittance",
        "Reference", "IsExternal", "AcousticRating", "Status",
        "SurfaceSpreadOfFlame", "Combustible", "IsSprinklered", "IsInsulated",
        "Finish", "Span", "Slope",
        "RebarLength", "RebarDiameter",
    }),
    "Qto_BaseQuantities": frozenset({
        "NetVolume", "GrossVolume", "Length", "Width", "Height", "Area",
        "CrossSectionArea", "Perimeter", "GrossFootprintArea", "NetFootprintArea",
        "GrossSideArea", "NetSideArea", "OuterSurfaceArea", "GrossWeight", "NetWeight",
        "RebarWeight", "RebarWeightPerMeter",
    }),
    "Manufacturer Information Properties": frozenset({
        "Manufacturer", "ProductName", "ReferenceLink", "Description", "Article",
    }),
    "Pset_ReinforcingBarCommon": frozenset({
        "Reference", "Status", "BarLength",
    }),
    "Pset_ReinforcingMeshCommon": frozenset({
        "Reference", "Status", "BarLength",
    }),
    "IfcMaterial": frozenset({"Material", "Description"}),
    "IfcSpatialContainer": frozenset({"Assembly", "Level"}),
}

REINFORCING_PRODUCT_TYPES: tuple[str, ...] = ("IFCREINFORCINGBAR", "IFCREINFORCINGMESH")

GENERAL_ATTRS_ORDER = ["IFC Class", "Name", "Description", "ObjectType", "Tag", "RebarScheduleNumber"]
PSET_COMMON_ORDER   = [
    "LoadBearing", "OverallHeight", "FireRating", "ThermalTransmittance",
    "Reference", "IsExternal", "AcousticRating", "Status",
    "SurfaceSpreadOfFlame", "Combustible", "IsSprinklered", "IsInsulated",
    "Finish", "Span", "Slope", "RebarLength", "RebarDiameter",
]

PSET_COMMON_FORCE_BLANK = frozenset({
    "LoadBearing", "OverallHeight", "FireRating", "ThermalTransmittance",
    "Reference", "IsExternal", "AcousticRating", "Status",
    "SurfaceSpreadOfFlame", "Combustible", "IsSprinklered", "IsInsulated",
    "Span", "Slope",
})
MANUFACTURER_ORDER  = ["Manufacturer", "ProductName", "ReferenceLink", "Description", "Article"]

BOOLEAN_FALSE_PROPS: frozenset[str] = frozenset({"IsExternal", "Combustible", "LoadBearing"})

# Parent assemblies make the tree tidier, but Trimble's assembly selection mode
# selects the whole parent when a child is clicked. Keep exact Assembly groups flat
# so selecting a roof beam does not highlight distant sibling assemblies.
CREATE_PARENT_ASSEMBLIES = False

NAMED_AT_1 = frozenset({
    "IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY",
    "IFCSPACE", "IFCPROPERTYSET", "IFCELEMENTQUANTITY",
})

NON_ELEMENT = frozenset({
    "IFCPROPERTYSET", "IFCPROPERTYSINGLEVALUE",
    "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES",
    "IFCRELAGGREGATES", "IFCRELCONTAINEDINSPATIALSTRUCTURE",
    "IFCRELASSIGNSTOGROUP", "IFCGROUP",
})

TREE_EXCLUDED_PRODUCT_TYPES: frozenset[str] = frozenset({
    "IFCOPENINGELEMENT",
})

def load_catalog() -> dict[str, dict[str, str]]:
    """Load the manufacturer/hardware catalog used by apply_catalog().

    Non-fatal by design: the catalog only enriches a handful of specific
    fastener/connector names (Manufacturer/ProductName/ReferenceLink), it
    never gates core structural data - a missing or malformed file just
    means those specific elements keep whatever fill_product_name() already
    set from the element's own IFC Name, matching this pipeline's general
    "never crash on missing optional enrichment data" policy (see
    spatial_templates.json's own optional-load-with-fallback convention).
    """
    path = ROOT / "manufacturer_catalog.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        print(f"Warning: manufacturer_catalog.json not found or invalid ({path}); catalog step will be a no-op.")
        return {}


CATALOG: dict[str, dict[str, str]] = load_catalog()


class IfcProcessor:
    def __init__(self, path: Path, visible_psets: set[str] | None = None) -> None:
        self.lines: list[str] = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        self.types:    dict[int, str]       = {}
        self.raw_args: dict[int, str]       = {}
        self.refs_by:  dict[int, list[int]] = {}
        self.line_idx: dict[int, int]       = {}
        self.new_line_idx: dict[int, int]   = {}
        self.new_lines:   list[str]         = []
        self.deleted:     set[int]          = set()
        self.max_id = 0

        for i, line in enumerate(self.lines):
            m = ENTITY_RE.match(line.strip())
            if not m:
                continue
            eid  = int(m.group(1))
            typ  = m.group(2)
            args = m.group(3)
            self.max_id = max(self.max_id, eid)
            self.types[eid]    = typ
            self.raw_args[eid] = args
            self.refs_by[eid]  = [int(r) for r in REF_RE.findall(args)]
            self.line_idx[eid] = i

        self._by_type: dict[str, list[int]] = defaultdict(list)
        for eid, typ in self.types.items():
            self._by_type[typ].append(eid)

        self._pset_name_cache: dict[int, str] = {}
        self._prop_name_cache: dict[int, str] = {}
        for eid, typ in self.types.items():
            if typ in ("IFCPROPERTYSET", "IFCELEMENTQUANTITY"):
                ss = decoded_strings(self.raw_args[eid])
                self._pset_name_cache[eid] = ss[1] if len(ss) >= 2 else ""
            elif typ.startswith("IFCPROPERTYSINGLEVALUE") or typ.startswith("IFCQUANTITY"):
                ss = decoded_strings(self.raw_args[eid])
                self._prop_name_cache[eid] = ss[0] if ss else ""

        self._pset_rel_cache: dict[int, list[int]] | None = None
        self._classification_rel_cache: dict[int, list[int]] | None = None
        self.visible_psets: set[str] | None = set(visible_psets) if visible_psets is not None else None
        self.visible_pset_props: dict[str, set[str]] | None = None
        self.spatial_name_overrides: dict[str, str] = {}

        self._element_eids: list[int] = [
            eid for eid, typ in self.types.items() if typ not in NON_ELEMENT
        ]

    def _next_id(self) -> int:
        self.max_id += 1
        return self.max_id

    def modify(self, eid: int, new_args: str) -> None:
        self.raw_args[eid] = new_args
        self.refs_by[eid]  = [int(r) for r in REF_RE.findall(new_args)]
        new_line = f"#{eid}={self.types[eid]}({new_args});\n"
        if eid in self.line_idx:
            self.lines[self.line_idx[eid]] = new_line
        elif eid in self.new_line_idx:
            self.new_lines[self.new_line_idx[eid]] = new_line

    def add(self, typ: str, args: str) -> int:
        eid = self._next_id()
        self.types[eid]        = typ
        self.raw_args[eid]     = args
        self.refs_by[eid]      = [int(r) for r in REF_RE.findall(args)]
        self.new_lines.append(f"#{eid}={typ}({args});\n")
        self.new_line_idx[eid] = len(self.new_lines) - 1
        self._by_type[typ].append(eid)
        if typ in ("IFCPROPERTYSET", "IFCELEMENTQUANTITY"):
            ss = decoded_strings(args)
            self._pset_name_cache[eid] = ss[1] if len(ss) >= 2 else ""
        elif typ.startswith("IFCPROPERTYSINGLEVALUE") or typ.startswith("IFCQUANTITY"):
            ss = decoded_strings(args)
            self._prop_name_cache[eid] = ss[0] if ss else ""
        return eid

    def delete(self, eid: int) -> None:
        self.deleted.add(eid)

    def _set_containment_objects(self, rel_eid: int, object_ids: list[int], storey_eid: int) -> None:
        """Rewrite an IFCRELCONTAINEDINSPATIALSTRUCTURE so it contains exactly
        `object_ids` under `storey_eid`. Name/Description are reset to `$`."""
        args = self.raw_args[rel_eid]
        refs = self.refs_by.get(rel_eid, [])
        owner = refs[0] if refs else 0
        prefix = args.split(f",#{owner},", 1)[0]
        objs_str = ",".join(f"#{o}" for o in object_ids)
        self.modify(rel_eid, f"{prefix},#{owner},$,$,({objs_str}),#{storey_eid}")

    def pset_name(self, pset_id: int) -> str:
        if pset_id in self._pset_name_cache:
            return self._pset_name_cache[pset_id]
        ss = decoded_strings(self.raw_args.get(pset_id, ""))
        return ss[1] if len(ss) >= 2 else ""

    def prop_name(self, prop_id: int) -> str:
        if prop_id in self._prop_name_cache:
            return self._prop_name_cache[prop_id]
        ss = decoded_strings(self.raw_args.get(prop_id, ""))
        return ss[0] if ss else ""

    def prop_refs_of(self, pset_id: int, accepted_type_prefix: str = "IFCPROPERTYSINGLEVALUE") -> list[int]:
        return [r for r in self.refs_by.get(pset_id, [])
                if self.types.get(r, "").startswith(accepted_type_prefix)]

    def _pset_related_objects(self) -> dict[int, list[int]]:
        if self._pset_rel_cache is not None:
            return self._pset_rel_cache
        rel: dict[int, list[int]] = defaultdict(list)
        for eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            if refs:
                rel[refs[-1]].extend(refs[1:-1])
        self._pset_rel_cache = dict(rel)
        return self._pset_rel_cache

    def _classification_related_objects(self) -> dict[int, list[int]]:
        """Reverse lookup: IfcClassificationReference/IfcClassification id ->
        related object ids, built from IFCRELASSOCIATESCLASSIFICATION - same
        RelatedObjects-list-plus-trailing-single-ref shape as
        IFCRELDEFINESBYPROPERTIES (see _pset_related_objects). Read-only
        display data for the Classification details tab; the core cleanup
        pipeline never mutates these relationships, so unlike _pset_rel_cache
        this never needs invalidating after a modify()."""
        if self._classification_rel_cache is not None:
            return self._classification_rel_cache
        rel: dict[int, list[int]] = defaultdict(list)
        for eid in self._by_type.get("IFCRELASSOCIATESCLASSIFICATION", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            if len(refs) >= 2:
                rel[refs[-1]].extend(refs[1:-1])
        self._classification_rel_cache = dict(rel)
        return self._classification_rel_cache

    def _psets_by_object(self) -> dict[int, dict[str, int]]:
        mapping: dict[int, dict[str, int]] = defaultdict(dict)
        for pset_id, objs in self._pset_related_objects().items():
            if pset_id in self.deleted:
                continue
            name = self.pset_name(pset_id)
            if not name:
                continue
            for obj_eid in objs:
                if obj_eid in self.deleted:
                    continue
                mapping[obj_eid].setdefault(name, pset_id)
        return mapping

    def _upsert_single_value_prop(self, pset_id: int, prop_name: str, value_expr: str) -> bool:
        prop_refs = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
        by_name = {self.prop_name(r): r for r in prop_refs}
        if prop_name in by_name:
            prop_id = by_name[prop_name]
            new_args = set_value_field(self.raw_args[prop_id], value_expr)
            if self.raw_args.get(prop_id, "") != new_args:
                self.modify(prop_id, new_args)
                return True
            return False

        new_id = self.add("IFCPROPERTYSINGLEVALUE", f"'{prop_name}',$,{value_expr},$")
        prop_refs.append(new_id)
        self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], prop_refs))
        return True

    def ensure_mass_unit_assigned(self) -> dict[str, int]:
        mass_unit_id = next(
            (
                eid
                for eid in self._by_type.get("IFCSIUNIT", [])
                if ".MASSUNIT." in self.raw_args.get(eid, "")
            ),
            None,
        )
        created = 0
        if mass_unit_id is None:
            mass_unit_id = self.add("IFCSIUNIT", "*,.MASSUNIT.,.KILO.,.GRAM.")
            created = 1

        updated = 0
        for assignment_id in self._by_type.get("IFCUNITASSIGNMENT", []):
            if assignment_id in self.deleted:
                continue
            unit_refs = self.refs_by.get(assignment_id, [])
            if mass_unit_id in unit_refs:
                return {"mass_unit_created": created, "unit_assignments_updated": updated}
            self.modify(assignment_id, rewrite_last_list(self.raw_args[assignment_id], unit_refs + [mass_unit_id]))
            updated += 1
            return {"mass_unit_created": created, "unit_assignments_updated": updated}

        return {"mass_unit_created": created, "unit_assignments_updated": updated}

    def remove_groups(self) -> dict[str, int]:
        groups      = set(self._by_type.get("IFCGROUP", []))
        assignments = set(self._by_type.get("IFCRELASSIGNSTOGROUP", []))
        unsafe: set[int] = set()
        for eid in self.types:
            if eid in assignments:
                continue
            for ref in self.refs_by.get(eid, []):
                if ref in groups:
                    unsafe.add(ref)
        if unsafe:
            preview = ", ".join(f"#{e}" for e in list(unsafe)[:5])
            raise RuntimeError(
                f"IFCGROUP entities referenced outside IFCRELASSIGNSTOGROUP: {preview}"
            )
        for eid in groups | assignments:
            self.delete(eid)
        return {"removed_IFCGROUP": len(groups), "removed_IFCRELASSIGNSTOGROUP": len(assignments)}

    def reassign_storeys(self) -> dict[str, int]:
        storey_names: dict[int, str] = {}
        for eid in self._by_type.get("IFCBUILDINGSTOREY", []):
            ds = decoded_strings(self.raw_args.get(eid, ""))
            if len(ds) >= 2 and ds[1]:
                storey_names[eid] = ds[1]
        storey_by_name = {name: eid for eid, name in storey_names.items()}

        def resolve_storey(name: str) -> int | None:
            if name in storey_by_name:
                return storey_by_name[name]
            for sname, seid in storey_by_name.items():
                for prefix in ("First floor", "Ground floor", "Second floor", "Third floor"):
                    if name.startswith(prefix) and sname.startswith(prefix):
                        return seid
            return None

        level_vals: dict[int, str] = {}
        for eid in self._by_type.get("IFCPROPERTYSINGLEVALUE", []):
            if self._prop_name_cache.get(eid) == "Level":
                ds = decoded_strings(self.raw_args.get(eid, ""))
                if len(ds) >= 2:
                    level_vals[eid] = ds[1]

        spatial_pset_level: dict[int, str] = {}
        for eid in self._by_type.get("IFCPROPERTYSET", []):
            if self._pset_name_cache.get(eid) == "IfcSpatialContainer":
                for ref in self.refs_by.get(eid, []):
                    if ref in level_vals:
                        spatial_pset_level[eid] = level_vals[ref]
                        break

        object_target: dict[int, str] = {}
        for eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            refs = self.refs_by.get(eid, [])
            if not refs:
                continue
            pset_id = refs[-1]
            if pset_id in spatial_pset_level:
                for obj in refs[1:-1]:
                    object_target[obj] = spatial_pset_level[pset_id]

        agg_children: dict[int, list[int]] = defaultdict(list)
        for eid in self._by_type.get("IFCRELAGGREGATES", []):
            refs = self.refs_by.get(eid, [])
            if len(refs) >= 3:
                agg_children[refs[1]].extend(refs[2:])

        contained_rels: list[tuple[int, list[int], int]] = []
        for eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            refs = self.refs_by.get(eid, [])
            if len(refs) < 2:
                continue
            contained_rels.append((eid, refs[1:-1], refs[-1]))

        obj_storey: dict[int, int] = {}
        for _, objs, storey in contained_rels:
            for obj in objs:
                obj_storey[obj] = storey

        reassigned: dict[int, list[int]] = defaultdict(list)
        moved = moved_by_desc = added_uncontained = 0

        for obj, cur_storey in obj_storey.items():
            if self.types.get(obj) in TREE_EXCLUDED_PRODUCT_TYPES:
                continue
            target = resolve_storey(object_target.get(obj, "")) if obj in object_target else None
            if target is None:
                desc_targets: list[int] = []
                stack = list(agg_children.get(obj, []))
                seen: set[int] = set()
                while stack:
                    child = stack.pop()
                    if child in seen:
                        continue
                    seen.add(child)
                    if child in object_target:
                        t = resolve_storey(object_target[child])
                        if t is not None:
                            desc_targets.append(t)
                    stack.extend(agg_children.get(child, []))
                if desc_targets:
                    target = max(set(desc_targets), key=desc_targets.count)
                    if target != cur_storey:
                        moved_by_desc += 1
            if target is None:
                target = cur_storey
            elif target != cur_storey:
                moved += 1
            reassigned[target].append(obj)

        for obj, target_name in object_target.items():
            if obj in obj_storey or obj in self.deleted:
                continue
            if self.types.get(obj) in TREE_EXCLUDED_PRODUCT_TYPES:
                continue
            target = resolve_storey(target_name)
            if target is None:
                continue
            reassigned[target].append(obj)
            added_uncontained += 1

        first_rel: dict[int, int] = {}
        for rel_id, _, storey in contained_rels:
            first_rel.setdefault(storey, rel_id)

        removed_extra = 0
        for rel_id, _, storey in contained_rels:
            if first_rel.get(storey) != rel_id:
                self.delete(rel_id)
                removed_extra += 1
                continue
            self._set_containment_objects(rel_id, reassigned.get(storey, []), storey)

        return {
            "storeys":                           len(storey_names),
            "objects_with_Level_property":       len(object_target),
            "objects_moved_by_Level":            moved,
            "objects_moved_by_descendants":      moved_by_desc,
            "uncontained_objects_added_by_Level": added_uncontained,
            "duplicate_containment_removed":     removed_extra,
        }

    def rename_spatial(self) -> dict[str, int]:
        SPATIAL = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}
        src_storey, tgt_storey = STOREY_COND_RENAME

        target_exists = False
        for eid in self._by_type.get("IFCBUILDINGSTOREY", []):
            if eid not in self.deleted:
                ds = decoded_strings(self.raw_args.get(eid, ""))
                if len(ds) >= 2 and ds[1] == tgt_storey:
                    target_exists = True
                    break

        counts: dict[str, int] = defaultdict(int)
        for typ in SPATIAL:
            for eid in self._by_type.get(typ, []):
                if eid in self.deleted:
                    continue
                ds = decoded_strings(self.raw_args.get(eid, ""))
                if len(ds) < 2:
                    continue
                name = ds[1]
                override_key = {
                    "IFCPROJECT": "project",
                    "IFCSITE": "site",
                    "IFCBUILDING": "building",
                }.get(typ)
                if override_key:
                    override = self.spatial_name_overrides.get(override_key, "").strip()
                    if override:
                        new_args = replace_nth_string(self.raw_args[eid], 1, override)
                        self.modify(eid, new_args)
                        counts[f"{typ} -> '{override}'"] += 1
                        continue
                if name in NAME_RENAMES:
                    new_name = NAME_RENAMES[name]
                    new_args = replace_nth_string(self.raw_args[eid], 1, new_name)
                    self.modify(eid, new_args)
                    counts[f"'{name}' -> '{new_name}'"] += 1
                elif name == src_storey and not target_exists:
                    new_args = replace_nth_string(self.raw_args[eid], 1, tgt_storey)
                    self.modify(eid, new_args)
                    counts[f"'{src_storey}' -> '{tgt_storey}'"] += 1

        return dict(counts)

    def filter_pset_relations(self) -> dict[str, int]:
        removed = kept = 0
        allowed_visible = self.visible_psets if self.visible_psets is not None else VISIBLE_PSETS
        allowed_groups = set(allowed_visible) | set(INTERNAL_PSETS)
        for eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            if not refs:
                self.delete(eid); removed += 1; continue
            pset_id   = refs[-1]
            pset_type = self.types.get(pset_id, "")
            if pset_type in ("IFCPROPERTYSET", "IFCELEMENTQUANTITY"):
                ds = decoded_strings(self.raw_args.get(pset_id, ""))
                name = ds[1] if len(ds) >= 2 else ""
            else:
                name = ""
            if name not in allowed_groups:
                self.delete(eid); removed += 1
            else:
                kept += 1
        self._pset_rel_cache = None
        return {"pset_relations_removed": removed, "pset_relations_kept": kept}

    def filter_pset_properties(self) -> dict[str, int]:
        removed = updated = empty_removed = 0
        pset_to_rel: dict[int, int] = {}
        for rel_eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if refs:
                pset_to_rel[refs[-1]] = rel_eid

        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            name = self.pset_name(pset_id)
            if self.visible_pset_props is not None and name not in self.visible_pset_props:
                continue
            allowed = self.visible_pset_props.get(name) if self.visible_pset_props is not None else ALLOWED_PROPS.get(name)
            if allowed is None:
                continue
            orig = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            kept = [r for r in orig if self.prop_name(r) in allowed]
            removed += len(orig) - len(kept)
            if tuple(kept) != tuple(orig):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], kept))
            if not kept:
                self.delete(pset_id)
                rel_eid = pset_to_rel.get(pset_id)
                if rel_eid is not None:
                    self.delete(rel_eid)
                empty_removed += 1

        for pset_id in self._by_type.get("IFCELEMENTQUANTITY", []):
            if pset_id in self.deleted:
                continue
            name = self.pset_name(pset_id)
            if name != "Qto_BaseQuantities":
                continue
            allowed = self.visible_pset_props.get(name) if self.visible_pset_props is not None else ALLOWED_PROPS["Qto_BaseQuantities"]
            orig = self.prop_refs_of(pset_id, "IFCQUANTITY")
            kept = [r for r in orig if self.prop_name(r) in allowed]
            removed += len(orig) - len(kept)
            if tuple(kept) != tuple(orig):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], kept))

        return {"props_removed_inside_psets": removed, "psets_updated": updated,
                "empty_psets_removed": empty_removed}

    @staticmethod
    def _make_guid(seed: int) -> str:
        chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
        n = seed + 0x123456789ABCDEF
        result = []
        for _ in range(22):
            result.append(chars[n & 0x3F])
            n >>= 6
        return "".join(result)

    def create_assemblies(self) -> dict[str, int]:
        """Group elements by Assembly value; variant B nested hierarchy."""
        SUFFIX_RE = re.compile(r"-(\d{1,2})$")

        pset_related = self._pset_related_objects()

        assembly_groups: dict[str, list[int]] = {}
        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "IfcSpatialContainer":
                continue
            for prop_id in self.prop_refs_of(pset_id):
                if self.prop_name(prop_id) != "Assembly":
                    continue
                ds = decoded_strings(self.raw_args.get(prop_id, ""))
                if len(ds) >= 2 and ds[1]:
                    val = ds[1]
                    for obj_eid in pset_related.get(pset_id, []):
                        if (
                            obj_eid not in self.deleted
                            and self.types.get(obj_eid) not in TREE_EXCLUDED_PRODUCT_TYPES
                        ):
                            assembly_groups.setdefault(val, []).append(obj_eid)
                break

        assembly_groups = {
            name: objs for name, objs in assembly_groups.items() if objs
        }

        if not assembly_groups:
            return {"assemblies_created": 0, "parents_created": 0, "elements_grouped": 0}

        base_to_raws: dict[str, list[str]] = {}
        for raw in assembly_groups:
            m = SUFFIX_RE.search(raw)
            base = raw[:m.start()] if m else raw
            base_to_raws.setdefault(base, []).append(raw)

        owner_eid = next(iter(self._by_type.get("IFCOWNERHISTORY", [])), 18)

        elem_to_storey: dict[int, int] = {}
        storey_containment: dict[int, int] = {}
        for rel_eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            storey_eid = refs[-1]
            storey_containment.setdefault(storey_eid, rel_eid)
            for e in refs[1:-1]:
                elem_to_storey[e] = storey_eid

        created = 0
        parents_created = 0
        total_elements = 0
        guid_seed = [self.max_id * 100]

        def _make_assembly(name: str) -> int:
            guid_seed[0] += 1
            asm_guid = self._make_guid(guid_seed[0])
            obj_type_str = f"Structural Framing Assembly:{name}"
            next_tag = self.max_id + 1
            full_name = f"{obj_type_str}:{next_tag}"
            name_enc  = f"'{encode_ifc(full_name)}'"
            otype_enc = f"'{encode_ifc(obj_type_str)}'"
            tag_enc   = f"'{next_tag}'"
            return self.add(
                "IFCELEMENTASSEMBLY",
                f"'{asm_guid}',#{owner_eid},{name_enc},$,{otype_enc},$,$,{tag_enc},.NOTDEFINED.,.RIGID_FRAME.",
            )

        def _make_aggregates(parent_eid: int, child_eids: list[int]) -> None:
            guid_seed[0] += 1
            rel_guid = self._make_guid(guid_seed[0])
            child_list = ",".join(f"#{e}" for e in child_eids)
            self.add(
                "IFCRELAGGREGATES",
                f"'{rel_guid}',#{owner_eid},$,$,#{parent_eid},({child_list})",
            )

        def _add_to_storey_containment(storey_eid: int, asm_eid: int, drop_eids: set) -> None:
            if storey_eid not in storey_containment:
                return
            rel_eid = storey_containment[storey_eid]
            cur_objs = self.refs_by[rel_eid][1:-1]
            new_objs = [o for o in cur_objs if o not in drop_eids] + [asm_eid]
            self._set_containment_objects(rel_eid, new_objs, storey_eid)

        if not CREATE_PARENT_ASSEMBLIES:
            for raw in sorted(assembly_groups):
                elem_eids = assembly_groups[raw]
                storey_votes: dict[int, int] = {}
                for e in elem_eids:
                    s = elem_to_storey.get(e)
                    if s:
                        storey_votes[s] = storey_votes.get(s, 0) + 1
                storey_eid = max(storey_votes, key=storey_votes.get) if storey_votes else None
                asm_eid = _make_assembly(raw)
                _make_aggregates(asm_eid, elem_eids)
                if storey_eid:
                    _add_to_storey_containment(storey_eid, asm_eid, set(elem_eids))
                created += 1
                total_elements += len(elem_eids)

            self._pset_rel_cache = None
            return {
                "assemblies_created": created,
                "parents_created": parents_created,
                "elements_grouped": total_elements,
            }

        for base_name, raw_names in sorted(base_to_raws.items()):
            if len(raw_names) >= 2:
                child_asm_eids: list[int] = []
                all_child_elems: set = set()
                storey_votes: dict[int, int] = {}
                for raw in sorted(raw_names):
                    elem_eids = assembly_groups[raw]
                    for e in elem_eids:
                        s = elem_to_storey.get(e)
                        if s:
                            storey_votes[s] = storey_votes.get(s, 0) + 1
                    child_asm = _make_assembly(raw)
                    _make_aggregates(child_asm, elem_eids)
                    child_asm_eids.append(child_asm)
                    all_child_elems.update(elem_eids)
                    created += 1
                    total_elements += len(elem_eids)
                parent_storey = max(storey_votes, key=storey_votes.get) if storey_votes else None
                parent_asm = _make_assembly(base_name)
                _make_aggregates(parent_asm, child_asm_eids)
                parents_created += 1
                if parent_storey:
                    _add_to_storey_containment(parent_storey, parent_asm, all_child_elems)
            else:
                raw = raw_names[0]
                elem_eids = assembly_groups[raw]
                storey_votes: dict[int, int] = {}
                for e in elem_eids:
                    s = elem_to_storey.get(e)
                    if s:
                        storey_votes[s] = storey_votes.get(s, 0) + 1
                storey_eid = max(storey_votes, key=storey_votes.get) if storey_votes else None
                asm_eid = _make_assembly(raw)
                _make_aggregates(asm_eid, elem_eids)
                if storey_eid:
                    _add_to_storey_containment(storey_eid, asm_eid, set(elem_eids))
                created += 1
                total_elements += len(elem_eids)

        self._pset_rel_cache = None
        return {"assemblies_created": created, "parents_created": parents_created, "elements_grouped": total_elements}

    def hide_internal_psets(self) -> dict[str, int]:
        """Remove visible relations to internal helper psets after they have been consumed."""
        removed_rels = 0
        removed_psets = 0
        for rel_eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if not refs:
                continue
            pset_id = refs[-1]
            if self.pset_name(pset_id) in INTERNAL_PSETS:
                self.delete(rel_eid)
                removed_rels += 1

        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) in INTERNAL_PSETS:
                self.delete(pset_id)
                removed_psets += 1

        self._pset_rel_cache = None
        return {"internal_pset_relations_hidden": removed_rels, "internal_psets_deleted": removed_psets}

    def fix_invalid_input_names(self) -> dict[str, int]:
        """
        Заменяет "Не верны данные ввода" (текст ошибки Revit-формулы)
        в Name у IFCREINFORCINGBAR + в связанных prop General Attributes
        на читаемое <ObjectType>:<EID>.

        Это обход проблемы Revit-семейства, в котором формула не вычисляется
        и подставляется текст ошибки вместо реального значения.
        """
        BAD = "\u041d\u0435 \u0432\u0435\u0440\u043d\u044b \u0434\u0430\u043d\u043d\u044b\u0435 \u0432\u0432\u043e\u0434\u0430"
        # = "Не верны данные ввода"

        # 1. Bars с плохим Name
        bar_info: dict[int, str] = {}  # eid -> ObjectType
        for eid in self._by_type.get("IFCREINFORCINGBAR", []):
            if eid in self.deleted:
                continue
            ds = decoded_strings(self.raw_args.get(eid, ""))
            if len(ds) < 3:
                continue
            if BAD in ds[1]:
                bar_info[eid] = ds[2]

        if not bar_info:
            return {"bars_renamed": 0, "props_fixed": 0}

        # 2. psets ссылающиеся на эти bars (через IFCRELDEFINESBYPROPERTIES)
        pset_to_bar: dict[int, int] = {}
        for rel_eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            pset = refs[-1]
            for obj in refs[1:-1]:
                if obj in bar_info:
                    pset_to_bar.setdefault(pset, obj)
                    break

        # 3. General Attributes — найти Name/Description props
        prop_to_bar: dict[int, int] = {}
        for pset_eid in pset_to_bar:
            if pset_eid in self.deleted:
                continue
            if self.pset_name(pset_eid) != "General Attributes":
                continue
            for prop in self.prop_refs_of(pset_eid, "IFCPROPERTYSINGLEVALUE"):
                prop_to_bar[prop] = pset_to_bar[pset_eid]

        # 4. Замена Name у баров
        bars_renamed = 0
        for eid, obj_type in bar_info.items():
            new_name = f"{obj_type}:{eid}"
            new_args = replace_nth_string(self.raw_args[eid], 1, new_name)
            self.modify(eid, new_args)
            bars_renamed += 1

        # 5. Замена значений props (Name, Description)
        props_fixed = 0
        for prop_eid, bar_eid in prop_to_bar.items():
            if prop_eid in self.deleted:
                continue
            ds = decoded_strings(self.raw_args.get(prop_eid, ""))
            # значение IFCTEXT — это вторая декодированная строка
            if len(ds) < 2 or BAD not in ds[1]:
                continue
            new_val = f"{bar_info[bar_eid]}:{bar_eid}"
            # Заменяем 2-ю строку в args (внутри IFCTEXT('...'))
            new_args = replace_nth_string(self.raw_args[prop_eid], 1, new_val)
            self.modify(prop_eid, new_args)
            props_fixed += 1

        return {"bars_renamed": bars_renamed, "props_fixed": props_fixed}

    def remove_duplicate_assemblies(self) -> dict[str, int]:
        """
        Удаляет ЛЮБУЮ Revit-IFCELEMENTASSEMBLY, у которой ВСЕ дочерние
        элементы уже находятся в других IFCRELAGGREGATES (т.е. дубли).

        Различение моих vs Revit: моя сборка имеет new_line_idx (создана в self.add()).
        Revit-овская имеет line_idx (из исходного файла).
        """
        # 1. Все сборки: разделить на мои и Revit
        revit_asm: set[int] = set()
        for eid in self._by_type.get("IFCELEMENTASSEMBLY", []):
            if eid in self.deleted:
                continue
            if eid in self.line_idx and eid not in self.new_line_idx:
                revit_asm.add(eid)

        if not revit_asm:
            return {"revit_assemblies_removed": 0, "aggregates_removed": 0}

        # 2. RELAGGREGATES: parent -> (rel_eid, children); child -> set(parents)
        agg_by_parent: dict[int, tuple] = {}
        child_to_parents: dict[int, set[int]] = defaultdict(set)
        for rel_eid in self._by_type.get("IFCRELAGGREGATES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            parent = refs[1]
            children = [
                c for c in refs[2:]
                if self.types.get(c) not in TREE_EXCLUDED_PRODUCT_TYPES
            ]
            agg_by_parent.setdefault(parent, (rel_eid, children))
            for c in children:
                child_to_parents[c].add(parent)

        # 3. Найти Revit-сборки полные дубли (все дети имеют parent помимо них)
        to_remove: set[int] = set()
        for asm in revit_asm:
            info = agg_by_parent.get(asm)
            if not info:
                continue
            rel_eid, children = info
            if not children:
                continue
            if all((child_to_parents[c] - {asm}) for c in children):
                to_remove.add(asm)

        if not to_remove:
            return {"revit_assemblies_removed": 0, "aggregates_removed": 0}

        # 4. Удалить сами сборки + RELAGGREGATES
        aggregates_removed = 0
        for asm in to_remove:
            self.delete(asm)
            info = agg_by_parent.get(asm)
            if info:
                self.delete(info[0])
                aggregates_removed += 1

        # 5. Удалить связанные IFCRELDEFINESBYPROPERTIES (где все объекты в to_remove)
        for rel_eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            objs = refs[1:-1]
            if objs and all(o in to_remove for o in objs):
                self.delete(rel_eid)

        # 6. Убрать из spatial containment
        for rel_eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            cur_objs = refs[1:-1]
            storey = refs[-1]
            new_objs = [o for o in cur_objs if o not in to_remove]
            if len(new_objs) == len(cur_objs):
                continue
            self._set_containment_objects(rel_eid, new_objs, storey)

        self._pset_rel_cache = None
        return {"revit_assemblies_removed": len(to_remove), "aggregates_removed": aggregates_removed}

    def remove_assembly_children_from_storey_containment(self) -> dict[str, int]:
        aggregated_children: set[int] = set()
        assembly_ids = {
            eid for eid in self._by_type.get("IFCELEMENTASSEMBLY", [])
            if eid not in self.deleted
        }
        for rel_eid in self._by_type.get("IFCRELAGGREGATES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 3 or refs[1] not in assembly_ids:
                continue
            aggregated_children.update(
                child for child in refs[2:]
                if child not in self.deleted
            )

        if not aggregated_children:
            return {"containments_updated": 0, "direct_assembly_children_removed": 0}

        updated = removed = 0
        for rel_eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 2:
                continue
            cur_objs = refs[1:-1]
            storey = refs[-1]
            new_objs = [obj for obj in cur_objs if obj not in aggregated_children]
            if len(new_objs) == len(cur_objs):
                continue
            removed += len(cur_objs) - len(new_objs)
            updated += 1
            self._set_containment_objects(rel_eid, new_objs, storey)

        return {"containments_updated": updated, "direct_assembly_children_removed": removed}

    def remove_duplicate_aggregate_parents(self) -> dict[str, int]:
        assembly_ids = {
            eid for eid in self._by_type.get("IFCELEMENTASSEMBLY", [])
            if eid not in self.deleted
        }
        child_to_parent_rels: dict[int, list[tuple[int, int]]] = defaultdict(list)
        rel_children: dict[int, list[int]] = {}
        rel_parent: dict[int, int] = {}
        for rel_eid in self._by_type.get("IFCRELAGGREGATES", []):
            if rel_eid in self.deleted:
                continue
            refs = self.refs_by.get(rel_eid, [])
            if len(refs) < 3 or refs[1] not in assembly_ids:
                continue
            parent = refs[1]
            children = [child for child in refs[2:] if child not in self.deleted]
            rel_parent[rel_eid] = parent
            rel_children[rel_eid] = children
            for child in children:
                child_to_parent_rels[child].append((parent, rel_eid))

        def _parent_score(child: int, parent: int) -> tuple[int, int]:
            child_type = self.types.get(child, "")
            parent_text = " ".join(decoded_strings(self.raw_args.get(parent, ""))).lower()
            score = 0
            if "structural framing assembly" in parent_text:
                score -= 10
            if "generic models assembly" in parent_text:
                score += 40
            if "structural rebar assembly" in parent_text:
                score += 80
            if child_type in REINFORCING_PRODUCT_TYPES and "rebar" in parent_text:
                score += 100
            return (score, -parent)

        keep_parent_by_child: dict[int, int] = {}
        for child, pairs in child_to_parent_rels.items():
            parents = sorted({parent for parent, _ in pairs})
            if len(parents) <= 1:
                continue
            keep_parent_by_child[child] = max(parents, key=lambda parent: _parent_score(child, parent))

        if not keep_parent_by_child:
            return {
                "duplicate_aggregate_children_resolved": 0,
                "aggregate_child_refs_removed": 0,
                "aggregate_rels_updated": 0,
                "empty_aggregate_rels_deleted": 0,
            }

        removed_refs = updated_rels = deleted_rels = 0
        for rel_eid, children in rel_children.items():
            parent = rel_parent[rel_eid]
            new_children = [
                child for child in children
                if keep_parent_by_child.get(child, parent) == parent
            ]
            if len(new_children) == len(children):
                continue
            removed_refs += len(children) - len(new_children)
            if new_children:
                self.modify(rel_eid, rewrite_last_list(self.raw_args[rel_eid], new_children))
                updated_rels += 1
            else:
                self.delete(rel_eid)
                deleted_rels += 1

        return {
            "duplicate_aggregate_children_resolved": len(keep_parent_by_child),
            "aggregate_child_refs_removed": removed_refs,
            "aggregate_rels_updated": updated_rels,
            "empty_aggregate_rels_deleted": deleted_rels,
        }

    def normalize_reinforcing_bar_properties(self) -> dict[str, int]:
        psets_by_object = self._psets_by_object()
        length_filled = diameter_filled = wpm_filled = weight_filled = qto_created = 0

        owner_eid = next(iter(self._by_type.get("IFCOWNERHISTORY", [])), 18)
        reinforcing_ids = [
            eid
            for typ in REINFORCING_PRODUCT_TYPES
            for eid in self._by_type.get(typ, [])
        ]
        for bar_id in reinforcing_ids:
            if bar_id in self.deleted:
                continue

            obj_psets = psets_by_object.get(bar_id, {})
            pset_common_id = obj_psets.get("Pset_Common")
            if pset_common_id is None:
                continue

            rebar_length_mm = None
            for prop_id in self.prop_refs_of(pset_common_id, "IFCPROPERTYSINGLEVALUE"):
                if self.prop_name(prop_id) != "RebarLength":
                    continue
                value_expr = prop_value_field(self.raw_args[prop_id])
                if value_expr != "$":
                    rebar_length_mm = parse_numeric_measure(value_expr)
                break

            rebar_common_id = obj_psets.get("Pset_ReinforcingBarCommon") or obj_psets.get("Pset_ReinforcingMeshCommon")
            if rebar_common_id is not None:
                for prop_id in self.prop_refs_of(rebar_common_id, "IFCPROPERTYSINGLEVALUE"):
                    if self.prop_name(prop_id) != "BarLength":
                        continue
                    value_expr = prop_value_field(self.raw_args[prop_id])
                    if value_expr != "$":
                        if self._upsert_single_value_prop(pset_common_id, "RebarLength", value_expr):
                            length_filled += 1
                        if rebar_length_mm is None:
                            rebar_length_mm = parse_numeric_measure(value_expr)
                    break

            ds = decoded_strings(self.raw_args.get(bar_id, ""))
            diameter_mm = parse_rebar_diameter_mm(*(ds[1:4]))
            qto_id = obj_psets.get("Qto_BaseQuantities")
            wpm: float | None = None
            if qto_id is not None:
                for prop_id in self.prop_refs_of(qto_id, "IFCPROPERTYSINGLEVALUE"):
                    if self.prop_name(prop_id) != "RebarWeightPerMeter":
                        continue
                    wpm = parse_numeric_measure(prop_value_field(self.raw_args[prop_id]))
                    break

            if diameter_mm is not None:
                diameter_expr = f"IFCLENGTHMEASURE({format_float(diameter_mm, 3)})"
                if self._upsert_single_value_prop(pset_common_id, "RebarDiameter", diameter_expr):
                    diameter_filled += 1

                if qto_id is None:
                    guid = self._make_guid(self.max_id * 1000 + bar_id)
                    qto_id = self.add(
                        "IFCPROPERTYSET",
                        f"'{guid}',#{owner_eid},'Qto_BaseQuantities',$,()",
                    )
                    rel_guid = self._make_guid(self.max_id * 1000 + bar_id + 1)
                    self.add(
                        "IFCRELDEFINESBYPROPERTIES",
                        f"'{rel_guid}',#{owner_eid},$,$,(#{bar_id}),#{qto_id}",
                    )
                    psets_by_object.setdefault(bar_id, {})["Qto_BaseQuantities"] = qto_id
                    qto_created += 1

                if wpm is None:
                    wpm = rebar_weight_per_meter_kg(diameter_mm)
                    wpm_expr = f"IFCMASSPERLENGTHMEASURE({format_float(wpm, 3)})"
                    if self._upsert_single_value_prop(qto_id, "RebarWeightPerMeter", wpm_expr):
                        wpm_filled += 1

            if qto_id is not None and rebar_length_mm is not None and wpm is not None:
                total_weight = (rebar_length_mm / 1000.0) * wpm
                weight_expr = f"IFCMASSMEASURE({format_float(total_weight, 3)})"
                if self._upsert_single_value_prop(qto_id, "RebarWeight", weight_expr):
                    weight_filled += 1

        unit_stats = self.ensure_mass_unit_assigned() if weight_filled else {
            "mass_unit_created": 0,
            "unit_assignments_updated": 0,
        }
        self._pset_rel_cache = None
        return {
            "rebar_length_filled": length_filled,
            "rebar_diameter_filled": diameter_filled,
            "rebar_weight_per_meter_filled": wpm_filled,
            "rebar_weight_filled": weight_filled,
            "qto_base_quantities_created": qto_created,
            **unit_stats,
        }

    def normalize_pset_common(self) -> dict[str, int]:
        pset_related = self._pset_related_objects()

        obj_props: dict[int, dict[str, int]] = defaultdict(dict)
        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            for ref in self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE"):
                pn = self.prop_name(ref)
                if pn in ALLOWED_PROPS["Pset_Common"]:
                    for obj in pset_related.get(pset_id, []):
                        obj_props[obj].setdefault(pn, ref)

        added = reused = updated = 0
        for pset_id in list(self._by_type.get("IFCPROPERTYSET", [])):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "Pset_Common":
                continue

            existing = {self.prop_name(r): r for r in self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")}
            related  = pset_related.get(pset_id, [])
            fallback: dict[str, int] = {}
            for obj in related:
                for pn, pid in obj_props[obj].items():
                    fallback.setdefault(pn, pid)

            ordered: list[int] = []
            for pn in PSET_COMMON_ORDER:
                if pn in existing:
                    ordered.append(existing[pn])
                elif pn in fallback:
                    ordered.append(fallback[pn]); reused += 1
                elif pn in PSET_COMMON_FORCE_BLANK:
                    ordered.append(self.add("IFCPROPERTYSINGLEVALUE", f"'{pn}',$,$,$"))
                    added += 1

            orig = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            if tuple(ordered) != tuple(orig):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], ordered))

        return {"pset_common_updated": updated, "props_reused": reused, "props_added_blank": added}

    def fill_object_type(self) -> dict[str, int]:
        obj_type: dict[int, str] = {}
        for eid in self._element_eids:
            if eid in self.deleted:
                continue
            ds = decoded_strings(self.raw_args.get(eid, ""))
            if len(ds) >= 3 and ds[2]:
                obj_type[eid] = ds[2]
            elif len(ds) >= 2 and ds[1]:
                obj_type[eid] = ds[1]

        pset_related = self._pset_related_objects()
        added = filled_existing = updated = 0

        for pset_id in list(self._by_type.get("IFCPROPERTYSET", [])):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "General Attributes":
                continue

            prop_refs   = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            prop_by_name = {self.prop_name(r): r for r in prop_refs}
            related_ot  = next(
                (obj_type[o] for o in pset_related.get(pset_id, []) if o in obj_type), ""
            )

            if "ObjectType" in prop_by_name:
                pid = prop_by_name["ObjectType"]
                if is_empty_value(self.raw_args.get(pid, "")) and related_ot:
                    self.modify(pid, set_value_field(
                        self.raw_args[pid],
                        f"IFCTEXT('{encode_ifc(related_ot)}')"
                    ))
                    filled_existing += 1
            elif related_ot:
                new_id = self.add("IFCPROPERTYSINGLEVALUE",
                    f"'ObjectType',$,IFCTEXT('{encode_ifc(related_ot)}'),$")
                prop_by_name["ObjectType"] = new_id
                added += 1

            ordered = [prop_by_name[n] for n in GENERAL_ATTRS_ORDER if n in prop_by_name]
            if tuple(ordered) != tuple(prop_refs):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], ordered))

        return {"objecttype_added": added, "objecttype_filled": filled_existing,
                "general_attr_psets_updated": updated}

    def fill_product_name(self) -> dict[str, int]:
        elem_name: dict[int, str] = {}
        for eid in self._element_eids:
            if eid in self.deleted:
                continue
            ds = decoded_strings(self.raw_args.get(eid, ""))
            if len(ds) >= 2 and ds[1]:
                elem_name[eid] = ds[1]

        pset_related = self._pset_related_objects()
        added = updated = 0

        for pset_id in list(self._by_type.get("IFCPROPERTYSET", [])):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "Manufacturer Information Properties":
                continue

            prop_refs = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            existing  = {self.prop_name(r) for r in prop_refs}
            if "ProductName" in existing:
                continue

            product_name = next(
                (elem_name[o] for o in pset_related.get(pset_id, []) if o in elem_name), None
            )
            if not product_name:
                continue

            new_id = self.add("IFCPROPERTYSINGLEVALUE",
                f"'ProductName',$,IFCTEXT('{encode_ifc(product_name)}'),$")
            prop_refs.append(new_id)
            self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], prop_refs))
            added += 1; updated += 1

        return {"product_name_added": added, "mfr_psets_updated": updated}

    def apply_catalog(self) -> dict[str, int]:
        elem_name: dict[int, str] = {}
        for eid in self._element_eids:
            if eid in self.deleted:
                continue
            ds = decoded_strings(self.raw_args.get(eid, ""))
            if len(ds) >= 2 and ds[1]:
                elem_name[eid] = ds[1]

        pset_related = self._pset_related_objects()
        updated = matched_objs = 0

        for pset_id in list(self._by_type.get("IFCPROPERTYSET", [])):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "Manufacturer Information Properties":
                continue

            related   = pset_related.get(pset_id, [])
            catalog_k = next((
                elem_name[o] for o in related
                if elem_name.get(o) in CATALOG
            ), None)
            if catalog_k is None:
                continue

            cat = CATALOG[catalog_k]
            matched_objs += len(related)

            prop_refs    = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            prop_by_name = {self.prop_name(r): r for r in prop_refs}
            ordered: list[int] = []

            for pn in MANUFACTURER_ORDER:
                val = cat.get(pn, "")
                if pn in prop_by_name:
                    pid = prop_by_name[pn]
                    self.modify(pid, set_value_field(
                        self.raw_args[pid],
                        f"IFCTEXT('{encode_ifc(val)}')"
                    ))
                    ordered.append(pid)
                else:
                    ordered.append(self.add("IFCPROPERTYSINGLEVALUE",
                        f"'{pn}',$,IFCTEXT('{encode_ifc(val)}'),$"))

            self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], ordered))
            updated += 1

        return {"catalog_psets_updated": updated, "catalog_matched_objects": matched_objs}

    def fill_boolean_false(self) -> dict[str, int]:
        filled = 0
        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "Pset_Common":
                continue
            for ref in self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE"):
                if ref in self.deleted:
                    continue
                pn = self.prop_name(ref)
                if pn in BOOLEAN_FALSE_PROPS and is_empty_value(self.raw_args.get(ref, "")):
                    self.modify(ref, set_value_field(self.raw_args[ref], "IFCBOOLEAN(.F.)"))
                    filled += 1
        return {"boolean_false_filled": filled}

    def remove_empty_properties(self) -> dict[str, int]:
        removed = entities_deleted = updated = 0
        allowed_visible = self.visible_psets if self.visible_psets is not None else VISIBLE_PSETS
        allowed_groups = set(allowed_visible) | set(INTERNAL_PSETS)
        preserve_empty_props: dict[str, set[str]] = {
            "Pset_Common": {"RebarLength", "RebarDiameter"},
            "Qto_BaseQuantities": {"RebarWeight", "RebarWeightPerMeter"},
            "IfcSpatialContainer": {"Assembly", "Level"},
        }

        for pset_id in self._by_type.get("IFCPROPERTYSET", []):
            if pset_id in self.deleted:
                continue
            pset_name = self.pset_name(pset_id)
            if pset_name not in allowed_groups:
                continue
            orig = self.prop_refs_of(pset_id, "IFCPROPERTYSINGLEVALUE")
            preserve = preserve_empty_props.get(pset_name, set())
            kept = [
                r
                for r in orig
                if not is_empty_value(self.raw_args.get(r, "")) or self.prop_name(r) in preserve
            ]
            for r in set(orig) - set(kept):
                self.delete(r); entities_deleted += 1
            removed += len(orig) - len(kept)
            if len(kept) != len(orig):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], kept))

        for pset_id in self._by_type.get("IFCELEMENTQUANTITY", []):
            if pset_id in self.deleted:
                continue
            if self.pset_name(pset_id) != "Qto_BaseQuantities":
                continue
            orig = self.prop_refs_of(pset_id, "IFCQUANTITY")
            kept = [r for r in orig if not is_empty_qty(self.raw_args.get(r, ""))]
            for r in set(orig) - set(kept):
                self.delete(r); entities_deleted += 1
            removed += len(orig) - len(kept)
            if len(kept) != len(orig):
                updated += 1
                self.modify(pset_id, rewrite_last_list(self.raw_args[pset_id], kept))

        return {"empty_props_removed": removed, "prop_entities_deleted": entities_deleted,
                "psets_updated": updated}

    def hide_trimble_extra_groups(self) -> dict[str, int]:
        """
        Hide system associations that Trimble exposes as extra parameter groups.

        This keeps geometry entities and our IfcMaterial property set intact, but removes
        the association links that make Trimble show type/layer/system material blocks.
        """
        targets = {
            "IFCRELDEFINESBYTYPE": "type_relations_hidden",
            "IFCPRESENTATIONLAYERASSIGNMENT": "presentation_layers_hidden",
            "IFCRELASSOCIATESMATERIAL": "material_associations_hidden",
        }
        counts = {label: 0 for label in targets.values()}
        for typ, label in targets.items():
            for eid in self._by_type.get(typ, []):
                if eid in self.deleted:
                    continue
                self.delete(eid)
                counts[label] += 1
        return counts

    def validate(self) -> list[str]:
        results: list[str] = []

        n = sum(1 for e in self._by_type.get("IFCGROUP", []) if e not in self.deleted)
        results.append(f"{'OK' if n == 0 else 'FAIL'}  IFCGROUP remaining: {n}")

        n = sum(1 for e in self._by_type.get("IFCRELASSIGNSTOGROUP", []) if e not in self.deleted)
        results.append(f"{'OK' if n == 0 else 'FAIL'}  IFCRELASSIGNSTOGROUP remaining: {n}")

        seen_storeys: set[int] = set()
        dups = 0
        containment_count = 0
        for eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if eid in self.deleted:
                continue
            containment_count += 1
            storey = (self.refs_by.get(eid) or [0])[-1]
            if storey in seen_storeys:
                dups += 1
            seen_storeys.add(storey)
        results.append(
            f"{'OK' if dups == 0 else 'FAIL'}  Duplicate containment relations: {dups}  "
            f"(total: {containment_count})"
        )

        excluded_in_containment = 0
        for eid in self._by_type.get("IFCRELCONTAINEDINSPATIALSTRUCTURE", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            for obj in refs[1:-1]:
                if self.types.get(obj) in TREE_EXCLUDED_PRODUCT_TYPES:
                    excluded_in_containment += 1
        results.append(
            f"{'OK' if excluded_in_containment == 0 else 'FAIL'}  "
            f"Tree-excluded products in containment: {excluded_in_containment}"
        )

        visible: set[str] = set()
        for eid in self._by_type.get("IFCRELDEFINESBYPROPERTIES", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            if not refs:
                continue
            ds = decoded_strings(self.raw_args.get(refs[-1], ""))
            if len(ds) >= 2:
                visible.add(ds[1])
        unexpected = visible - VISIBLE_PSETS
        results.append(
            f"{'OK' if not unexpected else 'FAIL'}  "
            f"Visible psets: {sorted(visible)}  "
            f"unexpected: {sorted(unexpected) if unexpected else 'none'}"
        )

        hidden_internal = not (visible & INTERNAL_PSETS)
        results.append(
            f"{'OK' if hidden_internal else 'FAIL'}  "
            f"Internal psets visible: {sorted(visible & INTERNAL_PSETS) if visible & INTERNAL_PSETS else 'none'}"
        )

        bad_names = 0
        for eid in self._by_type.get("IFCREINFORCINGBAR", []):
            if eid in self.deleted:
                continue
            if "Не верны данные ввода" in decoded_strings(self.raw_args.get(eid, "")):
                bad_names += 1
            elif "Не верны данные ввода" in decode_ifc(self.raw_args.get(eid, "")):
                bad_names += 1
        results.append(f"{'OK' if bad_names == 0 else 'FAIL'}  Bad rebar names: {bad_names}")

        child_to_parents: dict[int, set[int]] = defaultdict(set)
        assembly_count = 0
        for eid in self._by_type.get("IFCELEMENTASSEMBLY", []):
            if eid not in self.deleted:
                assembly_count += 1
        for eid in self._by_type.get("IFCRELAGGREGATES", []):
            if eid in self.deleted:
                continue
            refs = self.refs_by.get(eid, [])
            if len(refs) < 3:
                continue
            parent = refs[1]
            for child in refs[2:]:
                if self.types.get(child) in TREE_EXCLUDED_PRODUCT_TYPES:
                    continue
                child_to_parents[child].add(parent)
        duplicated_children = sum(1 for parents in child_to_parents.values() if len(parents) > 1)
        results.append(
            f"{'OK' if duplicated_children == 0 else 'FAIL'}  "
            f"Aggregate children with multiple parents: {duplicated_children}"
        )
        results.append(f"INFO  IFCELEMENTASSEMBLY remaining: {assembly_count}")

        for typ, label in (
            ("IFCRELDEFINESBYTYPE", "type relations"),
            ("IFCPRESENTATIONLAYERASSIGNMENT", "presentation layers"),
            ("IFCRELASSOCIATESMATERIAL", "material associations"),
        ):
            n = sum(1 for e in self._by_type.get(typ, []) if e not in self.deleted)
            results.append(f"{'OK' if n == 0 else 'WARN'}  Trimble extra {label}: {n}")

        end_markers = sum(1 for line in self.lines if line.strip() == "END-ISO-10303-21;")
        results.append(f"{'OK' if end_markers == 1 else 'FAIL'}  END-ISO-10303-21 markers: {end_markers}")

        renamed_project = False
        for eid in self._by_type.get("IFCPROJECT", []):
            if eid not in self.deleted:
                ds = decoded_strings(self.raw_args.get(eid, ""))
                if len(ds) >= 2 and ds[1] == "Reconstruction of the former warehouse":
                    renamed_project = True
        results.append(f"{'OK' if renamed_project else 'WARN'}  IFCPROJECT renamed")

        return results

    def write(self, output: Path) -> None:
        skip_orig: set[int] = {
            self.line_idx[eid] for eid in self.deleted if eid in self.line_idx
        }
        skip_new: set[int] = {
            self.new_line_idx[eid] for eid in self.deleted if eid in self.new_line_idx
        }
        new_lines_out = [
            line for i, line in enumerate(self.new_lines) if i not in skip_new
        ]

        endsec_pos = -1
        for i in range(len(self.lines) - 1, -1, -1):
            if i not in skip_orig and self.lines[i].strip() == "ENDSEC;":
                endsec_pos = i
                break

        with output.open("w", encoding="utf-8", newline="") as f:
            for i, line in enumerate(self.lines):
                if i in skip_orig:
                    continue
                if i == endsec_pos and new_lines_out:
                    f.writelines(new_lines_out)
                f.write(line)


def main() -> None:
    parser = argparse.ArgumentParser(description="IFC post-processing pipeline.")
    parser.add_argument("source", type=Path, help="Source IFC file")
    parser.add_argument("output", type=Path, help="Output IFC file")
    parser.add_argument(
        "--destructive-trimble-cleanup",
        action="store_true",
        help="Also run step [12.5]: PERMANENTLY delete all IFCRELDEFINESBYTYPE, "
        "IFCRELASSOCIATESMATERIAL and IFCPRESENTATIONLAYERASSIGNMENT relations "
        "(Trimble extra-group cleanup). Off by default because it destroys data.",
    )
    a = parser.parse_args()

    source = a.source.resolve()
    output = a.output.resolve()
    if source == output:
        raise SystemExit("Output path must differ from source.")

    print(f"Reading: {source.name}  ({source.stat().st_size / 1_048_576:.1f} MB)")
    proc = IfcProcessor(source)
    print(f"Parsed {len(proc.types):,} entities.  Max ID: #{proc.max_id:,}\n")

    steps = [
        ("[1/11] Remove IFCGROUP / IFCRELASSIGNSTOGROUP",   proc.remove_groups),
        ("[2/11] Reassign elements to correct storeys",      proc.reassign_storeys),
        ("[3/11] Rename spatial elements",                   proc.rename_spatial),
        ("[4/11] Remove relations to non-allowed psets",     proc.filter_pset_relations),
        ("[5/11] Filter properties inside allowed psets",    proc.filter_pset_properties),
        ("[5.5] Create assemblies from Assembly param",      proc.create_assemblies),
        ("[5.6] Fix invalid input names",                    proc.fix_invalid_input_names),
        ("[5.7] Remove duplicate Revit assemblies",          proc.remove_duplicate_assemblies),
        ("[5.75] Remove assembly children from storeys",     proc.remove_assembly_children_from_storey_containment),
        ("[5.76] Resolve duplicate aggregate parents",       proc.remove_duplicate_aggregate_parents),
        ("[5.8] Hide internal helper psets",                 proc.hide_internal_psets),
        ("[6/12] Normalize rebar-specific values",           proc.normalize_reinforcing_bar_properties),
        ("[7/12] Normalize Pset_Common",                     proc.normalize_pset_common),
        ("[8/12] Fill General Attributes.ObjectType",        proc.fill_object_type),
        ("[9/12] Fill Manufacturer Info.ProductName",        proc.fill_product_name),
        ("[10/12] Apply manufacturer catalog",               proc.apply_catalog),
        ("[11/12] Fill FALSE for boolean props",             proc.fill_boolean_false),
        ("[12/12] Remove empty property values",             proc.remove_empty_properties),
    ]
    if a.destructive_trimble_cleanup:
        steps.append(("[12.5] DESTRUCTIVE Trimble cleanup (type/layer/material relations)", proc.hide_trimble_extra_groups))
    else:
        print("  [12.5] Destructive Trimble cleanup: SKIPPED (enable with --destructive-trimble-cleanup)")

    for label, fn in steps:
        t = time.perf_counter()
        result = fn()
        dt = time.perf_counter() - t
        print(f"  {label}  [{dt:.1f}s]")
        for k, v in result.items():
            print(f"      {k}: {v:,}")

    print("\n-- Validation --")
    for line in proc.validate():
        print(" ", line)

    print(f"\nWriting: {output.name}")
    t = time.perf_counter()
    proc.write(output)
    print(f"  Written in {time.perf_counter()-t:.1f}s  ({output.stat().st_size / 1_048_576:.1f} MB)")


if __name__ == "__main__":
    main()
