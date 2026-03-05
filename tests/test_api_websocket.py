"""Tests for cr_review.api.websocket."""

import socket
import struct

import pytest

from cr_review.api.websocket import _OP_PONG, _OP_TEXT, WebSocket, WebSocketError


def _make_server_frame(opcode: int, data: bytes) -> bytes:
    """Build an unmasked server WebSocket frame."""
    frame = bytearray()
    frame.append(0x80 | opcode)
    length = len(data)
    if length < 126:
        frame.append(length)
    elif length < 65536:
        frame.append(126)
        frame.extend(struct.pack("!H", length))
    else:
        frame.append(127)
        frame.extend(struct.pack("!Q", length))
    frame.extend(data)
    return bytes(frame)


def _unmask_client_frame(frame_bytes: bytes) -> tuple[int, bytes]:
    """Parse and unmask a client-sent WebSocket frame."""
    opcode = frame_bytes[0] & 0x0F
    masked = bool(frame_bytes[1] & 0x80)
    length = frame_bytes[1] & 0x7F
    offset = 2

    if length == 126:
        length = struct.unpack("!H", frame_bytes[2:4])[0]
        offset = 4
    elif length == 127:
        length = struct.unpack("!Q", frame_bytes[2:10])[0]
        offset = 10

    if masked:
        mask = frame_bytes[offset : offset + 4]
        offset += 4
        payload = bytearray(frame_bytes[offset : offset + length])
        for i in range(length):
            payload[i] ^= mask[i % 4]
        return opcode, bytes(payload)

    return opcode, frame_bytes[offset : offset + length]


class TestWebSocketFraming:
    """Test send/recv frame logic using a socket pair."""

    def _make_ws_pair(self) -> tuple[WebSocket, socket.socket]:
        """Create a WebSocket and its paired raw socket for testing."""
        c, s = socket.socketpair()
        c.settimeout(5.0)
        s.settimeout(5.0)
        ws = WebSocket(c)
        ws._buffer = b""
        return ws, s

    def test_send_text(self) -> None:
        ws, server = self._make_ws_pair()
        try:
            ws.send("hello")
            raw = server.recv(4096)
            opcode, payload = _unmask_client_frame(raw)
            assert opcode == _OP_TEXT
            assert payload == b"hello"
        finally:
            ws.close()
            server.close()

    def test_recv_text(self) -> None:
        ws, server = self._make_ws_pair()
        try:
            frame = _make_server_frame(_OP_TEXT, b"world")
            server.sendall(frame)
            msg = ws.recv(timeout=5.0)
            assert msg == "world"
        finally:
            ws.close()
            server.close()

    def test_recv_auto_pong_on_ping(self) -> None:
        ws, server = self._make_ws_pair()
        try:
            # Send ping then text
            ping = _make_server_frame(0x9, b"")  # PING
            text = _make_server_frame(_OP_TEXT, b"after-ping")
            server.sendall(ping + text)

            msg = ws.recv(timeout=5.0)
            assert msg == "after-ping"

            # Verify pong was sent back
            pong_raw = server.recv(4096)
            opcode, _ = _unmask_client_frame(pong_raw)
            assert opcode == _OP_PONG
        finally:
            ws.close()
            server.close()

    def test_recv_close_raises(self) -> None:
        ws, server = self._make_ws_pair()
        try:
            close = _make_server_frame(0x8, struct.pack("!H", 1000))
            server.sendall(close)
            with pytest.raises(WebSocketError, match="closed by server"):
                ws.recv(timeout=5.0)
        finally:
            ws.close()
            server.close()

    def test_send_on_closed_raises(self) -> None:
        ws, server = self._make_ws_pair()
        ws.close()
        server.close()
        with pytest.raises(WebSocketError, match="closed"):
            ws.send("test")
