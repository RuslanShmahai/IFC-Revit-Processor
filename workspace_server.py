"""Local HTTP file server used to serve workspace files to the embedded WebEngine viewer."""
from __future__ import annotations

import mimetypes
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from process_ifc_ui import ROOT


class WorkspaceFileServer:
    """Small local file server for WebEngine-based viewers."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str = ""

    def start(self) -> None:
        if self._server is not None:
            return

        root = self.root

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/__file__":
                    params = urllib.parse.parse_qs(parsed.query)
                    raw_path = params.get("path", [""])[0]
                    if not raw_path:
                        self.send_error(400, "Missing path")
                        return
                    try:
                        file_path = Path(raw_path).resolve()
                        file_path.relative_to(root)
                    except Exception:
                        self.send_error(403, "Forbidden")
                        return
                    if not file_path.is_file():
                        self.send_error(404, "Not Found")
                        return
                    mime, _ = mimetypes.guess_type(str(file_path))
                    self.send_response(200)
                    self.send_header("Content-Type", mime or "application/octet-stream")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    # One whole-file read + one write instead of a 1 MB Python
                    # loop: while geometry extraction saturates the process,
                    # every loop iteration is another chance to lose the GIL,
                    # and the per-iteration handoffs starved chunk downloads
                    # for tens of seconds (measured on the 370 MB model).
                    self.wfile.write(file_path.read_bytes())
                    return

                try:
                    file_path = (root / parsed.path.lstrip("/")).resolve()
                    file_path.relative_to(root)
                except Exception:
                    self.send_error(403, "Forbidden")
                    return
                if file_path.is_file():
                    mime, _ = mimetypes.guess_type(str(file_path))
                    self.send_response(200)
                    self.send_header("Content-Type", mime or "application/octet-stream")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    with file_path.open("rb") as fh:
                        self.wfile.write(fh.read())
                    return

                self.send_error(404, "Not Found")

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}/"
        thread = threading.Thread(target=self._server.serve_forever, name="WorkspaceFileServer", daemon=True)
        thread.start()
        self._thread = thread

    def stop(self) -> None:
        if self._server is None:
            return
        try:
            self._server.shutdown()
            self._server.server_close()
        finally:
            self._server = None
            self._thread = None
            self.base_url = ""

    def file_url(self, path: Path) -> str:
        self.start()
        safe_chars = ":/"
        return f"{self.base_url}__file__?path={urllib.parse.quote(str(path.resolve()), safe=safe_chars)}"


WORKSPACE_SERVER = WorkspaceFileServer(ROOT)
