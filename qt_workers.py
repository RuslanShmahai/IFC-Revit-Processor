"""Background QObject workers for the Qt UI (processing pipeline, Excel roundtrip, structure indexing)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ifc_structure_index import IfcStructureIndex
from process_ifc_ui import CACHE_ROOT, ROOT, load_processor_class, load_xlsx_exporter
from processing_report import (
    build_processing_report_payload,
    write_processing_report_files,
)

XLSX_IMPORTER = ROOT / "scripts" / "import_ifc_elements_from_xlsx.py"
IFC_BACKEND = ROOT / "ifc_backend.py"
IFC_CACHE_DIR = CACHE_ROOT / "ifc"


def available_scripts() -> list[Path]:
    excluded = {"process_ifc_ui.py", "process_ifc_qt.py"}
    scripts = [
        p for p in ROOT.glob("process_ifc*.py")
        if p.name not in excluded and not p.name.endswith("_run.py")
    ]
    preferred = ROOT / "process_ifc.py"
    return sorted(scripts, key=lambda p: (p != preferred, p.name.lower()))


def load_xlsx_importer():
    spec = importlib.util.spec_from_file_location("ifc_xlsx_importer", XLSX_IMPORTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load Excel importer: {XLSX_IMPORTER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProcessingWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        script: Path,
        source: Path,
        output: Path,
        steps: list[tuple[str, str]],
        visible_psets: set[str] | None = None,
        visible_pset_props: dict[str, set[str]] | None = None,
        spatial_name_overrides: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.script = script
        self.source = source
        self.output = output
        self.steps = steps
        self.visible_psets = visible_psets
        self.visible_pset_props = visible_pset_props
        self.spatial_name_overrides = spatial_name_overrides or {}

    def run(self) -> None:
        report_lines: list[str] = []
        step_stats: dict[str, object] = {}
        validation_messages: list[str] = []
        errors: list[str] = []
        t_total = time.perf_counter()

        def log(line: str = "") -> None:
            report_lines.append(line)
            self.log.emit(line + "\n")

        def progress(value: float, step_text: str) -> None:
            self.progress.emit(value, step_text)

        def write_reports(total_seconds: float) -> None:
            payload = build_processing_report_payload(
                source_ifc=self.source,
                output_ifc=self.output,
                selected_script=str(self.script),
                enabled_steps=[method for _label, method in self.steps],
                step_stats=step_stats,
                validation_messages=validation_messages,
                errors=errors,
                total_seconds=total_seconds,
            )
            report_json, report_md = write_processing_report_files(self.output, payload)
            log(f"Processing report JSON: {report_json}")
            log(f"Processing report MD: {report_md}")
            report_path = self.output.with_suffix(".report.txt")
            report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
            log(f"Report saved: {report_path}")

        try:
            progress(0.0, "0 / 0")
            log(f"Script: {self.script}")
            log(f"Source: {self.source}")
            log(f"Output: {self.output}")
            log(f"Size: {self.source.stat().st_size / 1_048_576:.1f} MB")
            log("Enabled functions:")
            for label, method in self.steps:
                log(f"  {label}  ({method})")
            log("")

            processor_cls = load_processor_class(self.script)
            proc = processor_cls(self.source)
            if self.visible_psets is not None and hasattr(proc, "visible_psets"):
                proc.visible_psets = set(self.visible_psets)
            if self.visible_pset_props is not None and hasattr(proc, "visible_pset_props"):
                proc.visible_pset_props = {k: set(v) for k, v in self.visible_pset_props.items()}
            if hasattr(proc, "spatial_name_overrides"):
                proc.spatial_name_overrides = dict(self.spatial_name_overrides)
            log(f"Parsed entities: {len(proc.types):,}")
            log(f"Max STEP id: #{proc.max_id:,}")
            log("")
            progress(5.0, "Read")

            total_units = len(self.steps) + 3
            completed_units = 1

            for index, (label, method) in enumerate(self.steps, start=1):
                fn = getattr(proc, method, None)
                if fn is None:
                    raise RuntimeError(f"Selected script has no method: {method}")
                t = time.perf_counter()
                result = fn()
                dt = time.perf_counter() - t
                log(f"{label} [{dt:.1f}s]")
                step_stats[method] = result
                if isinstance(result, dict):
                    for key, value in result.items():
                        if isinstance(value, (int, float)):
                            log(f"  {key}: {value:,}")
                        else:
                            log(f"  {key}: {value}")
                else:
                    log(f"  result: {result}")
                log("")
                completed_units += 1
                progress(completed_units / total_units * 100.0, f"{index} / {len(self.steps)}")

            if hasattr(proc, "validate"):
                log("-- Validation --")
                for line in proc.validate():
                    validation_messages.append(line)
                    log(f"  {line}")
                log("")
            else:
                skipped_message = "-- Validation skipped: selected script has no validate() --"
                validation_messages.append(skipped_message)
                log(skipped_message)
                log("")
            completed_units += 1
            progress(completed_units / total_units * 100.0, "Validate")

            t = time.perf_counter()
            if hasattr(proc, "write"):
                proc.write(self.output)
            else:
                raise RuntimeError("Selected script has no write(output) method.")
            write_dt = time.perf_counter() - t
            total_dt = time.perf_counter() - t_total
            log(f"Written: {self.output}")
            log(f"Output size: {self.output.stat().st_size / 1_048_576:.1f} MB")
            log(f"Write time: {write_dt:.1f}s")
            log(f"Total time: {total_dt:.1f}s")

            write_reports(total_dt)
            progress(100.0, "Done")
            self.finished.emit(f"Готово. IFC и отчет сохранены.\n{self.output}")
        except Exception:
            log("-- ERROR --")
            errors.append(traceback.format_exc())
            log(errors[-1])
            try:
                write_reports(time.perf_counter() - t_total)
            except Exception:
                log("-- REPORT ERROR --")
                log(traceback.format_exc())
            progress(0.0, "Error")
            self.failed.emit("Ошибка обработки. Подробности в отчете.")


class ExcelScanWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            self.log.emit(f"Scan parameters: {self.source}\n")
            self.progress.emit(5.0, "Scan")
            exporter = load_xlsx_exporter()
            groups = exporter.scan_parameter_groups(self.source)
            total_params = sum(len(params) for _group, params in groups)
            self.log.emit(f"Psets found: {len(groups):,}\n")
            self.log.emit(f"Parameters found: {total_params:,}\n")
            self.progress.emit(100.0, "Scanned")
            self.finished.emit(groups)
        except Exception:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit("Ошибка сканирования параметров. Подробности в отчете.")


class ExcelExportWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, source: Path, output: Path, selected: list[tuple[str, list[str]]]) -> None:
        super().__init__()
        self.source = source
        self.output = output
        self.selected = selected

    def run(self) -> None:
        try:
            report_json = self.output.with_name(f"{self.output.stem}_export_report.json")
            report_md = self.output.with_name(f"{self.output.stem}_export_report.md")
            self.log.emit(f"Excel export source: {self.source}\n")
            self.log.emit(f"Excel output: {self.output}\n")
            self.log.emit("Selected parameters:\n")
            for group, params in self.selected:
                self.log.emit(f"  {group}: {len(params)}\n")
            self.progress.emit(10.0, "Export")
            exporter = load_xlsx_exporter()
            rows_count, columns_count = exporter.export_elements_to_xlsx(self.source, self.output, self.selected)
            self.log.emit(f"Rows exported: {rows_count:,}\n")
            self.log.emit(f"Columns: {columns_count:,}\n")
            self.log.emit(f"Created: {self.output}\n")
            self.log.emit(f"Export report JSON: {report_json}\n")
            self.log.emit(f"Export report MD: {report_md}\n")
            self.progress.emit(100.0, "Done")
            self.finished.emit(f"Готово. Excel-отчет сохранен: {self.output.name}")
        except Exception:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit("Ошибка выгрузки Excel. Подробности в отчете.")


class ExcelImportWorker(QObject):
    log = Signal(str)
    progress = Signal(float, str)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, source: Path, xlsx_path: Path, output: Path) -> None:
        super().__init__()
        self.source = source
        self.xlsx_path = xlsx_path
        self.output = output

    def run(self) -> None:
        try:
            self.log.emit(f"Excel import source IFC: {self.source}\n")
            self.log.emit(f"Excel import XLSX: {self.xlsx_path}\n")
            self.log.emit(f"Output IFC: {self.output}\n")
            self.progress.emit(10.0, "Import")
            importer = load_xlsx_importer()
            stats = importer.import_elements_from_xlsx(self.source, self.xlsx_path, self.output)
            for key, value in stats.items():
                self.log.emit(f"{key}: {value}\n")
            self.log.emit(f"Created: {self.output}\n")
            self.progress.emit(100.0, "Done")
            self.finished.emit(f"Готово. IFC обновлен: {self.output.name}")
        except Exception as exc:
            self.log.emit("-- ERROR --\n")
            self.log.emit(traceback.format_exc() + "\n")
            self.progress.emit(0.0, "Error")
            self.failed.emit(f"Ошибка импорта Excel: {exc}")


class StructureIndexWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, source: Path) -> None:
        super().__init__()
        self.source = source

    def run(self) -> None:
        try:
            IFC_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [sys.executable, str(IFC_BACKEND), "snapshot", str(self.source), str(IFC_CACHE_DIR)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                message = proc.stderr.strip() or proc.stdout.strip() or f"Backend exited with code {proc.returncode}"
                raise RuntimeError(message)
            cache_path = Path(proc.stdout.strip().splitlines()[-1])
            snapshot = json.loads(cache_path.read_text(encoding="utf-8"))
            self.finished.emit({"snapshot": snapshot, "index": IfcStructureIndex.from_snapshot(snapshot)})
        except Exception as exc:
            self.failed.emit(str(exc))
