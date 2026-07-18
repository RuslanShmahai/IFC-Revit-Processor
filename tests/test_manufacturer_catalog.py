"""Guards for manufacturer_catalog.json - the externalized data behind
process_ifc.apply_catalog() (see docs/DECISIONS.md #19 and
docs/ARCHITECTURE.md for why this file exists and how it's loaded)."""
from __future__ import annotations

from pathlib import Path

import pytest
from test_pipeline_golden import build_fixture

import process_ifc
from process_ifc import CATALOG, load_catalog


def test_real_catalog_file_has_expected_entries() -> None:
    # Catches accidental corruption/typos in the hand-maintained JSON file -
    # these two keys are exercised by tests/test_pipeline_golden.py's fixture.
    assert "HALFEN" in CATALOG
    assert CATALOG["HALFEN"]["Manufacturer"] == "Halfen"
    assert set(CATALOG["HALFEN"]) == {"ProductName", "Manufacturer", "ReferenceLink", "Description"}
    assert len(CATALOG) == 15


def test_missing_catalog_file_falls_back_to_empty_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(process_ifc, "ROOT", tmp_path)

    result = load_catalog()

    assert result == {}


def test_pipeline_runs_with_empty_catalog(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """apply_catalog() must be a harmless no-op, not a crash, when the
    catalog is empty (mirrors the missing-file fallback path end to end)."""
    monkeypatch.setattr(process_ifc, "CATALOG", {})

    text, _ids = build_fixture()
    source = tmp_path / "fixture.ifc"
    source.write_text(text, encoding="utf-8")

    proc = process_ifc.IfcProcessor(source)
    result = proc.apply_catalog()

    assert result == {"catalog_psets_updated": 0, "catalog_matched_objects": 0}
