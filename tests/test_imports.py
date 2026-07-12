from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize(
    "module_name",
    [
        "process_ifc",
        "ifc_backend",
        "native_geometry",
        "viewer_ipc",
        "native_viewer_app",
        "scripts.export_ifc_elements_to_xlsx",
        "scripts.import_ifc_elements_from_xlsx",
    ],
)
def test_core_modules_import(module_name: str) -> None:
    module = importlib.import_module(module_name)
    assert module is not None


def test_qt_module_imports_when_qt_available() -> None:
    pytest.importorskip("PySide6")
    module = importlib.import_module("process_ifc_qt")
    assert module is not None
