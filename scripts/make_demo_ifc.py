"""Generate a small, fully synthetic IFC4 demo model for distribution.

The demo ships inside the portable build (assets/demo/) so pilot users can try
the full workflow - viewer, pipeline, Excel round-trip - without any client
data. Deterministic output: GlobalIds derive from uuid5 over a fixed
namespace, so re-running the script produces an identical file.

Usage:
    python scripts/make_demo_ifc.py [output.ifc]
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

_GUID_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
_GUID_NAMESPACE = uuid.UUID("2f3e6f6e-9a54-4c1a-8e15-1d0a5f7b0c11")


def _compress_guid(value: uuid.UUID) -> str:
    n = value.int
    digits = []
    for _ in range(21):
        digits.append(_GUID_ALPHABET[n & 63])
        n >>= 6
    digits.append(_GUID_ALPHABET[n])
    return "".join(reversed(digits))


def _guid(key: str) -> str:
    return _compress_guid(uuid.uuid5(_GUID_NAMESPACE, key))


class _Builder:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self._next = 1

    def add(self, typ: str, args: str) -> int:
        eid = self._next
        self._next += 1
        self.lines.append(f"#{eid}={typ}({args});")
        return eid


def build_demo() -> str:
    b = _Builder()

    # Units (mm) + representation contexts, same shape as the viewer fixtures.
    origin = b.add("IFCCARTESIANPOINT", "(0.,0.,0.)")
    axis_z = b.add("IFCDIRECTION", "(0.,0.,1.)")
    axis_x = b.add("IFCDIRECTION", "(1.,0.,0.)")
    world = b.add("IFCAXIS2PLACEMENT3D", f"#{origin},#{axis_z},#{axis_x}")
    ctx = b.add("IFCGEOMETRICREPRESENTATIONCONTEXT", f"$,'Model',3,1.E-05,#{world},$")
    body = b.add(
        "IFCGEOMETRICREPRESENTATIONSUBCONTEXT",
        f"'Body','Model',*,*,*,*,#{ctx},$,.MODEL_VIEW.,$",
    )
    mm = b.add("IFCSIUNIT", "*,.LENGTHUNIT.,.MILLI.,.METRE.")
    m2 = b.add("IFCSIUNIT", "*,.AREAUNIT.,$,.SQUARE_METRE.")
    m3 = b.add("IFCSIUNIT", "*,.VOLUMEUNIT.,$,.CUBIC_METRE.")
    units = b.add("IFCUNITASSIGNMENT", f"(#{m2},#{m3},#{mm})")

    project = b.add(
        "IFCPROJECT",
        f"'{_guid('project')}',$,'Demo Project',$,$,$,$,(#{ctx}),#{units}",
    )
    site = b.add("IFCSITE", f"'{_guid('site')}',$,'Demo Site',$,$,$,$,$,$,$,$,$,$,$")
    building = b.add("IFCBUILDING", f"'{_guid('building')}',$,'Demo Building',$,$,$,$,$,$,$,$,$")
    storeys: list[int] = []
    for idx, name in enumerate(("Level 1", "Level 2")):
        storeys.append(
            b.add(
                "IFCBUILDINGSTOREY",
                f"'{_guid(f'storey{idx}')}',$,'{name}',$,$,$,$,$,$,{idx * 3200.0}",
            )
        )
    b.add("IFCRELAGGREGATES", f"'{_guid('agg-prj')}',$,$,$,#{project},(#{site})")
    b.add("IFCRELAGGREGATES", f"'{_guid('agg-site')}',$,$,$,#{site},(#{building})")
    storeys_list = ",".join(f"#{s}" for s in storeys)
    b.add("IFCRELAGGREGATES", f"'{_guid('agg-bld')}',$,$,$,#{building},({storeys_list})")

    def placement(x: float, y: float, z: float) -> int:
        point = b.add("IFCCARTESIANPOINT", f"({x},{y},{z})")
        axis = b.add("IFCAXIS2PLACEMENT3D", f"#{point},#{axis_z},#{axis_x}")
        return b.add("IFCLOCALPLACEMENT", f"$,#{axis}")

    def box_shape(width: float, depth: float, height: float) -> int:
        profile = b.add("IFCRECTANGLEPROFILEDEF", f".AREA.,$,$,{width},{depth}")
        solid = b.add("IFCEXTRUDEDAREASOLID", f"#{profile},#{world},#{axis_z},{height}")
        rep = b.add("IFCSHAPEREPRESENTATION", f"#{body},'Body','SweptSolid',(#{solid})")
        return b.add("IFCPRODUCTDEFINITIONSHAPE", f"$,$,(#{rep})")

    def pset(entity: int, key: str, pset_name: str, props: dict[str, str]) -> None:
        prop_ids = [
            b.add("IFCPROPERTYSINGLEVALUE", f"'{name}',$,{value},$")
            for name, value in props.items()
        ]
        props_list = ",".join(f"#{p}" for p in prop_ids)
        pset_id = b.add("IFCPROPERTYSET", f"'{_guid(key + pset_name)}',$,'{pset_name}',$,({props_list})")
        b.add("IFCRELDEFINESBYPROPERTIES", f"'{_guid(key + pset_name + 'rel')}',$,$,$,(#{entity}),#{pset_id}")

    for level, (storey, z, level_name) in enumerate(
        [(storeys[0], 0.0, "Level 1"), (storeys[1], 3200.0, "Level 2")]
    ):
        contained: list[int] = []

        key = f"slab{level}"
        slab = b.add(
            "IFCSLAB",
            f"'{_guid(key)}',$,'Floor Slab {level_name}',$,$,#{placement(4000.0, 2500.0, z)},#{box_shape(8000.0, 5000.0, 200.0)},$,.FLOOR.",
        )
        contained.append(slab)
        pset(slab, key, "Pset_Common", {"IsExternal": "IFCBOOLEAN(.F.)", "LoadBearing": "IFCBOOLEAN(.T.)"})
        pset(slab, key, "General Attributes", {"Level": f"IFCTEXT('{level_name}')"})

        wall_specs = [
            ("North", 4000.0, 4900.0, 8000.0, 200.0),
            ("South", 4000.0, 100.0, 8000.0, 200.0),
            ("West", 100.0, 2500.0, 200.0, 4600.0),
            ("East", 7900.0, 2500.0, 200.0, 4600.0),
        ]
        for wall_name, cx, cy, width, depth in wall_specs:
            key = f"wall{level}{wall_name}"
            wall = b.add(
                "IFCWALL",
                f"'{_guid(key)}',$,'Wall {wall_name} {level_name}',$,$,#{placement(cx, cy, z + 200.0)},#{box_shape(width, depth, 3000.0)},$,.SOLIDWALL.",
            )
            contained.append(wall)
            pset(wall, key, "Pset_Common", {"IsExternal": "IFCBOOLEAN(.T.)", "LoadBearing": "IFCBOOLEAN(.T.)"})
            pset(wall, key, "General Attributes", {"Level": f"IFCTEXT('{level_name}')"})

        for col_idx, (cx, cy) in enumerate([(2000.0, 1500.0), (6000.0, 1500.0), (2000.0, 3500.0), (6000.0, 3500.0)]):
            key = f"col{level}{col_idx}"
            column = b.add(
                "IFCCOLUMN",
                f"'{_guid(key)}',$,'Column C{col_idx + 1} {level_name}',$,$,#{placement(cx, cy, z + 200.0)},#{box_shape(300.0, 300.0, 3000.0)},$,.COLUMN.",
            )
            contained.append(column)
            pset(column, key, "Pset_Common", {"IsExternal": "IFCBOOLEAN(.F.)", "LoadBearing": "IFCBOOLEAN(.T.)"})
            pset(column, key, "General Attributes", {"Level": f"IFCTEXT('{level_name}')"})

        key = f"beam{level}"
        beam = b.add(
            "IFCBEAM",
            f"'{_guid(key)}',$,'Beam B1 {level_name}',$,$,#{placement(4000.0, 2500.0, z + 2900.0)},#{box_shape(6000.0, 300.0, 300.0)},$,.BEAM.",
        )
        contained.append(beam)
        pset(beam, key, "Pset_Common", {"IsExternal": "IFCBOOLEAN(.F.)", "LoadBearing": "IFCBOOLEAN(.T.)"})
        pset(beam, key, "General Attributes", {"Level": f"IFCTEXT('{level_name}')"})

        contained_list = ",".join(f"#{e}" for e in contained)
        b.add(
            "IFCRELCONTAINEDINSPATIALSTRUCTURE",
            f"'{_guid(f'cont{level}')}',$,$,$,({contained_list}),#{storey}",
        )

    header = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');",
        "FILE_NAME('demo_building.ifc','2026-07-17T00:00:00',('REVIT-IFC Processor'),('Synthetic demo'),'','','');",
        "FILE_SCHEMA(('IFC4'));",
        "ENDSEC;",
        "DATA;",
    ]
    footer = ["ENDSEC;", "END-ISO-10303-21;", ""]
    return "\n".join(header + b.lines + footer)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "assets" / "demo" / "demo_building.ifc"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_demo(), encoding="utf-8", newline="\n")
    print(f"Demo IFC written: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
