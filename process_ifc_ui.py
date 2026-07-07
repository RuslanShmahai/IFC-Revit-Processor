#!/usr/bin/env python3
"""
Shared pipeline paths, step definitions and dynamic script loaders.

Used by process_ifc_qt.py, qt_workers.py and workspace_server.py.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def _resolve_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_NAME = "REVIT-IFC Processor"

ROOT = _resolve_root()
SOURCE_DIR = ROOT / "source"
OUTPUT_DIR = ROOT / "output"
XLSX_EXPORTER = ROOT / "scripts" / "export_ifc_elements_to_xlsx.py"
SPATIAL_TEMPLATES_FILE = ROOT / "spatial_templates.json"

STEP_DEFS = [
    (
        "[1/11] Remove IFCGROUP / IFCRELASSIGNSTOGROUP",
        "remove_groups",
        "Удаляет старые группы IFCGROUP и связи IFCRELASSIGNSTOGROUP, которые часто создают лишние ветки в дереве Trimble.",
    ),
    (
        "[2/11] Reassign elements to correct storeys",
        "reassign_storeys",
        "Перераспределяет элементы по этажам на основе параметра Level / IfcSpatialContainer.Level и добавляет элементы, которые были вне пространственной структуры.",
    ),
    (
        "[3/11] Rename spatial elements",
        "rename_spatial",
        "Переименовывает верхние пространственные узлы и позволяет задать названия Project, Building и Site вручную из UI.",
    ),
    (
        "[4/11] Remove relations to non-allowed psets",
        "filter_pset_relations",
        "Оставляет связи только с выбранными видимыми Pset, а лишние pset-группы скрывает из панели свойств.",
    ),
    (
        "[5/11] Filter properties inside allowed psets",
        "filter_pset_properties",
        "Внутри разрешенных pset оставляет только параметры из IFC rules, остальные свойства удаляет из отображения.",
    ),
    (
        "[5.5] Create assemblies from Assembly param",
        "create_assemblies",
        "Создает сборки по параметру Assembly. Сейчас используется плоская структура, чтобы режим выбора сборок в Trimble не подсвечивал соседние элементы.",
    ),
    (
        "[5.6] Fix invalid input names",
        "fix_invalid_input_names",
        "Исправляет некорректные имена входных данных, например проблемные имена арматуры и связанные свойства.",
    ),
    (
        "[5.7] Remove duplicate Revit assemblies",
        "remove_duplicate_assemblies",
        "Удаляет дубли сборок, пришедшие из Revit, чтобы в Trimble не было повторяющихся и конфликтующих узлов.",
    ),
    (
        "[5.8] Hide internal helper psets",
        "hide_internal_psets",
        "Скрывает служебные pset, которые нужны скрипту для обработки, но не должны отображаться пользователю в Trimble.",
    ),
    (
        "[6/11] Normalize Pset_Common",
        "normalize_pset_common",
        "Приводит Pset_Common к требуемому набору параметров и значениям по правилам проекта.",
    ),
    (
        "[7/11] Fill General Attributes.ObjectType",
        "fill_object_type",
        "Заполняет ObjectType в General Attributes, чтобы тип объекта был виден в основной группе атрибутов.",
    ),
    (
        "[8/11] Fill Manufacturer Info.ProductName",
        "fill_product_name",
        "Переносит или заполняет ProductName в Manufacturer Information Properties.",
    ),
    (
        "[9/11] Apply manufacturer catalog",
        "apply_catalog",
        "Подставляет данные производителя, ссылку, описание, артикул и ProductName из встроенного каталога соответствий.",
    ),
    (
        "[10/11] Fill FALSE for boolean props",
        "fill_boolean_false",
        "Заполняет пустые boolean-поля значением FALSE, например IsExternal, Combustible и LoadBearing.",
    ),
    (
        "[11/11] Remove empty property values",
        "remove_empty_properties",
        "Удаляет свойства с пустыми значениями, чтобы Trimble не показывал пустые строки в панели параметров.",
    ),
    (
        "[11.5] Hide Trimble extra system groups",
        "hide_trimble_extra_groups",
        "Скрывает технические группы Trimble/Revit вроде ReferenceObject, CalculatedGeometryValues, Product, PresentationLayers и типовые связи.",
    ),
]


def load_processor_class(script_path: Path):
    module_name = f"ifc_pipeline_{script_path.stem}_{abs(hash(script_path))}"
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load script: {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    processor_cls = getattr(module, "IfcProcessor", None)
    if processor_cls is None:
        raise RuntimeError(f"Script has no IfcProcessor class: {script_path.name}")
    return processor_cls


def load_xlsx_exporter():
    spec = importlib.util.spec_from_file_location("ifc_xlsx_exporter", XLSX_EXPORTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load Excel exporter: {XLSX_EXPORTER}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
