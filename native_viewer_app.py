from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QThread, QUrl, Signal, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QTreeWidgetItemIterator,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ifc_backend import build_snapshot, snapshot_cache_path
from ifc_structure_index import IfcStructureIndex
from ifc_visibility import collect_structure_selection_ids
from native_geometry import PreviewMesh, extract_preview_meshes
from native_geometry_stream import GeometryChunk, serialize_chunk, stream_geometry
from process_ifc_ui import APP_NAME, ROOT
from viewer_web import ViewerBridge
from workspace_server import WorkspaceFileServer

try:
    from PySide6.QtWebChannel import QWebChannel
except ImportError:  # pragma: no cover - fallback for stripped builds
    QWebChannel = None


SPATIAL_TYPES = {"IFCPROJECT", "IFCSITE", "IFCBUILDING", "IFCBUILDINGSTOREY"}
GEOMETRY_CHUNK_CACHE_ROOT = ROOT / ".cache" / "native_viewer_geometry"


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
            self.finished.emit()
        except Exception as exc:
            self.failed.emit(str(exc))


def _session_chunk_dir(source: Path) -> Path:
    """Deterministic scratch directory for one source file's geometry chunks,
    under ROOT so WorkspaceFileServer's relative_to(root) sandboxing accepts it
    without modification. Not a content-addressed cache across runs (chunks are
    regenerated on every load in this version) - just a stable, debuggable
    location, cleared at the start of each streaming load."""
    digest = hashlib.sha1(str(source.resolve()).encode("utf-8")).hexdigest()[:16]
    return GEOMETRY_CHUNK_CACHE_ROOT / digest


