from __future__ import annotations

from process_ifc_qt_app import format_native_snapshot_summary


def test_native_snapshot_summary_includes_cache_details() -> None:
    text = format_native_snapshot_summary(
        {
            "source": "C:/models/sample.ifc",
            "entity_count": 128,
            "element_count": 96,
            "cache_hit": True,
            "elapsed_ms": 42.7,
            "process_rss_mb": 128.4,
            "cache_bytes": 2_097_152,
        }
    )

    assert "Native viewer ready for C:/models/sample.ifc." in text
    assert "Snapshot nodes: 128, elements: 96." in text
    assert "(cache hit, 43 ms" in text
    assert "rss 128.4 MB" in text
    assert "cache 2.0 MB" in text
