#!/usr/bin/env python3
"""
Small desktop UI for the IFC post-processing pipeline.

Run with:
    python process_ifc_ui.py
"""
from __future__ import annotations

import queue
import importlib.util
import sys
import threading
import time
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import (
    BOTH,
    Canvas,
    DISABLED,
    END,
    LEFT,
    NORMAL,
    PanedWindow,
    RIGHT,
    TOP,
    BooleanVar,
    Tk,
    filedialog,
    messagebox,
    StringVar,
    Text,
)
from tkinter import ttk


def _resolve_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = _resolve_root()
SOURCE_DIR = ROOT / "source"
OUTPUT_DIR = ROOT / "output"
XLSX_EXPORTER = ROOT / "scripts" / "export_ifc_elements_to_xlsx.py"
XLSX_IMPORTER = ROOT / "scripts" / "import_ifc_elements_from_xlsx.py"

COLORS = {
    "page_bg": "#f8fafc",
    "panel_bg": "#ffffff",
    "panel_soft": "#f8fafc",
    "header_bg": "#0f172a",
    "header_border": "#1e293b",
    "header_divider": "#334155",
    "text": "#0f172a",
    "text_soft": "#334155",
    "muted": "#64748b",
    "muted_soft": "#94a3b8",
    "border": "#e2e8f0",
    "border_soft": "#f1f5f9",
    "accent": "#2f6bff",
    "accent_green": "#059669",
    "accent_green_soft": "#18a84a",
    "accent_red": "#e11d48",
    "log_bg": "#0f172a",
    "log_fg": "#94a3b8",
    "button_hover": "#f8fafc",
}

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


def available_scripts() -> list[Path]:
    scripts = [
        p for p in ROOT.glob("process_ifc*.py")
        if p.name != "process_ifc_ui.py" and not p.name.endswith("_run.py")
    ]
    preferred = ROOT / "process_ifc.py"
    return sorted(scripts, key=lambda p: (p != preferred, p.name.lower()))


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


