from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import native_viewer_app
from native_geometry_stream import EntityRange, GeometryChunk, GeometryGroup


@pytest.fixture(scope="module", autouse=True)
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FakeFileServer:
    def file_url(self, path: Path) -> str:
        return f"file:///{path.name}"


def _make_chunk(*, entity_id: int, is_final: bool, processed_total: int, chunk_index: int) -> GeometryChunk:
    return GeometryChunk(
        groups={
            "IFCWALL": GeometryGroup(
                type_name="IFCWALL",
                verts=np.array([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], dtype=np.float32),
                indices=np.array([0, 1, 2], dtype=np.uint32),
                entity_ranges=[EntityRange(entity_id=entity_id, index_start=0, index_count=3)],
            )
        },
        elements_in_chunk=1,
        elements_processed_total=processed_total,
        is_final=is_final,
    )


def test_geometry_chunks_are_cached_and_replayed_without_recompute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "model.ifc"
    source.write_text("ISO-10303-21;", encoding="utf-8")
    chunk_dir = tmp_path / "geometry-cache"
    emitted: list[tuple[int, str, dict[str, object]]] = []
    stream_calls: list[Path] = []

    def fake_stream_geometry(path: Path, *, on_chunk, should_cancel=None, **kwargs) -> int:
        del should_cancel, kwargs
        stream_calls.append(path)
        on_chunk(_make_chunk(entity_id=1, is_final=False, processed_total=1, chunk_index=0))
        on_chunk(_make_chunk(entity_id=2, is_final=True, processed_total=2, chunk_index=1))
        return 2

    monkeypatch.setattr(native_viewer_app, "stream_geometry", fake_stream_geometry)

    worker = native_viewer_app.StreamingGeometryWorker(
        1,
        source,
        file_server=_FakeFileServer(),
        chunk_dir=chunk_dir,
    )
    worker.chunkReady.connect(lambda token, url, meta: emitted.append((token, url, meta)))
    worker.run()

    assert stream_calls == [source]
    assert [meta["cacheHit"] for _token, _url, meta in emitted] == [False, False]
    assert (chunk_dir / "manifest.json").is_file()
    assert len(list(chunk_dir.glob("chunk_*.bin"))) == 2

    emitted.clear()

    def should_not_run(*args, **kwargs) -> int:
        raise AssertionError("stream_geometry should not run on cache hit")

    monkeypatch.setattr(native_viewer_app, "stream_geometry", should_not_run)

    cached_worker = native_viewer_app.StreamingGeometryWorker(
        2,
        source,
        file_server=_FakeFileServer(),
        chunk_dir=chunk_dir,
    )
    cached_worker.chunkReady.connect(lambda token, url, meta: emitted.append((token, url, meta)))
    cached_worker.run()

    assert len(emitted) == 2
    assert [meta["cacheHit"] for _token, _url, meta in emitted] == [True, True]
    assert [meta["isFinal"] for _token, _url, meta in emitted] == [False, True]
    assert [meta["elementsProcessedTotal"] for _token, _url, meta in emitted] == [1, 2]
    assert stream_calls == [source]


def test_geometry_cache_invalidates_when_source_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "model.ifc"
    source.write_text("ISO-10303-21;FIRST", encoding="utf-8")
    chunk_dir = tmp_path / "geometry-cache"
    calls: list[Path] = []

    def fake_stream_geometry(path: Path, *, on_chunk, should_cancel=None, **kwargs) -> int:
        del should_cancel, kwargs
        calls.append(path)
        on_chunk(_make_chunk(entity_id=1, is_final=True, processed_total=1, chunk_index=0))
        return 1

    monkeypatch.setattr(native_viewer_app, "stream_geometry", fake_stream_geometry)

    worker = native_viewer_app.StreamingGeometryWorker(
        1,
        source,
        file_server=_FakeFileServer(),
        chunk_dir=chunk_dir,
    )
    worker.run()
    assert calls == [source]

    source.write_text("ISO-10303-21;SECOND", encoding="utf-8")

    calls.clear()
    worker2 = native_viewer_app.StreamingGeometryWorker(
        2,
        source,
        file_server=_FakeFileServer(),
        chunk_dir=chunk_dir,
    )
    worker2.run()

    assert calls == [source]


