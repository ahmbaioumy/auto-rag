"""G9 fix 2f: the loopback forwarder's connect timeout limits ONLY connecting; a session lives as long as both sides want it.

No SQL needed: a local fake server stands behind the forwarder. connect_timeout is 0.3 s here; every wait below is a multiple of it.
"""

from __future__ import annotations

import socket
import threading
import time
import unittest

from autorag.engine.egress_guard import LoopbackForwarder

_CONNECT = 0.3


class _FakeServer:
    """One-connection fake upstream: `handler(conn)` runs in its own thread."""

    def __init__(self, handler) -> None:  # type: ignore[no-untyped-def]
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(2)
        self.port = int(self._sock.getsockname()[1])
        self._handler = handler
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn:
            self._handler(conn)

    def close(self) -> None:
        self._sock.close()
        self._thread.join(5)


def _echo(conn: socket.socket) -> None:
    conn.settimeout(15)
    try:
        while True:
            data = conn.recv(4096)
            if not data:
                return
            conn.sendall(data)
    except OSError:
        return


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            break
        buf += part
    return buf


class TestForwarderSession(unittest.TestCase):
    def _open(self, handler):  # type: ignore[no-untyped-def]
        server = _FakeServer(handler)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        self.addCleanup(forwarder.close)
        client = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        self.addCleanup(client.close)
        return forwarder, client

    def test_data_flow_longer_than_five_times_the_connect_timeout_is_not_cut(self) -> None:
        _forwarder, client = self._open(_echo)
        end = time.monotonic() + 6 * _CONNECT
        sent = 0
        while time.monotonic() < end:
            client.sendall(b"ping")
            self.assertEqual(_recv_exact(client, 4), b"ping")
            sent += 1
            time.sleep(0.1)
        self.assertGreater(sent, 10)
        client.sendall(b"last")  # still alive after more than five connect timeouts
        self.assertEqual(_recv_exact(client, 4), b"last")

    def test_silence_of_three_times_the_connect_timeout_then_data_still_works(self) -> None:
        _forwarder, client = self._open(_echo)
        client.sendall(b"one")
        self.assertEqual(_recv_exact(client, 3), b"one")
        time.sleep(3 * _CONNECT + 0.3)  # silent both ways
        client.sendall(b"two")
        self.assertEqual(_recv_exact(client, 3), b"two")

    def test_server_side_silence_longer_than_the_connect_timeout_then_reply(self) -> None:
        def slow_reply(conn: socket.socket) -> None:
            conn.settimeout(15)
            _recv_exact(conn, 3)
            time.sleep(3 * _CONNECT + 0.3)  # a slow query: the upstream socket must not time out reading
            conn.sendall(b"answer")
            time.sleep(0.2)

        _forwarder, client = self._open(slow_reply)
        client.sendall(b"qry")
        self.assertEqual(_recv_exact(client, 6), b"answer")

    def test_stop_during_silence_ends_the_session_within_a_second_and_leaves_no_thread(self) -> None:
        before = set(threading.enumerate())
        server = _FakeServer(_echo)
        self.addCleanup(server.close)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        client = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        self.addCleanup(client.close)
        client.sendall(b"hi")
        self.assertEqual(_recv_exact(client, 2), b"hi")
        time.sleep(2 * _CONNECT)  # silent session
        t0 = time.monotonic()
        forwarder.stop()
        client.settimeout(3)
        try:
            data = client.recv(10)
        except OSError:
            data = b""
        self.assertEqual(data, b"")  # ended: EOF or reset, never data
        self.assertLess(time.monotonic() - t0, 1.0)
        forwarder.close()
        server.close()
        deadline = time.monotonic() + 3.0
        while (set(threading.enumerate()) - before) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(set(threading.enumerate()) - before, set())  # no thread of ours left behind (others' threads do not count)

    def test_half_close_the_rest_of_the_answer_arrives_completely(self) -> None:
        answer = [b"a" * 100, b"b" * 100, b"c" * 100]

        def reply_after_eof(conn: socket.socket) -> None:
            conn.settimeout(15)
            got = b""
            while True:
                part = conn.recv(4096)
                if not part:
                    break
                got += part
            for piece in answer:  # the client already said it is done sending
                conn.sendall(piece)
                time.sleep(0.4)

        _forwarder, client = self._open(reply_after_eof)
        client.sendall(b"request")
        client.shutdown(socket.SHUT_WR)
        received = _recv_exact(client, 300)
        self.assertEqual(received, b"".join(answer))

    def test_threads_before_equal_threads_after_a_normal_session(self) -> None:
        before = set(threading.enumerate())
        server = _FakeServer(_echo)
        forwarder = LoopbackForwarder("127.0.0.1", server.port, connect_timeout_sec=_CONNECT)
        client = socket.create_connection((forwarder.listen_host, forwarder.listen_port), timeout=10)
        client.sendall(b"x")
        self.assertEqual(_recv_exact(client, 1), b"x")
        client.close()
        time.sleep(0.5)
        forwarder.close()
        server.close()
        deadline = time.monotonic() + 3.0
        while (set(threading.enumerate()) - before) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(set(threading.enumerate()) - before, set())  # no thread of ours left behind (others' threads do not count)


if __name__ == "__main__":
    unittest.main()
