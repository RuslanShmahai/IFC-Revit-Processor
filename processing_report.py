from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _as_string_path(value: object) -> str:
    return str(Path(value)) if not isinstance(value, Path) else str(value)


def processing_report_paths(output_ifc: Path) -> tuple[Path, Path]:
    return output_ifc.with_suffix(".report.json"), output_ifc.with_suffix(".report.md")


def build_processing_report_payload(
    *,
    source_ifc,
    output_ifc,
    selected_script,
    enabled_steps,
    step_stats,
    validation_messages=None,
    errors=None,
    total_seconds=None,
) -> dict[str, object]:
    return {
        "source_ifc": _as_string_path(source_ifc),
        "output_ifc": _as_string_path(output_ifc),
        "selected_script": selected_script,
        "enabled_steps": list(enabled_steps),
        "step_stats": dict(step_stats),
        "validation_messages": list(validation_messages or []),
        "errors": list(errors or []),
        "total_seconds": total_seconds,
    }


def render_processing_report_markdown(payload: dict[str, object]) -> str:
    lines: list[str] = [
        "# Processing Report",
        "",
        f"- Source IFC: {payload.get('source_ifc', '')}",
        f"- Output IFC: {payload.get('output_ifc', '')}",
        f"- Selected script: {payload.get('selected_script', '')}",
        f"- Total seconds: {payload.get('total_seconds', '')}",
        "",
        "## Enabled Steps",
    ]

    enabled_steps = payload.get("enabled_steps", [])
    if isinstance(enabled_steps, list) and enabled_steps:
        for step in enabled_steps:
            lines.append(f"- {step}")
    else:
        lines.append("- None")

    lines.extend(["", "## Step Stats"])
    step_stats = payload.get("step_stats", {})
    if isinstance(step_stats, dict) and step_stats:
        for step_name, stats in step_stats.items():
            lines.append(f"- {step_name}")
            if isinstance(stats, dict) and stats:
                for key, value in stats.items():
                    lines.append(f"  - {key}: {value}")
            else:
                lines.append(f"  - {stats}")
    else:
        lines.append("- None")

    lines.extend(["", "## Validation Messages"])
    validation_messages = payload.get("validation_messages", [])
    if isinstance(validation_messages, list) and validation_messages:
        for message in validation_messages:
            lines.append(f"- {message}")
    else:
        lines.append("- None")

    lines.extend(["", "## Errors"])
    errors = payload.get("errors", [])
    if isinstance(errors, list) and errors:
        for error in errors:
            lines.append(f"- {error}")
    else:
        lines.append("- None")

    return "\n".join(lines) + "\n"


def write_processing_report_files(output_ifc: Path, payload: dict[str, object]) -> tuple[Path, Path]:
    report_json, report_md = processing_report_paths(output_ifc)
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    report_md.write_text(
        render_processing_report_markdown(payload),
        encoding="utf-8",
    )
    return report_json, report_md
