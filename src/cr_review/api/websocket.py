"""Minimal WebSocket client using stdlib only.

Implements just enough of RFC 6455 to support tRPC WS communication:
text frames, ping/pong, and clean close.
"""

from __future__ import annotations

import base64
import contextlib
import logging
import os
import socket
import ssl
import struct
import urllib.parse

# RFC 6455 frame length thresholds
_LEN_7BIT_MAX = 125
_LEN_16BIT = 126
_LEN_64BIT = 127
_LEN_16BIT_MAX = 65535

log = logging.getLogger(__name__)

# WebSocket opcodes
_OP_CONT = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA


class WebSocketError(Exception):
    """WebSocket connection or protocol error."""


class WebSocket:
    """Minimal WebSocket client for tRPC communication.

    Only supports text frames (JSON messages), ping/pong, and close.
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._closed = False
        self._buffer = b""

    @classmethod
    def connect(
        cls,
        url: str,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> WebSocket:
        """Open a WebSocket connection via HTTP upgrade handshake."""
        parsed = urllib.parse.urlparse(url)
        use_ssl = parsed.scheme == "wss"
        host = parsed.hostname or ""
        port = parsed.port or (443 if use_ssl else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        # TCP connect
        raw_sock = socket.create_connection((host, port), timeout=timeout)
        sock: socket.socket = raw_sock
        if use_ssl:
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw_sock, server_hostname=host)

        sock.settimeout(timeout)

        # WebSocket upgrade handshake
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        headers = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
        )
        if extra_headers:
            for k, v in extra_headers.items():
                headers += f"{k}: {v}\r\n"
        headers += "\r\n"

        sock.sendall(headers.encode("utf-8"))

        # Read response
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                msg = "Connection closed during handshake"
                raise WebSocketError(msg)
            response += chunk

        status_line = response.split(b"\r\n")[0].decode("utf-8")
        if "101" not in status_line:
            msg = f"WebSocket handshake failed: {status_line}"
            raise WebSocketError(msg)

        log.debug("WebSocket connected to %s", url)
        ws = cls(sock)

        # If there's data after the headers, it's the first frame(s)
        header_end = response.index(b"\r\n\r\n") + 4
        ws._buffer = response[header_end:]

        return ws

    def send(self, text: str) -> None:
        """Send a text frame."""
        if self._closed:
            msg = "WebSocket is closed"
            raise WebSocketError(msg)
        data = text.encode("utf-8")
        self._send_frame(_OP_TEXT, data)

    def recv(self, timeout: float | None = None) -> str:
        """Receive the next text message.

        Handles ping/pong automatically. Returns the text content.
        Raises WebSocketError on close or error.
        """
        if timeout is not None:
            self._sock.settimeout(timeout)

        while True:
            opcode, payload = self._recv_frame()

            if opcode == _OP_TEXT:
                return payload.decode("utf-8")
            if opcode == _OP_PING:
                self._send_frame(_OP_PONG, payload)
                continue
            if opcode == _OP_PONG:
                continue
            if opcode == _OP_CLOSE:
                self._closed = True
                with contextlib.suppress(OSError):
                    self._send_frame(_OP_CLOSE, payload[:2] if payload else b"")
                msg = "WebSocket closed by server"
                raise WebSocketError(msg)
            if opcode == _OP_BINARY:
                # Treat binary as text for tRPC compatibility
                return payload.decode("utf-8", errors="replace")

    def close(self) -> None:
        """Send close frame and shut down."""
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(OSError):
            self._send_frame(_OP_CLOSE, struct.pack("!H", 1000))
        with contextlib.suppress(OSError):
            self._sock.shutdown(socket.SHUT_RDWR)
        self._sock.close()

    def _send_frame(self, opcode: int, data: bytes) -> None:
        """Send a masked WebSocket frame (clients must mask)."""
        frame = bytearray()
        frame.append(0x80 | opcode)  # FIN + opcode

        length = len(data)
        if length <= _LEN_7BIT_MAX:
            frame.append(0x80 | length)  # MASK bit set
        elif length <= _LEN_16BIT_MAX:
            frame.append(0x80 | _LEN_16BIT)
            frame.extend(struct.pack("!H", length))
        else:
            frame.append(0x80 | _LEN_64BIT)
            frame.extend(struct.pack("!Q", length))

        mask = os.urandom(4)
        frame.extend(mask)
        # Apply mask
        masked = bytearray(len(data))
        for i in range(len(data)):
            masked[i] = data[i] ^ mask[i % 4]
        frame.extend(masked)

        self._sock.sendall(bytes(frame))

    def _recv_frame(self) -> tuple[int, bytes]:
        """Receive and decode a WebSocket frame."""
        header = self._recv_exact(2)
        opcode = header[0] & 0x0F
        masked = bool(header[1] & 0x80)
        length = header[1] & 0x7F

        if length == _LEN_16BIT:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == _LEN_64BIT:
            length = struct.unpack("!Q", self._recv_exact(8))[0]

        if masked:
            mask = self._recv_exact(4)
            masked_data = bytearray(self._recv_exact(length))
            for i in range(length):
                masked_data[i] ^= mask[i % 4]
            return opcode, bytes(masked_data)

        return opcode, self._recv_exact(length)

    def _recv_exact(self, n: int) -> bytes:
        """Read exactly n bytes, using the internal buffer first."""
        data = b""
        if self._buffer:
            if len(self._buffer) >= n:
                data = self._buffer[:n]
                self._buffer = self._buffer[n:]
                return data
            data = self._buffer
            self._buffer = b""

        while len(data) < n:
            remaining = n - len(data)
            try:
                chunk = self._sock.recv(min(remaining, 65536))
            except TimeoutError as e:
                msg = "WebSocket receive timed out"
                raise WebSocketError(msg) from e
            if not chunk:
                msg = "WebSocket connection closed unexpectedly"
                raise WebSocketError(msg)
            data += chunk

        return data