def load_xlsx_importer():
    spec = importlib.util.spec_from_file_location("ifc_xlsx_importer", XLSX_IMPORTER)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load Excel importer: {XLSX_IMPORTER}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class IfcUi:
    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("REVIT-IFC Processor")
        self.root.geometry("1040x720")
        self.root.minsize(960, 640)
        self.root.configure(bg=COLORS["page_bg"])

        self.source_var = StringVar()
        self.output_var = StringVar()
        self.xlsx_input_var = StringVar()
        self.xlsx_output_var = StringVar()
        self.script_var = StringVar()
        self.status_var = StringVar(value="Выберите IFC-файл и нажмите Run.")
        self.progress_var = StringVar(value="0%")
        self.step_var = StringVar(value="0 / 0")
        self.queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.progress_value = 0.0
        self.progress_target = 0.0
        self.steps_canvas_width = 0
        self.main_pane_width = 0
        self.script_paths = available_scripts()
        if self.script_paths:
            self.script_var.set(self.script_paths[0].name)
        self.step_vars: dict[str, BooleanVar] = {
            method: BooleanVar(value=True) for _label, method, _description in STEP_DEFS
        }
        self.step_checks: dict[str, ttk.Checkbutton] = {}
        self.step_detail_buttons: dict[str, ttk.Button] = {}
        self.step_detail_rows: dict[str, ttk.Label] = {}
        self.step_detail_visible: dict[str, bool] = {}
        self.param_selection: dict[tuple[str, str | None], bool] = {}
        self.param_tree_items: dict[str, tuple[str, str | None]] = {}

        self._build()
        self.refresh_step_availability()
        self.root.after(150, self._poll_queue)
        self.root.after(30, self._animate_progress)

    def _build(self) -> None:
        outer = tk.Frame(self.root, bg=COLORS["page_bg"], padx=12, pady=12)
        outer.pack(fill=BOTH, expand=True)

        header = tk.Frame(
            outer,
            bg=COLORS["header_bg"],
            height=48,
            highlightthickness=1,
            highlightbackground=COLORS["header_border"],
        )
        header.pack(fill="x", side=TOP)
        header.pack_propagate(False)

        header_left = tk.Frame(header, bg=COLORS["header_bg"])
        header_left.pack(side=LEFT, padx=20)
        icon = tk.Canvas(header_left, width=26, height=26, bg=COLORS["header_bg"], highlightthickness=0)
        icon.create_rectangle(2, 2, 24, 24, fill="white", outline="white")
        icon.create_oval(7, 7, 19, 19, fill=COLORS["header_bg"], outline=COLORS["header_bg"])
        icon.pack(side=LEFT)
        tk.Label(
            header_left,
            text="DAQEN",
            bg=COLORS["header_bg"],
            fg="white",
            font=("Segoe UI", 11, "bold"),
        ).pack(side=LEFT, padx=(10, 10))
        tk.Frame(
            header_left,
            bg=COLORS["header_divider"],
            width=1,
            height=16,
        ).pack(side=LEFT)
        tk.Label(
            header_left,
            text="REVIT-IFC Processor",
            bg=COLORS["header_bg"],
            fg=COLORS["muted_soft"],
            font=("Segoe UI", 11),
        ).pack(side=LEFT, padx=(10, 0))
        header_right = tk.Frame(header, bg=COLORS["header_bg"])
        header_right.pack(side=RIGHT, padx=16)
        tk.Label(
            header_right,
            text="v6",
            bg=COLORS["header_bg"],
            fg="#94a3b8",
            font=("Segoe UI", 9, "bold"),
        ).pack(side=LEFT, padx=(0, 10))
        tk.Label(
            header_right,
            text=".ifc",
            bg="#1e293b",
            fg="#64748b",
            font=("Consolas", 9, "bold"),
            padx=8,
            pady=2,
            relief="solid",
            bd=1,
        ).pack(side=LEFT)

        file_frame = tk.Frame(
            outer,
            bg=COLORS["panel_bg"],
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        file_frame.pack(fill="x", side=TOP)
        file_inner = tk.Frame(file_frame, bg=COLORS["panel_bg"], padx=20, pady=12)
        file_inner.pack(fill="x")
        file_inner.columnconfigure(1, weight=1)

        tk.Label(
            file_inner,
            text="Source IFC",
            bg=COLORS["panel_bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            width=12,
            anchor="e",
        ).grid(row=0, column=0, sticky="e", padx=(0, 10), pady=(0, 4))
        ttk.Button(file_inner, text="Browse", command=self.browse_source).grid(row=0, column=1, padx=(0, 8), pady=(0, 4), sticky="w")
        ttk.Entry(file_inner, textvariable=self.source_var).grid(row=0, column=2, sticky="ew", pady=(0, 4))

        tk.Label(
            file_inner,
            text="Output IFC",
            bg=COLORS["panel_bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            width=12,
            anchor="e",
        ).grid(row=1, column=0, sticky="e", padx=(0, 10), pady=(4, 0))
        ttk.Button(file_inner, text="Save As", command=self.browse_output).grid(row=1, column=1, padx=(0, 8), pady=(4, 0), sticky="w")
        ttk.Entry(file_inner, textvariable=self.output_var).grid(row=1, column=2, sticky="ew", pady=(4, 0))

        self.main_pane = PanedWindow(
            outer,
            orient="vertical",
            sashwidth=6,
            showhandle=True,
            handlesize=12,
            handlepad=80,
            sashrelief="flat",
            opaqueresize=False,
            bd=0,
            bg=COLORS["page_bg"],
            relief="flat",
        )
        self.main_pane.pack(fill=BOTH, expand=True, pady=(10, 0))
        self.main_pane.bind("<Configure>", self._on_main_pane_configure)
        top_pane = ttk.Frame(self.main_pane)
        bottom_pane = ttk.Frame(self.main_pane)
        self.main_pane.add(top_pane, minsize=160, stretch="always")
        self.main_pane.add(bottom_pane, minsize=180, stretch="always")

        self.mode_tabs = ttk.Notebook(top_pane, style="App.TNotebook")
        self.mode_tabs.pack(fill=BOTH, expand=True)
        process_tab = ttk.Frame(self.mode_tabs, padding=8)
        excel_tab = ttk.Frame(self.mode_tabs, padding=8)
        self.mode_tabs.add(process_tab, text="IFC processing")
        self.mode_tabs.add(excel_tab, text="Excel Export/Import")

        script_frame = ttk.Frame(process_tab)
        script_frame.pack(fill=BOTH, expand=True)
        script_frame.columnconfigure(1, weight=1)
        script_frame.rowconfigure(1, weight=1)

        # Row 0: script select + Refresh ... (spacer) ... All / None
        top_row = ttk.Frame(script_frame)
        top_row.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        top_row.columnconfigure(2, weight=1)
        ttk.Label(top_row, text="Script").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.script_combo = ttk.Combobox(
            top_row,
            textvariable=self.script_var,
            values=[p.name for p in self.script_paths],
            state="readonly",
            width=24,
        )
        self.script_combo.grid(row=0, column=1, sticky="w")
        self.script_combo.bind("<<ComboboxSelected>>", lambda _event: self.refresh_step_availability())
        ttk.Button(top_row, text="Refresh", command=self.refresh_scripts).grid(row=0, column=2, sticky="w", padx=(8, 0))
        ttk.Button(top_row, text="All", command=lambda: self.set_all_steps(True)).grid(row=0, column=3, padx=(8, 0))
        ttk.Button(top_row, text="None", command=lambda: self.set_all_steps(False)).grid(row=0, column=4, padx=(8, 0))

        checks_wrap = ttk.Frame(script_frame, height=280)
        checks_wrap.grid(row=1, column=0, columnspan=3, sticky="nsew")
        checks_wrap.grid_propagate(False)
        checks_wrap.rowconfigure(0, weight=1)
        checks_wrap.columnconfigure(0, weight=1)

        self.steps_canvas = Canvas(
            checks_wrap,
            height=280,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            background=COLORS["panel_bg"],
        )
        self.steps_canvas.grid(row=0, column=0, sticky="nsew")
        steps_scroll = ttk.Scrollbar(checks_wrap, orient="vertical", command=self.steps_canvas.yview)
        steps_scroll.grid(row=0, column=1, sticky="ns")
        self.steps_canvas.configure(yscrollcommand=steps_scroll.set)

        checks = ttk.Frame(self.steps_canvas, padding=(8, 6))
        self.steps_window = self.steps_canvas.create_window((0, 0), window=checks, anchor="nw")
        checks.bind(
            "<Configure>",
            lambda event: self.steps_canvas.configure(scrollregion=self.steps_canvas.bbox("all")),
        )
        self.steps_canvas.bind(
            "<Configure>",
            self._on_steps_canvas_configure,
        )
        self.steps_canvas.bind_all("<MouseWheel>", self._on_steps_mousewheel)

        checks.columnconfigure(1, weight=1)
        ttk.Label(checks, text="Use").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=(0, 4))
        ttk.Label(checks, text="Function").grid(row=0, column=1, sticky="w", padx=(0, 10), pady=(0, 4))
        ttk.Label(checks, text="Info").grid(row=0, column=2, sticky="w", pady=(0, 4))

        row = 1
        for label, method, description in STEP_DEFS:
            cb = ttk.Checkbutton(checks, variable=self.step_vars[method])
            cb.grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
            self.step_checks[method] = cb
            ttk.Label(checks, text=label).grid(row=row, column=1, sticky="w", padx=(0, 10), pady=2)
            detail_button = ttk.Button(
                checks,
                text=">",
                width=3,
                command=lambda step_method=method: self.toggle_step_detail(step_method),
            )
            detail_button.grid(row=row, column=2, sticky="w", pady=2)
            self.step_detail_buttons[method] = detail_button
            self.step_detail_visible[method] = False

            detail = ttk.Label(
                checks,
                text=description,
                wraplength=780,
                foreground="#4a4a4a",
                justify="left",
            )
            detail.grid(row=row + 1, column=1, columnspan=2, sticky="ew", padx=(0, 10), pady=(0, 8))
            detail.grid_remove()
            self.step_detail_rows[method] = detail
            row += 2

        excel_tab.columnconfigure(0, weight=1)
        excel_tab.rowconfigure(2, weight=1)
        xlsx_path_frame = ttk.Frame(excel_tab)
        xlsx_path_frame.grid(row=0, column=0, sticky="ew")
        xlsx_path_frame.columnconfigure(2, weight=1)
        ttk.Label(xlsx_path_frame, text="Input XLSX").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Button(xlsx_path_frame, text="Browse", command=self.browse_xlsx_input).grid(
            row=0, column=1, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Entry(xlsx_path_frame, textvariable=self.xlsx_input_var).grid(row=0, column=2, sticky="ew", pady=4)

        ttk.Label(xlsx_path_frame, text="Output XLSX").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Button(xlsx_path_frame, text="Save As", command=self.browse_xlsx_output).grid(
            row=1, column=1, padx=(0, 8), pady=4, sticky="w"
        )
        ttk.Entry(xlsx_path_frame, textvariable=self.xlsx_output_var).grid(row=1, column=2, sticky="ew", pady=4)

        ttk.Button(xlsx_path_frame, text="Copy Output -> Input", command=self.copy_xlsx_output_to_input).grid(
            row=2, column=1, columnspan=2, sticky="w", pady=(4, 0)
        )

        excel_buttons = ttk.Frame(excel_tab)
        excel_buttons.grid(row=1, column=0, sticky="ew", pady=(6, 6))
        self.scan_params_button = ttk.Button(excel_buttons, text="Scan parameters", command=self.scan_excel_params)
        self.scan_params_button.pack(side=LEFT)
        self.export_xlsx_button = ttk.Button(excel_buttons, text="Export XLSX", command=self.export_xlsx)
        self.export_xlsx_button.pack(side=LEFT, padx=(8, 0))
        self.import_xlsx_button = ttk.Button(excel_buttons, text="Import XLSX", command=self.import_xlsx)
        self.import_xlsx_button.pack(side=LEFT, padx=(8, 0))
        ttk.Button(excel_buttons, text="IFC rules only", command=self.select_default_excel_params).pack(
            side=LEFT, padx=(18, 0)
        )
        ttk.Button(excel_buttons, text="All", command=lambda: self.set_all_excel_params(True)).pack(
            side=LEFT, padx=(8, 0)
        )
        ttk.Button(excel_buttons, text="None", command=lambda: self.set_all_excel_params(False)).pack(
            side=LEFT, padx=(8, 0)
        )

        tree_frame = ttk.Frame(excel_tab)
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.param_tree = ttk.Treeview(
            tree_frame,
            columns=("filled", "total"),
            show="tree headings",
            selectmode="browse",
            height=8,
        )
        self.param_tree.heading("#0", text="Pset / Parameter")
        self.param_tree.heading("filled", text="Filled")
        self.param_tree.heading("total", text="Total")
        self.param_tree.column("#0", width=520, stretch=True)
        self.param_tree.column("filled", width=90, anchor="e", stretch=False)
        self.param_tree.column("total", width=90, anchor="e", stretch=False)
        self.param_tree.grid(row=0, column=0, sticky="nsew")
        param_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.param_tree.yview)
        param_scroll.grid(row=0, column=1, sticky="ns")
        self.param_tree.configure(yscrollcommand=param_scroll.set)
        self.param_tree.bind("<Button-1>", self._on_param_tree_click)

        controls = tk.Frame(bottom_pane, bg=COLORS["panel_bg"])
        controls.pack(fill="x", padx=20, pady=(10, 0))
        self.run_button = tk.Button(
            controls,
            text="▶  Run",
            command=self.run,
            bg=COLORS["header_bg"],
            fg="white",
            activebackground="#1e293b",
            activeforeground="white",
            relief="flat",
            bd=0,
            padx=20,
            pady=6,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.run_button.pack(side=LEFT)
        ttk.Button(controls, text="Clear Log", command=self.clear_log).pack(side=LEFT, padx=(8, 0))

        progress_wrap = ttk.Frame(controls)
        progress_wrap.pack(side=RIGHT, fill="x", expand=True, padx=(12, 0))
        progress_wrap.columnconfigure(0, weight=1)
        self.progress_canvas = Canvas(
            progress_wrap,
            height=22,
            highlightthickness=1,
            highlightbackground=COLORS["border"],
            background="#f1f5f9",
        )
        self.progress_canvas.grid(row=0, column=0, sticky="ew")
        ttk.Label(progress_wrap, textvariable=self.step_var, width=8, anchor="e").grid(
            row=0, column=1, padx=(8, 0)
        )
        self.progress_canvas.bind("<Configure>", lambda _event: self._draw_progress())

        self.status_label = tk.Label(
            bottom_pane,
            textvariable=self.status_var,
            bg=COLORS["panel_bg"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            anchor="w",
            padx=20,
            pady=8,
        )
        self.status_label.pack(fill="x")

        log_frame = tk.Frame(
            bottom_pane,
            bg=COLORS["log_bg"],
            highlightthickness=1,
            highlightbackground=COLORS["header_border"],
        )
        log_frame.pack(fill=BOTH, expand=True)
        log_body = tk.Frame(log_frame, bg=COLORS["log_bg"])
        log_body.pack(fill=BOTH, expand=True, padx=16, pady=10)
        log_body.rowconfigure(0, weight=1)
        log_body.columnconfigure(0, weight=1)

        self.log = Text(
            log_body,
            wrap="word",
            height=22,
            bg=COLORS["log_bg"],
            fg=COLORS["log_fg"],
            insertbackground=COLORS["log_fg"],
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=("Consolas", 10),
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(log_body, orient="vertical", command=self.log.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)

        self._append("Готово к запуску.\n")

    def browse_source(self) -> None:
        initial = SOURCE_DIR if SOURCE_DIR.exists() else ROOT
        path = filedialog.askopenfilename(
            title="Выберите IFC-файл",
            initialdir=str(initial),
            filetypes=[("IFC files", "*.ifc"), ("All files", "*.*")],
        )
        if not path:
            return
        source = Path(path)
        self.source_var.set(str(source))
        if not self.output_var.get().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            self.output_var.set(str(OUTPUT_DIR / f"{source.stem}_processed.ifc"))
        if not self.xlsx_output_var.get().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            default_xlsx = OUTPUT_DIR / f"{source.stem}_parameters.xlsx"
            self.xlsx_output_var.set(str(default_xlsx))
            if not self.xlsx_input_var.get().strip():
                self.xlsx_input_var.set(str(default_xlsx))

    def browse_output(self) -> None:
        initial = OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT
        path = filedialog.asksaveasfilename(
            title="Куда сохранить обработанный IFC",
            initialdir=str(initial),
            defaultextension=".ifc",
            filetypes=[("IFC files", "*.ifc"), ("All files", "*.*")],
        )
        if path:
            self.output_var.set(path)

    def browse_xlsx_input(self) -> None:
        initial = OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT
        path = filedialog.askopenfilename(
            title="Выберите XLSX-файл",
            initialdir=str(initial),
            filetypes=[("Excel files", "*.xlsx"), ("All files", "*.*")],
        )
        if path:
            self.xlsx_input_var.set(path)

    def browse_xlsx_output(self) -> None:
        initial = OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT
        path = filedialog.asksaveasfilename(
            title="Куда сохранить Excel-отчет",
            initialdir=str(initial),
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx"), ("All files", "*.*")],
        )
        if path:
            self.xlsx_output_var.set(path)

    def copy_xlsx_output_to_input(self) -> None:
        output = self.xlsx_output_var.get().strip()
        if not output:
            self.status_var.set("Сначала укажите Output XLSX.")
            return
        self.xlsx_input_var.set(output)
        self.status_var.set("Input XLSX заполнен из Output XLSX.")

    def toggle_step_detail(self, method: str) -> None:
        visible = not self.step_detail_visible.get(method, False)
        self.step_detail_visible[method] = visible
        if visible:
            self.step_detail_rows[method].grid()
            self.step_detail_buttons[method].configure(text="v")
        else:
            self.step_detail_rows[method].grid_remove()
            self.step_detail_buttons[method].configure(text=">")

    def _on_steps_mousewheel(self, event) -> None:
        widget = self.root.winfo_containing(event.x_root, event.y_root)
        if widget is None:
            return
        parent = widget
        while parent is not None:
            if parent == self.steps_canvas:
                self.steps_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
                return
            parent = parent.master

    def _on_steps_canvas_configure(self, event) -> None:
        if event.width == self.steps_canvas_width:
            return
        self.steps_canvas_width = event.width
        self.steps_canvas.itemconfigure(self.steps_window, width=event.width)

    def _on_main_pane_configure(self, event) -> None:
        if event.width == self.main_pane_width:
            return
        self.main_pane_width = event.width
        handle_offset = max(80, event.width // 2 - 6)
        self.main_pane.configure(handlepad=handle_offset)

    def _set_busy(self, busy: bool) -> None:
        state = DISABLED if busy else NORMAL
        self.run_button.configure(state=state)
        if hasattr(self, "scan_params_button"):
            self.scan_params_button.configure(state=state)
        if hasattr(self, "export_xlsx_button"):
            self.export_xlsx_button.configure(state=state)
        if hasattr(self, "import_xlsx_button"):
            self.import_xlsx_button.configure(state=state)

    def scan_excel_params(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Pipeline is running", "Обработка уже выполняется.")
            return
        source = Path(self.source_var.get().strip())
        if not source.exists():
            messagebox.showerror("Source IFC", "Укажите существующий IFC-файл.")
            return
        if not XLSX_EXPORTER.exists():
            messagebox.showerror("Excel exporter", f"Не найден скрипт: {XLSX_EXPORTER}")
            return
        if not self.xlsx_output_var.get().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            self.xlsx_output_var.set(str(OUTPUT_DIR / f"{source.stem}_parameters.xlsx"))

        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Scan")
        self.status_var.set("Сканирование параметров IFC...")
        self._set_status_color(COLORS["muted"])
        self.worker = threading.Thread(target=self._scan_excel_worker, args=(source,), daemon=True)
        self.worker.start()

    def _scan_excel_worker(self, source: Path) -> None:
        try:
            self.queue.put(("log", f"Scan parameters: {source}\n"))
            self.queue.put(("progress", (5.0, "Scan")))
            exporter = load_xlsx_exporter()
            groups = exporter.scan_parameter_groups(source)
            total_params = sum(len(params) for _group, params in groups)
            self.queue.put(("log", f"Psets found: {len(groups):,}\n"))
            self.queue.put(("log", f"Parameters found: {total_params:,}\n"))
            self.queue.put(("progress", (100.0, "Scanned")))
            self.queue.put(("excel_scan_done", groups))
        except Exception:
            self.queue.put(("log", "-- ERROR --\n"))
            self.queue.put(("log", traceback.format_exc() + "\n"))
            self.queue.put(("progress", (0.0, "Error")))
            self.queue.put(("error", "Ошибка сканирования параметров. Подробности в отчете."))

    def populate_param_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        self.param_tree.delete(*self.param_tree.get_children())
        self.param_selection.clear()
        self.param_tree_items.clear()
        for group, params in groups:
            filled = sum(item[1] for item in params)
            total = sum(item[2] for item in params)
            group_key = (group, None)
            self.param_selection[group_key] = True
            parent = self.param_tree.insert(
                "",
                "end",
                text=f"[x] {group}",
                values=(f"{filled:,}", f"{total:,}"),
                open=True,
            )
            self.param_tree_items[parent] = group_key
            for name, filled_count, total_count in params:
                key = (group, name)
                self.param_selection[key] = True
                child = self.param_tree.insert(
                    parent,
                    "end",
                    text=f"[x] {name}",
                    values=(f"{filled_count:,}", f"{total_count:,}"),
                )
                self.param_tree_items[child] = key
        self.select_default_excel_params()

    def _on_param_tree_click(self, event) -> None:
        item = self.param_tree.identify_row(event.y)
        if not item or item not in self.param_tree_items:
            return
        key = self.param_tree_items[item]
        group, name = key
        if name is None:
            new_value = not self.param_selection.get(key, False)
            self.param_selection[key] = new_value
            for child in self.param_tree.get_children(item):
                child_key = self.param_tree_items[child]
                self.param_selection[child_key] = new_value
        else:
            self.param_selection[key] = not self.param_selection.get(key, False)
            parent = self.param_tree.parent(item)
            self._sync_group_selection(parent)
        self.refresh_param_tree_labels()

    def _sync_group_selection(self, group_item: str) -> None:
        if not group_item:
            return
        group_key = self.param_tree_items[group_item]
        child_values = [
            self.param_selection.get(self.param_tree_items[child], False)
            for child in self.param_tree.get_children(group_item)
        ]
        self.param_selection[group_key] = bool(child_values) and all(child_values)

    def refresh_param_tree_labels(self) -> None:
        for item, key in self.param_tree_items.items():
            group, name = key
            if name is None:
                children = self.param_tree.get_children(item)
                child_values = [
                    self.param_selection.get(self.param_tree_items[child], False)
                    for child in children
                ]
                if child_values and all(child_values):
                    prefix = "[x]"
                elif any(child_values):
                    prefix = "[-]"
                else:
                    prefix = "[ ]"
                label = group
            else:
                prefix = "[x]" if self.param_selection.get(key, False) else "[ ]"
                label = name
            self.param_tree.item(item, text=f"{prefix} {label}")

    def set_all_excel_params(self, enabled: bool) -> None:
        if not self.param_tree_items:
            self.status_var.set("Сначала нажмите Scan parameters.")
            return
        for key in self.param_selection:
            self.param_selection[key] = enabled
        self.refresh_param_tree_labels()

    def select_default_excel_params(self) -> None:
        if not self.param_tree_items:
            self.status_var.set("Сначала нажмите Scan parameters.")
            return
        try:
            exporter = load_xlsx_exporter()
            defaults = {
                group: set(params)
                for group, params in exporter.PARAM_GROUPS
            }
        except Exception as exc:
            self.status_var.set(f"Не удалось загрузить IFC rules: {exc}")
            return
        for key in self.param_selection:
            group, name = key
            if name is None:
                self.param_selection[key] = group in defaults
            else:
                self.param_selection[key] = group in defaults and name in defaults[group]
        for item, key in self.param_tree_items.items():
            if key[1] is None:
                self._sync_group_selection(item)
        self.refresh_param_tree_labels()

    def selected_excel_param_groups(self) -> list[tuple[str, list[str]]]:
        selected: list[tuple[str, list[str]]] = []
        for group_item in self.param_tree.get_children(""):
            group, _name = self.param_tree_items[group_item]
            params = []
            for child in self.param_tree.get_children(group_item):
                child_group, param = self.param_tree_items[child]
                if param is not None and self.param_selection.get((child_group, param), False):
                    params.append(param)
            if params:
                selected.append((group, params))
        return selected

    def export_xlsx(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Pipeline is running", "Обработка уже выполняется.")
            return
        source = Path(self.source_var.get().strip())
        output = Path(self.xlsx_output_var.get().strip())
        if not source.exists():
            messagebox.showerror("Source IFC", "Укажите существующий IFC-файл.")
            return
        if not output.name:
            messagebox.showerror("Output XLSX", "Укажите путь для Excel-отчета.")
            return
        selected = self.selected_excel_param_groups()
        if not selected:
            messagebox.showerror("Excel parameters", "Выберите хотя бы один параметр для выгрузки.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Export")
        self.status_var.set("Выгрузка Excel-отчета...")
        self.worker = threading.Thread(
            target=self._export_xlsx_worker,
            args=(source, output, selected),
            daemon=True,
        )
        self.worker.start()

    def import_xlsx(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Pipeline is running", "Обработка уже выполняется.")
            return
        source = Path(self.source_var.get().strip())
        xlsx_path = Path(self.xlsx_input_var.get().strip())
        output = Path(self.output_var.get().strip())
        if not source.exists():
            messagebox.showerror("Source IFC", "Укажите существующий IFC-файл.")
            return
        if not xlsx_path.exists():
            messagebox.showerror("Input XLSX", "Укажите существующий XLSX-файл.")
            return
        if not output.name:
            messagebox.showerror("Output IFC", "Укажите путь для выходного IFC.")
            return
        if source.resolve() == output.resolve():
            messagebox.showerror("Output IFC", "Output должен отличаться от исходного файла.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Import")
        self.status_var.set("Импорт Excel в IFC...")
        self.worker = threading.Thread(
            target=self._import_xlsx_worker,
            args=(source, xlsx_path, output),
            daemon=True,
        )
        self.worker.start()

    def _export_xlsx_worker(
        self,
        source: Path,
        output: Path,
        selected: list[tuple[str, list[str]]],
    ) -> None:
        try:
            self.queue.put(("log", f"Excel export source: {source}\n"))
            self.queue.put(("log", f"Excel output: {output}\n"))
            self.queue.put(("log", "Selected parameters:\n"))
            for group, params in selected:
                self.queue.put(("log", f"  {group}: {len(params)}\n"))
            self.queue.put(("progress", (10.0, "Export")))
            exporter = load_xlsx_exporter()
            rows_count, columns_count = exporter.export_elements_to_xlsx(source, output, selected)
            self.queue.put(("log", f"Rows exported: {rows_count:,}\n"))
            self.queue.put(("log", f"Columns: {columns_count:,}\n"))
            self.queue.put(("log", f"Created: {output}\n"))
            self.queue.put(("progress", (100.0, "Done")))
            self.queue.put(("excel_done", f"Готово. Excel-отчет сохранен: {output.name}"))
        except Exception:
            self.queue.put(("log", "-- ERROR --\n"))
            self.queue.put(("log", traceback.format_exc() + "\n"))
            self.queue.put(("progress", (0.0, "Error")))
            self.queue.put(("error", "Ошибка выгрузки Excel. Подробности в отчете."))

    def _import_xlsx_worker(self, source: Path, xlsx_path: Path, output: Path) -> None:
        try:
            self.queue.put(("log", f"Excel import source IFC: {source}\n"))
            self.queue.put(("log", f"Excel import XLSX: {xlsx_path}\n"))
            self.queue.put(("log", f"Output IFC: {output}\n"))
            self.queue.put(("progress", (10.0, "Import")))
            importer = load_xlsx_importer()
            stats = importer.import_elements_from_xlsx(source, xlsx_path, output)
            for key, value in stats.items():
                self.queue.put(("log", f"{key}: {value}\n"))
            self.queue.put(("log", f"Created: {output}\n"))
            self.queue.put(("progress", (100.0, "Done")))
            self.queue.put(("excel_done", f"Готово. IFC обновлен: {output.name}"))
        except Exception as exc:
            self.queue.put(("log", "-- ERROR --\n"))
            self.queue.put(("log", traceback.format_exc() + "\n"))
            self.queue.put(("progress", (0.0, "Error")))
            self.queue.put(("error", f"Ошибка импорта Excel: {exc}"))

    def selected_script_path(self) -> Path | None:
        name = self.script_var.get().strip()
        for path in self.script_paths:
            if path.name == name:
                return path
        return None

    def selected_steps(self) -> list[tuple[str, str]]:
        return [
            (label, method)
            for label, method, _description in STEP_DEFS
            if self.step_vars[method].get()
            and str(self.step_checks[method].cget("state")) != DISABLED
        ]

    def refresh_scripts(self) -> None:
        current = self.script_var.get()
        self.script_paths = available_scripts()
        names = [p.name for p in self.script_paths]
        self.script_combo.configure(values=names)
        if current in names:
            self.script_var.set(current)
        elif names:
            self.script_var.set(names[0])
        else:
            self.script_var.set("")
        self.refresh_step_availability()

    def set_all_steps(self, enabled: bool) -> None:
        for method, var in self.step_vars.items():
            if str(self.step_checks[method].cget("state")) != DISABLED:
                var.set(enabled)

    def refresh_step_availability(self) -> None:
        script = self.selected_script_path()
        available: set[str] = set()
        error = ""
        if script is not None:
            try:
                processor_cls = load_processor_class(script)
                available = {
                    method for _label, method, _description in STEP_DEFS
                    if hasattr(processor_cls, method)
                }
            except Exception as exc:
                error = str(exc)

        for _label, method, _description in STEP_DEFS:
            state = NORMAL if method in available else DISABLED
            self.step_checks[method].configure(state=state)
            self.step_detail_buttons[method].configure(state=state)
            if state == DISABLED:
                self.step_vars[method].set(False)

        if error:
            self.status_var.set(f"Ошибка загрузки скрипта: {error}")
        elif script is None:
            self.status_var.set("Скрипты process_ifc*.py не найдены.")
        else:
            missing = len(STEP_DEFS) - len(available)
            suffix = f", недоступно шагов: {missing}" if missing else ""
            self.status_var.set(f"Скрипт: {script.name}{suffix}")

    def run(self) -> None:
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Pipeline is running", "Обработка уже выполняется.")
            return

        source = Path(self.source_var.get().strip())
        output = Path(self.output_var.get().strip())
        script = self.selected_script_path()
        steps = self.selected_steps()
        if not source.exists():
            messagebox.showerror("Source IFC", "Укажите существующий IFC-файл.")
            return
        if script is None or not script.exists():
            messagebox.showerror("Script", "Выберите существующий Python-скрипт.")
            return
        if not steps:
            messagebox.showerror("Functions", "Выберите хотя бы одну функцию.")
            return
        if source.resolve() == output.resolve():
            messagebox.showerror("Output IFC", "Output должен отличаться от исходного файла.")
            return

        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "0 / 0")
        self.status_var.set("Обработка выполняется...")
        self._set_status_color(COLORS["muted"])
        self.worker = threading.Thread(
            target=self._run_worker,
            args=(script, source, output, steps),
            daemon=True,
        )
        self.worker.start()

    def _run_worker(
        self,
        script: Path,
        source: Path,
        output: Path,
        steps: list[tuple[str, str]],
    ) -> None:
        report_lines: list[str] = []

        def log(line: str = "") -> None:
            report_lines.append(line)
            self.queue.put(("log", line + "\n"))

        def progress(value: float, step_text: str) -> None:
            self.queue.put(("progress", (value, step_text)))

        try:
            progress(0.0, "0 / 0")
            log(f"Script: {script}")
            log(f"Source: {source}")
            log(f"Output: {output}")
            log(f"Size: {source.stat().st_size / 1_048_576:.1f} MB")
            log("Enabled functions:")
            for label, method in steps:
                log(f"  {label}  ({method})")
            log("")

            t_total = time.perf_counter()
            processor_cls = load_processor_class(script)
            proc = processor_cls(source)
            log(f"Parsed entities: {len(proc.types):,}")
            log(f"Max STEP id: #{proc.max_id:,}")
            log("")
            progress(5.0, "Read")

            total_units = len(steps) + 3
            completed_units = 1

            for index, (label, method) in enumerate(steps, start=1):
                fn = getattr(proc, method, None)
                if fn is None:
                    raise RuntimeError(f"Selected script has no method: {method}")
                t = time.perf_counter()
                result = fn()
                dt = time.perf_counter() - t
                log(f"{label} [{dt:.1f}s]")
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
                progress(completed_units / total_units * 100.0, f"{index} / {len(steps)}")

            if hasattr(proc, "validate"):
                log("-- Validation --")
                for line in proc.validate():
                    log(f"  {line}")
                log("")
            else:
                log("-- Validation skipped: selected script has no validate() --")
                log("")
            completed_units += 1
            progress(completed_units / total_units * 100.0, "Validate")

            t = time.perf_counter()
            if hasattr(proc, "write"):
                proc.write(output)
            else:
                raise RuntimeError("Selected script has no write(output) method.")
            write_dt = time.perf_counter() - t
            total_dt = time.perf_counter() - t_total
            log(f"Written: {output}")
            log(f"Output size: {output.stat().st_size / 1_048_576:.1f} MB")
            log(f"Write time: {write_dt:.1f}s")
            log(f"Total time: {total_dt:.1f}s")

            report_path = output.with_suffix(".report.txt")
            report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
            log(f"Report saved: {report_path}")
            progress(100.0, "Done")
            self.queue.put(("done", "Готово. IFC и отчет сохранены."))
        except Exception:
            log("-- ERROR --")
            log(traceback.format_exc())
            progress(0.0, "Error")
            self.queue.put(("error", "Ошибка обработки. Подробности в отчете."))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, message = self.queue.get_nowait()
                if kind == "log":
                    self._append(str(message))
                elif kind == "progress":
                    value, step_text = message  # type: ignore[misc]
                    self._set_progress(float(value), str(step_text))
                elif kind == "excel_scan_done":
                    self._set_busy(False)
                    groups = message  # type: ignore[assignment]
                    self.populate_param_tree(groups)  # type: ignore[arg-type]
                    self.status_var.set("Параметры IFC отсканированы. Выберите Pset и параметры для Excel.")
                elif kind == "excel_done":
                    self._set_busy(False)
                    self.status_var.set(str(message))
                    self._set_progress(100.0, "Done")
                    self._set_status_color(COLORS["accent_green"])
                    messagebox.showinfo("CODEX-IFC", str(message))
                elif kind in {"done", "error"}:
                    self._set_busy(False)
                    self.status_var.set(str(message))
                    if kind == "done":
                        self._set_progress(100.0, "Done")
                        self._set_status_color(COLORS["accent_green"])
                        messagebox.showinfo("CODEX-IFC", str(message))
                    else:
                        self._set_status_color(COLORS["accent_red"])
                        messagebox.showerror("CODEX-IFC", str(message))
        except queue.Empty:
            pass
        self.root.after(150, self._poll_queue)

    def _set_status_color(self, color: str) -> None:
        if hasattr(self, "status_label"):
            try:
                self.status_label.configure(fg=color)
            except Exception:
                pass

    def _set_progress(self, value: float, step_text: str) -> None:
        self.progress_target = max(0.0, min(100.0, value))
        self.progress_var.set(f"{self.progress_target:.0f}%")
        self.step_var.set(step_text)
        self._draw_progress()

    def _animate_progress(self) -> None:
        delta = self.progress_target - self.progress_value
        if abs(delta) < 0.15:
            self.progress_value = self.progress_target
        else:
            self.progress_value += delta * 0.22
        self._draw_progress()
        self.root.after(30, self._animate_progress)

    def _draw_progress(self) -> None:
        canvas = self.progress_canvas
        width = max(canvas.winfo_width(), 1)
        height = max(canvas.winfo_height(), 1)
        fill_width = int(width * self.progress_value / 100.0)
        canvas.delete("all")
        canvas.create_rectangle(0, 0, width, height, fill="#f1f5f9", outline="")
        if fill_width > 0:
            canvas.create_rectangle(0, 0, fill_width, height, fill=COLORS["accent_green"], outline="")
        canvas.create_text(
            width // 2,
            height // 2,
            text=f"{self.progress_value:.0f}%",
            fill=COLORS["text_soft"],
            font=("Consolas", 9, "bold"),
        )

    def _append(self, text: str) -> None:
        self.log.configure(state=NORMAL)
        self.log.insert(END, text)
        self.log.see(END)
        self.log.configure(state=NORMAL)

    def clear_log(self) -> None:
        self.log.configure(state=NORMAL)
        self.log.delete("1.0", END)
        self.log.configure(state=NORMAL)


def main() -> None:
    root = Tk()
    try:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", background=COLORS["page_bg"], foreground=COLORS["text"])
        style.configure("TFrame", background=COLORS["page_bg"])
        style.configure("TLabel", background=COLORS["page_bg"], foreground=COLORS["text"])
        style.configure("TButton", padding=(12, 6), background=COLORS["panel_bg"], foreground="#475569")
        style.map("TButton", background=[("active", COLORS["button_hover"]), ("disabled", "#f8fafc")])
        style.configure(
            "TLabelframe",
            background=COLORS["panel_bg"],
            bordercolor=COLORS["border"],
            relief="flat",
        )
        style.configure(
            "TLabelframe.Label",
            background=COLORS["panel_bg"],
            foreground=COLORS["text"],
            font=("Segoe UI", 10, "bold"),
        )
        style.configure("TNotebook", background=COLORS["page_bg"], borderwidth=0)
        style.configure(
            "TNotebook.Tab",
            padding=(14, 8),
            background=COLORS["panel_bg"],
            foreground=COLORS["muted"],
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", COLORS["panel_bg"]), ("active", COLORS["button_hover"])],
            foreground=[("selected", COLORS["text"]), ("!selected", COLORS["muted"])],
        )
        style.configure(
            "Treeview",
            background=COLORS["panel_bg"],
            fieldbackground=COLORS["panel_bg"],
            foreground=COLORS["text"],
            rowheight=24,
            bordercolor=COLORS["border"],
            borderwidth=1,
        )
        style.configure(
            "Treeview.Heading",
            background=COLORS["panel_soft"],
            foreground=COLORS["muted"],
            font=("Segoe UI", 9, "bold"),
        )
    except Exception:
        pass
    IfcUi(root)
    root.mainloop()


if __name__ == "__main__":
    main()
