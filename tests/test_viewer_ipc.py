from __future__ import annotations

from viewer_ipc import decode_message, encode_message


def test_viewer_ipc_roundtrip() -> None:
    message = {"type": "command", "id": 7, "command": "load_model", "payload": {"path": "demo.ifc"}}

    encoded = encode_message(message)

    decoded = decode_message(encoded.decode("utf-8").strip())
    assert decoded == message
