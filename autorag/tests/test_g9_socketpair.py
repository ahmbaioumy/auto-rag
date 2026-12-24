"""WO-EGRESS-1: the web server's own self-pipe (socket.socketpair) and its browser connections pass the egress guard and the
watchdog; everything else stays refused. Real sockets; the "browser" is a process outside the watched process tree."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import psutil

from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError, EgressGuard, OwnConnections, scan_pid_tree_once

_WAIT_S = 60.0  # a cap only against a hung test
_LOOP = "127.0.0.1"

# Started by a parent that exits at once: it is then no descendant of the watched process, like a real browser.
_BROWSER = """
import socket, sys, time, pathlib
port, work = int(sys.argv[1]), pathlib.Path(sys.argv[2])
def wait(name):
    end = time.monotonic() + 60
    while not (work / name).exists() and time.monotonic() < end:
        time.sleep(0.02)
wait("go")
with socket.create_connection(("127.0.0.1", port), timeout=60) as s:
    s.sendall(b"GET / HTTP/1.1\\r\\nHost: 127.0.0.1\\r\\nConnection: keep-alive\\r\\n\\r\\n")
    data = b""
    while b"pong" not in data:
        part = s.recv(4096)
        if not part:
            break
        data += part
    (work / "reply.tmp").write_bytes(data)
    (work / "reply.tmp").replace(work / "reply")
    wait("release")  # the connection stays open while the watchdog runs
