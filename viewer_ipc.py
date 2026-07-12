from __future__ import annotations

import json
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from process_ifc_ui import ROOT


def encode_message(message: dict[str, object]) -> bytes:
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


def decode_message(line: str) -> dict[str, object] | None:
    try:
        payload = json.loads(line)
    except Exception:
        return None
    if isinstance(payload, dict):
        return payload
    return None


class NativeViewerController(QObject):
    started = Signal()
    stopped = Signal()
    messageReceived = Signal(dict)
    statusChanged = Signal(str)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process = QProcess(self)
        self._stdout_buffer = ""
        self._request_id = 0
        self._stopping = False
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._process.started.connect(self.started.emit)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)

    def is_running(self) -> bool:
        return self._process.state() != QProcess.NotRunning

    def start(self) -> None:
        if self.is_running():
            return
        program, args = self._launch_command()
        self._process.setProgram(program)
        self._process.setArguments(args)
        self._configure_process_environment()
        self._process.start()

    def stop(self) -> None:
        if self._process.state() == QProcess.NotRunning:
            return
        self._stopping = True
        self._process.closeWriteChannel()
        self._process.terminate()
        if not self._process.waitForFinished(1500):
            self._process.kill()
            self._process.waitForFinished(1500)

    def load_model(self, path: Path, *, mode: str = "native-viewer") -> int:
        self.start()
        return self.send_command("load_model", {"path": str(path), "mode": mode})

    def request_snapshot(self, path: Path) -> int:
        self.start()
        return self.send_command("request_snapshot", {"path": str(path)})

    def set_selection(self, ids: list[int]) -> int:
        self.start()
        return self.send_command("set_selection", {"ids": list(ids)})

    def set_visibility(self, action: str, ids: list[int] | None = None) -> int:
        self.start()
        return self.send_command("set_visibility", {"action": action, "ids": list(ids or [])})

    def get_properties(self, entity_id: int) -> int:
        self.start()
        return self.send_command("get_properties", {"entity_id": int(entity_id)})

    def heartbeat(self) -> int:
        self.start()
        return self.send_command("heartbeat", {})

    def send_command(self, command: str, payload: dict[str, object]) -> int:
        if self._process.state() == QProcess.NotRunning:
            self.start()
        self._request_id += 1
        message = {
            "type": "command",
            "id": self._request_id,
            "command": command,
            "payload": payload,
        }
        self._process.write(encode_message(message))
        return self._request_id

    def _launch_command(self) -> tuple[str, list[str]]:
        if getattr(sys, "frozen", False):
            return sys.executable, ["--native-viewer", "--ipc"]
        launcher = ROOT / "process_ifc_qt.py"
        return sys.executable, [str(launcher), "--native-viewer", "--ipc"]

    def _configure_process_environment(self) -> None:
        env = self._process.processEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONIOENCODING", "utf-8")
        self._process.setProcessEnvironment(env)

    def _read_stdout(self) -> None:
        data = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if not data:
            return
        self._stdout_buffer += data
        while "\n" in self._stdout_buffer:
            line, self._stdout_buffer = self._stdout_buffer.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            message = decode_message(line)
            if message is None:
                self.messageReceived.emit({"type": "log", "message": line})
                continue
            self.messageReceived.emit(message)
            msg_type = str(message.get("type") or "")
            if msg_type == "status":
                status = str(message.get("status") or "")
                if status:
                    self.statusChanged.emit(status)
            elif msg_type == "event" and str(message.get("event") or "") == "status":
                status = str(message.get("status") or "")
                if status:
                    self.statusChanged.emit(status)

    def _read_stderr(self) -> None:
        data = bytes(self._process.readAllStandardError()).decode("utf-8", errors="replace")
        if data.strip():
            self.messageReceived.emit({"type": "stderr", "message": data})

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        was_stopping = self._stopping
        self._stopping = False
        if exit_status == QProcess.CrashExit and not was_stopping:
            self.failed.emit(f"Native viewer process crashed (exit code {exit_code}).")
            return
        try:
            self.stopped.emit()
        except RuntimeError:
            pass

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if self._stopping:
            return
        self.failed.emit(f"Unable to start native viewer process ({error}).")