def test_geometry_cache_invalidates_when_content_changes_but_size_and_mtime_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model synced over the old file with timestamps preserved (robocopy /
    rsync -t) keeps size+mtime but changes bytes - the content fingerprint must
    force re-extraction instead of serving stale geometry."""
    source = tmp_path / "model.ifc"
    source.write_text("ISO-10303-21;AAAA", encoding="utf-8")
    chunk_dir = tmp_path / "geometry-cache"
    calls: list[Path] = []

    def fake_stream_geometry(path: Path, *, on_chunk, should_cancel=None, **kwargs) -> int:
        del should_cancel, kwargs
        calls.append(path)
        on_chunk(_make_chunk(entity_id=1, is_final=True, processed_total=1, chunk_index=0))
        return 1

    monkeypatch.setattr(native_viewer_app, "stream_geometry", fake_stream_geometry)

    native_viewer_app.StreamingGeometryWorker(
        1, source, file_server=_FakeFileServer(), chunk_dir=chunk_dir
    ).run()
    assert calls == [source]

    stat = source.stat()
    source.write_text("ISO-10303-21;BBBB", encoding="utf-8")  # same length
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert source.stat().st_mtime_ns == stat.st_mtime_ns
    assert source.stat().st_size == stat.st_size

    calls.clear()
    native_viewer_app.StreamingGeometryWorker(
        2, source, file_server=_FakeFileServer(), chunk_dir=chunk_dir
    ).run()
    assert calls == [source], "same size+mtime with different bytes must NOT be a cache hit"


def _make_cache_model_dir(root: Path, name: str, *, size_bytes: int, recency: float, with_manifest: bool = True) -> Path:
    model_dir = root / name
    model_dir.mkdir(parents=True)
    (model_dir / "chunk_00000.bin").write_bytes(b"x" * size_bytes)
    if with_manifest:
        manifest = model_dir / "manifest.json"
        manifest.write_text("{}", encoding="utf-8")
        os.utime(manifest, (recency, recency))
    return model_dir


def test_prune_geometry_cache_evicts_lru_until_within_limit(tmp_path: Path) -> None:
    root = tmp_path / "geometry"
    one_mb = 1024 * 1024
    oldest = _make_cache_model_dir(root, "oldest", size_bytes=one_mb, recency=1_000.0)
    incomplete = _make_cache_model_dir(root, "incomplete", size_bytes=one_mb, recency=0.0, with_manifest=False)
    middle = _make_cache_model_dir(root, "middle", size_bytes=one_mb, recency=2_000.0)
    newest = _make_cache_model_dir(root, "newest", size_bytes=one_mb, recency=3_000.0)

    # Limit of 3 MB: four ~1 MB models (+manifest bytes) exceed it, so the two
    # least-recently-used entries must go and the two newest must survive.
    freed = native_viewer_app.prune_geometry_cache(root=root, limit_mb=3)

    assert not incomplete.exists(), "manifest-less (incomplete) dirs are evicted first"
    assert not oldest.exists()
    assert middle.exists()
    assert newest.exists()
    assert freed >= 2 * one_mb


def test_prune_geometry_cache_never_evicts_keep_dir(tmp_path: Path) -> None:
    root = tmp_path / "geometry"
    one_mb = 1024 * 1024
    protected = _make_cache_model_dir(root, "protected", size_bytes=one_mb, recency=1.0)
    newer = _make_cache_model_dir(root, "newer", size_bytes=one_mb, recency=2_000.0)

    native_viewer_app.prune_geometry_cache(root=root, limit_mb=1, keep_dir=protected)

    assert protected.exists(), "the model currently being loaded must never be evicted"
    assert not newer.exists()


def test_clear_viewer_caches_removes_geometry_and_snapshots(tmp_path: Path) -> None:
    geometry_root = tmp_path / "geometry"
    snapshot_root = tmp_path / "snapshots"
    _make_cache_model_dir(geometry_root, "model-a", size_bytes=2048, recency=1.0)
    snapshot_root.mkdir()
    (snapshot_root / "model-a.json").write_text("{}", encoding="utf-8")

    freed = native_viewer_app.clear_viewer_caches(geometry_root=geometry_root, snapshot_root=snapshot_root)

    assert freed > 0
    assert not any(geometry_root.iterdir())
    assert not any(snapshot_root.iterdir())
