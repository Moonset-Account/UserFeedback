"""Minimal loopback TCP replay server used by verify.py.

Protocol (line oriented, localhost only):

* client connects and sends ``START <offset>\\n``;
* the server streams ``wire[offset:]`` in bounded chunks and closes the
  connection when the replay is complete.

Each connection is served on a daemon thread and tracked; when the client
closes early (the "switch read end" case) the handler notices the broken
socket, cleans up, and the connection set shrinks again -- demonstrating that
the old connection and its input are released at handoff.
"""

from __future__ import annotations

import socket
import threading
from contextlib import contextmanager
from typing import Optional


class ReplayServer:
    def __init__(self, wire: bytes, host: str = "127.0.0.1", port: int = 0,
                 chunk_size: int = 64) -> None:
        self.wire = bytes(wire)
        self.host = host
        self.port = port
        self.chunk_size = chunk_size
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._conns: set[socket.socket] = set()
        self._conns_lock = threading.Lock()
        self.handler_threads: list[threading.Thread] = []

    @property
    def address(self) -> tuple[str, int]:
        assert self._sock is not None
        return self._sock.getsockname()

    @property
    def active_connections(self) -> int:
        with self._conns_lock:
            return len(self._conns)

    def start(self) -> "ReplayServer":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, self.port))
        sock.listen(8)
        sock.settimeout(0.2)
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept_loop, name="replay-accept", daemon=True)
        self._thread.start()
        return self

    def stop(self, join_timeout: float = 3.0) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(join_timeout)
        # Close any surviving client sockets and wait for handlers.
        with self._conns_lock:
            conns = list(self._conns)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass
        for t in list(self.handler_threads):
            t.join(join_timeout)

    def __enter__(self) -> "ReplayServer":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                return
            with self._conns_lock:
                self._conns.add(conn)
            t = threading.Thread(target=self._handle, args=(conn,), name="replay-conn", daemon=True)
            self.handler_threads.append(t)
            t.start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5.0)
            buf = b""
            while b"\n" not in buf:
                part = conn.recv(256)
                if not part:
                    return
                buf += part
            line = buf.split(b"\n", 1)[0].decode("ascii").strip()
            offset = 0
            if line.upper().startswith("START"):
                parts = line.split()
                if len(parts) == 2:
                    offset = int(parts[1])
            offset = max(0, min(offset, len(self.wire)))
            payload = self.wire[offset:]
            for i in range(0, len(payload), self.chunk_size):
                if self._stop.is_set():
                    return
                conn.sendall(payload[i : i + self.chunk_size])
        except (OSError, ConnectionError):
            # Client went away (e.g. handoff closed the old read end).
            pass
        finally:
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass
            with self._conns_lock:
                self._conns.discard(conn)


def read_exact(sock: socket.socket, size: int) -> bytes:
    """Read exactly ``size`` bytes unless EOF."""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        part = sock.recv(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def read_until_eof(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        part = sock.recv(65536)
        if not part:
            break
        chunks.append(part)
    return b"".join(chunks)


def connect_start(server: ReplayServer, offset: int = 0, timeout: float = 5.0) -> socket.socket:
    sock = socket.create_connection(server.address, timeout=timeout)
    sock.settimeout(timeout)
    sock.sendall(f"START {offset}\n".encode("ascii"))
    return sock


@contextmanager
def tcp_handoff_check(wire: bytes, handoff_k: int):
    """Context manager yielding ``(server, run_check)``-style helpers.

    Usage inside verify::

        with ReplayServer(wire).start() as srv:
            ...
    """
    server = ReplayServer(wire).start()
    try:
        yield server
    finally:
        server.stop()
