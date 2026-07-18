"""Release-safety guards: the portable distribution must never contain client
data, internal engineering docs or runtime caches, and destructive pipeline
steps must stay opt-in.

The build-script checks are static (always run); the portable-folder checks
run only when a build exists on disk, so CI without a build still passes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PORTABLE_ROOT = ROOT / "portable" / "REVIT-IFC Processor"
BUILD_SCRIPT = ROOT / "build_portable.ps1"

ALLOWED_DATA_FILES = {"demo_building.ifc"}


def _copy_list_line() -> str:
    for line in BUILD_SCRIPT.read_text(encoding="utf-8").splitlines():
        if "foreach ($item in @(" in line:
            return line
    raise AssertionError("build_portable.ps1: payload copy list not found")


def test_build_script_does_not_copy_source_or_output() -> None:
    line = _copy_list_line()
    assert "'source'" not in line, "build_portable.ps1 copies source/ (client IFC) into the distribution"
    assert "'output'" not in line, "build_portable.ps1 copies output/ (client results) into the distribution"


def test_build_script_does_not_ship_internal_docs() -> None:
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert "Copy-Item (Join-Path $root 'docs')" not in text, "internal docs/ must not ship"
    copy_lines = [line for line in text.splitlines() if "Copy-Item" in line]
    assert not any("CLAUDE.md" in line for line in copy_lines), "CLAUDE.md must not ship"


def test_build_script_has_privacy_gate_and_version() -> None:
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    assert "PRIVACY VIOLATION" in text
    assert "--version-file" in text


def test_demo_ifc_is_present_and_synthetic() -> None:
    demo = ROOT / "assets" / "demo" / "demo_building.ifc"
    assert demo.is_file(), "run scripts/make_demo_ifc.py to generate the demo model"
    text = demo.read_text(encoding="utf-8")
    assert "Demo Project" in text
    assert len(text) < 100_000, "demo model must stay tiny"


def test_dist_docs_exist() -> None:
    for name in ("QUICK_START.md", "KNOWN_LIMITATIONS.md", "RELEASE_NOTES.md", "FEEDBACK_FORM.md"):
        assert (ROOT / "docs" / "dist" / name).is_file(), f"missing distribution doc: {name}"


@pytest.mark.skipif(not PORTABLE_ROOT.is_dir(), reason="portable build not present")
def test_portable_contains_no_client_data() -> None:
    violations: list[str] = []
    for pattern in ("*.ifc", "*.ifczip", "*.ifcxml", "*.xlsx", "*.xls"):
        for f in PORTABLE_ROOT.rglob(pattern):
            if f.name not in ALLOWED_DATA_FILES:
                violations.append(str(f.relative_to(PORTABLE_ROOT)))
    for forbidden in (".cache", "CLAUDE.md", "docs", "NVIDIA Corporation", "reports"):
        if (PORTABLE_ROOT / forbidden).exists():
            violations.append(forbidden)
    for pattern in ("*.report.json", "*.report.md", "*.report.txt", "*_import_report.*", "*_export_report.*"):
        violations.extend(str(f.relative_to(PORTABLE_ROOT)) for f in PORTABLE_ROOT.rglob(pattern))
    assert not violations, f"portable build contains data that must not ship: {violations}"


@pytest.mark.skipif(not PORTABLE_ROOT.is_dir(), reason="portable build not present")
def test_portable_exe_has_version() -> None:
    import ctypes

    exe = PORTABLE_ROOT / "REVIT-IFC Processor.exe"
    assert exe.is_file()
    size = ctypes.windll.version.GetFileVersionInfoSizeW(str(exe), None)
    assert size > 0, "EXE has no version resource"