class StreamingGeometryWorker(QObject):
    """Full-model geometry extraction via native_geometry_stream.stream_geometry(),
    writing each chunk as a binary file served over HTTP (see WorkspaceFileServer)
    instead of emitting mesh payloads through Qt signals as JSON - the vertex/index
    volume for a real model (millions of floats) makes JSON/Qt-signal marshaling a
    bottleneck. Only the tiny per-chunk URL + metadata crosses the Qt signal/JS
    boundary; the actual geometry bytes are fetched by the browser directly."""

    chunkReady = Signal(str, dict)  # (chunk_url, metadata)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, source: Path, *, file_server: WorkspaceFileServer, chunk_dir: Path) -> None:
        super().__init__()
        self.source = source
        self._file_server = file_server
        self._chunk_dir = chunk_dir

    def run(self) -> None:
        try:
            self._chunk_dir.mkdir(parents=True, exist_ok=True)
            for existing in self._chunk_dir.glob("chunk_*.bin"):
                existing.unlink(missing_ok=True)

            chunk_index = 0

            def on_chunk(chunk: GeometryChunk) -> None:
                nonlocal chunk_index
                chunk_path = self._chunk_dir / f"chunk_{chunk_index:05d}.bin"
                chunk_path.write_bytes(serialize_chunk(chunk))
                url = self._file_server.file_url(chunk_path)
                metadata = {
                    "groupTypes": list(chunk.groups.keys()),
                    "elementsInChunk": chunk.elements_in_chunk,
                    "elementsProcessedTotal": chunk.elements_processed_total,
                    "isFinal": chunk.is_final,
                    "chunkIndex": chunk_index,
                }
                self.chunkReady.emit(url, metadata)
                chunk_index += 1

            stream_geometry(self.source, on_chunk=on_chunk)
            self.finished.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class GeometryPreviewWidget(QFrame):
    # Re-emits ViewerBridge.elementClicked (raw JSON payload string) so the
    # owning NativeViewerWindow can drive tree selection without this widget
    # needing to know about the structure tree at all.
    elementClickedRaw = Signal(str)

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
        self._web_view: QWidget | None = None
        self._geometry_server = WorkspaceFileServer(ROOT)
        self.console_messages: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        toolbar = QWidget()
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(8)
        self.preview_button = QPushButton("Load preview")
        self.preview_button.clicked.connect(self._reload_preview)
        self.focus_button = QPushButton("Focus selected")
        self.focus_button.clicked.connect(self._focus_selected)
        self.fit_button = QPushButton("Fit")
        self.fit_button.clicked.connect(self.fit_scene)
        self.geometry_status = QLabel("3D not loaded")
        self.geometry_status.setStyleSheet("color: #64748b;")
        toolbar_layout.addWidget(self.preview_button)
        toolbar_layout.addWidget(self.focus_button)
        toolbar_layout.addWidget(self.fit_button)
        toolbar_layout.addStretch(1)
        toolbar_layout.addWidget(self.geometry_status)
        layout.addWidget(toolbar)

        self._placeholder = QLabel("3D preview is deferred. Open the 3D tab or press Load preview.")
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
        if self._source is None:
            return
        self.activate_3d()
        self.load_source(self._source, focus_entity_id=self._focus_entity_id)

    def _on_console_message(self, message: str) -> None:
        self.console_messages.append(message)
        if len(self.console_messages) > 500:
            del self.console_messages[:-500]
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
        if self._source is not None:
            self.load_source(self._source, focus_entity_id=self._focus_entity_id)

    def _reset_scene(self) -> None:
        self._mesh_count = 0
        self._bounds_min = None
        self._bounds_max = None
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
        self._run_js(f"window.__setSelection && window.__setSelection({json.dumps(list(ids))});")

    def set_visibility(self, action: str, ids: list[int]) -> None:
        self._run_js(
            f"window.__setVisibility && window.__setVisibility({json.dumps(action)}, {json.dumps(list(ids))});"
        )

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

    def _on_worker_failed(self, message: str) -> None:
        self.geometry_status.setText(f"3D load failed: {message}")

    def _on_geometry_chunk(self, url: str, metadata: dict[str, object]) -> None:
        self._mesh_count = int(metadata.get("elementsProcessedTotal", self._mesh_count))
        status = f"{self._mesh_count} elements streamed"
        if metadata.get("isFinal"):
            status += " (complete)"
        self.geometry_status.setText(status)
        self._run_js(
            "if (window.__loadGeometryChunk) { "
            f"window.__loadGeometryChunk({json.dumps(url)}, {json.dumps(metadata, ensure_ascii=False)}); "
            "} else { console.error('__loadGeometryChunk not ready yet'); }"
        )
        if metadata.get("isFinal"):
            self._fit_to_bounds()

    def _start_full_worker(self, source: Path) -> None:
        if self._worker_thread is not None and self._worker_thread.isRunning():
            self._worker_thread.quit()
            self._worker_thread.wait(1000)
        self._source = source
        self._focus_entity_id = None
        self._reset_scene()
        self._run_js("window.__clearGeometryChunks && window.__clearGeometryChunks();")
        thread = QThread(self)
        worker = StreamingGeometryWorker(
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
        self._source = source
        self._focus_entity_id = focus_entity_id
        if not self._web_ready:
            self.geometry_status.setText("3D preview deferred")
            return
        if focus_entity_id is not None:
            self._start_worker(source, focus_entity_id=focus_entity_id, limit=1)
        else:
            self._start_full_worker(source)

    def fit_scene(self) -> None:
        self._fit_to_bounds()

    def _make_html(self, initial_meshes: list[dict[str, object]]) -> str:
        initial_meshes_json = json.dumps(initial_meshes, ensure_ascii=False)
        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <style>
    html, body {{ margin: 0; height: 100%; background: #f6f8fb; overflow: hidden; font-family: 'Segoe UI', sans-serif; }}
    #stage {{ position: relative; width: 100%; height: 100%; }}
    #overlay {{
      position: absolute; inset: 12px auto auto 12px; z-index: 2;
      background: rgba(255,255,255,0.88); border: 1px solid #e2e8f0; border-radius: 10px;
      padding: 10px 12px; color: #0f172a; box-shadow: 0 10px 30px rgba(15,23,42,0.08);
    }}
    #status {{ font-size: 12px; color: #64748b; margin-top: 4px; }}
    canvas {{ display: block; }}
  </style>
  <script src="qrc:///qtwebchannel/qwebchannel.js"></script>
  <script type="importmap">
  {{
    "imports": {{
      "three": "https://unpkg.com/three@0.182.0/build/three.module.js",
      "three/": "https://unpkg.com/three@0.182.0/",
      "three/examples/jsm/controls/OrbitControls.js": "https://unpkg.com/three@0.182.0/examples/jsm/controls/OrbitControls.js"
    }}
  }}
  </script>
</head>
<body>
  <div id="stage">
    <div id="overlay">
      <div style="font-weight:700;">3D preview</div>
      <div id="status">Waiting for geometry...</div>
    </div>
  </div>
  <script type="module">
    import * as THREE from 'three';
    import {{ OrbitControls }} from 'three/examples/jsm/controls/OrbitControls.js';

    const stage = document.getElementById('stage');
    const status = document.getElementById('status');
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf6f8fb);
    const camera = new THREE.PerspectiveCamera(45, stage.clientWidth / stage.clientHeight, 0.1, 1000000);
    camera.position.set(1800, 1200, 1800);
    // logarithmicDepthBuffer fixes z-fighting between thin/dense geometry (rebar)
    // and solid elements at distance - see docs/DECISIONS.md #10. Adaptive near/far
    // (configureCameraClipping below) is a secondary safety net against clipping,
    // not the primary z-fighting fix - do not remove logarithmicDepthBuffer.
    const renderer = new THREE.WebGLRenderer({{ antialias: true, logarithmicDepthBuffer: true }});
    renderer.setPixelRatio(window.devicePixelRatio || 1);
    renderer.setSize(stage.clientWidth, stage.clientHeight);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    stage.appendChild(renderer.domElement);

    // Diagnostic instrumentation (investigating a "whole model blanks out for
    // a fraction of a second, after several minutes of use" report - see
    // docs/DECISIONS.md #18). These log unambiguously via console.error (and
    // therefore to the Python-side terminal/stderr, since ViewerWebPage
    // captures all console messages) whenever the GPU context is actually
    // lost/restored or a frame is skipped due to invalid camera state -
    // confirms or rules out the two leading theories without needing browser
    // devtools.
    let contextLossCount = 0;
    renderer.domElement.addEventListener('webglcontextlost', (event) => {{
      contextLossCount += 1;
      console.error(`WebGL context LOST (count=${{contextLossCount}}) at ${{new Date().toISOString()}}`);
    }});
    renderer.domElement.addEventListener('webglcontextrestored', () => {{
      console.error(`WebGL context RESTORED at ${{new Date().toISOString()}} - geometry was NOT re-uploaded, scene will stay blank until reloaded`);
    }});

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(0, 0, 0);

    // Click-to-select bridge (Step 2, docs/DECISIONS.md #18) - same
    // QWebChannel/qtBridge pattern as the legacy (That Open) viewer.
    let qtBridge = null;
    if (typeof QWebChannel !== 'undefined' && typeof qt !== 'undefined' && qt.webChannelTransport) {{
      new QWebChannel(qt.webChannelTransport, (channel) => {{
        qtBridge = channel.objects.viewerBridge || null;
      }});
    }}
    function reportElementClick(payload) {{
      if (qtBridge && typeof qtBridge.reportElementClick === 'function') {{
        qtBridge.reportElementClick(JSON.stringify(payload ?? {{}}));
      }}
    }}

    scene.add(new THREE.AxesHelper(500));
    scene.add(new THREE.GridHelper(5000, 50, 0x94a3b8, 0xcbd5e1));
    scene.add(new THREE.AmbientLight(0xffffff, 1.4));
    const dir = new THREE.DirectionalLight(0xffffff, 1.6);
    dir.position.set(1000, 2000, 1000);
    scene.add(dir);
    const group = new THREE.Group();
    // IFC geometry is Z-up; three.js scenes (camera, grid, orbit controls) are
    // Y-up by convention. Rotate only the loaded-geometry group, not the
    // scene/grid/axes, to convert Z-up -> Y-up without touching the reference
    // helpers which are already authored for Y-up.
    group.rotation.x = -Math.PI / 2;
    scene.add(group);
    let bounds = new THREE.Box3();
    let hasBounds = false;

    // Per-IFC-type merged geometry state (Step 1 of the native-viewer plan, see
    // docs/DECISIONS.md #14): one THREE.Mesh per IFC type, rebuilt from a growing
    // Float32Array/Uint32Array buffer as binary geometry chunks arrive, instead of
    // one mesh per element - keeps draw call count in the dozens instead of
    // thousands on a real full-size model. entityRanges is scaffolding for Step 2
    // (selection): maps triangle-index ranges within each type's merged index
    // buffer back to the source entity_id, for future raycast-hit resolution.
    const typeMeshes = new Map();
    const typeBuffers = new Map();
    const typeMaterials = new Map();

    // Per-entity render state (Step 2, docs/DECISIONS.md #18): kept only in the
    // JS scene, not mirrored in Python - Python only ever sends "what changed",
    // this recomputes THREE.BufferGeometry.groups (via entityRanges, already
    // index-buffer-offset/length pairs from Step 1) + a small per-type material
    // array, so selection/visibility never rebuild vertex/index buffers.
    const hiddenIds = new Set();
    let isolateIds = null; // null = no isolate active; otherwise the full visible set
    const selectedIds = new Set();
    const transparentIds = new Set();

    function isEffectivelyHidden(entityId) {{
      if (hiddenIds.has(entityId)) return true;
      if (isolateIds !== null && !isolateIds.has(entityId)) return true;
      return false;
    }}

    // Priority when multiple states apply to the same entity: hidden always
    // wins (nothing else matters if it isn't drawn), then selected (the most
    // important user-facing feedback), then transparent, else normal.
    function materialIndexForEntity(entityId) {{
      if (isEffectivelyHidden(entityId)) return 3;
      if (selectedIds.has(entityId)) return 1;
      if (transparentIds.has(entityId)) return 2;
      return 0;
    }}

    // OrbitControls with enableDamping can, in rare cases (a known three.js
    // edge case near polar angles / zero-length vectors during spherical
    // coordinate conversion), momentarily produce a NaN camera position or
    // target. An invalid position/target yields an invalid view/projection
    // matrix, which WebGL renders as nothing at all for that frame - visually
    // indistinguishable from the whole model instantaneously vanishing and
    // reappearing once the next valid frame arrives. Track the last known-good
    // camera state and recover to it immediately if this is ever detected,
    // instead of leaving the camera (and the next several frames, until
    // damping happens to self-correct) in a broken state.
    const lastGoodCameraPosition = camera.position.clone();
    const lastGoodCameraTarget = controls.target.clone();

    function isFiniteVector3(v) {{
      return Number.isFinite(v.x) && Number.isFinite(v.y) && Number.isFinite(v.z);
    }}

    function configureCameraClipping() {{
      if (!isFiniteVector3(camera.position) || !isFiniteVector3(controls.target)) {{
        console.error('Camera state became non-finite, recovering to last known-good position');
        camera.position.copy(lastGoodCameraPosition);
        controls.target.copy(lastGoodCameraTarget);
        controls.update();
      }} else {{
        lastGoodCameraPosition.copy(camera.position);
        lastGoodCameraTarget.copy(controls.target);
      }}
      const distance = camera.position.distanceTo(controls.target);
      if (!Number.isFinite(distance) || distance <= 0) {{
        camera.near = 0.1;
        camera.far = 1000000;
      }} else {{
        camera.near = Math.min(Math.max(distance * 0.0005, 0.01), 5);
        camera.far = Math.max(distance * 50, 1000);
      }}
      camera.updateProjectionMatrix();
    }}
    controls.addEventListener('change', configureCameraClipping);
    controls.addEventListener('change', requestRender);

    function clearPreview() {{
      while (group.children.length) {{
        const child = group.children.pop();
        if (child && child.geometry) child.geometry.dispose();
        // A type mesh's material can be either a single material (fast path,
        // nothing selected/hidden for that type) or an array (Step 2's
        // multi-material draw-groups, once a selection/visibility action was
        // applied) - Array has no .dispose(), so calling it unconditionally
        // threw here and aborted this whole cleanup loop partway through,
        // leaving stale meshes/buffers behind on any reload after a
        // selection had been made.
        if (child && child.material) {{
          const materials = Array.isArray(child.material) ? child.material : [child.material];
          for (const m of materials) {{
            if (m) m.dispose();
          }}
        }}
      }}
      typeMeshes.clear();
      typeBuffers.clear();
      typeMaterials.clear();
      hiddenIds.clear();
      isolateIds = null;
      selectedIds.clear();
      transparentIds.clear();
      bounds = new THREE.Box3();
      hasBounds = false;
      status.textContent = 'Waiting for geometry...';
    }}

    function typeColor(typeName) {{
      const map = {{
        'IFCBEAM': 0x8b5cf6,
        'IFCCOLUMN': 0x0ea5e9,
        'IFCWALL': 0x10b981,
        'IFCSLAB': 0xf59e0b,
        'IFCDOOR': 0xef4444,
        'IFCWINDOW': 0x06b6d4,
        'IFCSTAIR': 0x8b5cf6,
        'IFCRAILING': 0x64748b,
        'IFCELEMENTASSEMBLY': 0x14b8a6,
      }};
      return map[String(typeName || '').toUpperCase()] || 0x94a3b8;
    }}

    // The geometry pipeline groups meshes by IFC type only, not by actual
    // per-element IFC material/surface style (extracting real material
    // transparency would need a separate pipeline change) - approximate glass
    // by making the IFCWINDOW type translucent, which covers the common case.
    function typeMaterialOptions(typeName) {{
      if (String(typeName || '').toUpperCase() === 'IFCWINDOW') {{
        return {{ transparent: true, opacity: 0.35, side: THREE.DoubleSide }};
      }}
      return {{}};
    }}

    // Small fixed material-variant palette per IFC type, indexed by
    // materialIndexForEntity()'s return value (0=normal, 1=selected,
    // 2=transparent, 3=hidden) - built once per type and reused across
    // rebuilds/state changes, so applyRenderState() never allocates materials.
    function ensureTypeMaterials(typeName) {{
      let variants = typeMaterials.get(typeName);
      if (variants) return variants;
      const base = {{
        color: typeColor(typeName),
        metalness: 0.05,
        roughness: 0.9,
        ...typeMaterialOptions(typeName),
      }};
      const normal = new THREE.MeshStandardMaterial(base);
      // Flat, solid highlight color - matches the legacy (That Open) viewer's
      // makeSelectionMaterial() exactly (#00d5ff, opaque, no emissive tint on
      // top of the type color). Deliberately does NOT keep the base type
      // color/metalness/roughness (unlike transparent/hidden below, which do
      // spread ...base) - selection must look like one consistent color
      // regardless of the underlying element's type, not a tinted version of
      // whatever color that type normally renders as.
      const selected = new THREE.MeshStandardMaterial({{
        color: 0x00d5ff,
        metalness: 0,
        roughness: 0.6,
      }});
      const transparent = new THREE.MeshStandardMaterial({{
        ...base,
        transparent: true,
        opacity: 0.4,
      }});
      const hidden = new THREE.MeshStandardMaterial({{ ...base, visible: false }});
      variants = {{ normal, selected, transparent, hidden }};
      typeMaterials.set(typeName, variants);
      return variants;
    }}

    // Rebuilds geometry.groups for one type mesh from its (sorted, contiguous)
    // entityRanges + the current hidden/isolate/selected/transparent state -
    // cheap: iterates an already-in-memory array, no vertex/index buffer copy
    // or GPU re-upload. Coalesces adjacent same-state ranges into one group so
    // typical sparse selections stay far below one group per entity.
    //
    // Fast path: when nothing in this type has any non-normal state, use a
    // single plain material and no groups at all - identical to Step 1's
    // original single-material-per-type approach. Keeping every type mesh
    // permanently in multi-material/grouped mode (even with nothing selected)
    // is unnecessary GPU/driver overhead during ordinary camera navigation;
    // only switch to the heavier multi-material path once a selection/
    // visibility action is actually in effect for that type.
    function applyEntityGroups(typeName, mesh, buf) {{
      const variants = ensureTypeMaterials(typeName);
      const hasSpecialState = buf.entityRanges.some(
        (rng) => materialIndexForEntity(rng.entityId) !== 0
      );
      if (!hasSpecialState) {{
        mesh.material = variants.normal;
        mesh.geometry.clearGroups();
        return;
      }}
      mesh.material = [variants.normal, variants.selected, variants.transparent, variants.hidden];
      const geometry = mesh.geometry;
      geometry.clearGroups();
      let groupStart = null;
      let groupEnd = null;
      let groupMatIdx = null;
      for (const rng of buf.entityRanges) {{
        const idx = materialIndexForEntity(rng.entityId);
        if (groupMatIdx === idx && rng.indexStart === groupEnd) {{
          groupEnd = rng.indexStart + rng.indexCount;
        }} else {{
          if (groupMatIdx !== null) {{
            geometry.addGroup(groupStart, groupEnd - groupStart, groupMatIdx);
          }}
          groupStart = rng.indexStart;
          groupEnd = rng.indexStart + rng.indexCount;
          groupMatIdx = idx;
        }}
      }}
      if (groupMatIdx !== null) {{
        geometry.addGroup(groupStart, groupEnd - groupStart, groupMatIdx);
      }}
    }}

    function applyRenderState() {{
      for (const [typeName, mesh] of typeMeshes) {{
        const buf = typeBuffers.get(typeName);
        if (!buf) continue;
        applyEntityGroups(typeName, mesh, buf);
      }}
      render();
    }}

    function setSelection(ids) {{
      selectedIds.clear();
      for (const id of ids || []) {{
        selectedIds.add(id);
      }}
      applyRenderState();
    }}

    function setVisibility(action, ids) {{
      const idList = ids || [];
      if (action === 'hide') {{
        for (const id of idList) hiddenIds.add(id);
      }} else if (action === 'isolate') {{
        isolateIds = new Set(idList);
      }} else if (action === 'showAll') {{
        hiddenIds.clear();
        isolateIds = null;
      }} else if (action === 'transparent') {{
        // Toggle, matching the legacy (That Open) viewer's semantics: if every
        // id is already transparent, clear all of them; otherwise set all.
        const allTransparent = idList.length > 0 && idList.every((id) => transparentIds.has(id));
        for (const id of idList) {{
          if (allTransparent) {{
            transparentIds.delete(id);
          }} else {{
            transparentIds.add(id);
          }}
        }}
      }}
      applyRenderState();
    }}

    // Click-to-select raycasting (Step 2, docs/DECISIONS.md #18). entityRanges
    // per type are index-array offset/length pairs, monotonically increasing
    // as chunks arrive in order (Step 1) - binary-searchable.
    function findEntityForFaceIndex(entityRanges, faceIndex) {{
      const target = faceIndex * 3;
      let lo = 0;
      let hi = entityRanges.length - 1;
      while (lo <= hi) {{
        const mid = (lo + hi) >> 1;
        const rng = entityRanges[mid];
        if (target < rng.indexStart) {{
          hi = mid - 1;
        }} else if (target >= rng.indexStart + rng.indexCount) {{
          lo = mid + 1;
        }} else {{
          return rng.entityId;
        }}
      }}
      return null;
    }}

    const raycaster = new THREE.Raycaster();
    const pointer = new THREE.Vector2();

    function resolveClickEntity(event) {{
      const rect = renderer.domElement.getBoundingClientRect();
      pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
      pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
      raycaster.setFromCamera(pointer, camera);
      const candidates = [...typeMeshes.values()];
      const intersections = raycaster.intersectObjects(candidates, false);
      for (const hit of intersections) {{
        const typeName = hit.object.name;
        const buf = typeBuffers.get(typeName);
        if (!buf || hit.faceIndex === undefined || hit.faceIndex === null) continue;
        const entityId = findEntityForFaceIndex(buf.entityRanges, hit.faceIndex);
        if (entityId === null) continue;
        // Hidden geometry is still raycastable (it's only invisible via
        // material, not removed) - skip it and keep checking further hits,
        // which THREE.Raycaster already returns sorted by distance.
        if (isEffectivelyHidden(entityId)) continue;
        return entityId;
      }}
      return null;
    }}

    // A plain 'click' listener also fires at the end of every OrbitControls
    // drag (orbit/pan) - the browser emits a synthetic click on pointerup as
    // long as it's the same element, regardless of how far the pointer moved
    // in between. Without disambiguation, every camera drag was triggering a
    // raycast + spurious select/deselect + an IPC round-trip to the host,
    // which is what made interaction feel unstable/glitchy. Use the standard
    // pointerdown/pointerup-with-movement-threshold pattern instead.
    let pointerDownPos = null;
    renderer.domElement.addEventListener('pointerdown', (event) => {{
      pointerDownPos = {{ x: event.clientX, y: event.clientY }};
    }});
    renderer.domElement.addEventListener('pointerup', (event) => {{
      const start = pointerDownPos;
      pointerDownPos = null;
      if (!start) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (Math.hypot(dx, dy) > 5) return; // treat as a drag (orbit/pan), not a click
      try {{
        const entityId = resolveClickEntity(event);
        if (entityId !== null) {{
          reportElementClick({{ localId: entityId, cleared: false }});
        }} else {{
          reportElementClick({{ localId: null, cleared: true }});
        }}
      }} catch (error) {{
        console.error('Click-to-select failed', error);
      }}
    }});

    function addMesh(meshData) {{
      if (!meshData || !meshData.verts || !meshData.faces) return;
      const vertices = new Float32Array(meshData.verts);
      const indices = new Uint32Array(meshData.faces);
      if (!vertices.length || !indices.length) return;
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.BufferAttribute(vertices, 3));
      geometry.setIndex(new THREE.BufferAttribute(indices, 1));
      geometry.computeVertexNormals();
      geometry.computeBoundingBox();
      const material = new THREE.MeshStandardMaterial({{
        color: typeColor(meshData.entity_type),
        metalness: 0.05,
        roughness: 0.9,
        ...typeMaterialOptions(meshData.entity_type),
      }});
      const mesh = new THREE.Mesh(geometry, material);
      mesh.name = meshData.label || `${{meshData.entity_type || 'IfcProduct'}} #${{meshData.entity_id || ''}}`;
      group.add(mesh);
      if (geometry.boundingBox) {{
        if (!hasBounds) {{
          bounds.copy(geometry.boundingBox);
          hasBounds = true;
        }} else {{
          bounds.union(geometry.boundingBox);
        }}
      }}
    }}

    function ensureTypeBuffer(typeName) {{
      let buf = typeBuffers.get(typeName);
      if (!buf) {{
        buf = {{ verts: new Float32Array(0), indices: new Uint32Array(0), entityRanges: [] }};
        typeBuffers.set(typeName, buf);
      }}
      return buf;
    }}

    function rebuildTypeMesh(typeName, buf, computeNormals) {{
      const existing = typeMeshes.get(typeName);
      if (existing) {{
        group.remove(existing);
        existing.geometry.dispose();
      }}
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute('position', new THREE.BufferAttribute(buf.verts, 3));
      geometry.setIndex(new THREE.BufferAttribute(buf.indices, 1));
      // Recomputing normals over the WHOLE accumulated buffer on every single
      // chunk is O(total size) per chunk, i.e. O(n * chunkCount) overall - this
      // was the cause of loading visibly stalling near the end of a real
      // full-model load (see docs/DECISIONS.md #17 first-QA-round notes) once
      // a type's accumulated buffer grew large. Only pay that cost on the final
      // chunk of the whole stream; intermediate rebuilds render without
      // per-vertex lighting (flat/unlit-looking) until the model finishes
      // loading, which is an acceptable progressive-loading trade-off.
      if (computeNormals) {{
        geometry.computeVertexNormals();
      }}
      geometry.computeBoundingBox();
      // Single plain material by default (Step 1 behavior) - no groups, no
      // multi-material array. applyEntityGroups()/applyRenderState() (Step 2)
      // switches this to the heavier multi-material form only once a
      // selection/visibility action is actually applied to this type; see the
      // comment on applyEntityGroups for why this fast path matters.
      const materials = ensureTypeMaterials(typeName);
      const mesh = new THREE.Mesh(geometry, materials.normal);
      mesh.name = typeName;
      group.add(mesh);
      typeMeshes.set(typeName, mesh);
      if (geometry.boundingBox) {{
        if (!hasBounds) {{
          bounds.copy(geometry.boundingBox);
          hasBounds = true;
        }} else {{
          bounds.union(geometry.boundingBox);
        }}
      }}
    }}

    function appendChunkGroup(typeName, newVerts, newIndices, newEntityRanges, computeNormals) {{
      const buf = ensureTypeBuffer(typeName);
      const vertexOffset = buf.verts.length / 3;
      const indexOffset = buf.indices.length;

      const mergedVerts = new Float32Array(buf.verts.length + newVerts.length);
      mergedVerts.set(buf.verts, 0);
      mergedVerts.set(newVerts, buf.verts.length);

      const mergedIndices = new Uint32Array(buf.indices.length + newIndices.length);
      mergedIndices.set(buf.indices, 0);
      for (let i = 0; i < newIndices.length; i++) {{
        mergedIndices[buf.indices.length + i] = newIndices[i] + vertexOffset;
      }}

      for (const rng of newEntityRanges) {{
        buf.entityRanges.push({{
          entityId: rng.entityId,
          indexStart: indexOffset + rng.indexStart,
          indexCount: rng.indexCount,
        }});
      }}

      buf.verts = mergedVerts;
      buf.indices = mergedIndices;
      rebuildTypeMesh(typeName, buf, computeNormals);
    }}

    // Binary geometry chunk format (see native_geometry_stream.py's
    // serialize_chunk()/deserialize_chunk() for the authoritative spec - keep
    // this parser in sync with that module if the format changes). All integers
    // are little-endian uint32; vertex floats are float32.
    function parseChunkBuffer(arrayBuffer) {{
      const view = new DataView(arrayBuffer);
      const decoder = new TextDecoder('utf-8');
      let offset = 0;

      const magic = String.fromCharCode(
        view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3)
      );
      offset += 4;
      if (magic !== 'IFCG') {{
        throw new Error(`Bad geometry chunk magic: ${{magic}}`);
      }}
      const version = view.getUint32(offset, true); offset += 4;
      const isFinal = view.getUint32(offset, true) !== 0; offset += 4;
      const elementsInChunk = view.getUint32(offset, true); offset += 4;
      const elementsProcessedTotal = view.getUint32(offset, true); offset += 4;
      const groupCount = view.getUint32(offset, true); offset += 4;

      const groups = [];
      for (let g = 0; g < groupCount; g++) {{
        const nameLen = view.getUint32(offset, true); offset += 4;
        const typeName = decoder.decode(new Uint8Array(arrayBuffer, offset, nameLen));
        offset += nameLen;

        const vertexCount = view.getUint32(offset, true); offset += 4;
        const vertsByteLen = vertexCount * 3 * 4;
        const verts = new Float32Array(arrayBuffer.slice(offset, offset + vertsByteLen));
        offset += vertsByteLen;

        const indexCount = view.getUint32(offset, true); offset += 4;
        const indicesByteLen = indexCount * 4;
        const indices = new Uint32Array(arrayBuffer.slice(offset, offset + indicesByteLen));
        offset += indicesByteLen;

        const entityRangeCount = view.getUint32(offset, true); offset += 4;
        const entityRanges = [];
        for (let e = 0; e < entityRangeCount; e++) {{
          const entityId = view.getUint32(offset, true); offset += 4;
          const indexStart = view.getUint32(offset, true); offset += 4;
          const idxCount = view.getUint32(offset, true); offset += 4;
          entityRanges.push({{ entityId, indexStart, indexCount: idxCount }});
        }}
        groups.push({{ typeName, verts, indices, entityRanges }});
      }}

      return {{ version, isFinal, elementsInChunk, elementsProcessedTotal, groups }};
    }}

    async function loadGeometryChunk(url, metadata) {{
      try {{
        const response = await fetch(url);
        if (!response.ok) {{
          throw new Error(`HTTP ${{response.status}}`);
        }}
        const arrayBuffer = await response.arrayBuffer();
        const chunk = parseChunkBuffer(arrayBuffer);
        const typesInThisChunk = new Set();
        for (const group of chunk.groups) {{
          if (group.verts.length && group.indices.length) {{
            appendChunkGroup(group.typeName, group.verts, group.indices, group.entityRanges, chunk.isFinal);
            typesInThisChunk.add(group.typeName);
          }}
        }}
        if (chunk.isFinal) {{
          // A type that stopped receiving new data in an earlier chunk (not
          // present in this final chunk's groups) still needs its normals
          // computed once at completion - it was never rebuilt with
          // computeNormals=true otherwise.
          for (const [typeName, buf] of typeBuffers) {{
            if (!typesInThisChunk.has(typeName)) {{
              rebuildTypeMesh(typeName, buf, true);
            }}
          }}
        }}
        const suffix = chunk.isFinal ? ' (complete)' : '...';
        status.textContent = `${{chunk.elementsProcessedTotal}} elements loaded${{suffix}}`;
        if (chunk.isFinal) {{
          fitScene();
        }}
        render();
      }} catch (error) {{
        console.error('Failed to load geometry chunk', url, error);
        status.textContent = `Geometry chunk load failed: ${{error}}`;
      }}
    }}

    function clearGeometryChunks() {{
      clearPreview();
    }}

    function fitScene() {{
      if (!hasBounds) return;
      const size = new THREE.Vector3();
      const center = new THREE.Vector3();
      bounds.getSize(size);
      bounds.getCenter(center);
      const span = Math.max(size.x, size.y, size.z, 100);
      const distance = Math.max(span * 1.8, 200);
      controls.target.copy(center);
      camera.position.set(center.x + distance, center.y + distance, center.z + distance);
      configureCameraClipping();
      controls.update();
    }}

    function loadPreview(meshes, clearFirst = true) {{
      if (clearFirst) clearPreview();
      for (const mesh of meshes || []) {{
        addMesh(mesh);
      }}
      status.textContent = meshes && meshes.length ? `${{meshes.length}} mesh(es) loaded` : 'No preview geometry available';
      fitScene();
      render();
    }}

    // On-demand rendering (investigating docs/DECISIONS.md #18's flicker
    // report): previously animate() called render() unconditionally every
    // single frame forever, even with a fully static scene (camera at rest,
    // nothing selected) - for a CAD-like viewer where the vast majority of
    // time nothing is actually changing, this means constant GPU
    // present/composite work with no visual benefit, which is both wasteful
    // and maximizes exposure to any intermittent frame-presentation glitch
    // (more frames rendered = more chances to hit one). needsRender is set
    // whenever something that could actually change the picture happens
    // (camera moved, including during OrbitControls damping decay - 'change'
    // keeps firing until it settles; window resized; geometry/selection
    // state changed) and animate() only calls render() when set, instead of
    // unconditionally - standard practice for static/CAD-like three.js
    // scenes, not exclusive to chasing this specific bug.
    let needsRender = true;
    function requestRender() {{
      needsRender = true;
    }}

    // Circuit breaker against a possible OrbitControls damping edge case:
    // if enableDamping's decay never converges exactly to zero (a documented
    // floating-point residual-oscillation risk in some three.js versions),
    // 'change' could keep firing forever even with zero real interaction,
    // defeating the on-demand-rendering gate above (it would still render
    // every frame, just via requestRender() instead of unconditionally) -
    // this was observed via a live DevTools Performance recording showing
    // sustained WebGL rendering activity (repeated gl.uniform3f calls, i.e.
    // real render() calls) minutes after the last real user interaction, with
    // no click/selection/camera drag happening during the recording. Once
    // more than GESTURE_SETTLE_MS has passed since the last genuine user
    // gesture (pointerdown or wheel), further 'change'-triggered renders are
    // suppressed regardless of why 'change' fired - normal OrbitControls
    // damping settles in well under this window, so this should never affect
    // legitimate interaction.
    const GESTURE_SETTLE_MS = 2000;
    let lastUserGestureTime = 0;
    let isDragging = false;
    renderer.domElement.addEventListener('pointerdown', () => {{
      isDragging = true;
      lastUserGestureTime = performance.now();
    }});
    // Keep the gesture timer alive throughout a drag longer than
    // GESTURE_SETTLE_MS (pointerdown alone only marks the start) - listened
    // on window, not just the canvas, so a drag that ends with the pointer
    // released outside the canvas still correctly stops isDragging (mirrors
    // the click-vs-drag pointerup handling below).
    window.addEventListener('pointermove', () => {{
      if (isDragging) lastUserGestureTime = performance.now();
    }});
    window.addEventListener('pointerup', () => {{
      isDragging = false;
    }});
    renderer.domElement.addEventListener('wheel', () => {{
      lastUserGestureTime = performance.now();
    }}, {{ passive: true }});

    function render() {{
      controls.update();
      renderer.render(scene, camera);
    }}

    function onResize() {{
      const width = stage.clientWidth;
      const height = stage.clientHeight;
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
      renderer.setSize(width, height);
      render();
    }}

    window.__clearPreview = clearPreview;
    window.__fitScene = fitScene;
    window.__loadPreview = loadPreview;
    window.__loadGeometryChunk = loadGeometryChunk;
    window.__clearGeometryChunks = clearGeometryChunks;
    window.__setSelection = setSelection;
    window.__setVisibility = setVisibility;
    window.addEventListener('resize', onResize);
    clearPreview();
    loadPreview({initial_meshes_json}, true);

    // Diagnostic: periodic JS heap sample (investigating the "flicker starts
    // after several minutes, then persists" report - see docs/DECISIONS.md
    // #18). performance.memory is Chromium-only/non-standard but available in
    // QtWebEngine; a steadily growing usedJSHeapSize over many samples would
    // indicate a genuine JS-side leak rather than a one-off GPU/driver event.
    if (performance.memory) {{
      setInterval(() => {{
        const usedMb = (performance.memory.usedJSHeapSize / 1048576).toFixed(1);
        const totalMb = (performance.memory.totalJSHeapSize / 1048576).toFixed(1);
        console.log(`[diag] JS heap: ${{usedMb}}/${{totalMb}} MB, type meshes: ${{typeMeshes.size}}, context loss count: ${{contextLossCount}}`);
      }}, 30000);
    }}

    function animate() {{
      requestAnimationFrame(animate);
      if (needsRender) {{
        needsRender = false;
        // Suppress 'change'-triggered renders once well past any real
        // interaction (or if there was never any) - see the circuit-breaker
        // comment above. Direct render() calls elsewhere (load/resize/
        // selection/fitScene) are unaffected, they never go through this
        // gate - so this cannot suppress the legitimate initial-load render.
        const sinceGesture = performance.now() - lastUserGestureTime;
        if (sinceGesture < GESTURE_SETTLE_MS) {{
          render();
        }}
      }}
    }}
    animate();
  </script>
