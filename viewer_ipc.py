from __future__ import annotations

import json
import sys
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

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
    stateChanged = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._process = QProcess(self)
        self._stdout_buffer = ""
        self._request_id = 0
        self._stopping = False
        self._ready = False
        self._state = "stopped"
        self._pending_commands: list[dict[str, object]] = []
        self._stderr_tail: deque[str] = deque(maxlen=40)
        self._command_started_at: dict[int, tuple[str, float]] = {}
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.timeout.connect(self._flush_pending_commands)
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.setInterval(10_000)
        self._startup_timer.timeout.connect(self._on_startup_timeout)
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._process.started.connect(self.started.emit)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)

    def is_running(self) -> bool:
        return self._process.state() != QProcess.NotRunning

    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        self.stateChanged.emit(state)
        self.statusChanged.emit(state)

    def start(self) -> None:
        if self.is_running():
            return
        program, args = self._launch_command()
        self._process.setProgram(program)
        self._process.setArguments(args)
        self._configure_process_environment()
        self._ready = False
        self._set_state("starting")
        self._startup_timer.start()
        self._process.start()

    def stop(self) -> None:
        if self._process.state() == QProcess.NotRunning:
            return
        self._stopping = True
        self._startup_timer.stop()
        self._ready = False
        self._pending_commands.clear()
        self._process.closeWriteChannel()
        self._process.terminate()
        if not self._process.waitForFinished(1500):
            self._process.kill()
            self._process.waitForFinished(1500)

    def open_model(self, path: Path) -> int:
        self._pending_commands = [item for item in self._pending_commands if item.get("command") != "load_model"]
        self._set_state("starting" if not self.is_running() else "loading")
        return self.send_command("load_model", {"path": str(path)})

    def load_model(self, path: Path, *, mode: str = "native-viewer") -> int:
        del mode
        return self.open_model(path)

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
        self._command_started_at[self._request_id] = (command, time.perf_counter())
        if command == "set_selection":
            self._pending_commands = [item for item in self._pending_commands if item.get("command") != "set_selection"]
        if self._ready:
            self._pending_commands.append(message)
            if not self._flush_timer.isActive():
                self._flush_timer.start(0)
        else:
            self._pending_commands.append(message)
        return self._request_id

    def _write_message(self, message: dict[str, object]) -> None:
        if self._process.state() == QProcess.NotRunning:
            self._pending_commands.append(message)
            self.start()
            return
        written = self._process.write(encode_message(message))
        if written < 0:
            self._pending_commands.insert(0, message)
            self._fail(f"Unable to send {message.get('command', 'command')} to Native Viewer.")

    def _flush_pending_commands(self) -> None:
        if self._process.state() == QProcess.NotRunning or not self._ready:
            return
        pending, self._pending_commands = self._pending_commands, []
        for message in pending:
            self._write_message(message)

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
            if str(message.get("type") or "") == "response":
                request_id = message.get("id")
                if isinstance(request_id, int):
                    command_info = self._command_started_at.pop(request_id, None)
                    if command_info is not None:
                        command, started_at = command_info
                        elapsed_ms = (time.perf_counter() - started_at) * 1000.0
                        status = str(message.get("status") or "response")
                        self.messageReceived.emit(
                            {
                                "type": "log",
                                "message": f"[trace] {command}#{request_id} {status} in {elapsed_ms:.1f} ms",
                            }
                        )
            msg_type = str(message.get("type") or "")
            if msg_type == "status":
                status = str(message.get("status") or "")
                if status:
                    if status == "ready":
                        self._startup_timer.stop()
                        self._ready = True
                        self._set_state("ready")
                        self._flush_pending_commands()
                    else:
                        self.statusChanged.emit(status)
            elif msg_type == "event":
                event = str(message.get("event") or "")
                payload = message.get("payload")
                if event == "status":
                    status = str(message.get("status") or "")
                    if status:
                        self.statusChanged.emit(status)
                elif event == "load_status" and isinstance(payload, dict):
                    phase = str(payload.get("phase") or "loading")
                    if phase == "ready":
                        self._set_state("loaded")
                    elif phase == "error":
                        self._set_state("error")
                    else:
                        self._set_state("loading")
                elif event == "load_failed":
                    self._set_state("error")

    def _read_stderr(self) -> None:
        data = bytes(self._process.readAllStandardError()).decode("utf-8", errors="replace")
        if data.strip():
            self._stderr_tail.extend(line for line in data.splitlines() if line.strip())
            self.messageReceived.emit({"type": "stderr", "message": data})

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        was_stopping = self._stopping
        self._stopping = False
        self._startup_timer.stop()
        self._ready = False
        self._set_state("stopped")
        if exit_status == QProcess.CrashExit and not was_stopping:
            self._fail(f"Native viewer process crashed (exit code {exit_code}).")
            return
        try:
            self.stopped.emit()
        except RuntimeError:
            pass

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if self._stopping:
            return
        self._startup_timer.stop()
        self._ready = False
        self._fail(f"Unable to start native viewer process ({error}).")

    def _on_startup_timeout(self) -> None:
        if self._ready or self._stopping:
            return
        self._fail("Native Viewer did not report ready within 10 seconds.")
        self.stop()

    def _fail(self, message: str) -> None:
        self._set_state("error")
        if self._stderr_tail:
            message += "\n\nRecent diagnostics:\n" + "\n".join(self._stderr_tail)
        self.failed.emit(message)
        self._command_started_at.clear()
