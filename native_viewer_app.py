from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wintypes
import hashlib
import json
import os
import shutil
import sys
import threading
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPropertyAnimation,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedLayout,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QVBoxLayout,
    QWidget,
)

from ifc_backend import build_snapshot, load_cached_snapshot, snapshot_cache_path
from ifc_structure_index import IfcStructureIndex
from ifc_visibility import collect_structure_selection_ids
from native_geometry import PreviewMesh, extract_preview_meshes
from native_geometry_stream import (
    CHUNK_FORMAT_VERSION,
    GeometryChunk,
    serialize_chunk,
    stream_geometry,
)
from process_ifc_ui import APP_NAME, CACHE_ROOT, ROOT
from viewer_web import ViewerBridge
from workspace_server import WorkspaceFileServer

try:
    from PySide6.QtWebChannel import QWebChannel
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebChannel = None  # type: ignore[assignment,misc]


SPATIAL_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}
GEOMETRY_CHUNK_CACHE_ROOT = CACHE_ROOT / "native_viewer_geometry"
GEOMETRY_CACHE_SCHEMA = "native-viewer-geometry-cache-v1"
SNAPSHOT_CACHE_ROOT = CACHE_ROOT / "ifc"
# Total on-disk budget for cached model geometry across all models; least
# recently used models are evicted after each load. Override with the env var
# for machines with tighter/looser disk budgets.
GEOMETRY_CACHE_LIMIT_MB_ENV = "IFC_VIEWER_GEOMETRY_CACHE_LIMIT_MB"
DEFAULT_GEOMETRY_CACHE_LIMIT_MB = 10_240

# Benchmark instrumentation: active only when IFC_VIEWER_BENCH_LOG points at a
# JSONL file to append to - a normal user session pays nothing beyond one env
# lookup. JS-side events arrive through the existing console-message channel
# as "[bench] {json}" lines and are re-stamped with this process clock on
# receipt, so no JS/Python clock sync is needed.
_BENCH_LOG_PATH = os.environ.get("IFC_VIEWER_BENCH_LOG", "")
_BENCH_EPOCH = time.perf_counter()


def _bench_log(event: str, **data: object) -> None:
    if not _BENCH_LOG_PATH:
        return
    payload = {"t_s": time.perf_counter() - _BENCH_EPOCH, "event": event, **data}
    try:
        with open(_BENCH_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass

NATIVE_VIEWER_QSS = """
QMainWindow, QWidget {
    background: #f3f5f6;
    color: #263238;
    font-family: "Segoe UI";
    font-size: 12px;
}
QLabel {
    background: transparent;
}
QTreeWidget, QTableWidget, QTextEdit, QTabWidget::pane {
    background: #ffffff;
    border: 1px solid #d7dde1;
    border-radius: 4px;
    selection-background-color: #d8f3e8;
    selection-color: #16372b;
}
QHeaderView::section {
    background: #eef1f3;
    color: #53616a;
    border: 0;
    border-right: 1px solid #d7dde1;
    border-bottom: 1px solid #d7dde1;
    padding: 7px 8px;
    font-weight: 600;
}
QTreeWidget::item, QTableWidget::item {
    min-height: 24px;
    padding: 2px 4px;
}
QTreeWidget::item:selected, QTableWidget::item:selected {
    background: #d8f3e8;
    color: #16372b;
}
QTreeWidget::indicator {
    width: 15px;
    height: 15px;
    margin-left: 3px;
    margin-right: 5px;
    border: 1px solid #87949c;
    border-radius: 3px;
    background: #ffffff;
}
QTreeWidget::indicator:hover {
    border-color: #00a878;
    background: #eefaf6;
}
QTreeWidget::indicator:checked {
    border: 3px solid #007f5f;
    background: #00a878;
}
QTreeWidget::indicator:indeterminate {
    border: 3px solid #ffffff;
    background: #00a878;
}
QPushButton {
    background: #ffffff;
    border: 1px solid #cbd3d8;
    border-radius: 4px;
    padding: 6px 12px;
}
QPushButton:hover {
    border-color: #00a878;
    background: #f1fbf7;
}
QPushButton#PrimaryButton {
    background: #00a878;
    border-color: #00a878;
    color: white;
    font-weight: 600;
}
QTabBar::tab {
    background: #e9edef;
    border: 1px solid #d7dde1;
    padding: 7px 12px;
}
QTabBar::tab:selected {
    background: #ffffff;
    color: #007f5f;
    border-bottom-color: #ffffff;
}
QSplitter::handle {
    background: #d7dde1;
    width: 1px;
}
QScrollBar:vertical {
    width: 10px;
    background: #eef1f3;
}
QScrollBar::handle:vertical {
    background: #b5c0c7;
    border-radius: 5px;
    min-height: 28px;
}
"""

_PROCESS_MEMORY_INFO_FIELDS = (
    ("cb", wintypes.DWORD),
    ("PageFaultCount", wintypes.DWORD),
    ("PeakWorkingSetSize", ctypes.c_size_t),
    ("WorkingSetSize", ctypes.c_size_t),
    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
    ("QuotaPagedPoolUsage", ctypes.c_size_t),
    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
    ("PagefileUsage", ctypes.c_size_t),
    ("PeakPagefileUsage", ctypes.c_size_t),
)


def _current_process_memory_mb() -> float | None:
    """Return the current process working set in MB on Windows, if available."""
    if sys.platform != "win32":
        return None
    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = list(_PROCESS_MEMORY_INFO_FIELDS) + [("PrivateUsage", ctypes.c_size_t)]

    counters = PROCESS_MEMORY_COUNTERS_EX()
    counters.cb = ctypes.sizeof(counters)
    try:
        # Explicit argtypes/restype are required: without them ctypes passes
        # HANDLE/pointer arguments as truncated C ints on 64-bit and the call
        # fails (returns 0), making this function silently report None.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = kernel32.K32GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        get_current_process = kernel32.GetCurrentProcess
        get_current_process.restype = wintypes.HANDLE
        if not fn(get_current_process(), ctypes.byref(counters), counters.cb):
            return None
    except Exception:
        return None
    return float(counters.WorkingSetSize) / 1_048_576.0


def _path_total_size_bytes(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    if not path.is_dir():
        return 0
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def _send_message(message: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


class StdinReader(QObject):
    lineReceived = Signal(str)
    finished = Signal()

    def run(self) -> None:
        try:
            for line in sys.stdin:
                self.lineReceived.emit(line.rstrip("\n"))
        finally:
            self.finished.emit()


class SnapshotWorker(QObject):
    completed = Signal(int, object, object, object, object)
    failed = Signal(int, object, str)
    finished = Signal()

    def __init__(self, token: int, source: Path) -> None:
        super().__init__()
        self.token = token
        self.source = source

    def run(self) -> None:
        try:
            started_at = time.perf_counter()
            cache_dir = SNAPSHOT_CACHE_ROOT
            cache_dir.mkdir(parents=True, exist_ok=True)
            cached = load_cached_snapshot(self.source, cache_dir)
            cache_hit = cached is not None
            if cached is not None:
                snapshot_file, snapshot = cached
            else:
                snapshot_file = snapshot_cache_path(self.source, cache_dir)
                snapshot = build_snapshot(self.source)
                snapshot_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
            metadata = {
                "cache_hit": cache_hit,
                "elapsed_ms": (time.perf_counter() - started_at) * 1000.0,
                "cache_file": str(snapshot_file),
                "cache_bytes": _path_total_size_bytes(snapshot_file),
                "process_rss_mb": _current_process_memory_mb(),
            }
            self.completed.emit(self.token, self.source, snapshot_file, snapshot, metadata)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.token, self.source, str(exc))
        finally:
            self.finished.emit()


class GeometryPreviewWorker(QObject):
    chunkReady = Signal(object)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, source: Path, *, focus_entity_id: int | None = None, limit: int = 80) -> None:
        super().__init__()
        self.source = source
        self.focus_entity_id = focus_entity_id
        self.limit = limit

    def run(self) -> None:
        try:
            meshes = extract_preview_meshes(self.source, focus_entity_id=self.focus_entity_id, limit=self.limit)
            self.chunkReady.emit(meshes)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


def _detail_rows_for_tab(index: IfcStructureIndex, entity_id: int, tab_index: int) -> list[tuple[str, ...]]:
    tab_key = ("properties", "location", "classification", "relations")
    key = tab_key[tab_index] if 0 <= tab_index < len(tab_key) else "properties"
    if key == "properties":
        rows: list[tuple[str, ...]] = []
        for section, section_rows in index.selected_properties(entity_id).items():
            for name, value, unit in section_rows:
                rows.append((section, name, value, unit))
        return rows
    if key == "location":
        return index.location_rows(entity_id)
    if key == "classification":
        return index.classification_rows(entity_id)
    return index.relation_rows(entity_id)


class DetailRowsWorker(QObject):
    finished = Signal(int, int, int, object)
    failed = Signal(int, int, int, str)

    def __init__(self, token: int, entity_id: int, tab_index: int, index: IfcStructureIndex) -> None:
        super().__init__()
        self.token = token
        self.entity_id = entity_id
        self.tab_index = tab_index
        self.index = index

    def run(self) -> None:
        try:
            rows = _detail_rows_for_tab(self.index, self.entity_id, self.tab_index)
            self.finished.emit(self.token, self.entity_id, self.tab_index, rows)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.token, self.entity_id, self.tab_index, str(exc))


class ReverseSelectionWorker(QObject):
    finished = Signal(int, int, object)
    failed = Signal(int, int, str)

    def __init__(self, token: int, entity_id: int, index: IfcStructureIndex, selection_mode: str) -> None:
        super().__init__()
        self.token = token
        self.entity_id = entity_id
        self.index = index
        self.selection_mode = selection_mode

    def run(self) -> None:
        try:
            ids = collect_structure_selection_ids(self.index, self.entity_id, selection_mode=self.selection_mode)
            self.finished.emit(self.token, self.entity_id, ids)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.token, self.entity_id, str(exc))


def _session_chunk_dir(source: Path) -> Path:
    """Deterministic scratch directory for one source file's geometry chunks,
    under ROOT so WorkspaceFileServer's relative_to(root) sandboxing accepts it
    without modification. Not a content-addressed cache across runs (chunks are
    regenerated on every load in this version) - just a stable, debuggable
    location, cleared at the start of each streaming load."""
    digest = hashlib.sha1(str(source.resolve()).encode("utf-8")).hexdigest()[:16]
    return GEOMETRY_CHUNK_CACHE_ROOT / digest


def _geometry_cache_manifest_path(chunk_dir: Path) -> Path:
    return chunk_dir / "manifest.json"


_FINGERPRINT_SAMPLE_BYTES = 1024 * 1024


def _content_fingerprint(source: Path) -> str:
    """Cheap content fingerprint: sha256 over file size + first and last 1 MB.
    Guards against the real-world case size+mtime cannot catch: a model synced
    over the old one with timestamps preserved (robocopy/rsync). Not a full
    content hash by design - hashing a ~400 MB IFC on every load would cost
    seconds on the warm path; the STEP header (export timestamp) lives in the
    head sample and entity ids shift on any re-export, so head+tail+size is
    enough discrimination in practice."""
    stat = source.stat()
    hasher = hashlib.sha256()
    hasher.update(str(stat.st_size).encode("ascii"))
    with source.open("rb") as fh:
        hasher.update(fh.read(_FINGERPRINT_SAMPLE_BYTES))
        if stat.st_size > 2 * _FINGERPRINT_SAMPLE_BYTES:
            fh.seek(-_FINGERPRINT_SAMPLE_BYTES, os.SEEK_END)
            hasher.update(fh.read(_FINGERPRINT_SAMPLE_BYTES))
        elif stat.st_size > _FINGERPRINT_SAMPLE_BYTES:
            hasher.update(fh.read())
    return hasher.hexdigest()


def _source_geometry_signature(source: Path) -> dict[str, object]:
    stat = source.stat()
    return {
        "source": str(source.resolve()),
        "source_size": stat.st_size,
        "source_mtime_ns": stat.st_mtime_ns,
        "content_fingerprint": _content_fingerprint(source),
    }


