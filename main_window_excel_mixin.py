"""MainWindow mixin: Excel Export/Import tab."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from process_ifc_ui import APP_NAME, OUTPUT_DIR, ROOT, XLSX_EXPORTER, load_xlsx_exporter
from qt_workers import ExcelExportWorker, ExcelImportWorker, ExcelScanWorker


class MainWindowExcelMixin:
    def _build_excel_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        xlsx_box = QGroupBox("Excel files")
        xlsx_layout = QGridLayout(xlsx_box)
        xlsx_layout.setContentsMargins(12, 14, 12, 12)
        xlsx_layout.setHorizontalSpacing(8)
        xlsx_layout.setVerticalSpacing(6)
        input_label = QLabel("Input XLSX")
        input_label.setFixedWidth(82)
        xlsx_layout.addWidget(input_label, 0, 0)
        xlsx_layout.addWidget(self._button("Browse", self.browse_xlsx_input), 0, 1)
        xlsx_layout.addWidget(self.xlsx_input_edit, 0, 2)
        output_label = QLabel("Output XLSX")
        output_label.setFixedWidth(82)
        xlsx_layout.addWidget(output_label, 1, 0)
        xlsx_layout.addWidget(self._button("Save As", self.browse_xlsx_output), 1, 1)
        xlsx_layout.addWidget(self.xlsx_output_edit, 1, 2)
        xlsx_layout.addWidget(QLabel(""), 2, 0)
        xlsx_layout.addWidget(self._button("Copy Output -> Input", self.copy_xlsx_output_to_input), 2, 1, 1, 2)
        xlsx_layout.setColumnStretch(2, 1)
        layout.addWidget(xlsx_box)

        row = QHBoxLayout()
        row.addWidget(self._button("Scan parameters", self.scan_excel_params))
        self.scan_params_button = row.itemAt(0).widget()
        self.export_button = self._button("Export XLSX", self.export_xlsx)
        row.addWidget(self.export_button)
        self.import_button = self._button("Import XLSX", self.import_xlsx)
        row.addWidget(self.import_button)
        row.addWidget(self._button("IFC rules only", self.select_default_excel_params))
        row.addWidget(self._button("All", lambda: self.set_all_excel_params(True)))
        row.addWidget(self._button("None", lambda: self.set_all_excel_params(False)))
        row.addStretch(1)
        layout.addLayout(row)

        self.param_tree = QTreeWidget()
        self.param_tree.setHeaderLabels(["Pset / Parameter", "Filled", "Total"])
        self.param_tree.setAlternatingRowColors(True)
        self.param_tree.setColumnWidth(0, 560)
        self.param_tree.setColumnWidth(1, 100)
        self.param_tree.setColumnWidth(2, 100)
        self.param_tree.itemClicked.connect(self._on_param_tree_item_clicked)
        layout.addWidget(self.param_tree, 1)
        self.excel_not_scanned_label = QLabel("Нажмите Scan parameters для загрузки списка pset и параметров из IFC-файла.")
        self.excel_not_scanned_label.setAlignment(Qt.AlignCenter)
        self.excel_not_scanned_label.setStyleSheet("color:#94a3b8; padding: 24px;")
        self.excel_not_scanned_label.setVisible(True)
        layout.addWidget(self.excel_not_scanned_label)
        return tab

    def browse_xlsx_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Куда сохранить Excel-отчет", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "Excel files (*.xlsx);;All files (*.*)")
        if path:
            self.xlsx_output_edit.setText(path)

    def browse_xlsx_input(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите XLSX для импорта", str(OUTPUT_DIR if OUTPUT_DIR.exists() else ROOT), "Excel files (*.xlsx);;All files (*.*)")
        if path:
            self.xlsx_input_edit.setText(path)

    def copy_xlsx_output_to_input(self) -> None:
        output = self.xlsx_output_edit.text().strip()
        if not output:
            self.status_label.setText("Сначала укажите Output XLSX.")
            return
        self.xlsx_input_edit.setText(output)
        self.status_label.setText("Input XLSX заполнен из Output XLSX.")

    def scan_excel_params(self) -> None:
        source = Path(self.source_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not XLSX_EXPORTER.exists():
            QMessageBox.critical(self, "Excel exporter", f"Не найден скрипт: {XLSX_EXPORTER}")
            return
        if not self.xlsx_output_edit.text().strip():
            OUTPUT_DIR.mkdir(exist_ok=True)
            default_xlsx = str(OUTPUT_DIR / f"{source.stem}_parameters.xlsx")
            self.xlsx_output_edit.setText(default_xlsx)
            if not self.xlsx_input_edit.text().strip():
                self.xlsx_input_edit.setText(default_xlsx)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Scan")
        self.status_label.setText("Сканирование Pset и параметров IFC...")
        self._run_worker(ExcelScanWorker(source), self._on_excel_scan_done, self._on_worker_failed)

    def _on_excel_scan_done(self, groups) -> None:
        self._populate_param_tree(groups)
        self._populate_visible_pset_tree(groups)
        self.excel_not_scanned_label.setVisible(False)
        self.status_label.setText("Pset и параметры IFC отсканированы. Выберите данные для Excel и видимость Pset в IFC.")
        self._set_busy(False)
        self._set_progress(100.0, "Scanned")
        self._sync_step_dependent_sections()

    def _populate_param_tree(self, groups: list[tuple[str, list[tuple[str, int, int]]]]) -> None:
        self.param_tree.clear()
        self.param_selection.clear()
        self.param_tree_items.clear()
        self.param_tree_group_items.clear()
        for group, params in groups:
            filled = sum(item[1] for item in params)
            total = sum(item[2] for item in params)
            group_item = QTreeWidgetItem([group, f"{filled:,}", f"{total:,}"])
            group_item.setCheckState(0, Qt.Checked)
            self.param_selection[(group, None)] = True
            self.param_tree.addTopLevelItem(group_item)
            self.param_tree_group_items[group] = group_item
            self.param_tree_items[id(group_item)] = (group, None)
            for name, filled_count, total_count in params:
                child = QTreeWidgetItem([name, f"{filled_count:,}", f"{total_count:,}"])
                child.setCheckState(0, Qt.Checked)
                group_item.addChild(child)
                self.param_selection[(group, name)] = True
                self.param_tree_items[id(child)] = (group, name)
        self.select_default_excel_params()
        self.param_tree.expandAll()

    def _on_param_tree_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        key = self.param_tree_items.get(id(item))
        if key is None:
            return
        group, name = key
        if name is None:
            new_state = item.checkState(0) != Qt.Checked
            item.setCheckState(0, Qt.Checked if new_state else Qt.Unchecked)
            self.param_selection[key] = new_state
            for i in range(item.childCount()):
                child = item.child(i)
                child_key = self.param_tree_items.get(id(child))
                if child_key is not None:
                    child.setCheckState(0, Qt.Checked if new_state else Qt.Unchecked)
                    self.param_selection[child_key] = new_state
        else:
            self.param_selection[key] = item.checkState(0) == Qt.Checked
            parent = item.parent()
            if parent is not None:
                child_states = [parent.child(i).checkState(0) == Qt.Checked for i in range(parent.childCount())]
                parent.setCheckState(0, Qt.Checked if all(child_states) else Qt.PartiallyChecked if any(child_states) else Qt.Unchecked)
                self.param_selection[self.param_tree_items[id(parent)]] = all(child_states)

    def set_all_excel_params(self, enabled: bool) -> None:
        for key in list(self.param_selection):
            self.param_selection[key] = enabled
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group_item.setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)
            for j in range(group_item.childCount()):
                group_item.child(j).setCheckState(0, Qt.Checked if enabled else Qt.Unchecked)

    def select_default_excel_params(self) -> None:
        if self.param_tree.topLevelItemCount() == 0:
            self.status_label.setText("Сначала нажмите Scan parameters.")
            return
        try:
            exporter = load_xlsx_exporter()
            defaults = {group: set(params) for group, params in exporter.PARAM_GROUPS}
        except Exception as exc:
            self.status_label.setText(f"Не удалось загрузить IFC rules: {exc}")
            return
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group = group_item.text(0)
            g_state = group in defaults
            group_item.setCheckState(0, Qt.Checked if g_state else Qt.Unchecked)
            self.param_selection[(group, None)] = g_state
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                name = child.text(0)
                c_state = g_state and name in defaults[group]
                child.setCheckState(0, Qt.Checked if c_state else Qt.Unchecked)
                self.param_selection[(group, name)] = c_state

    def selected_excel_param_groups(self) -> list[tuple[str, list[str]]]:
        selected: list[tuple[str, list[str]]] = []
        for i in range(self.param_tree.topLevelItemCount()):
            group_item = self.param_tree.topLevelItem(i)
            group = group_item.text(0)
            params = []
            for j in range(group_item.childCount()):
                child = group_item.child(j)
                if child.checkState(0) == Qt.Checked:
                    params.append(child.text(0))
            if params:
                selected.append((group, params))
        return selected

    def export_xlsx(self) -> None:
        source = Path(self.source_edit.text().strip())
        output = Path(self.xlsx_output_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not output.name:
            QMessageBox.critical(self, "Output XLSX", "Укажите путь для Excel-отчета.")
            return
        selected = self.selected_excel_param_groups()
        if not selected:
            QMessageBox.critical(self, "Excel parameters", "Выберите хотя бы один параметр для выгрузки.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Export")
        self.status_label.setText("Выгрузка Excel-отчета...")
        self._run_worker(ExcelExportWorker(source, output, selected), self._on_excel_export_done, self._on_worker_failed)

    def import_xlsx(self) -> None:
        source = Path(self.source_edit.text().strip())
        xlsx_path = Path(self.xlsx_input_edit.text().strip())
        output = Path(self.output_edit.text().strip())
        if not source.exists():
            QMessageBox.critical(self, "Source IFC", "Укажите существующий IFC-файл.")
            return
        if not xlsx_path.exists():
            QMessageBox.critical(self, "Excel import", "Укажите существующий XLSX-файл.")
            return
        if not output.name:
            QMessageBox.critical(self, "Output IFC", "Укажите путь для выходного IFC.")
            return
        if source.resolve() == output.resolve():
            QMessageBox.critical(self, "Output IFC", "Output должен отличаться от исходного файла.")
            return
        output.parent.mkdir(parents=True, exist_ok=True)
        self.clear_log()
        self._set_busy(True)
        self._set_progress(0.0, "Import")
        self.status_label.setText("Импорт значений из Excel...")
        self._run_worker(ExcelImportWorker(source, xlsx_path, output), self._on_excel_import_done, self._on_worker_failed)

    def _on_excel_export_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        QMessageBox.information(self, APP_NAME, message)

    def _on_excel_import_done(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_progress(100.0, "Done")
        self._set_busy(False)
        if self.viewer_panel is not None:
            self.viewer_panel.refresh_preview(force=True)
        QMessageBox.information(self, APP_NAME, message)
