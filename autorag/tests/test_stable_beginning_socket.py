"""A stopped advance reading closes its connection although no reply header has come: a real server on loopback holds them back.
(Without the engine tests' socket block, which would stop the stand-in server itself.)"""

from __future__ import annotations

import json
import socket
import threading
import unittest

from autorag.tests import test_stable_beginning as base


class TheServerIsTold(unittest.TestCase):
    setUp = base.ACancelNeverWaitsForTheServer.setUp
    runner = base.ACancelNeverWaitsForTheServer.runner
    ask_during_warm = base.ACancelNeverWaitsForTheServer.ask_during_warm

    def test_the_server_is_told_by_a_closed_connection(self) -> None:
        started, closed = threading.Event(), threading.Event()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        self.addCleanup(listener.close)
        body = json.dumps(base._REPLY).encode()

        def client(conn: socket.socket) -> None:
            with conn:
                data = b""
                while b"schema" not in data or not data.endswith(b"}"):
                    part = conn.recv(65536)
                    if not part:
                        return
                    data += part
                if b"query_form" in data:
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
                    return
                started.set()  # no header is sent
                conn.settimeout(25)
                try:
                    if not conn.recv(1):
                        closed.set()
                except ConnectionError:
                    closed.set()
                except TimeoutError:
                    pass

        def accept() -> None:
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                threading.Thread(target=client, args=(conn,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        form, took = self.ask_during_warm(self.runner(f"http://127.0.0.1:{listener.getsockname()[1]}"), started)
        self.assertEqual(form, {"operation": "sum"})
        self.assertLess(took, 6)
        self.assertTrue(closed.wait(5), "the server was never told to stop reading")


if __name__ == "__main__":
    unittest.main()
