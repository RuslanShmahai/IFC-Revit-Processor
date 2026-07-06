from __future__ import annotations

import json
from pathlib import Path

from processing_report import (
    build_processing_report_payload,
    processing_report_paths,
    render_processing_report_markdown,
    write_processing_report_files,
)


def test_processing_report_paths() -> None:
    output_ifc = Path("output.ifc")

    report_json, report_md = processing_report_paths(output_ifc)

    assert report_json == Path("output.report.json")
    assert report_md == Path("output.report.md")


def test_build_processing_report_payload_contains_required_fields() -> None:
    source_path = Path("source.ifc")
    output_path = Path("output.ifc")
    payload = build_processing_report_payload(
        source_ifc=source_path,
        output_ifc=output_path,
        selected_script="process_ifc.py",
        enabled_steps=["remove_groups", "reassign_storeys"],
        step_stats={"remove_groups": {"removed_IFCGROUP": 2}},
        validation_messages=["OK validation"],
        errors=["WARN something"],
        total_seconds=12.5,
    )

    assert payload["source_ifc"] == str(source_path)
    assert payload["output_ifc"] == str(output_path)
    assert payload["selected_script"] == "process_ifc.py"
    assert payload["enabled_steps"] == ["remove_groups", "reassign_storeys"]
    assert payload["step_stats"] == {"remove_groups": {"removed_IFCGROUP": 2}}
    assert payload["validation_messages"] == ["OK validation"]
    assert payload["errors"] == ["WARN something"]
    assert payload["total_seconds"] == 12.5


def test_render_processing_report_markdown_contains_summary() -> None:
    payload = {
        "source_ifc": "source.ifc",
        "output_ifc": "output.ifc",
        "selected_script": "process_ifc.py",
        "enabled_steps": ["remove_groups"],
        "step_stats": {
            "remove_groups": {"removed_IFCGROUP": 2, "removed_IFCRELASSIGNSTOGROUP": 1}
        },
        "validation_messages": ["OK  IFCGROUP remaining: 0"],
        "errors": ["WARN  Something to review"],
        "total_seconds": 3.2,
    }

    markdown = render_processing_report_markdown(payload)

    assert "# Processing Report" in markdown
    assert "- Source IFC: source.ifc" in markdown
    assert "- Output IFC: output.ifc" in markdown
    assert "- Selected script: process_ifc.py" in markdown
    assert "- remove_groups" in markdown
    assert "removed_IFCGROUP: 2" in markdown
    assert "removed_IFCRELASSIGNSTOGROUP: 1" in markdown
    assert "OK  IFCGROUP remaining: 0" in markdown
    assert "WARN  Something to review" in markdown


def test_write_processing_report_files_creates_json_and_md(tmp_path: Path) -> None:
    output_ifc = tmp_path / "nested" / "model.ifc"
    payload = build_processing_report_payload(
        source_ifc=tmp_path / "source.ifc",
        output_ifc=output_ifc,
        selected_script="process_ifc.py",
        enabled_steps=["remove_groups"],
        step_stats={"remove_groups": {"removed_IFCGROUP": 1}},
        validation_messages=[],
        errors=[],
        total_seconds=1.25,
    )

    report_json, report_md = write_processing_report_files(output_ifc, payload)

    assert report_json == output_ifc.with_suffix(".report.json")
    assert report_md == output_ifc.with_suffix(".report.md")
    assert report_json.exists()
    assert report_md.exists()

    json_payload = json.loads(report_json.read_text(encoding="utf-8"))
    assert json_payload == payload
    markdown = report_md.read_text(encoding="utf-8")
    assert "Processing Report" in markdown
    assert "removed_IFCGROUP: 1" in markdown