"""
_LAUNCHER = "import subprocess, sys; subprocess.Popen([sys.executable, '-I', '-B', '-c', *sys.argv[1:]], " \
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((_LOOP, 0))
        return int(s.getsockname()[1])


def _start_browser(port: int, work: Path) -> None:
    subprocess.run([sys.executable, "-I", "-B", "-c", _LAUNCHER, _BROWSER, str(port), str(work)], check=True, timeout=_WAIT_S)
    (work / "go").write_text("go")


def _wait(condition) -> None:
    end = time.monotonic() + _WAIT_S
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("condition not reached")
        time.sleep(0.02)


class _GuardCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        svc = ConfigService()
        self.guard = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=self.work / "audit.sqlite",
                                             last_block_path=self.work / "block.json")

    @contextlib.contextmanager
    def as_app(self, *, watchdog: bool = True):
        """Guard first, then watchdog, as app_main.run starts them."""
        with self.guard.socket_guard.intercept_sockets():
            if watchdog:
                self.guard.start_watchdog()
            try:
                yield
            finally:
                if watchdog:
                    self.guard.stop_watchdog()

    def polls(self) -> int:
        return int(self.guard._watchdog_stats["polls_completed"])  # noqa: SLF001

    def rounds(self, more: int = 5) -> None:
        start = self.polls()
        _wait(lambda: self.polls() >= start + more or not self.guard.is_healthy())

    def assert_running(self) -> None:
        self.assertIsNone(self.guard.last_block)
        self.assertEqual(self.guard.state, "RUNNING")
        self.assertTrue(self.guard.is_healthy())
        self.assertFalse((self.work / "block.json").exists())


class TestServerUnderGuard(_GuardCase):
    def test_asyncio_server_answers_a_browser_and_stays_up(self) -> None:
        port = _free_port()
        self.guard.allow_inbound_port(port)

        async def main() -> bytes:
            async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                await reader.readuntil(b"\r\n\r\n")
                body = await asyncio.get_running_loop().run_in_executor(None, lambda: b"pong")  # thread pool
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n" + body)
                await writer.drain()
                await reader.read()  # until the browser closes
                writer.close()

            server = await asyncio.start_server(handle, _LOOP, port)
            async with server:
                await asyncio.to_thread(_start_browser, port, self.work)
                await asyncio.to_thread(_wait, (self.work / "reply").exists)
                await asyncio.to_thread(self.rounds)
                (self.work / "release").write_text("x")
                await asyncio.to_thread(self.rounds)
            return (self.work / "reply").read_bytes()

        with self.as_app():
            reply = asyncio.run(main())
            self.rounds()  # after the loop closed its self-pipe
            self.assert_running()
        self.assertIn(b"200 OK", reply)
        self.assertIn(b"pong", reply)

    @unittest.skipUnless(importlib.util.find_spec("uvicorn"), "uvicorn is not installed on this machine")
    def test_real_uvicorn_answers_a_browser_and_stays_up(self) -> None:
        import uvicorn

        port = _free_port()
        self.guard.allow_inbound_port(port)

        async def app(scope, receive, send) -> None:
            if scope["type"] == "lifespan":
                while True:
                    message = await receive()
                    await send({"type": message["type"] + ".complete"})
                    if message["type"] == "lifespan.shutdown":
                        return
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"4")]})
            await send({"type": "http.response.body", "body": b"pong"})

        server = uvicorn.Server(uvicorn.Config(app, host=_LOOP, port=port, access_log=False))  # as ui.server.serve
        failures: list[BaseException] = []

        def drive() -> None:
            try:
                _wait(lambda: server.started)
                _start_browser(port, self.work)
                _wait((self.work / "reply").exists)
                self.rounds()
                (self.work / "release").write_text("x")
                self.rounds()
            except BaseException as exc:  # noqa: BLE001 - reported by the test thread
                failures.append(exc)
            finally:
                server.should_exit = True

        with self.as_app():
            driver = threading.Thread(target=drive, daemon=True)
            driver.start()
            server.run()
            driver.join(_WAIT_S)
            self.rounds()
            self.assert_running()
        self.assertEqual(failures, [])
        self.assertIn(b"pong", (self.work / "reply").read_bytes())


class TestCounter(_GuardCase):
    def _trap(self) -> tuple[socket.socket, tuple[str, int]]:
        trap = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(trap.close)
        trap.bind((_LOOP, 0))
        trap.listen(8)
        return trap, trap.getsockname()

    def _refused(self, address: tuple[str, int], method: str = "connect") -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            with self.assertRaises(EgressBlockedError):
                getattr(s, method)(address)

    def _audit_text(self) -> str:
        return (self.work / "block.json").read_text(encoding="utf-8")

    def test_pair_works_and_opens_nothing_else(self) -> None:
        _trap, trap_address = self._trap()
        original = socket.socketpair
        with self.as_app(watchdog=False):
            left, right = socket.socketpair()
            with left, right:
                left.sendall(b"x")
                self.assertEqual(right.recv(1), b"x")
                self.assertIsNone(self.guard.scan_own_pid_once())
                pair_address = left.getsockname()  # the listener's address, closed again
            self._refused(pair_address)
            self._refused(trap_address)
            self._refused(trap_address, "connect_ex")
            self.assertIn(str(trap_address[1]), self._audit_text())
            self._refused(("203.0.113.9", 443))
            with self.assertRaises(EgressBlockedError):
                socket.getaddrinfo("example.invalid", 443)
            with self.assertRaises(EgressBlockedError):
                socket.socketpair(socket.AF_INET6)
            self.assertEqual(self.guard.socket_guard.allowlist, set())
        self.assertIs(socket.socketpair, original)

    def test_nothing_is_open_during_the_call_or_after_an_exception(self) -> None:
        _trap, trap_address = self._trap()
        real_accept = socket.socket.accept
        refused: list[str] = []

        def try_connect(address: tuple[str, int], label: str) -> None:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.connect(address)
                except EgressBlockedError:
                    refused.append(label)

        def accept_with_attempts(listener: socket.socket):
            inside = listener.getsockname()
            for target, name in ((inside, "pair-address"), (trap_address, "trap")):
                other = threading.Thread(target=try_connect, args=(target, "thread-" + name))
                other.start()
                other.join(_WAIT_S)
                try_connect(target, "same-" + name)
            return real_accept(listener)

        def accept_fails(listener: socket.socket):
            raise OSError("boom")

        with self.as_app(watchdog=False):
            with mock.patch.object(socket.socket, "accept", accept_with_attempts):
                left, right = socket.socketpair()
                left.close()
                right.close()
            self.assertEqual(refused, ["thread-pair-address", "same-pair-address", "thread-trap", "same-trap"])
            with mock.patch.object(socket.socket, "accept", accept_fails):
                with self.assertRaises(OSError):
                    socket.socketpair()
            self.assertFalse(self.guard.socket_guard.own.lock.locked())
            self._refused(trap_address)
            self._refused(trap_address, "connect_ex")

    def test_foreign_process_on_loopback_is_still_a_violation(self) -> None:
        port = _free_port()
        self.guard.allow_inbound_port(port)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as web:
            web.bind((_LOOP, port))
            web.listen(1)
            # A CHILD of the app (watched, unlike the browser) connecting on loopback, even to the web port.
            child = subprocess.Popen(
                [sys.executable, "-I", "-B", "-c",
                 f"import socket, time; s = socket.create_connection(('{_LOOP}', {port}), 30); time.sleep(60)"])
            self.addCleanup(child.wait, _WAIT_S)
            self.addCleanup(child.kill)
            with self.as_app():
                _wait(lambda: self.guard.state == "EGRESS_HALTED")
                self.assertEqual(self.guard.last_block["remote_port"], port)
                self.assertIn(str(port), self._audit_text())


class TestWatchdogRule(unittest.TestCase):
    """The rule itself, on fixed connection tables (the states cannot be produced on demand with real sockets)."""

    A, B, WEB, BROWSER = (_LOOP, 50001), (_LOOP, 50002), (_LOOP, 8765), (_LOOP, 50100)

    def setUp(self) -> None:
        self.own = OwnConnections()
        pid = os.getpid()
        self.own.pair_ends.update({(pid, self.A, self.B), (pid, self.B, self.A)})

    def _conn(self, local, remote, status=psutil.CONN_ESTABLISHED):
        def address(value):
            return mock.Mock(ip=value[0], port=value[1]) if value else ()

        return mock.Mock(laddr=address(local), raddr=address(remote), status=status, type=socket.SOCK_STREAM)

    def _scan(self, *conns, inbound: set[int] | None = None):
        proc = mock.Mock(pid=os.getpid())
        proc.children.return_value = []
        proc.net_connections.return_value = list(conns)
        return scan_pid_tree_once(root_pid=os.getpid(), allowlisted_ports=set(), audit_db_path=None, last_block_path=None,
                                  process_factory=lambda _pid: proc, own=self.own, inbound_ports=inbound)

    def test_both_ends_of_an_own_pair(self) -> None:
        self.assertIsNone(self._scan(self._conn(self.A, self.B), self._conn(self.B, self.A)))

    def test_one_open_end_alone_is_a_violation(self) -> None:
        self.assertIsNotNone(self._scan(self._conn(self.A, self.B)))

    def test_closing_end_of_an_own_pair_is_no_alarm_until_it_is_gone(self) -> None:
        for status in (psutil.CONN_CLOSE_WAIT, psutil.CONN_FIN_WAIT2):
            self.assertIsNone(self._scan(self._conn(self.A, self.B, status)))
        self.assertIsNone(self._scan())
        self.assertEqual(self.own.pair_ends, set())
        self.assertIsNotNone(self._scan(self._conn(self.A, self.B, psutil.CONN_CLOSE_WAIT)))

    def test_pair_not_made_by_the_guard_is_a_violation_also_when_closing(self) -> None:
        other = (_LOOP, 3128)
        self.assertIsNotNone(self._scan(self._conn(self.A, other), self._conn(other, self.A)))
        self.assertIsNotNone(self._scan(self._conn(self.A, other, psutil.CONN_CLOSE_WAIT)))

    def test_ends_of_another_process_do_not_count(self) -> None:
        self.own.pair_ends = {(os.getpid() + 1, self.A, self.B), (os.getpid() + 1, self.B, self.A)}
        self.assertIsNotNone(self._scan(self._conn(self.A, self.B), self._conn(self.B, self.A)))

    def test_web_port_clients(self) -> None:
        listen = self._conn(self.WEB, None, psutil.CONN_LISTEN)
        client = self._conn(self.WEB, self.BROWSER)
        self.assertIsNotNone(self._scan(listen, client))  # port not registered
        self.assertIsNotNone(self._scan(client, inbound={8765}))  # registered, but this process does not listen
        outside = self._conn(self.WEB, ("203.0.113.9", 443))
        self.assertIsNotNone(self._scan(listen, outside, inbound={8765}))
        self.assertIsNotNone(self._scan(listen, self._conn(self.BROWSER, self.WEB), inbound={8765}))  # we connect to it
        self.assertIsNone(self._scan(listen, client, inbound={8765}))
        self.assertIsNone(self._scan(client, inbound={8765}))  # shutdown: listener closed first, client still served
        self.assertIsNone(self._scan(inbound={8765}))
        self.assertEqual(self.own.accepted, set())

    def test_inbound_port_gives_no_connect_permission(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            guard = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=Path(tmp) / "a.sqlite",
                                            last_block_path=Path(tmp) / "b.json")
            guard.allow_inbound_port(8765)
            with guard.socket_guard.intercept_sockets(), socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                with self.assertRaises(EgressBlockedError):
                    s.connect(self.WEB)


if __name__ == "__main__":
    unittest.main()
