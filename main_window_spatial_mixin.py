"""MainWindow mixin: Project/Building/Site spatial rename overrides and templates."""
from __future__ import annotations

import json

from process_ifc_ui import SPATIAL_TEMPLATES_FILE


class MainWindowSpatialMixin:
    def _spatial_section_text(self) -> str:
        source_selected = bool(self.source_edit.text().strip())
        enabled = source_selected and self._step_is_enabled_and_checked("rename_spatial")
        template_count = len(self.spatial_templates)
        if not source_selected:
            return f"Select Source IFC to edit Project / Building / Site. Saved templates: {template_count}."
        if not enabled:
            return "Step 3/11 is off. The block stays visible, but the override fields are disabled."
        if template_count:
            return f"Step 3/11 is on. Load a template or edit overrides manually. Saved templates: {template_count}."
        return "Step 3/11 is on. Enter overrides manually or save the current values as a template."

    def _spatial_section_count_text(self) -> str:
        return f"Templates: {len(self.spatial_templates)}"

    def _load_spatial_templates(self) -> None:
        self.spatial_templates = {}
        if SPATIAL_TEMPLATES_FILE.exists():
            try:
                data = json.loads(SPATIAL_TEMPLATES_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    for name, payload in data.items():
                        if not isinstance(name, str) or not isinstance(payload, dict):
                            continue
                        self.spatial_templates[name] = {
                            "project": str(payload.get("project", "")).strip(),
                            "building": str(payload.get("building", "")).strip(),
                            "site": str(payload.get("site", "")).strip(),
                        }
            except Exception:
                self.spatial_templates = {}
        self._refresh_spatial_template_combo()
        self._sync_step_dependent_sections()

    def _refresh_spatial_template_combo(self, select_name: str | None = None) -> None:
        if not hasattr(self, "spatial_template_combo"):
            return
        self.spatial_template_combo.blockSignals(True)
        self.spatial_template_combo.clear()
        for name in sorted(self.spatial_templates):
            self.spatial_template_combo.addItem(name)
        if select_name is not None:
            idx = self.spatial_template_combo.findText(select_name)
            if idx >= 0:
                self.spatial_template_combo.setCurrentIndex(idx)
        self.spatial_template_combo.blockSignals(False)

    def _current_spatial_template_payload(self) -> dict[str, str]:
        return {
            "project": self.project_name_edit.text().strip(),
            "building": self.building_name_edit.text().strip(),
            "site": self.site_name_edit.text().strip(),
        }

    def _apply_spatial_template_payload(self, payload: dict[str, str]) -> None:
        self.project_name_edit.setText(payload.get("project", ""))
        self.building_name_edit.setText(payload.get("building", ""))
        self.site_name_edit.setText(payload.get("site", ""))

    def load_spatial_template(self) -> None:
        if self.spatial_template_combo.count() == 0:
            self.status_label.setText("Нет сохраненных шаблонов для Rename spatial elements.")
            return
        name = self.spatial_template_combo.currentText().strip()
        payload = self.spatial_templates.get(name)
        if payload is None:
            self.status_label.setText("Выберите шаблон для загрузки.")
            return
        self._apply_spatial_template_payload(payload)
        self.status_label.setText(f'Шаблон "{name}" загружен.')

    def save_spatial_template(self) -> None:
        name = self.spatial_template_name_edit.text().strip()
        if not name:
            self.status_label.setText("Укажите имя шаблона для сохранения.")
            return
        self.spatial_templates[name] = self._current_spatial_template_payload()
        try:
            SPATIAL_TEMPLATES_FILE.write_text(
                json.dumps(self.spatial_templates, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            self.status_label.setText(f"Не удалось сохранить шаблон: {exc}")
            return
        self._refresh_spatial_template_combo(select_name=name)
        self.status_label.setText(f'Шаблон "{name}" сохранен.')

    def delete_spatial_template(self) -> None:
        if self.spatial_template_combo.count() == 0:
            self.status_label.setText("Нет шаблонов для удаления.")
            return
        name = self.spatial_template_combo.currentText().strip()
        if name not in self.spatial_templates:
            self.status_label.setText("Выберите шаблон для удаления.")
            return
        del self.spatial_templates[name]
        try:
            SPATIAL_TEMPLATES_FILE.write_text(
                json.dumps(self.spatial_templates, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            self.status_label.setText(f"Не удалось обновить список шаблонов: {exc}")
            return
        self._refresh_spatial_template_combo()
        self.status_label.setText(f'Шаблон "{name}" удален.')

    def spatial_name_overrides(self) -> dict[str, str]:
        return {
            "project": self.project_name_edit.text().strip(),
            "building": self.building_name_edit.text().strip(),
            "site": self.site_name_edit.text().strip(),
        }