def _load_geometry_cache_manifest(source: Path, chunk_dir: Path) -> dict[str, object] | None:
    manifest_path = _geometry_cache_manifest_path(chunk_dir)
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(manifest, dict):
        return None
    signature = _source_geometry_signature(source)
    if (
        manifest.get("schema") != GEOMETRY_CACHE_SCHEMA
        or manifest.get("source") != signature["source"]
        or manifest.get("source_size") != signature["source_size"]
        or manifest.get("source_mtime_ns") != signature["source_mtime_ns"]
        or manifest.get("content_fingerprint") != signature["content_fingerprint"]
        or manifest.get("geometry_library") != "hybrid-cgal-simple-opencascade"
        or manifest.get("chunk_format_version") != CHUNK_FORMAT_VERSION
    ):
        return None
    records = manifest.get("chunks")
    if not isinstance(records, list) or not records:
        return None
    for record in records:
        if not isinstance(record, dict):
            return None
        file_name = str(record.get("file") or "")
        if not file_name:
            return None
        if not (chunk_dir / file_name).is_file():
            return None
    return manifest


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def geometry_cache_limit_mb() -> int:
    raw = os.environ.get(GEOMETRY_CACHE_LIMIT_MB_ENV, "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_GEOMETRY_CACHE_LIMIT_MB
    return value if value > 0 else DEFAULT_GEOMETRY_CACHE_LIMIT_MB


def prune_geometry_cache(
    *,
    root: Path | None = None,
    keep_dir: Path | None = None,
    limit_mb: int | None = None,
) -> int:
    """Evict least-recently-used cached model geometry until the cache root is
    within the size budget. Recency is the manifest's mtime (touched on every
    cache hit); directories without a manifest (cancelled/incomplete runs) sort
    oldest and go first. Returns bytes freed. keep_dir (the model currently
    being loaded) is never evicted regardless of budget."""
    cache_root = root if root is not None else GEOMETRY_CHUNK_CACHE_ROOT
    if not cache_root.is_dir():
        return 0
    limit_bytes = (limit_mb if limit_mb is not None else geometry_cache_limit_mb()) * 1024 * 1024
    entries: list[tuple[float, Path, int]] = []
    for child in cache_root.iterdir():
        if not child.is_dir():
            continue
        manifest_path = _geometry_cache_manifest_path(child)
        try:
            recency = manifest_path.stat().st_mtime if manifest_path.is_file() else 0.0
        except OSError:
            recency = 0.0
        entries.append((recency, child, _dir_size_bytes(child)))
    total = sum(size for _recency, _child, size in entries)
    freed = 0
    for _recency, child, size in sorted(entries, key=lambda item: item[0]):
        if total <= limit_bytes:
            break
        if keep_dir is not None and child == keep_dir:
            continue
        shutil.rmtree(child, ignore_errors=True)
        total -= size
        freed += size
    return freed


def clear_viewer_caches(
    *,
    geometry_root: Path | None = None,
    snapshot_root: Path | None = None,
) -> int:
    """Delete all cached geometry chunks and structure snapshots (derived,
    regenerable data - the next load simply re-extracts). Returns bytes freed."""
    freed = 0
    for root in (
        geometry_root if geometry_root is not None else GEOMETRY_CHUNK_CACHE_ROOT,
        snapshot_root if snapshot_root is not None else SNAPSHOT_CACHE_ROOT,
    ):
        if not root.is_dir():
            continue
        for child in root.iterdir():
            try:
                if child.is_dir():
                    size = _dir_size_bytes(child)
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    size = child.stat().st_size
                    child.unlink(missing_ok=True)
            except OSError:
                continue
            freed += size
    return freed


def _write_geometry_cache_manifest(source: Path, chunk_dir: Path, chunk_records: list[dict[str, object]]) -> None:
    manifest = {
        "schema": GEOMETRY_CACHE_SCHEMA,
        **_source_geometry_signature(source),
        "geometry_library": "hybrid-cgal-simple-opencascade",
        "chunk_format_version": CHUNK_FORMAT_VERSION,
        "chunks": chunk_records,
    }
    manifest_path = _geometry_cache_manifest_path(chunk_dir)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(manifest_path)


class StreamingGeometryWorker(QObject):
    """Full-model geometry extraction via native_geometry_stream.stream_geometry(),
    writing each chunk as a binary file served over HTTP (see WorkspaceFileServer)
    instead of emitting mesh payloads through Qt signals as JSON - the vertex/index
    volume for a real model (millions of floats) makes JSON/Qt-signal marshaling a
    bottleneck. Only the tiny per-chunk URL + metadata crosses the Qt signal/JS
    boundary; the actual geometry bytes are fetched by the browser directly."""

    chunkReady = Signal(int, str, dict)  # (load_token, chunk_url, metadata)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, token: int, source: Path, *, file_server: WorkspaceFileServer, chunk_dir: Path) -> None:
        super().__init__()
        self.token = token
        self.source = source
        self._file_server = file_server
        self._chunk_dir = chunk_dir
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        self._cancelled.set()

    def _clear_chunk_dir(self) -> None:
        self._chunk_dir.mkdir(parents=True, exist_ok=True)
        for existing in self._chunk_dir.glob("chunk_*.bin"):
            existing.unlink(missing_ok=True)
        manifest_path = _geometry_cache_manifest_path(self._chunk_dir)
        manifest_path.unlink(missing_ok=True)

    def _emit_cached_chunks(self, manifest: dict[str, object]) -> int:
        records = manifest.get("chunks")
        if not isinstance(records, list):
            raise RuntimeError("Invalid geometry cache manifest.")
        total_processed = 0
        for chunk_index, record in enumerate(records):
            if self._cancelled.is_set():
                return total_processed
            if not isinstance(record, dict):
                raise RuntimeError("Invalid geometry cache manifest.")
            file_name = str(record.get("file") or "")
            if not file_name:
                raise RuntimeError("Invalid geometry cache manifest.")
            chunk_path = self._chunk_dir / file_name
            if not chunk_path.is_file():
                raise RuntimeError(f"Missing cached geometry chunk: {chunk_path}")
            metadata = {
                "groupTypes": [str(value) for value in record.get("groupTypes", []) if isinstance(value, str)],
                "elementsInChunk": int(record.get("elementsInChunk") or 0),
                "elementsProcessedTotal": int(record.get("elementsProcessedTotal") or 0),
                "isFinal": bool(record.get("isFinal")),
                "chunkIndex": int(record.get("chunkIndex") or chunk_index),
                "cacheHit": True,
            }
            total_processed = metadata["elementsProcessedTotal"]
            self.chunkReady.emit(self.token, self._file_server.file_url(chunk_path), metadata)
        return total_processed

    def run(self) -> None:
        try:
            self._chunk_dir.mkdir(parents=True, exist_ok=True)
            cached_manifest = _load_geometry_cache_manifest(self.source, self._chunk_dir)
            if cached_manifest is not None:
                # Touch the manifest so LRU eviction sees this model as
                # recently used.
                try:
                    os.utime(_geometry_cache_manifest_path(self._chunk_dir))
                except OSError:
                    pass
                self._emit_cached_chunks(cached_manifest)
                return
            self._clear_chunk_dir()

            chunk_index = 0
            chunk_records: list[dict[str, object]] = []

            def on_chunk(chunk: GeometryChunk) -> None:
                nonlocal chunk_index
                chunk_path = self._chunk_dir / f"chunk_{chunk_index:05d}.bin"
                chunk_path.write_bytes(serialize_chunk(chunk))
                record = {
                    "file": chunk_path.name,
                    "groupTypes": list(chunk.groups.keys()),
                    "elementsInChunk": chunk.elements_in_chunk,
                    "elementsProcessedTotal": chunk.elements_processed_total,
                    "isFinal": chunk.is_final,
                    "chunkIndex": chunk_index,
                }
                chunk_records.append(record)
                url = self._file_server.file_url(chunk_path)
                metadata = {**record, "cacheHit": False}
                if not self._cancelled.is_set():
                    self.chunkReady.emit(self.token, url, metadata)
                chunk_index += 1

            stream_geometry(self.source, on_chunk=on_chunk, should_cancel=self._cancelled.is_set)
            if not self._cancelled.is_set() and chunk_records:
                _write_geometry_cache_manifest(self.source, self._chunk_dir, chunk_records)
                # Enforce the cache size budget now that this model is fully
                # cached - runs on the worker thread, so multi-GB evictions
                # never block the UI. The just-written model is never evicted.
                # Root is derived from chunk_dir (not the module constant) so
                # tests with a temp chunk_dir never touch the real user cache.
                prune_geometry_cache(root=self._chunk_dir.parent, keep_dir=self._chunk_dir)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
        finally:
            self.finished.emit()


class GeometryPreviewWidget(QFrame):
    # Re-emits ViewerBridge.elementClicked (raw JSON payload string) so the
    # owning NativeViewerWindow can drive tree selection without this widget
    # needing to know about the structure tree at all.
    elementClickedRaw = Signal(str)
    loadStatus = Signal(str, int, str)
    loadFailed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("GeometryPreview")
        self._source: Path | None = None
        self._focus_entity_id: int | None = None
        self._mesh_count = 0
        self._bounds_min: np.ndarray | None = None
        self._bounds_max: np.ndarray | None = None
        self._worker_thread: QThread | None = None
        self._worker: GeometryPreviewWorker | StreamingGeometryWorker | None = None
        self._web_ready = False
        self._page_ready = False
        self._pending_source: Path | None = None
        self._renderer_probe_attempts = 0
        self._load_generation = 0
        self._pending_full_load: tuple[int, Path] | None = None
        self._web_view: QWidget | None = None
        self._geometry_server = WorkspaceFileServer(ROOT)
        self.console_messages: list[str] = []
        self._selected_ids: list[int] = []
        self._pending_selection_ids: list[int] | None = None
        self._applied_selection_signature: tuple[int, ...] | None = None
        self._pending_view_action: str | None = None
        self._pending_focus_ids: list[int] | None = None
        self._render_profile = "quality"
        self._loading_active = False
        self._geometry_load_started_at: float | None = None
        self._geometry_first_chunk_ms: float | None = None
        self._selection_flush_timer = QTimer(self)
        self._selection_flush_timer.setSingleShot(True)
        self._selection_flush_timer.setInterval(0)
        self._selection_flush_timer.timeout.connect(self._flush_pending_selection)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        toolbar = QWidget()
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(8)
        self.preview_button = QPushButton("Reload")
        self.preview_button.setObjectName("PrimaryButton")
        self.preview_button.clicked.connect(self._reload_preview)
        self.focus_button = QPushButton("Focus selected")
        self.focus_button.clicked.connect(self.focus_selected)
        self.fit_button = QPushButton("Fit")
        self.fit_button.clicked.connect(self.fit_scene)
        # Manual toggle, not an automatic heuristic - reliably detecting "weak
        # GPU" from inside a sandboxed renderer process isn't practical, and a
        # manual choice is honest about the quality/speed trade-off. Default
        # is "quality" (native devicePixelRatio, i.e. exactly prior behavior)
        # so nobody gets a surprise regression from this toggle existing.
        self.render_profile_button = QPushButton("Quality")
        self.render_profile_button.setCheckable(True)
        self.render_profile_button.setToolTip(
            "Quality: native display resolution. Performance: caps rendering at "
            "1 device pixel, trading sharpness on HiDPI displays for GPU headroom "
            "on large models."
        )
        self.render_profile_button.toggled.connect(self._on_render_profile_toggled)
        self.geometry_status = QLabel("3D not loaded")
        self.geometry_status.setStyleSheet("color: #64748b;")
        toolbar_layout.addWidget(self.preview_button)
        toolbar_layout.addWidget(self.focus_button)
        toolbar_layout.addWidget(self.fit_button)
        toolbar_layout.addWidget(self.render_profile_button)
        toolbar_layout.addStretch(1)
        toolbar_layout.addWidget(self.geometry_status)
        layout.addWidget(toolbar)

        self._placeholder = QLabel("Select a model in the main application to start the viewer.")
        self._placeholder.setAlignment(Qt.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._placeholder.setMinimumHeight(420)
        self._placeholder.setStyleSheet("color: #64748b; border: 1px dashed #cbd5e1; border-radius: 10px;")
        layout.addWidget(self._placeholder, 1)

    def _reload_preview(self) -> None:
        if self._source is None:
            return
        self.activate_3d()
        self.load_source(self._source, focus_entity_id=None)

    def _focus_selected(self) -> None:
        self.focus_selected()

    def _focus_target_ids(self) -> list[int]:
        """Zoom target: the whole current multi-selection, not just the first
        id - falling back to the single focus entity when nothing is selected."""
        pending = getattr(self, "_pending_focus_ids", None)
        if pending:
            return list(pending)
        selected_ids = list(getattr(self, "_selected_ids", []))
        if selected_ids:
            return selected_ids
        focus_entity_id = getattr(self, "_focus_entity_id", None)
        return [focus_entity_id] if focus_entity_id is not None else []

    def focus_selected(self, ids: list[int] | None = None) -> None:
        if ids is not None:
            self._pending_focus_ids = [int(item) for item in ids if isinstance(item, int)]
        if not self._web_ready or not self._page_ready:
            self._pending_view_action = "focus"
            self.geometry_status.setText("3D preview is still starting; focus will run when ready.")
            return
        if self._loading_active:
            self._pending_view_action = "focus"
            self.geometry_status.setText("3D preview is still loading; focus will run when ready.")
            return
        self._pending_view_action = None
        focus_ids = self._focus_target_ids()
        self._pending_focus_ids = None
        self._run_js(f"window.__focusSelection && window.__focusSelection({json.dumps(focus_ids)});")

    def _on_console_message(self, message: str) -> None:
        self.console_messages.append(message)
        if len(self.console_messages) > 500:
            del self.console_messages[:-500]
        if _BENCH_LOG_PATH and "[bench] " in message:
            # ViewerWebPage wraps console text as "Level: {text} (source:line)",
            # so extract the JSON between the marker and the last closing brace.
            start = message.index("[bench] ") + len("[bench] ")
            end = message.rfind("}")
            payload: object = None
            if end >= start:
                try:
                    payload = json.loads(message[start : end + 1])
                except ValueError:
                    payload = None
            if isinstance(payload, dict):
                event = str(payload.pop("event", "unknown"))
                _bench_log(f"js_{event}", **payload)
                if event == "probes_complete":
                    QTimer.singleShot(500, QApplication.quit)
        print(f"[native-viewer JS console] {message}", file=sys.stderr, flush=True)

    def activate_3d(self) -> None:
        if self._web_ready:
            return
        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView  # type: ignore
        except ImportError:  # pragma: no cover - fallback on stripped builds
            if hasattr(self, "_placeholder"):
                self._placeholder.setText("QtWebEngine is unavailable in this build.")
            return
        self._web_view = QWebEngineView()
        self._web_view.setMinimumHeight(420)
        self._web_view.loadFinished.connect(self._on_web_load_finished)
        page = None
        try:
            from viewer_web import ViewerWebPage

            page = ViewerWebPage(self._on_console_message, self._web_view)
            self._web_view.setPage(page)
        except ImportError:  # pragma: no cover - fallback for stripped builds
            pass
        # Click-to-select bridge (Step 2, docs/DECISIONS.md #18) - same
        # ViewerBridge/QWebChannel pattern the legacy viewer uses
        # (viewer_panel_bridge_mixin.py::_install_bridge), reused unchanged.
        if QWebChannel is not None and page is not None:
            self._web_channel = QWebChannel(page)
            self._viewer_bridge = ViewerBridge(self)
            self._viewer_bridge.elementClicked.connect(self.elementClickedRaw.emit)
            self._web_channel.registerObject("viewerBridge", self._viewer_bridge)
            page.setWebChannel(self._web_channel)
        # Base URL must match the geometry chunk HTTP server's own origin
        # (http://127.0.0.1:<port>/), not an unrelated placeholder origin - an
        # https:// (or otherwise cross-origin) page fetching http://127.0.0.1
        # chunk URLs is blocked by Chromium's mixed-content/CORS policy, causing
        # every fetch() in loadGeometryChunk() to fail silently (no visible error
        # in the Qt-side status label, since that label only reflects Python-side
        # extraction progress, not whether the JS fetch actually succeeded).
        self._geometry_server.start()
        self._web_view.setHtml(self._make_html([]), QUrl(self._geometry_server.base_url))
        if hasattr(self, "_placeholder") and self.layout() is not None:
            self.layout().replaceWidget(self._placeholder, self._web_view)
            self._placeholder.setParent(None)
        else:
            self.layout().addWidget(self._web_view, 1)
        self._web_ready = True
        self._page_ready = False
        self.loadStatus.emit("renderer", 55, "Waiting for 3D renderer...")

    def _on_web_load_finished(self, ok: bool) -> None:
        if not ok:
            self._discard_renderer()
            self.loadFailed.emit("The 3D renderer page failed to load.")
            return
        self._renderer_probe_attempts = 0
        self._probe_renderer_ready()

    def _probe_renderer_ready(self) -> None:
        if self._web_view is None:
            return

        def handle_ready(result: object) -> None:
            try:
                data = json.loads(result) if isinstance(result, str) else {}
            except json.JSONDecodeError:
                data = {}
            if bool(data.get("ready")):
                self._page_ready = True
                self.loadStatus.emit("renderer", 65, "3D renderer ready")
                self.set_render_profile(self._render_profile)
                self._flush_pending_selection()
                source, self._pending_source = self._pending_source, None
                if source is not None:
                    self._start_full_worker(source)
                return
            self._renderer_probe_attempts += 1
            if self._renderer_probe_attempts >= 40:
                detail = str(data.get("error") or "The 3D renderer did not become ready.")
                diagnostics = str(data.get("diagnostics") or "")
                if diagnostics:
                    detail += f" ({diagnostics})"
                self._discard_renderer()
                self.loadFailed.emit(detail)
                return
            QTimer.singleShot(100, self._probe_renderer_ready)

        page = self._web_view.page()
        if page is not None:
            page.runJavaScript(
                "JSON.stringify({ready: Boolean(window.__enqueueGeometryChunk && window.__clearPreview), "
                "error: String(window.__viewerBootError || ''), "
                "diagnostics: `modules=${document.querySelectorAll('script[type=module]').length}, "
                "resources=${performance.getEntriesByType('resource').map(x => x.name).join('|')}`})",
                handle_ready,
            )

    def _discard_renderer(self) -> None:
        web_view, self._web_view = self._web_view, None
        self._web_ready = False
        self._page_ready = False
        self._loading_active = False
        self._pending_view_action = None
        self._pending_focus_ids = None
        self._pending_selection_ids = None
        if web_view is not None and self.layout() is not None:
            self.layout().removeWidget(web_view)
            web_view.deleteLater()
        self._placeholder = QLabel("3D renderer is unavailable. Use Retry in the main application.")
        self._placeholder.setAlignment(Qt.AlignCenter)
        self._placeholder.setWordWrap(True)
        self._placeholder.setMinimumHeight(420)
        self._placeholder.setStyleSheet("color: #64748b; border: 1px dashed #cbd5e1; border-radius: 10px;")
        if self.layout() is not None:
            self.layout().addWidget(self._placeholder, 1)

    def _reset_scene(self) -> None:
        self._loading_active = True
        self._mesh_count = 0
        self._bounds_min = None
        self._bounds_max = None
        self._geometry_load_started_at = time.perf_counter()
        self._geometry_first_chunk_ms = None
        self.geometry_status.setText("Loading 3D preview...")
        self._run_js("window.__clearPreview && window.__clearPreview();")

    def _mesh_color(self, entity_type: str) -> QColor:
        palette = {
            "IFCBEAM": "#8b5cf6",
            "IFCCOLUMN": "#0ea5e9",
            "IFCWALL": "#10b981",
            "IFCSLAB": "#f59e0b",
            "IFCDOOR": "#ef4444",
            "IFCWINDOW": "#06b6d4",
            "IFCSTAIR": "#8b5cf6",
            "IFCRAILING": "#64748b",
            "IFCELEMENTASSEMBLY": "#14b8a6",
        }
        return QColor(palette.get(entity_type.upper(), "#94a3b8"))

    def _update_bounds(self, verts: np.ndarray) -> None:
        if verts.size == 0:
            return
        points = verts.reshape((-1, 3))
        mins = points.min(axis=0)
        maxs = points.max(axis=0)
        if self._bounds_min is None or self._bounds_max is None:
            self._bounds_min = mins
            self._bounds_max = maxs
            return
        self._bounds_min = np.minimum(self._bounds_min, mins)
        self._bounds_max = np.maximum(self._bounds_max, maxs)

    def _fit_to_bounds(self) -> None:
        self._run_js("window.__fitScene && window.__fitScene();")

    def set_selection(self, ids: list[int]) -> None:
        # Highlight-only - must never call load_source()/reload the scene here.
        # Selecting something in the tree/3D view must not destroy the already
        # fully-streamed model (see docs/DECISIONS.md #18, the _select_entity
        # regression this replaces).
        normalized_ids = [int(item) for item in ids if isinstance(item, int)]
        self._selected_ids = normalized_ids
        self._focus_entity_id = normalized_ids[0] if normalized_ids else None
        self._pending_selection_ids = normalized_ids
        if self._web_ready and self._page_ready:
            self._flush_pending_selection()
            if self._pending_selection_ids is not None and self._applied_selection_signature != tuple(self._pending_selection_ids):
                if not self._selection_flush_timer.isActive():
                    self._selection_flush_timer.start(0)

    def set_visibility(self, action: str, ids: list[int]) -> None:
        self._run_js(
            f"window.__setVisibility && window.__setVisibility({json.dumps(action)}, {json.dumps(list(ids))});"
        )

    def set_render_profile(self, profile: str) -> None:
        self._render_profile = "performance" if profile == "performance" else "quality"
        self._run_js(f"window.__setRenderProfile && window.__setRenderProfile({json.dumps(self._render_profile)});")

    def _on_render_profile_toggled(self, checked: bool) -> None:
        self.render_profile_button.setText("Performance" if checked else "Quality")
        self.set_render_profile("performance" if checked else "quality")

    def _flush_pending_selection(self) -> None:
        ids = self._pending_selection_ids
        if ids is None or not self._web_ready or not self._page_ready:
            return
        signature = tuple(ids)
        if signature == self._applied_selection_signature:
            return
        self._applied_selection_signature = signature
        self._run_js(f"window.__setSelection && window.__setSelection({json.dumps(ids)});")

    def _run_js(self, script: str) -> None:
        # Pre-existing bug fixed here: this used to check hasattr(self, "web_view")
        # and then read self.web_view - but the actual attribute is self._web_view
        # (leading underscore, set in __init__/activate_3d). hasattr() on the wrong
        # name was always False, so this method always returned before ever
        # calling page.runJavaScript() - silently breaking every JS call it makes
        # (__loadPreview, __clearPreview, __fitScene, and the new streaming-chunk
        # calls added in Step 1), with no visible error anywhere.
        if not self._web_ready or self._web_view is None:
            return
        page = self._web_view.page()
        if page is not None:
            page.runJavaScript(script)

    def _load_meshes(self, meshes: list[PreviewMesh]) -> None:
        self._mesh_count = len(meshes)
        if not meshes:
            self.geometry_status.setText("No preview geometry available")
        else:
            self.geometry_status.setText(f"{self._mesh_count} meshes loaded")
            payload = [mesh.__dict__ for mesh in meshes]
            self._run_js(f"window.__loadPreview({json.dumps(payload, ensure_ascii=False)});")
            self._fit_to_bounds()
        self._loading_active = False
        self._maybe_run_pending_view_action()

    def _start_worker(self, source: Path, *, focus_entity_id: int | None = None, limit: int = 80) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            self._worker_thread.quit()
            self._worker_thread.wait(1000)
        self._source = source
        self._focus_entity_id = focus_entity_id
        self._reset_scene()
        thread = QThread(self)
        worker = GeometryPreviewWorker(source, focus_entity_id=focus_entity_id, limit=limit)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.chunkReady.connect(self._load_meshes)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_worker_refs)
        self._worker_thread = thread
        self._worker = worker
        thread.start()

    def _clear_worker_refs(self) -> None:
        self._worker_thread = None
        self._worker = None
        pending, self._pending_full_load = self._pending_full_load, None
        if pending is not None:
            token, source = pending
            if token == self._load_generation:
                QTimer.singleShot(0, lambda: self._start_full_worker(source, token=token))

    def _on_worker_failed(self, message: str) -> None:
        self.geometry_status.setText(f"3D load failed: {message}")
        self._loading_active = False
        self.loadFailed.emit(message)

    def _on_geometry_chunk(self, token: int, url: str, metadata: dict[str, object]) -> None:
        if token != self._load_generation:
            return
        self._mesh_count = int(metadata.get("elementsProcessedTotal", self._mesh_count))
        if self._geometry_load_started_at is not None and self._geometry_first_chunk_ms is None:
            self._geometry_first_chunk_ms = (time.perf_counter() - self._geometry_load_started_at) * 1000.0
            _bench_log("first_chunk_emitted", cache_hit=bool(metadata.get("cacheHit")))
        status = f"{self._mesh_count} elements streamed"
        if metadata.get("isFinal"):
            parts: list[str] = []
            if metadata.get("cacheHit"):
                parts.append("cache hit")
            if self._geometry_first_chunk_ms is not None:
                parts.append(f"first chunk {self._geometry_first_chunk_ms:.0f} ms")
            if self._geometry_load_started_at is not None:
                parts.append(f"geometry {(time.perf_counter() - self._geometry_load_started_at) * 1000.0:.0f} ms")
            memory_mb = _current_process_memory_mb()
            if memory_mb is not None:
                parts.append(f"rss {memory_mb:.1f} MB")
            if self._source is not None:
                cache_bytes = _path_total_size_bytes(_session_chunk_dir(self._source))
                parts.append(f"cache {cache_bytes / 1_048_576.0:.1f} MB")
            if parts:
                status += f" ({', '.join(parts)})"
            else:
                status += " (complete)"
        self.geometry_status.setText(status)
        self.loadStatus.emit(
            "ready" if metadata.get("isFinal") else "geometry",
            100 if metadata.get("isFinal") else min(95, 65 + self._mesh_count // 500),
            status,
        )
        if _BENCH_LOG_PATH:
            metadata = {**metadata, "bench": True}
        self._run_js(
            "if (window.__enqueueGeometryChunk) { "
            f"window.__enqueueGeometryChunk({json.dumps(url)}, {json.dumps(metadata, ensure_ascii=False)}); "
            "} else { console.error('__enqueueGeometryChunk not ready yet'); }"
        )
        if metadata.get("isFinal"):
            self._loading_active = False
            # Final camera fit happens on the JS side (loadGeometryChunk's
            # isFinal branch) where it can respect user interaction - a
            # Python-side unconditional __fitScene here would yank the camera
            # away from a user already orbiting the partially loaded model.
            self._maybe_run_pending_view_action()
            _bench_log(
                "final_chunk_emitted",
                elements=self._mesh_count,
                cache_hit=bool(metadata.get("cacheHit")),
            )

    def _start_full_worker(self, source: Path, *, token: int | None = None) -> None:
        token = self._load_generation if token is None else token
        if token != self._load_generation:
            return
        if self._worker_thread is not None and self._worker_thread.isRunning():
            if isinstance(self._worker, StreamingGeometryWorker):
                self._worker.cancel()
            self._pending_full_load = (token, source)
            return
        self._source = source
        self._focus_entity_id = None
        self._reset_scene()
        self._run_js("window.__clearGeometryChunks && window.__clearGeometryChunks();")
        thread = QThread(self)
        worker = StreamingGeometryWorker(
            token,
            source,
            file_server=self._geometry_server,
            chunk_dir=_session_chunk_dir(source),
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.chunkReady.connect(self._on_geometry_chunk)
        worker.failed.connect(self._on_worker_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_worker_refs)
        self._worker_thread = thread
        self._worker = worker
        thread.start()

    def load_source(self, source: Path, *, focus_entity_id: int | None = None) -> None:
        self._load_generation += 1
        self._source = source
        self._focus_entity_id = focus_entity_id
        self._applied_selection_signature = None
        if not self._web_ready:
            self._pending_source = source
            self.activate_3d()
            return
        if focus_entity_id is not None:
            self._start_worker(source, focus_entity_id=focus_entity_id, limit=1)
        elif self._page_ready:
            self._start_full_worker(source)
        else:
            self._pending_source = source

    def prepare_source(self, source: Path) -> None:
        """Select a model without creating WebEngine or extracting geometry."""
        self._source = source
        self._focus_entity_id = None
        self._applied_selection_signature = None
        self.geometry_status.setText("Ready to load")

    def fit_scene(self) -> None:
        if not self._web_ready or not self._page_ready:
            self._pending_view_action = "fit"
            self.geometry_status.setText("3D preview is still starting; fit will run when ready.")
            return
        if self._loading_active:
            self._pending_view_action = "fit"
            self.geometry_status.setText("3D preview is still loading; fit will run when ready.")
            return
        self._pending_view_action = None
        self._fit_to_bounds()

    def _maybe_run_pending_view_action(self) -> None:
        if self._pending_view_action is None or not self._web_ready or not self._page_ready or self._loading_active:
            return
        action = self._pending_view_action
        self._pending_view_action = None
        if action == "focus":
            focus_ids = self._focus_target_ids()
            self._pending_focus_ids = None
            self._run_js(f"window.__focusSelection && window.__focusSelection({json.dumps(focus_ids)});")
        elif action == "fit":
            self.fit_scene()

    def _make_html(self, initial_meshes: list[dict[str, object]]) -> str:
        initial_meshes_json = json.dumps(initial_meshes, ensure_ascii=False)
        html = self._render_geometry_preview_html(initial_meshes_json)
        vendor_url = self._geometry_server.base_url + "assets/viewer/vendor/three/"
        return html.replace(
            "__THREE_MODULE_URL__",
            vendor_url + "three.module.js",
        ).replace(
            "__ORBIT_CONTROLS_URL__",
            vendor_url + "OrbitControls.js",
        )

    _GEOMETRY_PREVIEW_TEMPLATE_PATH = ROOT / "assets" / "viewer" / "native_viewer_template.html"
    _geometry_preview_template_cache: str | None = None

    @classmethod
    def _render_geometry_preview_html(cls, initial_meshes_json: str) -> str:
        if cls._geometry_preview_template_cache is None:
            cls._geometry_preview_template_cache = cls._GEOMETRY_PREVIEW_TEMPLATE_PATH.read_text(encoding="utf-8")
        return cls._geometry_preview_template_cache.replace("__INITIAL_MESHES_JSON__", initial_meshes_json)


class NativeViewerWindow(QMainWindow):
    commandReceived = Signal(object)

    def __init__(self, initial_path: Path | None = None) -> None:
        super().__init__()
        self.commandReceived.connect(self.handle_command)
        self.setWindowTitle(f"{APP_NAME} - Native Viewer")
        self.resize(1480, 860)
        self.setMinimumSize(1180, 680)
        self.setStyleSheet(NATIVE_VIEWER_QSS)
        self._source_path: Path | None = None
        self._snapshot_path: Path | None = None
        self._snapshot: dict[str, object] | None = None
        self._snapshot_metadata: dict[str, object] | None = None
        self._index: IfcStructureIndex | None = None
        self._item_by_entity: dict[int, QTreeWidgetItem] = {}
        self._selected_entity_id: int | None = None
        self._current_selection_ids: list[int] = []
        self._detail_cache: dict[int, dict[str, list[tuple[str, ...]]]] = {}
        self._selection_expansion_cache: dict[tuple[int, str], list[int]] = {}
        self._last_tree_selection_signature: tuple[int, ...] | None = None
        self._current_detail_entity_id: int | None = None
        self._detail_request_token = 0
        self._detail_worker_thread: QThread | None = None
        self._detail_worker: DetailRowsWorker | None = None
        self._pending_detail_request: tuple[int, int, int] | None = None
        self._detail_refresh_token = 0
        self._pending_detail_refresh: tuple[int, int] | None = None
        self._load_token = 0
        self._snapshot_thread: QThread | None = None
        self._snapshot_worker: SnapshotWorker | None = None
        self._pending_snapshot: tuple[int, Path] | None = None
        self._close_pending = False
        self._details_page: QWidget | None = None
        self._details_splitter_saved_sizes: list[int] | None = None
        self._checked_entity_ids: list[int] = []
        self._checked_entity_id_counts: dict[int, int] = {}
        self._checked_entity_item_cache: dict[int, int | None] = {}
        self._checked_entity_signature: tuple[int, ...] | None = None
        self._reverse_selection_generation = 0
        self._reverse_selection_worker_thread: QThread | None = None
        self._reverse_selection_worker: ReverseSelectionWorker | None = None
        self._pending_reverse_selection_job: tuple[int, int, str] | None = None
        self._reverse_tree_reveal_generation = 0
        self._reverse_tree_reveal_signature: tuple[int, ...] | None = None
        self._reverse_tree_reveal_ids: deque[int] = deque()
        self._reverse_tree_reveal_timer = QTimer(self)
        self._reverse_tree_reveal_timer.setSingleShot(True)
        self._reverse_tree_reveal_timer.timeout.connect(self._drain_reverse_tree_reveal)
        self._viewer_ready = False
        self._viewer_loading_phase = "idle"
        self._viewer_loading_progress = 0
        self._viewer_loading_message = "Native viewer ready."
        self._loading_spinner_frames = ("◐", "◓", "◑", "◒")
        self._loading_spinner_index = 0

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.header = QLabel("Native viewer-process ready")
        self.header.setStyleSheet("font-size: 14px; font-weight: 700; color: #0f172a;")
        self.subtitle = QLabel("Load a snapshot or source IFC through IPC. This viewer is structure-first.")
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet("color: #475569;")
        self._top_actions = QWidget()
        top_actions_layout = QHBoxLayout(self._top_actions)
        top_actions_layout.setContentsMargins(0, 0, 0, 0)
        top_actions_layout.setSpacing(8)
        self.details_button = QPushButton("Show Details")
        self.details_button.clicked.connect(self.toggle_details_panel)
        # Element/Assembly selection-mode toggle (parity with the legacy
        # viewer): in Assembly mode a click on any member selects the whole
        # topmost assembly, both from the 3D viewport and from the tree.
        self._selection_mode = "element"
        self.selection_mode_button = QPushButton("Selection: Element")
        self.selection_mode_button.setCheckable(True)
        self.selection_mode_button.setToolTip(
            "Toggle between selecting single elements and whole assemblies (a click on an assembly member selects the topmost assembly)."
        )
        self.selection_mode_button.toggled.connect(self._on_selection_mode_toggled)
        self.zoom_button = QPushButton("Zoom In")
        self.zoom_button.clicked.connect(self.zoom_selected)
        self.hide_button = QPushButton("Hide")
        self.hide_button.clicked.connect(self.hide_selected)
        self.isolate_button = QPushButton("Isolate")
        self.isolate_button.clicked.connect(self.isolate_selected)
        self.unhide_button = QPushButton("Unhide All")
        self.unhide_button.clicked.connect(self.unhide_all)
        self.clear_cache_button = QPushButton("Clear Cache")
        self.clear_cache_button.setToolTip(
            "Delete cached geometry and structure snapshots for all models. "
            "Nothing is lost - the next load re-extracts them (a cold load takes longer)."
        )
        self.clear_cache_button.clicked.connect(self.clear_viewer_cache)
        top_actions_layout.addWidget(self.details_button)
        top_actions_layout.addWidget(self.selection_mode_button)
        top_actions_layout.addWidget(self.zoom_button)
        top_actions_layout.addWidget(self.hide_button)
        top_actions_layout.addWidget(self.isolate_button)
        top_actions_layout.addWidget(self.unhide_button)
        top_actions_layout.addStretch(1)
        top_actions_layout.addWidget(self.clear_cache_button)
        self._content_page = QWidget()
        content_layout = QVBoxLayout(self._content_page)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(8)
        content_layout.addWidget(self.header)
        content_layout.addWidget(self.subtitle)
        content_layout.addWidget(self._top_actions)

        self.splitter = QSplitter(Qt.Horizontal)
        content_layout.addWidget(self.splitter, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        left_layout.addWidget(QLabel("Structure"))
        self.structure_tree = QTreeWidget()
        self.structure_tree.setHeaderLabels(["Type", "Name", "Description"])
        # Column widths were never configured, so Qt's default (narrow) column
        # 0 width left no room for the checkbox + branch indent + tree text
        # together on top-level rows and on rows with long Type text (e.g.
        # "Access floor type 6") - the Name column's content then rendered
        # immediately adjacent/overlapping, making the checkbox appear to sit
        # mid-text instead of at the row's start. Interactive (not
        # ResizeToContents) is used deliberately - ResizeToContents
        # recomputes on every row insert, which would reintroduce an O(n)
        # per-item cost risk on a ~24k-node tree (see docs/DECISIONS.md #18's
        # checkbox-cascade hang investigation) for no real benefit here; a
        # fixed generous initial width, still user-resizable, is enough.
        self.structure_tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.structure_tree.setColumnWidth(0, 320)
        self.structure_tree.setColumnWidth(1, 260)
        self.structure_tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.structure_tree.itemSelectionChanged.connect(self._on_tree_selection_changed)
        self.structure_tree.itemChanged.connect(self._on_tree_item_changed)
        self.structure_tree.itemExpanded.connect(self._on_structure_item_expanded)
        self._checkbox_updating = False
        left_layout.addWidget(self.structure_tree, 1)

        viewer_page = QWidget()
        viewer_layout = QVBoxLayout(viewer_page)
        viewer_layout.setContentsMargins(0, 0, 0, 0)
        viewer_layout.setSpacing(6)
        viewer_layout.addWidget(QLabel("Viewer"))
        self.geometry_preview = GeometryPreviewWidget()
        self.geometry_preview.elementClickedRaw.connect(self._on_geometry_element_clicked)
        self.geometry_preview.loadStatus.connect(self._on_geometry_load_status)
        self.geometry_preview.loadFailed.connect(self._on_geometry_load_failed)
        viewer_layout.addWidget(self.geometry_preview, 1)

        details_page = QWidget()
        self._details_page = details_page
        details_layout = QVBoxLayout(details_page)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(6)
        details_header = QWidget()
        details_header_layout = QHBoxLayout(details_header)
        details_header_layout.setContentsMargins(0, 0, 0, 0)
        details_header_layout.setSpacing(8)
        details_header_layout.addWidget(QLabel("Details"))
        self.details_toggle_button = QToolButton()
        self.details_toggle_button.setProperty("disclosure", True)
        self.details_toggle_button.setText("▸")
        self.details_toggle_button.setToolTip("Collapse Details")
        self.details_toggle_button.setCursor(Qt.PointingHandCursor)
        self.details_toggle_button.clicked.connect(self.toggle_details_panel)
        details_header_layout.addStretch(1)
        details_header_layout.addWidget(self.details_toggle_button)
        details_layout.addWidget(details_header)
        self.tabs = QTabWidget()
        self.properties_table = self._make_table(["Section", "Name", "Value", "Unit"])
        self.location_table = self._make_table(["Name", "Value", "Unit"])
        self.classification_table = self._make_table(["Name", "Value", "Unit"])
        self.relations_table = self._make_table(["Name", "Value", "Unit"])
        self.tabs.addTab(self.properties_table, "Properties")
        self.tabs.addTab(self.location_table, "Location")
        self.tabs.addTab(self.classification_table, "Classification")
        self.tabs.addTab(self.relations_table, "Relations")
        self.tabs.currentChanged.connect(self._on_details_tab_changed)
        details_layout.addWidget(self.tabs, 1)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        details_layout.addWidget(self.log)

        self.splitter.addWidget(left)
        self.splitter.addWidget(viewer_page)
        self.splitter.addWidget(details_page)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 5)
        self.splitter.setStretchFactor(2, 2)
        self.splitter.setSizes([360, 820, 360])
        if hasattr(self, "details_toggle_button"):
            self.details_toggle_button.setText("▾")
            self.details_toggle_button.setToolTip("Collapse Details")
        self._update_selection_action_state()
        self._loading_overlay = QWidget(self._content_page)
        self._loading_overlay.setObjectName("LoadingOverlay")
        self._loading_overlay.setStyleSheet(
            "background: rgba(15, 23, 42, 120);"
            "border-radius: 14px;"
        )
        self._loading_opacity = QGraphicsOpacityEffect(self._loading_overlay)
        self._loading_opacity.setOpacity(0.0)
        self._loading_overlay.setGraphicsEffect(self._loading_opacity)
        self._loading_fade = QPropertyAnimation(self._loading_opacity, b"opacity", self)
        self._loading_fade.setDuration(220)
        self._loading_fade.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._loading_spinner_timer = QTimer(self)
        self._loading_spinner_timer.setInterval(90)
        self._loading_spinner_timer.timeout.connect(self._advance_loading_spinner)
        loading_layout = QVBoxLayout(self._loading_overlay)
        loading_layout.setContentsMargins(24, 24, 24, 24)
        loading_layout.setSpacing(0)
        loading_layout.addStretch(1)
        loading_card = QFrame()
        loading_card.setObjectName("SectionCard")
        loading_card.setStyleSheet(
            "QFrame#SectionCard {"
            "background: rgba(255, 255, 255, 0.90);"
            "border: 1px solid rgba(255, 255, 255, 180);"
            "border-radius: 18px;"
            "}"
        )
        loading_card_layout = QVBoxLayout(loading_card)
        loading_card_layout.setContentsMargins(20, 18, 20, 18)
        loading_card_layout.setSpacing(8)
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(12)
        self._loading_spinner = QLabel("◐")
        self._loading_spinner.setObjectName("SectionTitle")
        self._loading_spinner.setAlignment(Qt.AlignCenter)
        self._loading_spinner.setMinimumWidth(24)
        self._loading_spinner.setStyleSheet("font-size: 20px; color: #0f172a;")
        title_block = QWidget()
        title_block_layout = QVBoxLayout(title_block)
        title_block_layout.setContentsMargins(0, 0, 0, 0)
        title_block_layout.setSpacing(2)
        loading_title = QLabel("Loading viewer")
        loading_title.setObjectName("SectionTitle")
        loading_title.setStyleSheet("font-size: 17px; color: #0f172a;")
        loading_title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self._loading_phase_label = QLabel("Preparing...")
        self._loading_phase_label.setObjectName("SectionNote")
        self._loading_phase_label.setStyleSheet("color: #64748b; font-size: 11px;")
        self._loading_phase_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        title_block_layout.addWidget(loading_title)
        title_block_layout.addWidget(self._loading_phase_label)
        top_row.addWidget(self._loading_spinner)
        top_row.addWidget(title_block, 1)
        self._loading_message_label = QLabel("Preparing native viewer...")
        self._loading_message_label.setAlignment(Qt.AlignCenter)
        self._loading_message_label.setWordWrap(True)
        self._loading_message_label.setStyleSheet("color: #475569;")
        self._loading_progress = QProgressBar()
        self._loading_progress.setRange(0, 100)
        self._loading_progress.setValue(0)
        self._loading_progress.setFormat("%p%")
        self._loading_progress.setTextVisible(True)
        self._loading_progress.setMinimumWidth(320)
        self._loading_progress.setFixedHeight(18)
        self._loading_progress.setStyleSheet(
            "QProgressBar {"
            "border: 1px solid rgba(15, 23, 42, 40);"
            "border-radius: 9px;"
            "background: rgba(15, 23, 42, 12);"
            "color: #0f172a;"
            "text-align: center;"
            "font-size: 10px;"
            "}"
            "QProgressBar::chunk {"
            "border-radius: 8px;"
            "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #10b981, stop:1 #0ea5e9);"
            "}"
        )
        loading_card_layout.addLayout(top_row)
        loading_card_layout.addWidget(self._loading_progress)
        self._loading_message_label.setAlignment(Qt.AlignCenter)
        self._loading_message_label.setStyleSheet("color: #334155; font-size: 11px;")
        loading_card_layout.addWidget(self._loading_message_label)
        loading_layout.addWidget(loading_card, 0, Qt.AlignHCenter)
        loading_layout.addStretch(1)
        self._viewer_stage = QWidget()
        stage_layout = QStackedLayout(self._viewer_stage)
        stage_layout.setStackingMode(QStackedLayout.StackingMode.StackAll)
        stage_layout.setContentsMargins(0, 0, 0, 0)
        stage_layout.addWidget(self._content_page)
        stage_layout.addWidget(self._loading_overlay)
        layout.addWidget(self._viewer_stage, 1)
        self._set_viewer_loading_state(False, phase="idle", progress=0, message=self._viewer_loading_message)
        self.setCentralWidget(central)

        if _BENCH_LOG_PATH:
            self._bench_rss_timer = QTimer(self)
            self._bench_rss_timer.setInterval(500)
            self._bench_rss_timer.timeout.connect(
                lambda: _bench_log("rss_sample", rss_mb=_current_process_memory_mb())
            )
            self._bench_rss_timer.start()

        if initial_path is not None and initial_path.exists():
            # Deferred one event-loop turn so the window paints first: loading
            # kicks off WebEngine creation + two parser threads, and doing that
            # inside the constructor delayed the first window paint to ~10 s
            # on a large model (measured; target is <1 s).
            QTimer.singleShot(0, lambda: self.load_source(initial_path))

    def _make_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table.horizontalHeader().setStretchLastSection(True)
        for column in range(len(headers)):
            if column == 0:
                table.setColumnWidth(column, 180)
            elif column == 1:
                table.setColumnWidth(column, 240)
            elif column == len(headers) - 1:
                table.setColumnWidth(column, 100)
            else:
                table.setColumnWidth(column, 140)
        return table

    def _detail_table_for_index(self, index: int) -> QTableWidget | None:
        tables = [
            getattr(self, "properties_table", None),
            getattr(self, "location_table", None),
            getattr(self, "classification_table", None),
            getattr(self, "relations_table", None),
        ]
        if 0 <= index < len(tables):
            return tables[index]
        return None

    def _detail_tab_key(self, index: int) -> str:
        keys = ("properties", "location", "classification", "relations")
        if 0 <= index < len(keys):
            return keys[index]
        return "properties"

    def _viewer_content_widgets(self) -> list[QWidget]:
        widgets: list[QWidget] = []
        for name in (
            "structure_tree",
            "geometry_preview",
            "tabs",
            "details_toggle_button",
            "log",
        ):
            widget = getattr(self, name, None)
            if isinstance(widget, QWidget):
                widgets.append(widget)
        return widgets

    def _set_viewer_interactive(self, enabled: bool) -> None:
        for widget in self._viewer_content_widgets():
            widget.setEnabled(enabled)
        if hasattr(self, "_content_page") and self._content_page is not None:
            self._content_page.setEnabled(enabled)

    def _set_viewer_loading_state(self, active: bool, *, phase: str, progress: int, message: str) -> None:
        self._viewer_ready = not active and phase != "error"
        self._viewer_loading_phase = phase
        self._viewer_loading_progress = int(max(0, min(100, progress)))
        self._viewer_loading_message = message
        loader_visible = active or phase == "error"
        phase_label = {
            "snapshot": "Reading IFC",
            "tree": "Building structure",
            "renderer": "Preparing 3D",
            "geometry": "Streaming geometry",
            "ready": "Ready",
            "error": "Load error",
        }.get(phase, "Loading")
        if hasattr(self, "_loading_message_label") and self._loading_message_label is not None:
            self._loading_message_label.setText(message)
        if hasattr(self, "_loading_phase_label") and self._loading_phase_label is not None:
            self._loading_phase_label.setText(phase_label)
        if hasattr(self, "_loading_progress") and self._loading_progress is not None:
            self._loading_progress.setValue(self._viewer_loading_progress)
        if hasattr(self, "_loading_overlay") and self._loading_overlay is not None:
            self._animate_loading_overlay(loader_visible)
        if loader_visible and hasattr(self, "_loading_spinner_timer") and self._loading_spinner_timer is not None:
            if not self._loading_spinner_timer.isActive():
                self._loading_spinner_timer.start()
        elif hasattr(self, "_loading_spinner_timer") and self._loading_spinner_timer is not None:
            self._loading_spinner_timer.stop()
            if hasattr(self, "_loading_spinner") and self._loading_spinner is not None:
                self._loading_spinner.setText("◐")
        self._set_viewer_interactive(not loader_visible)

    def _refresh_viewer_loading_state(self) -> None:
        if self._viewer_loading_phase == "error":
            self._set_viewer_loading_state(True, phase="error", progress=self._viewer_loading_progress, message=self._viewer_loading_message)
        elif self._viewer_ready:
            self._set_viewer_loading_state(False, phase="ready", progress=100, message=self._viewer_loading_message)
        else:
            self._set_viewer_loading_state(True, phase=self._viewer_loading_phase, progress=self._viewer_loading_progress, message=self._viewer_loading_message)

    def _animate_loading_overlay(self, visible: bool) -> None:
        if not hasattr(self, "_loading_opacity") or self._loading_opacity is None:
            return
        if hasattr(self, "_loading_fade") and self._loading_fade is not None:
            self._loading_fade.stop()
            if visible and hasattr(self, "_loading_overlay") and self._loading_overlay is not None:
                self._loading_overlay.setVisible(True)
            self._loading_opacity.setOpacity(1.0 if visible else 0.0)
            self._loading_fade.setStartValue(self._loading_opacity.opacity())
            self._loading_fade.setEndValue(1.0 if visible else 0.0)
            try:
                self._loading_fade.finished.disconnect()
            except (TypeError, RuntimeError):
                pass
            if not visible and hasattr(self, "_loading_overlay") and self._loading_overlay is not None:
                self._loading_fade.finished.connect(lambda: self._loading_overlay.setVisible(False))
            self._loading_fade.start()
        else:
            self._loading_opacity.setOpacity(1.0 if visible else 0.0)
            if hasattr(self, "_loading_overlay") and self._loading_overlay is not None:
                self._loading_overlay.setVisible(visible)

    def _advance_loading_spinner(self) -> None:
        if not hasattr(self, "_loading_spinner") or self._loading_spinner is None:
            return
        if not self._viewer_loading_phase or self._viewer_loading_phase == "ready":
            self._loading_spinner.setText("◐")
            return
        self._loading_spinner_index = (self._loading_spinner_index + 1) % len(self._loading_spinner_frames)
        self._loading_spinner.setText(self._loading_spinner_frames[self._loading_spinner_index])

    def _clear_checked_entity_cache(self) -> None:
        if not hasattr(self, "_checked_entity_ids") or self._checked_entity_ids is None:
            self._checked_entity_ids = []
        if not hasattr(self, "_checked_entity_id_counts") or self._checked_entity_id_counts is None:
            self._checked_entity_id_counts = {}
        if not hasattr(self, "_checked_entity_item_cache") or self._checked_entity_item_cache is None:
            self._checked_entity_item_cache = {}
        self._checked_entity_ids.clear()
        self._checked_entity_id_counts.clear()
        self._checked_entity_item_cache.clear()
        self._checked_entity_signature = ()

    def _cancel_reverse_selection_reveal(self) -> None:
        self._reverse_selection_generation += 1
        self._pending_reverse_selection_job = None
        self._reverse_tree_reveal_generation += 1
        if self._reverse_selection_worker_thread is not None and self._reverse_selection_worker_thread.isRunning():
            self._reverse_selection_worker_thread.requestInterruption()
        self._reverse_selection_worker = None
        self._reverse_tree_reveal_signature = None
        self._reverse_tree_reveal_ids = deque()
        if hasattr(self, "_reverse_tree_reveal_timer") and self._reverse_tree_reveal_timer is not None:
            self._reverse_tree_reveal_timer.stop()

    def _queue_reverse_selection_worker(self, local_id: int, *, selection_mode: str = "element") -> None:
        token = self._reverse_selection_generation + 1
        self._pending_reverse_selection_job = (token, local_id, selection_mode)
        QTimer.singleShot(
            0,
            lambda token=token, local_id=local_id, selection_mode=selection_mode: self._start_reverse_selection_worker(
                token,
                local_id,
                selection_mode=selection_mode,
            ),
        )

    def _start_reverse_selection_worker(self, token: int, local_id: int, *, selection_mode: str = "element") -> None:
        if self._index is None:
            return
        if self._pending_reverse_selection_job != (token, local_id, selection_mode):
            return
        self._pending_reverse_selection_job = None
        if self._reverse_selection_worker_thread is not None and self._reverse_selection_worker_thread.isRunning():
            self._reverse_selection_worker_thread.requestInterruption()
        self._reverse_selection_generation = token
        thread = QThread(self)
        worker = ReverseSelectionWorker(token, local_id, self._index, selection_mode)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_reverse_selection_worker_finished)
        worker.failed.connect(self._on_reverse_selection_worker_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._cleanup_reverse_selection_worker)
        self._reverse_selection_worker_thread = thread
        self._reverse_selection_worker = worker
        thread.start()

    def _cleanup_reverse_selection_worker(self) -> None:
        self._reverse_selection_worker_thread = None
        self._reverse_selection_worker = None

    def _on_reverse_selection_worker_finished(self, token: int, entity_id: int, ids: object) -> None:
        if token != self._reverse_selection_generation or not isinstance(ids, list):
            return
        expanded = [int(value) for value in ids if isinstance(value, int)]
        if not expanded:
            expanded = [entity_id]
        self._apply_selection(expanded, defer_tree_reveal=True)

    def _on_reverse_selection_worker_failed(self, token: int, entity_id: int, message: str) -> None:
        if token != self._reverse_selection_generation:
            return
        self._apply_selection([entity_id], defer_tree_reveal=True)

    def _queue_reverse_tree_reveal(self, ids: list[int]) -> None:
        if not ids:
            self._reverse_tree_reveal_signature = None
            self._reverse_tree_reveal_ids = deque()
            return
        signature = tuple(ids)
        if signature == self._reverse_tree_reveal_signature and self._reverse_tree_reveal_ids:
            return
        self._reverse_tree_reveal_generation += 1
        self._reverse_tree_reveal_signature = signature
        self._reverse_tree_reveal_ids = deque(ids)
        if not self._reverse_tree_reveal_timer.isActive():
            self._reverse_tree_reveal_timer.start(0)

    def _select_tree_items_for_ids(self, ids: list[int]) -> None:
        if not hasattr(self, "structure_tree"):
            return
        items: list[QTreeWidgetItem] = []
        seen: set[int] = set()
        for eid in ids:
            if eid in seen:
                continue
            seen.add(eid)
            item = self._item_by_entity.get(eid)
            if item is not None:
                items.append(item)
        if not items:
            return
        self.structure_tree.blockSignals(True)
        try:
            self.structure_tree.clearSelection()
            self.structure_tree.setCurrentItem(items[0])
            for item in items:
                item.setSelected(True)
            self.structure_tree.scrollToItem(items[0])
        finally:
            self.structure_tree.blockSignals(False)
        self._last_tree_selection_signature = tuple(eid for eid in ids if eid in self._item_by_entity)

    def _drain_reverse_tree_reveal(self) -> None:
        if self._index is None:
            self._reverse_tree_reveal_ids = deque()
            return
        generation = self._reverse_tree_reveal_generation
        batch_started_at = time.perf_counter()
        batch_count = 0
        while self._reverse_tree_reveal_ids:
            if generation != self._reverse_tree_reveal_generation:
                return
            entity_id = self._reverse_tree_reveal_ids.popleft()
            self._reveal_tree_item(entity_id)
            batch_count += 1
            if batch_count >= 6 or (time.perf_counter() - batch_started_at) >= 0.008:
                break
        if generation != self._reverse_tree_reveal_generation:
            return
        if self._reverse_tree_reveal_ids:
            if not self._reverse_tree_reveal_timer.isActive():
                self._reverse_tree_reveal_timer.start(0)
            return
        if self._reverse_tree_reveal_signature is not None:
            self._select_tree_items_for_ids(list(self._reverse_tree_reveal_signature))
        self._reverse_tree_reveal_signature = None

    def _record_checked_entity_id(self, entity_id: int) -> None:
        count = self._checked_entity_id_counts.get(entity_id, 0) + 1
        self._checked_entity_id_counts[entity_id] = count
        if count == 1:
            self._checked_entity_ids.append(entity_id)

    def _forget_checked_entity_id(self, entity_id: int) -> None:
        count = self._checked_entity_id_counts.get(entity_id, 0)
        if count <= 1:
            self._checked_entity_id_counts.pop(entity_id, None)
            try:
                self._checked_entity_ids.remove(entity_id)
            except ValueError:
                pass
            return
        self._checked_entity_id_counts[entity_id] = count - 1

    def _checked_entity_ids_for_item(self, item: QTreeWidgetItem) -> list[int]:
        entity_id = self._structure_item_entity_id(item)
        if entity_id is None or item.checkState(0) != Qt.CheckState.Checked:
            return []
        return [entity_id]

    def _sync_checked_entity_cache_for_item(self, item: QTreeWidgetItem) -> None:
        key = id(item)
        new_ids = self._checked_entity_ids_for_item(item)
        old_id = self._checked_entity_item_cache.get(key)
        new_id = new_ids[0] if new_ids else None
        if old_id == new_id:
            return
        if old_id is not None:
            self._forget_checked_entity_id(old_id)
        if new_id is not None:
            self._record_checked_entity_id(new_id)
            self._checked_entity_item_cache[key] = new_id
        else:
            self._checked_entity_item_cache.pop(key, None)

    def _refresh_checked_entity_cache_for_branch(self, item: QTreeWidgetItem) -> None:
        stack = [item]
        visited: list[QTreeWidgetItem] = []
        while stack:
            current = stack.pop()
            visited.append(current)
            for i in range(current.childCount()):
                stack.append(current.child(i))
        for current in visited:
            self._sync_checked_entity_cache_for_item(current)
        parent = item.parent()
        while parent is not None:
            self._sync_checked_entity_cache_for_item(parent)
            parent = parent.parent()

    def _reconcile_checked_entity_cache(self) -> None:
        self._clear_checked_entity_cache()
        if self._index is None or not hasattr(self, "structure_tree"):
            return
        iterator = QTreeWidgetItemIterator(self.structure_tree)
        while iterator.value():
            self._sync_checked_entity_cache_for_item(iterator.value())
            iterator += 1
        self._checked_entity_signature = tuple(self._checked_entity_ids)

    def _clear_selection_cache(self) -> None:
        if not hasattr(self, "_selection_expansion_cache") or self._selection_expansion_cache is None:
            self._selection_expansion_cache = {}
        self._selection_expansion_cache.clear()
        self._last_tree_selection_signature = None

    def _expanded_selection_ids(self, entity_id: int, *, selection_mode: str = "element") -> list[int]:
        if self._index is None:
            return [entity_id]
        if not hasattr(self, "_selection_expansion_cache") or self._selection_expansion_cache is None:
            self._selection_expansion_cache = {}
        key = (entity_id, selection_mode)
        cached = self._selection_expansion_cache.get(key)
        if cached is not None:
            return list(cached)
        expanded = collect_structure_selection_ids(self._index, entity_id, selection_mode=selection_mode)
        self._selection_expansion_cache[key] = list(expanded)
        return list(expanded)

    def _clear_detail_cache(self) -> None:
        if not hasattr(self, "_detail_cache") or self._detail_cache is None:
            self._detail_cache = {}
        self._detail_cache.clear()
        self._detail_request_token += 1
        self._pending_detail_request = None
        self._detail_refresh_token += 1
        self._pending_detail_refresh = None

    def _cached_detail_rows(self, entity_id: int, tab_index: int) -> list[tuple[str, ...]] | None:
        if not hasattr(self, "_detail_cache") or self._detail_cache is None:
            self._detail_cache = {}
        cache = self._detail_cache.get(entity_id)
        if cache is None:
            return None
        return cache.get(self._detail_tab_key(tab_index))

    def _store_detail_rows(self, entity_id: int, tab_index: int, rows: list[tuple[str, ...]]) -> None:
        if not hasattr(self, "_detail_cache") or self._detail_cache is None:
            self._detail_cache = {}
        cache = self._detail_cache.setdefault(entity_id, {})
        cache[self._detail_tab_key(tab_index)] = rows

    def _start_detail_request(self, entity_id: int, tab_index: int) -> None:
        token = self._detail_request_token + 1
        self._detail_request_token = token
        if self._detail_worker_thread is not None and self._detail_worker_thread.isRunning():
            self._pending_detail_request = (token, entity_id, tab_index)
            return
        self._launch_detail_worker(token, entity_id, tab_index)

    def _launch_detail_worker(self, token: int, entity_id: int, tab_index: int) -> None:
        if self._index is None:
            return
        thread = QThread(self)
        worker = DetailRowsWorker(token, entity_id, tab_index, self._index)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._on_detail_rows_ready)
        worker.failed.connect(self._on_detail_rows_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._clear_detail_worker_refs)
        self._detail_worker_thread = thread
        self._detail_worker = worker
        thread.start()

    def _clear_detail_worker_refs(self) -> None:
        self._detail_worker_thread = None
        self._detail_worker = None
        pending = self._pending_detail_request
        self._pending_detail_request = None
        if pending is not None:
            token, entity_id, tab_index = pending
            if token == self._detail_request_token:
                self._launch_detail_worker(token, entity_id, tab_index)

    def _on_detail_rows_ready(self, token: int, entity_id: int, tab_index: int, rows: object) -> None:
        if token != self._detail_request_token or entity_id != self._current_detail_entity_id:
            return
        if not isinstance(rows, list):
            return
        normalized_rows: list[tuple[str, ...]] = []
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) > 0:
                normalized_rows.append(tuple(str(value) for value in row))
        self._store_detail_rows(entity_id, tab_index, normalized_rows)
        table = self._detail_table_for_index(tab_index)
        if table is not None:
            self._set_table_rows(table, normalized_rows)

    def _on_detail_rows_failed(self, token: int, entity_id: int, tab_index: int, message: str) -> None:
        if token != self._detail_request_token or entity_id != self._current_detail_entity_id:
            return
        table = self._detail_table_for_index(tab_index)
        if table is not None:
            self._set_table_rows(table, [])
        if message:
            self.subtitle.setText(f"Details could not be loaded: {message}")

    def _render_detail_tab(self, entity_id: int, tab_index: int | None = None) -> None:
        if self._index is None or not hasattr(self, "tabs"):
            return
        index = self.tabs.currentIndex() if tab_index is None else tab_index
        table = self._detail_table_for_index(index)
        if table is None:
            return
        rows = self._cached_detail_rows(entity_id, index)
        if rows is not None:
            self._set_table_rows(table, rows)
            return
        self._set_table_rows(table, [])
        self._start_detail_request(entity_id, index)

    def _queue_detail_refresh(self, entity_id: int) -> None:
        if self._index is None:
            return
        self._detail_refresh_token += 1
        token = self._detail_refresh_token
        self._pending_detail_refresh = (token, entity_id)
        QTimer.singleShot(0, lambda: self._flush_pending_detail_refresh(token, entity_id))

    def _flush_pending_detail_refresh(self, token: int, entity_id: int) -> None:
        pending = self._pending_detail_refresh
        if pending != (token, entity_id):
            return
        if token != self._detail_refresh_token or entity_id != self._current_detail_entity_id:
            return
        self._pending_detail_refresh = None
        self._clear_details()
        self._render_detail_tab(entity_id)

    def _update_visible_details(self) -> None:
        entity_id = self._current_detail_entity_id
        if entity_id is None or self._index is None:
            return
        self._render_detail_tab(entity_id)

    def toggle_details_panel(self) -> None:
        if self._details_page is None or self.splitter is None:
            return
        visible = self._details_page.isVisible()
        if visible:
            self._details_splitter_saved_sizes = self.splitter.sizes()
            self._details_page.setVisible(False)
            if hasattr(self, "details_toggle_button"):
                self.details_toggle_button.setText("▸")
                self.details_toggle_button.setToolTip("Expand Details")
            sizes = self.splitter.sizes()
            left_size = sizes[0] if len(sizes) > 0 else 1
            viewer_size = sizes[1] if len(sizes) > 1 else 1
            self.splitter.setSizes([max(1, left_size), max(1, viewer_size), 0])
        else:
            self._details_page.setVisible(True)
            if hasattr(self, "details_toggle_button"):
                self.details_toggle_button.setText("▾")
                self.details_toggle_button.setToolTip("Collapse Details")
            if self._details_splitter_saved_sizes:
                self.splitter.setSizes(self._details_splitter_saved_sizes)
            else:
                self.splitter.setSizes([360, 820, 360])
        self._update_selection_action_state()

    def hide_selected(self) -> None:
        ids = self._selection_action_ids()
        if not ids or not hasattr(self, "geometry_preview"):
            return
        self.geometry_preview.set_visibility("hide", ids)

    def isolate_selected(self) -> None:
        ids = self._selection_action_ids()
        if not ids or not hasattr(self, "geometry_preview"):
            return
        self.geometry_preview.set_visibility("isolate", ids)

    def unhide_all(self) -> None:
        if not hasattr(self, "geometry_preview"):
            return
        self.geometry_preview.set_visibility("showAll", [])

    def clear_viewer_cache(self) -> None:
        """User-facing cache clear: geometry chunks + structure snapshots.
        Refused while background work is writing to the cache - deleting chunk
        files mid-extraction would corrupt the manifest being built."""
        geometry_thread = self.geometry_preview._worker_thread
        snapshot_running = self._snapshot_thread is not None and self._snapshot_thread.isRunning()
        geometry_running = geometry_thread is not None and geometry_thread.isRunning()
        if snapshot_running or geometry_running:
            self.subtitle.setText("Cache cannot be cleared while a model is loading - try again when loading finishes.")
            return
        freed = clear_viewer_caches()
        freed_mb = freed / (1024 * 1024)
        self.subtitle.setText(
            f"Viewer cache cleared ({freed_mb:.0f} MB freed). The next model load will be a cold one."
        )
        self._log(f"Cache cleared: {freed_mb:.1f} MB freed.")

    def _on_selection_mode_toggled(self, checked: bool) -> None:
        self._selection_mode = "assembly" if checked else "element"
        self.selection_mode_button.setText("Selection: Assembly" if checked else "Selection: Element")
        # Re-apply the active selection under the new mode so the toggle takes
        # effect immediately, not only on the next click.
        active_id = getattr(self, "_selected_entity_id", None)
        if active_id is not None:
            expanded = self._expanded_selection_ids(active_id, selection_mode=self._selection_mode)
            self._apply_selection(expanded or [active_id], defer_tree_reveal=True)

    def zoom_selected(self) -> None:
        ids = self._selection_action_ids()
        if not ids or not hasattr(self, "geometry_preview"):
            return
        # Pass the full expanded selection (assembly members, checked basket)
        # so Zoom In frames everything that is actually highlighted, not just
        # the first id.
        self.geometry_preview.focus_selected(ids)

    def _bring_to_front(self) -> None:
        """Restore and foreground the viewer when the host opens/reloads it."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self, 1500)

    def closeEvent(self, event) -> None:  # noqa: N802
        geometry_thread = self.geometry_preview._worker_thread
        snapshot_running = self._snapshot_thread is not None and self._snapshot_thread.isRunning()
        geometry_running = geometry_thread is not None and geometry_thread.isRunning()
        if snapshot_running or geometry_running:
            event.ignore()
            self._close_pending = True
            self.subtitle.setText("Finishing background viewer work before closing...")
            if isinstance(self.geometry_preview._worker, StreamingGeometryWorker):
                self.geometry_preview._worker.cancel()
            QTimer.singleShot(100, self._finish_pending_close)
            return
        self.geometry_preview._geometry_server.stop()
        super().closeEvent(event)

    def _finish_pending_close(self) -> None:
        if not self._close_pending:
            return
        snapshot_running = self._snapshot_thread is not None and self._snapshot_thread.isRunning()
        geometry_thread = self.geometry_preview._worker_thread
        geometry_running = geometry_thread is not None and geometry_thread.isRunning()
        if snapshot_running or geometry_running:
            QTimer.singleShot(100, self._finish_pending_close)
            return
        self._close_pending = False
        self.close()

    def _log(self, text: str) -> None:
        self.log.append(text)

    def _on_view_tab_changed(self, index: int) -> None:
        if index == 1 and hasattr(self, "geometry_preview"):
            self.geometry_preview.activate_3d()

    def _set_table_rows(self, table: QTableWidget, rows: Sequence[tuple[str, ...]]) -> None:
        table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            table.setRowCount(len(rows))
            for row_idx, row in enumerate(rows):
                for col_idx, value in enumerate(row):
                    item = QTableWidgetItem(str(value))
                    table.setItem(row_idx, col_idx, item)
        finally:
            table.setUpdatesEnabled(True)
            table.blockSignals(False)

    def _clear_details(self) -> None:
        for table_name in ("properties_table", "location_table", "classification_table", "relations_table"):
            table = getattr(self, table_name, None)
            if table is not None:
                self._set_table_rows(table, [])

    def _selection_action_ids(self) -> list[int]:
        ids = [entity_id for entity_id in getattr(self, "_current_selection_ids", []) if isinstance(entity_id, int)]
        if ids:
            return ids
        selected_entity_id = getattr(self, "_selected_entity_id", None)
        if selected_entity_id is not None:
            return [selected_entity_id]
        return []

    def _update_selection_action_state(self) -> None:
        enabled = bool(self._selection_action_ids())
        for button_name in ("zoom_button", "hide_button", "isolate_button"):
            button = getattr(self, button_name, None)
            if button is not None:
                button.setEnabled(enabled)
        unhide_button = getattr(self, "unhide_button", None)
        if unhide_button is not None:
            unhide_button.setEnabled(True)
        details_button = getattr(self, "details_button", None)
        details_page = getattr(self, "_details_page", None)
        if details_button is not None:
            visible = bool(details_page.isVisible()) if details_page is not None else True
            details_button.setText("Hide Details" if visible else "Show Details")

    def _apply_selection(self, ids: list[int], *, defer_tree_reveal: bool = False) -> None:
        """Apply a (possibly multi-id) selection: tree highlight + Details
        (first id, matching legacy "active row" semantics under multi-select)
        + 3D highlight via the already-loaded scene. Never reloads the scene -
        see docs/DECISIONS.md #18 (this replaces the old _select_entity, which
        called geometry_preview.load_source() and destroyed the fully-streamed
        model on every selection).

        Tree mutations are wrapped in blockSignals() so this can be called
        from an IPC-originated set_selection without the resulting
        itemSelectionChanged re-emitting a spurious selection_changed event
        back to the host - see docs/DECISIONS.md #18's echo-window note.
        """
        if not ids or self._index is None:
            self._cancel_reverse_selection_reveal()
            self._selected_entity_id = None
            self._current_selection_ids = []
            self._current_detail_entity_id = None
            self.structure_tree.blockSignals(True)
            self.structure_tree.clearSelection()
            self.structure_tree.blockSignals(False)
            self._clear_details()
            if hasattr(self, "geometry_preview"):
                self.geometry_preview.set_selection([])
            self._update_selection_action_state()
            return
        if not defer_tree_reveal:
            self._cancel_reverse_selection_reveal()
        self._selected_entity_id = ids[0]
        self._current_selection_ids = list(dict.fromkeys(ids))
        self._current_detail_entity_id = ids[0]
        if hasattr(self, "geometry_preview"):
            self.geometry_preview.set_selection(ids)
        self._queue_detail_refresh(ids[0])
        self._update_selection_action_state()
        if defer_tree_reveal:
            if ids[0] in self._item_by_entity:
                self._select_tree_items_for_ids([ids[0]])
            self._queue_reverse_tree_reveal(ids)
            return

        items: list[QTreeWidgetItem] = []
        seen: set[int] = set()
        for eid in ids:
            if eid in seen:
                continue
            seen.add(eid)
            item = self._item_by_entity.get(eid)
            if item is None:
                item = self._reveal_tree_item(eid)
            if item is not None:
                items.append(item)
        if not items:
            return

        self.structure_tree.blockSignals(True)
        try:
            self.structure_tree.clearSelection()
            self.structure_tree.setCurrentItem(items[0])
            for item in items:
                item.setSelected(True)
            self.structure_tree.scrollToItem(items[0])
        finally:
            self.structure_tree.blockSignals(False)

    def _on_geometry_element_clicked(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json)
        except (TypeError, ValueError):
            return
        local_id = data.get("localId")
        cleared = bool(data.get("cleared"))
        if cleared or not isinstance(local_id, int):
            self._apply_selection([])
            self._emit_event("selection_changed", {"cleared": True, "localId": None, "entity_id": None, "properties": {}})
            return
        apply_started_at = time.perf_counter()
        self._apply_selection([local_id], defer_tree_reveal=True)
        _bench_log(
            "click_apply_selection",
            ms=(time.perf_counter() - apply_started_at) * 1000.0,
            entity_id=local_id,
        )
        self._queue_reverse_selection_worker(local_id, selection_mode=self._selection_mode)
        self._emit_event(
            "selection_changed",
            {
                "entity_id": local_id,
                "localId": local_id,
                "cleared": False,
                "properties": {},
            },
        )

    def _on_tree_selection_changed(self) -> None:
        # Multi-select comes for free from Qt's own ExtendedSelection mode
        # (Ctrl+click / Shift+click) - selectedItems() already reflects it,
        # no anchor-based bookkeeping needed since this tree is never lazily
        # populated (unlike the legacy tree). See docs/DECISIONS.md #18.
        items = self.structure_tree.selectedItems()
        raw_ids = [item.data(0, Qt.ItemDataRole.UserRole) for item in items]
        raw_ids = [eid for eid in raw_ids if isinstance(eid, int)]
        if not raw_ids:
            self._last_tree_selection_signature = None
            return
        signature = tuple(raw_ids)
        if signature == self._last_tree_selection_signature:
            return
        self._last_tree_selection_signature = signature
        expanded: list[int] = []
        seen: set[int] = set()
        for eid in raw_ids:
            for expanded_id in self._expanded_selection_ids(eid, selection_mode=self._selection_mode):
                if expanded_id not in seen:
                    seen.add(expanded_id)
                    expanded.append(expanded_id)
        primary_id = raw_ids[0]
        self._selected_entity_id = primary_id
        self._current_selection_ids = list(expanded)
        self._current_detail_entity_id = primary_id
        if hasattr(self, "geometry_preview"):
            self.geometry_preview.set_selection(expanded)
        self._queue_detail_refresh(primary_id)
        self._update_selection_action_state()
        self._emit_event(
            "selection_changed",
            {
                "entity_id": primary_id,
                "localId": primary_id,
                "cleared": False,
                "properties": {},
            },
        )

    def _on_details_tab_changed(self, index: int) -> None:
        if self._current_detail_entity_id is None:
            return
        self._render_detail_tab(self._current_detail_entity_id, index)

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        # Checkbox basket, independent of active-row/Details selection above -
        # by construction (this handler never touches _selected_entity_id/
        # _show_entity), checking a box can never steal active-row focus,
        # matching the legacy viewer's active-row/checkbox-basket separation
        # (docs/DECISIONS.md #8) without needing to port that separation
        # explicitly. It DOES drive the 3D highlight though (merged with
        # whatever the active row is, mirroring legacy's
        # _on_structure_item_changed -> _merge_selection_ids pattern) - the
        # checkbox basket's whole point is to let the user visually build up
        # a highlighted set, that's not the same as changing what Details
        # shows.
        if column != 0 or self._checkbox_updating:
            return
        self._checkbox_updating = True
        # The cascade below periodically calls QApplication.processEvents()
        # to avoid blocking the Qt event loop long enough to trip Windows'
        # ApplicationHang watchdog on a large subtree (docs/DECISIONS.md #18).
        # Disabling the tree for the duration prevents a queued user click
        # from being processed reentrantly mid-cascade while blockSignals()
        # is active - such a click's own itemSelectionChanged/itemChanged
        # would otherwise be silently dropped (blockSignals does not defer
        # signals, it discards them), effectively losing the click.
        self.structure_tree.setEnabled(False)
        try:
            self.structure_tree.blockSignals(True)
            state = item.checkState(0)
            self._set_checkbox_subtree_state(item, state)
            self._update_checkbox_parent_state(item.parent())
            self.structure_tree.blockSignals(False)
            self._refresh_checked_entity_cache_for_branch(item)
            active_ids = [self._selected_entity_id] if self._selected_entity_id is not None else []
            merged_ids: list[int] = []
            seen: set[int] = set()
            for eid in active_ids + self._checked_entity_ids:
                if eid not in seen:
                    seen.add(eid)
                    merged_ids.append(eid)
            self._checked_entity_signature = tuple(self._checked_entity_ids)
            self._current_selection_ids = list(merged_ids)
            if hasattr(self, "geometry_preview"):
                self.geometry_preview.set_selection(merged_ids)
            self._update_selection_action_state()
        finally:
            self._checkbox_updating = False
            self.structure_tree.setEnabled(True)

    def _set_checkbox_subtree_state(self, item: QTreeWidgetItem, state: Qt.CheckState) -> None:
        # Iterative, not recursive, and yields to the Qt event loop
        # periodically (see docs/DECISIONS.md #18's follow-up note) - checking
        # a spatial container (Project/Site/Building/Storey) can cascade to
        # tens of thousands of tree items on a real model. Each
        # checkState()/setCheckState() call crosses the Python/C++ boundary;
        # doing that uninterrupted for the whole subtree was blocking the Qt
        # main thread long enough to trip Windows' ApplicationHang watchdog.
        stack = [item]
        processed = 0
        while stack:
            current = stack.pop()
            if current.checkState(0) != state:
                current.setCheckState(0, state)
            if state != Qt.CheckState.PartiallyChecked:
                for i in range(current.childCount()):
                    stack.append(current.child(i))
            processed += 1
            if processed % 500 == 0:
                QApplication.processEvents()

    def _update_checkbox_parent_state(self, item: QTreeWidgetItem | None) -> None:
        # Previously built a full child_states list via a list comprehension
        # over ALL of item's children before checking anything - a "Walls"
        # group (or any parent) with thousands of direct children meant this
        # ran full-cost on every single checkbox click on ANY of its members,
        # not just on large-subtree clicks - the gap _set_checkbox_subtree_state
        # and _collect_checked_entity_ids were already fixed for (see
        # docs/DECISIONS.md #18's third QA-round note). Now short-circuits as
        # soon as the result is determined (mixed states -> PartiallyChecked)
        # and yields to the event loop periodically for the pathological case
        # where a determination still requires scanning many children.
        while item is not None:
            child_count = item.childCount()
            if child_count == 0:
                item = item.parent()
                continue
            saw_checked = False
            saw_unchecked = False
            new_state: Qt.CheckState | None = None
            for i in range(child_count):
                state = item.child(i).checkState(0)
                if state == Qt.CheckState.PartiallyChecked:
                    new_state = Qt.CheckState.PartiallyChecked
                    break
                if state == Qt.CheckState.Checked:
                    saw_checked = True
                else:
                    saw_unchecked = True
                if saw_checked and saw_unchecked:
                    new_state = Qt.CheckState.PartiallyChecked
                    break
                if (i + 1) % 500 == 0:
                    QApplication.processEvents()
            if new_state is None:
                new_state = Qt.CheckState.Checked if saw_checked else Qt.CheckState.Unchecked
            if item.checkState(0) != new_state:
                item.setCheckState(0, new_state)
            item = item.parent()

    def _collect_checked_entity_ids(self) -> list[int]:
        # Runs after every single checkbox toggle - same hang risk as the
        # subtree cascade above (full-tree Qt iteration, ~24k+ items on a
        # real model), so it gets the same periodic processEvents() yield.
        ids: list[int] = []
        iterator = QTreeWidgetItemIterator(self.structure_tree)
        processed = 0
        while iterator.value():
            item = iterator.value()
            if item.checkState(0) == Qt.CheckState.Checked:
                entity_id = item.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(entity_id, int):
                    ids.append(entity_id)
            iterator += 1
            processed += 1
            if processed % 500 == 0:
                QApplication.processEvents()
        return ids

    def _emit_event(self, event: str, payload: dict[str, object]) -> None:
        _send_message({"type": "event", "event": event, "payload": payload})

    def _emit_load_status(
        self,
        phase: str,
        progress: int,
        message: str,
        *,
        source: Path | None = None,
        token: int | None = None,
    ) -> None:
        phase_key = str(phase or "loading")
        progress_value = int(max(0, min(100, progress)))
        if phase_key == "ready":
            self._viewer_ready = True
        elif phase_key != "error":
            self._viewer_ready = False
        if phase_key == "ready":
            self._set_viewer_loading_state(False, phase=phase_key, progress=progress_value, message=message)
        elif phase_key == "error":
            self._set_viewer_loading_state(True, phase=phase_key, progress=progress_value, message=message)
        else:
            self._set_viewer_loading_state(True, phase=phase_key, progress=progress_value, message=message)
        self.subtitle.setText(message)
        self._emit_event(
            "load_status",
            {
                "source": str(source or self._source_path or ""),
                "phase": phase_key,
                "progress": progress_value,
                "message": message,
                "load_token": self._load_token if token is None else token,
            },
        )

    def _on_geometry_load_status(self, phase: str, progress: int, message: str) -> None:
        self._emit_load_status(phase, progress, message)

    def _on_geometry_load_failed(self, message: str) -> None:
        self._emit_event(
            "load_failed",
            {
                "source": str(self._source_path or ""),
                "phase": "geometry",
                "progress": 0,
                "message": message,
                "load_token": self._load_token,
            },
        )
        self._emit_load_status("error", 0, f"3D load failed: {message}")

    def _emit_response(self, request_id: int | None, status: str, payload: dict[str, object] | None = None) -> None:
        message: dict[str, object] = {"type": "response", "status": status}
        if request_id is not None:
            message["id"] = request_id
        if payload is not None:
            message["payload"] = payload
        _send_message(message)

    def _load_snapshot(
        self,
        snapshot: dict[str, object],
        *,
        source_path: Path | None = None,
        snapshot_path: Path | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self._snapshot = snapshot
        self._snapshot_metadata = metadata
        self._clear_detail_cache()
        self._clear_selection_cache()
        self._clear_checked_entity_cache()
        self._cancel_reverse_selection_reveal()
        self._current_detail_entity_id = None
        self._source_path = source_path or (Path(str(snapshot.get("source"))) if snapshot.get("source") else None)
        self._snapshot_path = snapshot_path
        self._index = IfcStructureIndex.from_snapshot(snapshot)
        self._item_by_entity.clear()
        self.structure_tree.clear()
        self.header.setText(self._source_path.name if self._source_path else "Native viewer-process ready")
        self.subtitle.setText(
            f"Snapshot ready: {snapshot.get('entity_count', 0)} nodes, "
            f"{snapshot.get('element_count', 0)} elements."
        )
        self._build_tree()
        if hasattr(self, "geometry_preview") and self._source_path is not None:
            self.geometry_preview.prepare_source(self._source_path)
        self._log(f"Snapshot loaded: {self._source_path or 'snapshot'}")
        self._emit_event(
            "snapshot_ready",
            {
                "source": str(self._source_path) if self._source_path else "",
                "snapshot_path": str(self._snapshot_path) if self._snapshot_path else "",
                "entity_count": snapshot.get("entity_count", 0),
                "element_count": snapshot.get("element_count", 0),
                **(metadata or {}),
            },
        )
        self._refresh_viewer_loading_state()

    def _build_tree(self) -> None:
        if self._index is None:
            return
        self._item_by_entity.clear()
        self.structure_tree.blockSignals(True)
        try:
            self.structure_tree.clear()
            roots = self._index.iter_spatial_roots()
            if not roots:
                roots = sorted(self._index.root_projects)
            for root_id in roots:
                if self._index.node_kind(root_id) in SPATIAL_TYPES:
                    self._add_tree_item(None, root_id)
        finally:
            self.structure_tree.blockSignals(False)

    def _structure_item_entity_id(self, item: QTreeWidgetItem) -> int | None:
        raw = item.data(0, Qt.ItemDataRole.UserRole)
        return raw if isinstance(raw, int) else None

    def _structure_expandable_children(self, entity_id: int) -> list[int]:
        if self._index is None:
            return []
        entity_kind = self._index.node_kind(entity_id)
        children: list[int] = []
        seen: set[int] = set()
        source_ids: list[int] = []
        if entity_kind == "IFCBUILDINGSTOREY":
            source_ids.extend(
                child_id
                for child_id in self._index.contained_by_storey.get(entity_id, [])
                if isinstance(child_id, int)
            )
        source_ids.extend(
            child_id
            for child_id in self._index.children_by_parent.get(entity_id, [])
            if isinstance(child_id, int)
        )
        for child_id in source_ids:
            if child_id in seen:
                continue
            kind = self._index.node_kind(child_id)
            # A storey's contained elements AND an assembly's aggregated
            # members (IfcRelAggregates, same relationship the spatial chain
            # uses) can be any product type, not just spatial containers or
            # nested assemblies - restricting to SPATIAL_TYPES here silently
            # dropped every real member (beams/columns/connections/...) of an
            # IfcElementAssembly, leaving it permanently childless in the tree.
            if (
                entity_kind not in ("IFCBUILDINGSTOREY", "IFCELEMENTASSEMBLY")
                and kind not in SPATIAL_TYPES
                and kind != "IFCELEMENTASSEMBLY"
            ):
                continue
            if kind in {"IFCPROPERTYSET", "IFCELEMENTQUANTITY", "IFCRELDEFINESBYPROPERTIES"}:
                continue
            seen.add(child_id)
            children.append(child_id)
        return sorted(children, key=lambda eid: self._index._display_name(eid).lower())

    def _structure_item_is_expandable(self, entity_id: int) -> bool:
        return bool(self._structure_expandable_children(entity_id))

    def _add_tree_item(self, parent: QTreeWidgetItem | None, entity_id: int) -> QTreeWidgetItem:
        assert self._index is not None
        row = self._index.element_row(entity_id)
        item = QTreeWidgetItem(list(row))
        item.setData(0, Qt.ItemDataRole.UserRole, entity_id)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, False)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        self._item_by_entity[entity_id] = item
        if parent is None:
            self.structure_tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        if self._structure_item_is_expandable(entity_id):
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            placeholder = QTreeWidgetItem(["", "Loading members", "", ""])
            placeholder.setFlags(placeholder.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            item.addChild(placeholder)
        else:
            item.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        return item

    def _populate_tree_children(self, item: QTreeWidgetItem, entity_id: int) -> None:
        if self._index is None:
            return
        if item.data(0, Qt.ItemDataRole.UserRole + 1) is True:
            return
        if item.childCount() == 1 and item.child(0).text(1) == "Loading members":
            item.takeChildren()
        for child_id in self._structure_expandable_children(entity_id):
            if self._item_by_entity.get(child_id) is not None:
                continue
            self._add_tree_item(item, child_id)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, True)

    def _on_structure_item_expanded(self, item: QTreeWidgetItem) -> None:
        entity_id = self._structure_item_entity_id(item)
        if entity_id is None:
            return
        self._populate_tree_children(item, entity_id)

    def _reveal_tree_item(self, entity_id: int) -> QTreeWidgetItem | None:
        if self._index is None:
            return None
        item = self._item_by_entity.get(entity_id)
        if item is not None:
            return item
        chain: list[int] = [entity_id]
        current = self._index.parent_by_child.get(entity_id)
        while current is not None and current not in chain:
            chain.append(current)
            current = self._index.parent_by_child.get(current)
        chain.reverse()
        root_id = next((item_id for item_id in chain if self._index.node_kind(item_id) in SPATIAL_TYPES), None)
        if root_id is None:
            return None
        parent_item = self._item_by_entity.get(root_id)
        if parent_item is None:
            parent_item = self._add_tree_item(None, root_id)
        root_index = chain.index(root_id)
        for child_entity in chain[root_index + 1 :]:
            parent_entity = self._structure_item_entity_id(parent_item)
            if parent_entity is not None:
                self._populate_tree_children(parent_item, parent_entity)
            child_item = self._item_by_entity.get(child_entity)
            if child_item is None:
                child_item = next(
                    (
                        parent_item.child(i)
                        for i in range(parent_item.childCount())
                        if self._structure_item_entity_id(parent_item.child(i)) == child_entity
                    ),
                    None,
                )
            if child_item is None:
                return None
            parent_item.setExpanded(True)
            parent_item = child_item
        return parent_item

    def _show_entity(self, entity_id: int) -> None:
        if self._index is None:
            return
        self._current_detail_entity_id = entity_id
        self._render_detail_tab(entity_id)

    def load_source(self, source: Path) -> int:
        source = source.resolve()
        self._load_token += 1
        token = self._load_token
        self._source_path = source
        _bench_log("load_requested", source=str(source))
        self.header.setText(source.name)
        self._set_viewer_loading_state(True, phase="snapshot", progress=5, message="Reading IFC structure...")
        self._log(f"Loading source IFC: {source}")
        self._emit_load_status("snapshot", 5, "Reading IFC structure...", source=source, token=token)
        # Structure snapshot and geometry extraction read the same file with
        # two independent parsers (IfcProcessor / ifcopenshell). Sequencing
        # them cost ~20 s of cold start on a 370 MB model (geometry only began
        # after the snapshot finished), so geometry now starts immediately in
        # parallel - GeometryPreviewWidget queues it internally until the
        # renderer page is ready.
        self.geometry_preview.load_source(source)
        if self._snapshot_thread is not None and self._snapshot_thread.isRunning():
            self._pending_snapshot = (token, source)
            return token
        self._start_snapshot_worker(token, source)
        return token

    def _start_snapshot_worker(self, token: int, source: Path) -> None:
        thread = QThread(self)
        worker = SnapshotWorker(token, source)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self._on_snapshot_completed)
        worker.failed.connect(self._on_snapshot_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_snapshot_thread_finished)
        self._snapshot_thread = thread
        self._snapshot_worker = worker
        thread.start()

    def _on_snapshot_completed(
        self,
        token: int,
        source: object,
        snapshot_file: object,
        snapshot: object,
        metadata: object,
    ) -> None:
        if token != self._load_token or not isinstance(source, Path) or not isinstance(snapshot, dict):
            return
        snapshot_path = snapshot_file if isinstance(snapshot_file, Path) else Path(str(snapshot_file))
        snapshot_meta = metadata if isinstance(metadata, dict) else {}
        cache_state = "cache hit" if snapshot_meta.get("cache_hit") else "cache miss"
        elapsed_ms = snapshot_meta.get("elapsed_ms")
        memory_mb = snapshot_meta.get("process_rss_mb")
        cache_bytes = snapshot_meta.get("cache_bytes")
        metric_bits: list[str] = []
        if isinstance(memory_mb, (int, float)):
            metric_bits.append(f"rss {float(memory_mb):.1f} MB")
        if isinstance(cache_bytes, (int, float)):
            metric_bits.append(f"cache {float(cache_bytes) / 1_048_576.0:.1f} MB")
        metric_suffix = f", {', '.join(metric_bits)}" if metric_bits else ""
        if isinstance(elapsed_ms, (int, float)):
            detail = f"Building structure tree... ({cache_state}, {elapsed_ms:.0f} ms{metric_suffix})"
        else:
            detail = f"Building structure tree... ({cache_state}{metric_suffix})"
        _bench_log(
            "structure_ready",
            cache_hit=bool(snapshot_meta.get("cache_hit")),
            elapsed_ms=elapsed_ms if isinstance(elapsed_ms, (int, float)) else None,
        )
        self._emit_load_status("tree", 35, detail, source=source, token=token)
        self._snapshot_path = snapshot_path
        self._load_snapshot(snapshot, source_path=source, snapshot_path=snapshot_path, metadata=snapshot_meta)
        _bench_log("tree_ready")
        # Geometry extraction already started in load_source(), in parallel
        # with this snapshot - do NOT call geometry_preview.load_source()
        # again here: it would bump the load generation and restart the
        # extraction that is already streaming.
        self._emit_load_status("renderer", 50, "Starting 3D renderer...", source=source, token=token)

    def _on_snapshot_failed(self, token: int, source: object, message: str) -> None:
        if token != self._load_token:
            return
        source_path = source if isinstance(source, Path) else Path(str(source))
        self._emit_event(
            "load_failed",
            {
                "source": str(source_path),
                "phase": "snapshot",
                "progress": 0,
                "message": message,
                "load_token": token,
            },
        )
        self._emit_load_status("error", 0, f"IFC load failed: {message}", source=source_path, token=token)

    def _on_snapshot_thread_finished(self) -> None:
        self._snapshot_thread = None
        self._snapshot_worker = None
        pending, self._pending_snapshot = self._pending_snapshot, None
        if pending is not None:
            token, source = pending
            if token == self._load_token:
                self._start_snapshot_worker(token, source)

    def handle_command(self, message: dict[str, object]) -> None:
        command = str(message.get("command") or "")
        request_id = message.get("id")
        try:
            request_id_int = int(request_id) if request_id is not None else None
        except (TypeError, ValueError):
            request_id_int = None
        payload = message.get("payload")
        if not isinstance(payload, dict):
            payload = {}

        if command == "heartbeat":
            self._emit_response(
                request_id_int,
                "ok",
                {
                    "status": "alive",
                    "source": str(self._source_path) if self._source_path else "",
                    "snapshot_path": str(self._snapshot_path) if self._snapshot_path else "",
                },
            )
            return
        if command == "load_model":
            path_text = str(payload.get("path") or "")
            if not path_text:
                self._emit_response(request_id_int, "error", {"error": "Missing path"})
                return
            source = Path(path_text)
            try:
                source_exists = source.is_file()
            except OSError as exc:
                self._emit_response(request_id_int, "error", {"error": f"Cannot access file: {source}: {exc}"})
                return
            if not source_exists:
                self._emit_response(request_id_int, "error", {"error": f"Missing file: {source}"})
                return
            self._bring_to_front()
            token = self.load_source(source)
            self._emit_response(
                request_id_int,
                "accepted",
                {
                    "source": str(source.resolve()),
                    "load_token": token,
                },
            )
            return
        if command == "request_snapshot":
            path_text = str(payload.get("path") or "")
            if not path_text:
                self._emit_response(request_id_int, "error", {"error": "Missing path"})
                return
            source = Path(path_text)
            try:
                source_exists = source.is_file()
            except OSError as exc:
                self._emit_response(request_id_int, "error", {"error": f"Cannot access file: {source}: {exc}"})
                return
            if not source_exists:
                self._emit_response(request_id_int, "error", {"error": f"Missing file: {source}"})
                return
            self.load_source(source)
            self._emit_response(
                request_id_int,
                "ok",
                {
                    "snapshot_path": str(self._snapshot_path) if self._snapshot_path else "",
                    "entity_count": self._snapshot.get("entity_count", 0) if self._snapshot else 0,
                    "element_count": self._snapshot.get("element_count", 0) if self._snapshot else 0,
                    **(self._snapshot_metadata or {}),
                },
            )
            return
        if command == "set_selection":
            ids = payload.get("ids")
            # Ids arriving over IPC are trusted as already fully expanded
            # (assembly members etc.) by the host's own selection logic before
            # it called set_selection - do not re-expand here, that could
            # double-apply or diverge from the host's selection_mode.
            selected_ids = [int(v) for v in ids if isinstance(v, int)] if isinstance(ids, list) else []
            self._apply_selection(selected_ids)
            self._emit_response(request_id_int, "ok", {"selected_ids": selected_ids})
            return
        if command == "set_visibility":
            action = str(payload.get("action") or "")
            ids = payload.get("ids")
            visibility_ids = [int(v) for v in ids if isinstance(v, int)] if isinstance(ids, list) else []
            self.subtitle.setText(f"Visibility action received: {action}")
            if hasattr(self, "geometry_preview"):
                self.geometry_preview.set_visibility(action, visibility_ids)
            self._emit_response(request_id_int, "ok", {"action": action, "ids": visibility_ids})
            return
        if command == "get_properties":
            entity_id = payload.get("entity_id")
            if not isinstance(entity_id, int) or self._index is None:
                self._emit_response(request_id_int, "error", {"error": "Missing entity_id"})
                return
            self._emit_response(
                request_id_int,
                "ok",
                {"entity_id": entity_id, "properties": self._index.selected_properties(entity_id)},
            )
            return
        if command == "shutdown":
            self._emit_response(request_id_int, "ok", {"status": "shutting down"})
            QApplication.instance().quit()
            return
        self._emit_response(request_id_int, "error", {"error": f"Unknown command: {command}"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Native IFC viewer-process.")
    parser.add_argument("--ipc", action="store_true", help="Enable stdin/stdout JSON IPC.")
    parser.add_argument("--path", type=Path, default=None, help="Optional IFC path to open immediately.")
    args, _rest = parser.parse_known_args(argv)

    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")

    # Fairer GIL handoff (default 5 ms): during extraction the streaming
    # worker's numpy/serialize work competes with the chunk HTTP server thread
    # in this same process; a shorter switch interval keeps chunk downloads
    # from stalling behind long GIL-holding stretches.
    sys.setswitchinterval(0.001)

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

    app = QApplication(sys.argv)
    window = NativeViewerWindow(args.path)
    window.show()
    _bench_log("window_shown")
    if _BENCH_LOG_PATH:
        QTimer.singleShot(0, lambda: _bench_log("event_loop_responsive"))
    _send_message({"type": "status", "status": "ready", "payload": {"ipc": bool(args.ipc)}})

    if args.ipc:
        reader = StdinReader()
        thread = QThread()
        reader.moveToThread(thread)
        thread.started.connect(reader.run)
        def _handle_line(line: str) -> None:
            if not line.strip():
                return
            try:
                message = json.loads(line)
            except Exception as exc:
                _send_message({"type": "response", "status": "error", "payload": {"error": str(exc)}})
                return
            if isinstance(message, dict):
                window.commandReceived.emit(message)

        reader.lineReceived.connect(_handle_line)
        reader.finished.connect(thread.quit)
        window._ipc_reader = reader  # type: ignore[attr-defined]
        window._ipc_reader_thread = thread  # type: ignore[attr-defined]
        thread.start()
        app.aboutToQuit.connect(thread.quit)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
