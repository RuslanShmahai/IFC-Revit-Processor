from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QProcess

from viewer_ipc import NativeViewerController, decode_message, encode_message


def test_viewer_ipc_roundtrip() -> None:
    message = {"type": "command", "id": 7, "command": "load_model", "payload": {"path": "demo.ifc"}}

    encoded = encode_message(message)

    decoded = decode_message(encoded.decode("utf-8").strip())
    assert decoded == message


def test_controller_queues_model_until_ready_and_flushes_once() -> None:
    class _FakeProcess:
        def state(self) -> QProcess.ProcessState:
            return QProcess.ProcessState.Running

        def write(self, data: bytes) -> int:
            self.written = getattr(self, "written", [])
            self.written.append(data)
            return len(data)

    controller = NativeViewerController()
    fake_process = _FakeProcess()
    controller.start = lambda: None  # type: ignore[method-assign]
    controller._process = fake_process  # type: ignore[method-assign]
    controller._ready = True

    controller.open_model(Path("first.ifc"))

    assert controller._pending_commands == [
        {
            "type": "command",
            "id": 1,
            "command": "load_model",
            "payload": {"path": "first.ifc"},
        }
    ]
    assert getattr(fake_process, "written", []) == []
    assert len(controller._pending_commands) == 1

    controller._flush_pending_commands()
    controller._flush_pending_commands()

    assert len(fake_process.written) == 1  # type: ignore[attr-defined]
    assert b'"command": "load_model"' in fake_process.written[0]  # type: ignore[index]


def test_controller_replaces_stale_pending_model_request() -> None:
    controller = NativeViewerController()
    controller.start = lambda: None  # type: ignore[method-assign]

    controller.open_model(Path("first.ifc"))
    controller.open_model(Path("second.ifc"))

    load_commands = [item for item in controller._pending_commands if item.get("command") == "load_model"]
    assert len(load_commands) == 1
    assert load_commands[0]["payload"] == {"path": "second.ifc"}


def test_controller_flushes_without_waiting_for_bytes_written() -> None:
    class _FakeProcess:
        def state(self) -> QProcess.ProcessState:
            return QProcess.ProcessState.Running

        def write(self, data: bytes) -> int:
            self.written = getattr(self, "written", [])
            self.written.append(data)
            return len(data)

        def waitForBytesWritten(self, _msec: int) -> bool:  # pragma: no cover - should never be called
            raise AssertionError("waitForBytesWritten should not be used on the hot path")

    controller = NativeViewerController()
    controller._process = _FakeProcess()  # type: ignore[method-assign]
    controller._ready = True
    controller.send_command("set_selection", {"ids": [1]})
    controller.send_command("set_selection", {"ids": [2]})

    controller._flush_pending_commands()

    assert len(controller._process.written) == 1  # type: ignore[attr-defined]
    assert b'"ids": [2]' in controller._process.written[0]  # type: ignore[index]


def test_controller_emits_latency_trace_on_response() -> None:
    class _FakeProcess:
        def state(self) -> QProcess.ProcessState:
            return QProcess.ProcessState.Running

        def readAllStandardOutput(self) -> bytes:
            return b'{"type":"response","id":1,"status":"ok"}\n'

    controller = NativeViewerController()
    controller._process = _FakeProcess()  # type: ignore[method-assign]
    controller._ready = True
    messages: list[dict[str, object]] = []
    controller.messageReceived.connect(messages.append)

    controller.send_command("set_selection", {"ids": [42]})
    controller._read_stdout()

    trace_messages = [msg for msg in messages if msg.get("type") == "log" and "[trace] set_selection#1 ok in" in str(msg.get("message"))]
    assert trace_messages, messages
