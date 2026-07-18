"""MainWindow mixin: script selection and processing-step checkboxes."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from process_ifc_ui import (
    DESTRUCTIVE_STEPS,
    STEP_DEFS,
    load_processor_class,
    step_default_enabled,
)
from qt_workers import available_scripts


class MainWindowStepsMixin:
    def _load_scripts(self) -> None:
        self.script_combo.blockSignals(True)
        self.script_combo.clear()
        self.script_paths = available_scripts()
        self.script_combo.addItems([p.name for p in self.script_paths])
        if self.script_paths:
            self.script_combo.setCurrentIndex(0)
        self.script_combo.blockSignals(False)
        self.refresh_step_availability()

    def selected_script_path(self) -> Path | None:
        idx = self.script_combo.currentIndex()
        if 0 <= idx < len(self.script_paths):
            return self.script_paths[idx]
        return None

    def _make_step_row(self, label: str, method: str, description: str) -> QWidget:
        row = QWidget()
        row.setObjectName("StepRow")
        self.step_rows[method] = row
        layout = QVBoxLayout(row)
        layout.setContentsMargins(12, 5, 12, 5)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        detail = QToolButton()
        detail.setProperty("disclosure", True)
        detail.setText("▸")
        detail.setFont(QFont("Segoe UI", 11, QFont.Bold))
        detail.setFixedSize(16, 16)
        detail.setAutoRaise(True)
        detail.setCursor(Qt.PointingHandCursor)
        detail.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.step_detail_buttons[method] = detail
        top.addWidget(detail)

        cb = QCheckBox()
        cb.setFixedWidth(20)
        self.step_checkboxes[method] = cb
        top.addWidget(cb)
        destructive = method in DESTRUCTIVE_STEPS
        name = QLabel(f"⚠ {label}" if destructive else label)
        if destructive:
            name.setStyleSheet("font-weight: 600; color: #b45309;")
        else:
            name.setStyleSheet("font-weight: 500;")
        name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.step_name_labels[method] = name
        top.addWidget(name, 1)
        if method in {"rename_spatial", "filter_pset_relations"}:
            row.setProperty("linkedSection", True)
        layout.addLayout(top)

        desc = QLabel(description)
        desc.setWordWrap(True)
        desc.setVisible(False)
        desc.setStyleSheet("color:#64748b; padding-left: 40px; font-size: 11px; line-height: 1.5;")
        self.step_detail_labels[method] = desc
        layout.addWidget(desc)

        default_enabled = step_default_enabled(method)
        self.selected_steps_state[method] = default_enabled
        cb.setChecked(default_enabled)

        def toggle_detail() -> None:
            visible = not desc.isVisible()
            desc.setVisible(visible)
            detail.setText("▾" if visible else "▸")

        detail.clicked.connect(toggle_detail)
        cb.toggled.connect(lambda _checked, m=method: self._sync_step_dependent_sections())
        return row

    def refresh_scripts(self) -> None:
        current = self.script_combo.currentText()
        self._load_scripts()
        idx = self.script_combo.findText(current)
        if idx >= 0:
            self.script_combo.setCurrentIndex(idx)

    def set_all_steps(self, enabled: bool) -> None:
        for method, cb in self.step_checkboxes.items():
            if not cb.isEnabled():
                continue
            # Bulk "select all" never turns a destructive step ON - deleting
            # IFC data requires an explicit individual opt-in. Bulk "clear all"
            # still unchecks it.
            if enabled and method in DESTRUCTIVE_STEPS:
                continue
            cb.setChecked(enabled)

    def refresh_step_availability(self) -> None:
        # rebuild the step list to keep logic simple and deterministic
        while self.steps_layout.count():
            item = self.steps_layout.takeAt(0)
            widget = item.widget()
            if widget is None:
                continue
            if widget in {self.spatial_section_card, self.visible_pset_section_card}:
                widget.setParent(None)
                continue
            widget.deleteLater()
        self.step_checkboxes.clear()
        self.step_detail_buttons.clear()
        self.step_detail_labels.clear()
        self.step_rows.clear()
        self.step_name_labels.clear()
        script = self.selected_script_path()
        source_selected = bool(self.source_edit.text().strip())
        self.step_method_available = set()
        error = ""
        if script is not None:
            try:
                processor_cls = load_processor_class(script)
                self.step_method_available = {method for _label, method, _desc in STEP_DEFS if hasattr(processor_cls, method)}
            except Exception as exc:
                error = str(exc)
        for label, method, desc in STEP_DEFS:
            row = self._make_step_row(label, method, desc)
            cb = self.step_checkboxes[method]
            enabled = source_selected and method in self.step_method_available
            row.setEnabled(enabled)
            cb.setEnabled(enabled)
            self._set_step_row_text_color(method, enabled)
            detail_button = self.step_detail_buttons.get(method)
            if detail_button is not None:
                detail_button.setEnabled(enabled)
            if not enabled:
                cb.setChecked(False)
            self.steps_layout.addWidget(row)
            if method == "rename_spatial":
                self.steps_layout.addWidget(self.spatial_section_card)
            elif method == "filter_pset_relations":
                self.steps_layout.addWidget(self.visible_pset_section_card)
        self.steps_layout.addStretch(1)
        self._set_steps_interactive(source_selected)
        self._sync_step_dependent_sections()
        if hasattr(self, "steps_hint_label") and self.steps_hint_label is not None:
            self.steps_hint_label.setVisible(not source_selected)
        if error:
            self.status_label.setText(f"Ошибка загрузки скрипта: {error}")
        elif script is None:
            self.status_label.setText("Скрипты process_ifc*.py не найдены.")
        else:
            missing = len(STEP_DEFS) - len(self.step_method_available)
            suffix = f", недоступно шагов: {missing}" if missing else ""
            self.status_label.setText(f"Скрипт: {script.name}{suffix}")

    def selected_steps(self) -> list[tuple[str, str]]:
        steps = []
        for label, method, _desc in STEP_DEFS:
            cb = self.step_checkboxes.get(method)
            if cb and cb.isChecked() and cb.isEnabled():
                steps.append((label, method))
        return steps

    def _step_is_enabled_and_checked(self, method: str) -> bool:
        cb = self.step_checkboxes.get(method)
        return bool(cb and cb.isEnabled() and cb.isChecked())

    def _set_steps_interactive(self, enabled: bool) -> None:
        if hasattr(self, "steps_all_button") and self.steps_all_button is not None:
            self.steps_all_button.setEnabled(enabled)
        if hasattr(self, "steps_none_button") and self.steps_none_button is not None:
            self.steps_none_button.setEnabled(enabled)
        if not enabled:
            self._set_section_active(self.spatial_section_card, self.spatial_section_note, False)
            self._set_section_active(self.visible_pset_section_card, self.visible_pset_section_note, False)

    def _set_step_row_text_color(self, method: str, enabled: bool) -> None:
        label = self.step_name_labels.get(method)
        if label is None:
            return
        color = "#0f172a" if enabled else "#94a3b8"
        label.setStyleSheet(f"font-weight: 500; color: {color};")
