"""Streaming, full-model IFC geometry extraction for the native viewer.

Unlike native_geometry.py's extract_preview_meshes() (one ifcopenshell.geom.create_shape()
call per element, in a plain Python loop, capped at a small element count for the
"focus on one entity" preview case), this module uses ifcopenshell.geom.iterator -
IfcOpenShell's built-in multithreaded C++ iterator - to extract geometry for an
entire model, grouped by IFC type for merged per-type rendering (see
docs/DECISIONS.md #14 for the throughput measurement that selected this approach
and the "hybrid-cgal-simple-opencascade" kernel specifically).

Chunks are emitted incrementally via a callback as extraction proceeds, rather than
buffered until the whole model is done, so a consumer (e.g. the native viewer's
Three.js scene) can start rendering before extraction finishes.

Each emitted GeometryChunk's per-group vertex/index arrays are LOCAL to that chunk
(indices start at 0 for that chunk's own vertex array) - a consumer accumulating
chunks into a persistent per-type buffer must track a running vertex-count offset
per group name and add it to incoming indices before appending, exactly like
concat_chunks_into_full_groups() below does for the Python-side round-trip test.

Performance note: geometry.verts/geometry.faces (Python tuples) are NOT used here -
converting millions of tuple elements to Python lists/ints is the dominant cost of
a naive implementation (measured: raw ifcopenshell.geom.iterator extraction takes
~25s on the ~388 MB / 24k-element real validation model, but a first version of
this module that built plain Python lists per element took ~89s - see
docs/DECISIONS.md #14). Instead this module reads geometry.verts_buffer/
geometry.faces_buffer (raw bytes: float64 and uint32 respectively, confirmed by
inspection) directly into numpy arrays with np.frombuffer (zero-copy), and
accumulates per-group data as a list of small numpy arrays (O(1) append) that is
concatenated once per chunk flush - not per element - to avoid O(n^2) numpy
re-allocation from repeated np.concatenate calls.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import ifcopenshell
import ifcopenshell.geom as geom
import numpy as np

CHUNK_MAGIC = b"IFCG"
CHUNK_FORMAT_VERSION = 1

GEOMETRY_LIBRARY = "hybrid-cgal-simple-opencascade"
EXCLUDE_TYPES = ["IfcSpace", "IfcOpeningElement"]
DEFAULT_ELEMENTS_PER_CHUNK = 500

_EMPTY_F32 = np.empty(0, dtype=np.float32)
_EMPTY_U32 = np.empty(0, dtype=np.uint32)


@dataclass(slots=True)
class EntityRange:
    """Maps a contiguous slice of a group's index buffer back to the IFC entity
    it came from, so a raycast hit (triangle index within the merged mesh) can be
    resolved to an entity_id for selection."""

    entity_id: int
    index_start: int
    index_count: int


@dataclass(slots=True)
class GeometryGroup:
    """Vertex/index buffers for one IFC type, local to a single chunk (see module
    docstring - indices are 0-based against this group's own verts). verts is a
    flat float32 array (x, y, z, x, y, z, ...); indices is a flat uint32 array of
    triangle vertex indices."""

    type_name: str
    verts: np.ndarray = field(default_factory=lambda: _EMPTY_F32)
    indices: np.ndarray = field(default_factory=lambda: _EMPTY_U32)
    entity_ranges: list[EntityRange] = field(default_factory=list)

    @property
    def vertex_count(self) -> int:
        return int(self.verts.size // 3)

    @property
    def index_count(self) -> int:
        return int(self.indices.size)


@dataclass(slots=True)
class GeometryChunk:
    groups: dict[str, GeometryGroup]
    elements_in_chunk: int
    elements_processed_total: int
    is_final: bool


class _GroupAccumulator:
    """Mutable, append-only accumulator for one IFC type within a single chunk.
    Holds lists of small numpy sub-arrays (one per element) so appending during
    the extraction loop is O(1); converted to a final GeometryGroup (one
    np.concatenate per buffer) only when the chunk is flushed."""

    __slots__ = ("type_name", "vert_parts", "index_parts", "entity_ranges", "vertex_count", "index_count")

    def __init__(self, type_name: str) -> None:
        self.type_name = type_name
        self.vert_parts: list[np.ndarray] = []
        self.index_parts: list[np.ndarray] = []
        self.entity_ranges: list[EntityRange] = []
        self.vertex_count = 0
        self.index_count = 0

    def add_element(self, entity_id: int, verts_f32: np.ndarray, faces_u32: np.ndarray) -> None:
        rebased = faces_u32 + np.uint32(self.vertex_count)
        self.vert_parts.append(verts_f32)
        self.index_parts.append(rebased)
        self.entity_ranges.append(
            EntityRange(entity_id=entity_id, index_start=self.index_count, index_count=int(faces_u32.size))
        )
        self.vertex_count += int(verts_f32.size // 3)
        self.index_count += int(faces_u32.size)

    def to_group(self) -> GeometryGroup:
        verts = np.concatenate(self.vert_parts) if self.vert_parts else _EMPTY_F32
        indices = np.concatenate(self.index_parts) if self.index_parts else _EMPTY_U32
        return GeometryGroup(
            type_name=self.type_name,
            verts=verts,
            indices=indices,
            entity_ranges=self.entity_ranges,
        )


def make_settings() -> "geom.settings":
    settings = geom.settings()
    for name, value in (
        ("use-world-coords", True),
        ("weld-vertices", True),
        ("disable-opening-subtractions", True),
        ("apply-default-materials", True),
        ("convert-back-units", True),
    ):
        try:
            settings.set(name, value)
        except Exception:  # noqa: BLE001 - defensive, some settings may not exist across versions
            continue
    return settings


def stream_geometry(
    source: Path,
    *,
    on_chunk: Callable[[GeometryChunk], None],
    num_threads: int | None = None,
    elements_per_chunk: int = DEFAULT_ELEMENTS_PER_CHUNK,
    settings: "geom.settings | None" = None,
) -> int:
    """Extract full-model geometry grouped by IFC type, calling on_chunk
    incrementally. Returns the total number of elements with tessellated
    geometry that were processed.

    Do not pass num_threads > 1 together with cache-shapes=True on the settings
    object - confirmed to segfault (see docs/DECISIONS.md #14). This function's
    own make_settings() never sets cache-shapes, but a caller-supplied settings
    object must respect the same rule.
    """
    threads = num_threads or os.cpu_count() or 4
    active_settings = settings or make_settings()

    it = geom.iterator(
        active_settings,
        str(source),
        threads,
        exclude=EXCLUDE_TYPES,
        geometry_library=GEOMETRY_LIBRARY,
    )
    ok = it.initialize()
    if not ok:
        return 0

    pending: dict[str, _GroupAccumulator] = {}
    total_processed = 0
    since_last_chunk = 0

    def flush(*, final: bool) -> None:
        nonlocal pending, since_last_chunk
        if not pending and not final:
            return
        chunk = GeometryChunk(
            groups={name: acc.to_group() for name, acc in pending.items()},
            elements_in_chunk=since_last_chunk,
            elements_processed_total=total_processed,
            is_final=final,
        )
        on_chunk(chunk)
        pending = {}
        since_last_chunk = 0

    while True:
        try:
            elem = it.get()
        except Exception:  # noqa: BLE001 - a single element failing to tessellate should not abort the run
            elem = None

        if elem is not None:
            geometry = getattr(elem, "geometry", None)
            entity_id = getattr(elem, "id", None)
            type_name = str(getattr(elem, "type", None) or "UNKNOWN").upper()
            if geometry is not None and entity_id is not None:
                verts_buffer = getattr(geometry, "verts_buffer", None)
                faces_buffer = getattr(geometry, "faces_buffer", None)
                if verts_buffer and faces_buffer:
                    verts_f32 = np.frombuffer(verts_buffer, dtype=np.float64).astype(np.float32)
                    faces_u32 = np.frombuffer(faces_buffer, dtype=np.uint32)
                    if verts_f32.size and faces_u32.size:
                        acc = pending.get(type_name)
                        if acc is None:
                            acc = _GroupAccumulator(type_name)
                            pending[type_name] = acc
                        acc.add_element(int(entity_id), verts_f32, faces_u32)
            total_processed += 1
            since_last_chunk += 1

        if since_last_chunk >= elements_per_chunk:
            flush(final=False)

        if not it.next():
            break

    flush(final=True)
    return total_processed


def concat_chunks_into_full_groups(chunks: list[GeometryChunk]) -> dict[str, GeometryGroup]:
    """Reference re-assembly of a chunk stream into full per-type groups, mirroring
    exactly what a consumer (e.g. the JS side) must do: track a running vertex
    offset per group name and re-base each chunk's local indices/entity_ranges
    onto it before appending. Used to verify stream_geometry()'s output is
    equivalent to a non-chunked extraction; not used by the native viewer itself
    (which accumulates directly into GPU buffers instead of Python arrays)."""
    vert_parts: dict[str, list[np.ndarray]] = {}
    index_parts: dict[str, list[np.ndarray]] = {}
    entity_ranges: dict[str, list[EntityRange]] = {}
    vertex_offsets: dict[str, int] = {}
    index_offsets: dict[str, int] = {}

    for chunk in chunks:
        for type_name, group in chunk.groups.items():
            if type_name not in vert_parts:
                vert_parts[type_name] = []
                index_parts[type_name] = []
                entity_ranges[type_name] = []
                vertex_offsets[type_name] = 0
                index_offsets[type_name] = 0

            offset = vertex_offsets[type_name]
            vert_parts[type_name].append(group.verts)
            index_parts[type_name].append(group.indices + np.uint32(offset) if group.indices.size else group.indices)
            index_offset = index_offsets[type_name]
            for rng in group.entity_ranges:
                entity_ranges[type_name].append(
                    EntityRange(
                        entity_id=rng.entity_id,
                        index_start=index_offset + rng.index_start,
                        index_count=rng.index_count,
                    )
                )
            vertex_offsets[type_name] = offset + group.vertex_count
            index_offsets[type_name] = index_offset + group.index_count

    full: dict[str, GeometryGroup] = {}
    for type_name in vert_parts:
        full[type_name] = GeometryGroup(
            type_name=type_name,
            verts=np.concatenate(vert_parts[type_name]) if vert_parts[type_name] else _EMPTY_F32,
            indices=np.concatenate(index_parts[type_name]) if index_parts[type_name] else _EMPTY_U32,
            entity_ranges=entity_ranges[type_name],
        )
    return full


# --- Binary chunk serialization -------------------------------------------------
#
# Wire format for transferring a GeometryChunk to the native viewer's Three.js
# scene without going through JSON (which does not scale to millions of numbers -
# see docs/DECISIONS.md #14). All integers/floats are little-endian, matching
# JavaScript DataView's default `littleEndian` argument and this project's
# Windows/x86-64 target (see docs/PRD_IFC_Manager.md - no non-x86 deployment target
# exists, so no byte-order conversion is done for portability that isn't needed).
#
# Layout:
#   header:
#     magic            4 bytes   b"IFCG"
#     version           u32
#     is_final           u32   (0 or 1)
#     elements_in_chunk        u32
#     elements_processed_total u32
#     group_count               u32
#   per group (repeated group_count times):
#     type_name_len            u32
#     type_name                 utf-8 bytes, type_name_len bytes
#     vertex_count              u32
#     verts                       float32[vertex_count * 3]
#     index_count               u32
#     indices                    uint32[index_count]
#     entity_range_count        u32
#     entity_ranges               (entity_id u32, index_start u32, index_count u32) x entity_range_count

_HEADER_STRUCT = struct.Struct("<4sIIIII")
_GROUP_HEADER_STRUCT = struct.Struct("<I")
_U32 = struct.Struct("<I")
_ENTITY_RANGE_STRUCT = struct.Struct("<III")


def serialize_chunk(chunk: GeometryChunk) -> bytes:
    parts: list[bytes] = [
        _HEADER_STRUCT.pack(
            CHUNK_MAGIC,
            CHUNK_FORMAT_VERSION,
            1 if chunk.is_final else 0,
            chunk.elements_in_chunk,
            chunk.elements_processed_total,
            len(chunk.groups),
        )
    ]
    for type_name, group in chunk.groups.items():
        name_bytes = type_name.encode("utf-8")
        parts.append(_GROUP_HEADER_STRUCT.pack(len(name_bytes)))
        parts.append(name_bytes)
        parts.append(_U32.pack(group.vertex_count))
        parts.append(np.ascontiguousarray(group.verts, dtype="<f4").tobytes())
        parts.append(_U32.pack(group.index_count))
        parts.append(np.ascontiguousarray(group.indices, dtype="<u4").tobytes())
        parts.append(_U32.pack(len(group.entity_ranges)))
        for rng in group.entity_ranges:
            parts.append(_ENTITY_RANGE_STRUCT.pack(rng.entity_id, rng.index_start, rng.index_count))
    return b"".join(parts)


def deserialize_chunk(data: bytes) -> GeometryChunk:
    offset = 0
    magic, version, is_final, elements_in_chunk, elements_total, group_count = _HEADER_STRUCT.unpack_from(data, offset)
    if magic != CHUNK_MAGIC:
        raise ValueError(f"Bad chunk magic: {magic!r}")
    if version != CHUNK_FORMAT_VERSION:
        raise ValueError(f"Unsupported chunk format version: {version}")
    offset += _HEADER_STRUCT.size

    groups: dict[str, GeometryGroup] = {}
    for _ in range(group_count):
        (name_len,) = _GROUP_HEADER_STRUCT.unpack_from(data, offset)
        offset += _GROUP_HEADER_STRUCT.size
        type_name = data[offset : offset + name_len].decode("utf-8")
        offset += name_len

        (vertex_count,) = _U32.unpack_from(data, offset)
        offset += _U32.size
        verts_byte_len = vertex_count * 3 * 4
        verts = np.frombuffer(data, dtype="<f4", count=vertex_count * 3, offset=offset).copy()
        offset += verts_byte_len

        (index_count,) = _U32.unpack_from(data, offset)
        offset += _U32.size
        indices_byte_len = index_count * 4
        indices = np.frombuffer(data, dtype="<u4", count=index_count, offset=offset).copy()
        offset += indices_byte_len

        (entity_range_count,) = _U32.unpack_from(data, offset)
        offset += _U32.size
        entity_ranges: list[EntityRange] = []
        for _ in range(entity_range_count):
            entity_id, index_start, idx_count = _ENTITY_RANGE_STRUCT.unpack_from(data, offset)
            offset += _ENTITY_RANGE_STRUCT.size
            entity_ranges.append(EntityRange(entity_id=entity_id, index_start=index_start, index_count=idx_count))

        groups[type_name] = GeometryGroup(
            type_name=type_name,
            verts=verts,
            indices=indices,
            entity_ranges=entity_ranges,
        )

    return GeometryChunk(
        groups=groups,
        elements_in_chunk=elements_in_chunk,
        elements_processed_total=elements_total,
        is_final=bool(is_final),
    )
