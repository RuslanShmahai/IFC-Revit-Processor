from __future__ import annotations

import json
from pathlib import Path

from test_pipeline_golden import build_fixture

from ifc_backend import (
    SNAPSHOT_SCHEMA,
    build_snapshot,
    load_cached_snapshot,
    snapshot_cache_path,
)


def _write_fixture(tmp_path: Path) -> Path:
    text, _ids = build_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")
    return source


def test_load_cached_snapshot_accepts_current_snapshot(tmp_path: Path) -> None:
    source = _write_fixture(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    snapshot = build_snapshot(source)
    cache_file = snapshot_cache_path(source, cache_dir)
    cache_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

    cached = load_cached_snapshot(source, cache_dir)

    assert cached is not None
    loaded_path, loaded_snapshot = cached
    assert loaded_path == cache_file
    assert loaded_snapshot["schema"] == SNAPSHOT_SCHEMA


def test_load_cached_snapshot_rejects_stale_schema_even_at_same_cache_path(tmp_path: Path) -> None:
    source = _write_fixture(tmp_path)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    snapshot = build_snapshot(source)
    snapshot["schema"] = "ifc-structure-snapshot-v2"
    cache_file = snapshot_cache_path(source, cache_dir)
    cache_file.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

    assert load_cached_snapshot(source, cache_dir) is None
