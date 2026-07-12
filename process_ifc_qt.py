#!/usr/bin/env python3
"""Entry point that can launch either the host UI or the native viewer process."""
from __future__ import annotations

import sys

from native_viewer_app import main as native_viewer_main


def _filtered_args(flag: str) -> list[str]:
    return [arg for arg in sys.argv[1:] if arg != flag]


if "--native-viewer" in sys.argv:
    raise SystemExit(native_viewer_main(_filtered_args("--native-viewer")))

from process_ifc_qt_app import *  # noqa: F401,F403


if __name__ == "__main__":
    raise SystemExit(main())