</body>
</html>"""


class NativeViewerWindow(QMainWindow):
    def __init__(self, initial_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} - Native Viewer")
        self.resize(1180, 760)
        self.setMinimumSize(960, 640)
        self._source_path: Path | None = None
        self._snapshot_path: Path | None = None
        self._snapshot: dict[str, object] | None = None
        self._index: IfcStructureIndex | None = None
        self._item_by_entity: dict[int, QTreeWidgetItem] = {}
        self._selected_entity_id: int | None = None

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self.header = QLabel("Native viewer-process ready")
        self.header.setStyleSheet("font-size: 14px; font-weight: 700; color: #0f172a;")
        self.subtitle = QLabel("Load a snapshot or source IFC through IPC. This viewer is structure-first.")
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet("color: #475569;")
        layout.addWidget(self.header)
        layout.addWidget(self.subtitle)

        self.splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(self.splitter, 1)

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
        self._checked_entity_ids: list[int] = []
        self._checkbox_updating = False
        left_layout.addWidget(self.structure_tree, 1)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        self.view_tabs = QTabWidget()

        details_page = QWidget()
        details_layout = QVBoxLayout(details_page)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.setSpacing(6)
        self.tabs = QTabWidget()
        self.properties_table = self._make_table(["Section", "Name", "Value", "Unit"])
        self.location_table = self._make_table(["Name", "Value", "Unit"])
        self.classification_table = self._make_table(["Name", "Value", "Unit"])
        self.relations_table = self._make_table(["Name", "Value", "Unit"])
        self.tabs.addTab(self.properties_table, "Properties")
        self.tabs.addTab(self.location_table, "Location")
        self.tabs.addTab(self.classification_table, "Classification")
        self.tabs.addTab(self.relations_table, "Relations")
        details_layout.addWidget(self.tabs, 1)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(120)
        details_layout.addWidget(self.log)

        geometry_page = QWidget()
        geometry_layout = QVBoxLayout(geometry_page)
        geometry_layout.setContentsMargins(0, 0, 0, 0)
        geometry_layout.setSpacing(6)
        self.geometry_preview = GeometryPreviewWidget()
        self.geometry_preview.elementClickedRaw.connect(self._on_geometry_element_clicked)
        geometry_layout.addWidget(self.geometry_preview, 1)

        self.view_tabs.addTab(details_page, "Details")
        self.view_tabs.addTab(geometry_page, "3D")
        self.view_tabs.currentChanged.connect(self._on_view_tab_changed)
        right_layout.addWidget(self.view_tabs, 1)

        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([680, 480])
        self.setCentralWidget(central)

        if initial_path is not None and initial_path.exists():
            self.load_source(initial_path)

    def _make_table(self, headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _log(self, text: str) -> None:
        self.log.append(text)

    def _on_view_tab_changed(self, index: int) -> None:
        if index == 1 and hasattr(self, "geometry_preview"):
            self.geometry_preview.activate_3d()

    def _set_table_rows(self, table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
        table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            for col_idx, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                table.setItem(row_idx, col_idx, item)
        table.resizeRowsToContents()

    def _clear_details(self) -> None:
        self._set_table_rows(self.properties_table, [])
        self._set_table_rows(self.location_table, [])
        self._set_table_rows(self.classification_table, [])
        self._set_table_rows(self.relations_table, [])

    def _apply_selection(self, ids: list[int]) -> None:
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
            self._selected_entity_id = None
            self.structure_tree.blockSignals(True)
            self.structure_tree.clearSelection()
            self.structure_tree.blockSignals(False)
            self._clear_details()
            if hasattr(self, "geometry_preview"):
                self.geometry_preview.set_selection([])
            return
        items = [self._item_by_entity[eid] for eid in ids if eid in self._item_by_entity]
        if not items:
            return
        self._selected_entity_id = ids[0]
        self.structure_tree.blockSignals(True)
        self.structure_tree.clearSelection()
        self.structure_tree.setCurrentItem(items[0])
        for item in items:
            item.setSelected(True)
        self.structure_tree.scrollToItem(items[0])
        self.structure_tree.blockSignals(False)
        self._show_entity(ids[0])
        if hasattr(self, "geometry_preview"):
            self.geometry_preview.set_selection(ids)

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
        ids = collect_structure_selection_ids(self._index, local_id, selection_mode="element")
        self._apply_selection(ids)
        self._emit_event(
            "selection_changed",
            {
                "entity_id": local_id,
                "localId": local_id,
                "cleared": False,
                "properties": self._index.selected_properties(local_id) if self._index else {},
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
            return
        expanded: list[int] = []
        seen: set[int] = set()
        for eid in raw_ids:
            for expanded_id in collect_structure_selection_ids(self._index, eid, selection_mode="element"):
                if expanded_id not in seen:
                    seen.add(expanded_id)
                    expanded.append(expanded_id)
        primary_id = raw_ids[0]
        self._selected_entity_id = primary_id
        self._show_entity(primary_id)
        if hasattr(self, "geometry_preview"):
            self.geometry_preview.set_selection(expanded)
        self._emit_event(
            "selection_changed",
            {
                "entity_id": primary_id,
                "localId": primary_id,
                "cleared": False,
                "properties": self._index.selected_properties(primary_id) if self._index else {},
            },
        )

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
            self._checked_entity_ids = self._collect_checked_entity_ids()
            active_ids = [self._selected_entity_id] if self._selected_entity_id is not None else []
            merged_ids: list[int] = []
            seen: set[int] = set()
            for eid in active_ids + self._checked_entity_ids:
                if eid not in seen:
                    seen.add(eid)
                    merged_ids.append(eid)
            if hasattr(self, "geometry_preview"):
                self.geometry_preview.set_selection(merged_ids)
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
    ) -> None:
        self._snapshot = snapshot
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
            self.geometry_preview.load_source(self._source_path)
        self._log(f"Snapshot loaded: {self._source_path or 'snapshot'}")
        self._emit_event(
            "snapshot_ready",
            {
                "source": str(self._source_path) if self._source_path else "",
                "snapshot_path": str(self._snapshot_path) if self._snapshot_path else "",
                "entity_count": snapshot.get("entity_count", 0),
                "element_count": snapshot.get("element_count", 0),
            },
        )

    def _build_tree(self) -> None:
        if self._index is None:
            return
        roots = self._index.iter_spatial_roots()
        for root_id in roots:
            root_item = self._add_entity_item(None, root_id)
            self._append_spatial_children(root_item, root_id)

    def _append_spatial_children(self, parent_item: QTreeWidgetItem, parent_id: int) -> None:
        if self._index is None:
            return
        parent_kind = self._index.node_kind(parent_id)
        if parent_kind == "IFCBUILDINGSTOREY":
            self._append_storey_contents(parent_item, parent_id)
            return
        for child_id in self._index.children_by_parent.get(parent_id, []):
            child_kind = self._index.node_kind(child_id)
            if child_kind in SPATIAL_TYPES:
                child_item = self._add_entity_item(parent_item, child_id)
                self._append_spatial_children(child_item, child_id)
            elif child_kind == "IFCELEMENTASSEMBLY":
                child_item = self._add_entity_item(parent_item, child_id)
                self._append_assembly_children(child_item, child_id)

    def _append_storey_contents(self, storey_item: QTreeWidgetItem, storey_id: int) -> None:
        if self._index is None:
            return
        assemblies = self._index.storey_assemblies(storey_id)
        if assemblies:
            assemblies_item = QTreeWidgetItem(["Group", "Assemblies", ""])
            assemblies_item.setFlags(assemblies_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            storey_item.addChild(assemblies_item)
            for assembly_id in assemblies:
                assembly_item = self._add_entity_item(assemblies_item, assembly_id)
                self._append_assembly_children(assembly_item, assembly_id)

        loose_groups = self._index.storey_loose_groups(storey_id)
        for group_name, entity_ids in loose_groups.items():
            group_item = QTreeWidgetItem(["Group", group_name, ""])
            group_item.setFlags(group_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
            storey_item.addChild(group_item)
            for entity_id in entity_ids:
                self._add_entity_item(group_item, entity_id)

    def _append_assembly_children(self, assembly_item: QTreeWidgetItem, assembly_id: int) -> None:
        if self._index is None:
            return
        for child_id in self._index._assembly_child_ids(assembly_id):
            child_kind = self._index.node_kind(child_id)
            child_item = self._add_entity_item(assembly_item, child_id)
            if child_kind == "IFCELEMENTASSEMBLY":
                self._append_assembly_children(child_item, child_id)

    def _add_entity_item(self, parent: QTreeWidgetItem | None, entity_id: int) -> QTreeWidgetItem:
        assert self._index is not None
        row = self._index.element_row(entity_id)
        item = QTreeWidgetItem(list(row))
        item.setData(0, Qt.ItemDataRole.UserRole, entity_id)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, True)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Unchecked)
        self._item_by_entity[entity_id] = item
        if parent is None:
            self.structure_tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        return item

    def _show_entity(self, entity_id: int) -> None:
        if self._index is None:
            return
        props = self._index.selected_properties(entity_id)
        prop_rows: list[tuple[str, str, str, str]] = []
        for section, rows in props.items():
            for name, value, unit in rows:
                prop_rows.append((section, name, value, unit))
        self._set_table_rows(self.properties_table, prop_rows)
        self._set_table_rows(self.location_table, self._index.location_rows(entity_id))
        self._set_table_rows(self.classification_table, self._index.classification_rows(entity_id))
        self._set_table_rows(self.relations_table, self._index.relation_rows(entity_id))

    def load_source(self, source: Path) -> None:
        source = source.resolve()
        self._source_path = source
        self.header.setText(source.name)
        self.subtitle.setText("Building snapshot and structure tree...")
        self._log(f"Loading source IFC: {source}")
        cache_dir = ROOT / ".cache" / "ifc"
        cache_dir.mkdir(parents=True, exist_ok=True)
        snapshot_file = snapshot_cache_path(source, cache_dir)
        if snapshot_file.exists():
            try:
                snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
                if snapshot.get("source") == str(source):
                    self._snapshot_path = snapshot_file
                    self._load_snapshot(snapshot, source_path=source, snapshot_path=snapshot_file)
                    return
            except Exception:
                pass
        snapshot = build_snapshot(source)
        snapshot_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
        self._snapshot_path = snapshot_file
        self._load_snapshot(snapshot, source_path=source, snapshot_path=snapshot_file)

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
            if not source.exists():
                self._emit_response(request_id_int, "error", {"error": f"Missing file: {source}"})
                return
            self.load_source(source)
            self._emit_response(
                request_id_int,
                "ok",
                {
                    "source": str(self._source_path) if self._source_path else "",
                    "snapshot_path": str(self._snapshot_path) if self._snapshot_path else "",
                    "entity_count": self._snapshot.get("entity_count", 0) if self._snapshot else 0,
                    "element_count": self._snapshot.get("element_count", 0) if self._snapshot else 0,
                },
            )
            return
        if command == "request_snapshot":
            path_text = str(payload.get("path") or "")
            if not path_text:
                self._emit_response(request_id_int, "error", {"error": "Missing path"})
                return
            source = Path(path_text)
            if not source.exists():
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

    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)

    app = QApplication(sys.argv)
    window = NativeViewerWindow(args.path)
    window.show()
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
                window.handle_command(message)

        reader.lineReceived.connect(_handle_line)
        reader.finished.connect(thread.quit)
        window._ipc_reader = reader  # type: ignore[attr-defined]
        window._ipc_reader_thread = thread  # type: ignore[attr-defined]
        thread.start()
        app.aboutToQuit.connect(thread.quit)

    if args.path is not None and args.path.exists():
        window.load_source(args.path)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
