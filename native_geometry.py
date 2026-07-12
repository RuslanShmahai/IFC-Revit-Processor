from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import ifcopenshell
import ifcopenshell.geom as geom


@dataclass(slots=True)
class PreviewMesh:
    entity_id: int
    entity_type: str
    label: str
    verts: tuple[float, ...]
    faces: tuple[int, ...]


def make_geom_settings() -> geom.settings:
    settings = geom.settings()
    for name, value in (
        ("use-world-coords", True),
        ("disable-opening-subtractions", True),
        ("convert-back-units", True),
        ("apply-default-materials", True),
        ("disable-boolean-result", True),
        ("no-normals", True),
        ("unify-shapes", False),
    ):
        try:
            settings.set(name, value)
        except Exception:
            continue
    return settings


def _preview_label(product) -> str:
    try:
        name = getattr(product, "Name", None)
        if name:
            return str(name)
    except Exception:
        pass
    try:
        return f"#{int(product.id())}"
    except Exception:
        return "#?"


def _has_representation(product) -> bool:
    try:
        return bool(getattr(product, "Representation", None))
    except Exception:
        return False


def _preview_products(model, focus_entity_id: int | None = None, limit: int = 80) -> list[object]:
    if focus_entity_id is not None:
        try:
            product = model.by_id(int(focus_entity_id))
        except Exception:
            product = None
        if product is not None and _has_representation(product):
            return [product]

    products: list[object] = []
    for product in model.by_type("IfcProduct"):
        if not _has_representation(product):
            continue
        products.append(product)
        if len(products) >= limit:
            break
    return products


def _mesh_from_shape(product, shape) -> PreviewMesh | None:
    geometry = getattr(shape, "geometry", None)
    if geometry is None:
        return None
    verts = getattr(geometry, "verts", None)
    faces = getattr(geometry, "faces", None)
    if not verts or not faces:
        return None
    return PreviewMesh(
        entity_id=int(product.id()),
        entity_type=str(product.is_a()),
        label=_preview_label(product),
        verts=tuple(float(v) for v in verts),
        faces=tuple(int(v) for v in faces),
    )


def extract_preview_meshes(source: Path, *, focus_entity_id: int | None = None, limit: int = 80) -> list[PreviewMesh]:
    model = ifcopenshell.open(str(source))
    settings = make_geom_settings()
    meshes: list[PreviewMesh] = []
    for product in _preview_products(model, focus_entity_id=focus_entity_id, limit=limit):
        try:
            shape = geom.create_shape(settings, product)
        except Exception:
            continue
        mesh = _mesh_from_shape(product, shape)
        if mesh is None:
            continue
        meshes.append(mesh)
        if focus_entity_id is not None:
            break
    return meshes
