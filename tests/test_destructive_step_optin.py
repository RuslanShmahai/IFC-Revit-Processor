"""The destructive Trimble-cleanup step must stay a per-run, explicit opt-in:
unchecked by default, excluded from bulk select-all, honestly described, and
surfaced in the processing report when it did run."""

from __future__ import annotations

from process_ifc_ui import DESTRUCTIVE_STEPS, STEP_DEFS, step_default_enabled
from processing_report import render_processing_report_markdown


def test_destructive_step_is_registered_and_off_by_default() -> None:
    methods = [method for _label, method, _desc in STEP_DEFS]
    assert "hide_trimble_extra_groups" in methods
    assert "hide_trimble_extra_groups" in DESTRUCTIVE_STEPS
    assert step_default_enabled("hide_trimble_extra_groups") is False
    assert step_default_enabled("remove_groups") is True


def test_destructive_step_description_is_honest() -> None:
    desc = next(desc for _label, method, desc in STEP_DEFS if method == "hide_trimble_extra_groups")
    label = next(label for label, method, _desc in STEP_DEFS if method == "hide_trimble_extra_groups")
    assert "УДАЛЯЕТ" in desc.upper()
    assert "Destructive" in label
    for relation in ("IFCRELDEFINESBYTYPE", "IFCRELASSOCIATESMATERIAL", "IFCPRESENTATIONLAYERASSIGNMENT"):
        assert relation in desc


def test_report_highlights_destructive_changes_when_step_ran() -> None:
    payload = {
        "enabled_steps": ["remove_groups", "hide_trimble_extra_groups"],
        "step_stats": {
            "hide_trimble_extra_groups": {
                "type_relations_hidden": 12,
                "material_associations_hidden": 7,
                "presentation_layers_hidden": 3,
            }
        },
    }
    md = render_processing_report_markdown(payload)
    assert "## Destructive Changes" in md
    assert "БЕЗВОЗВРАТНО" in md
    assert "type_relations_hidden: 12" in md


def test_report_destructive_section_empty_when_step_skipped() -> None:
    md = render_processing_report_markdown({"enabled_steps": ["remove_groups"], "step_stats": {}})
    assert "## Destructive Changes" in md
    assert "деструктивные шаги не выполнялись" in md


def test_cli_gates_destructive_step_behind_flag() -> None:
    import inspect

    import process_ifc

    source = inspect.getsource(process_ifc.main)
    assert "destructive_trimble_cleanup" in source
    assert "SKIPPED" in source
