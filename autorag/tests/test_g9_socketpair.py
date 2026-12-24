"""WO-EGRESS-1/2: the web server's own self-pipe (socket.socketpair) and the connections it really accepted pass the egress
guard and the watchdog; everything else stays refused. Real sockets on loopback only; the "browser" is a process outside
the watched process tree. Outside addresses appear only as refused arguments and in fixed connection tables."""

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
from autorag.engine.egress_guard import (EgressBlockedError, EgressGuard, OwnConnections, OwnEnd, WatchdogFailureError,
                                          scan_pid_tree_once)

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
        listener = self.guard.open_web_listener(0)
        port = listener.getsockname()[1]
        self.guard.socket_guard.own.pending_max_s = 2.0  # so only the accept record can keep the connection allowed

        async def main() -> bytes:
            close_now, closed = asyncio.Event(), asyncio.Event()

            async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                await reader.readuntil(b"\r\n\r\n")
                body = await asyncio.get_running_loop().run_in_executor(None, lambda: b"pong")  # thread pool
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\n" + body)
                await writer.drain()
                await close_now.wait()
                writer.close()  # the server closes first: its end stays in FIN_WAIT while the browser holds on
                closed.set()

            server = await asyncio.start_server(handle, sock=listener)
            async with server:
                await asyncio.to_thread(_start_browser, port, self.work)
                await asyncio.to_thread(_wait, (self.work / "reply").exists)
                await asyncio.sleep(2.5)  # past the time an unaccepted client is tolerated
                await asyncio.to_thread(self.rounds)  # accepted and open
                close_now.set()
                await closed.wait()
                await asyncio.to_thread(self.rounds)  # closed by us, browser still connected
                self.assertTrue(self.guard.is_healthy(), self.guard.last_block)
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

        listener = self.guard.open_web_listener(0)
        port = listener.getsockname()[1]
        self.guard.socket_guard.own.pending_max_s = 2.0  # so only the accept record can keep the connection allowed

        async def app(scope, receive, send) -> None:
            if scope["type"] == "lifespan":
                while True:
                    message = await receive()
                    await send({"type": message["type"] + ".complete"})
                    if message["type"] == "lifespan.shutdown":
                        return
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"4")]})
            await send({"type": "http.response.body", "body": b"pong"})

        server = uvicorn.Server(uvicorn.Config(app, host=_LOOP, port=port, access_log=False))
        failures: list[BaseException] = []

        def drive() -> None:
            try:
                _wait(lambda: server.started)
                _start_browser(port, self.work)
                _wait((self.work / "reply").exists)
                time.sleep(2.5)  # past the time an unaccepted client is tolerated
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
            server.run(sockets=[listener])  # as ui.server.serve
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

    def _web(self) -> tuple[socket.socket, int]:
        listener = self.guard.open_web_listener(0)
        self.addCleanup(listener.close)
        listener.listen(8)
        return listener, listener.getsockname()[1]

    def _child(self, code: str) -> None:
        child = subprocess.Popen([sys.executable, "-I", "-B", "-c", code + "; time.sleep(60)"])
        self.addCleanup(child.wait, _WAIT_S)
        self.addCleanup(child.kill)

    def _halts(self) -> None:
        with self.as_app():
            _wait(lambda: self.guard.state == "EGRESS_HALTED")

    def test_child_connecting_to_the_web_port_is_a_violation(self) -> None:
        _listener, port = self._web()
        # A CHILD of the app (watched, unlike the browser) connecting on loopback, even to the web port.
        self._child(f"import socket, time; s = socket.create_connection(('{_LOOP}', {port}), 30)")
        self._halts()
        self.assertEqual(self.guard.last_block["remote_port"], port)
        self.assertNotEqual(self.guard.last_block["pid"], os.getpid())
        self.assertIn(str(port), self._audit_text())

    def test_child_with_its_own_listener_gets_nothing(self) -> None:
        self._web()
        self._child("import socket, time; l = socket.socket(); l.bind(('127.0.0.1', 0)); l.listen(); "
                    "c = socket.create_connection(l.getsockname(), 30); a = l.accept()")
        self._halts()
        self.assertNotEqual(self.guard.last_block["pid"], os.getpid())

    def test_web_port_cannot_be_the_source_of_an_outgoing_connection(self) -> None:
        _listener, port = self._web()
        for reuse in (False, True):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if reuse:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                with self.assertRaises(OSError):
                    s.bind((_LOOP, port))

    def test_a_loopback_client_that_is_never_accepted_becomes_a_violation(self) -> None:
        _listener, port = self._web()
        self.guard.socket_guard.own.pending_max_s = 1.0
        _start_browser(port, self.work)
        self.addCleanup((self.work / "release").write_text, "x")
        _wait(lambda: any(c.raddr and c.status == psutil.CONN_ESTABLISHED for c in psutil.Process().net_connections("tcp")))
        self.assertIsNone(self.guard.scan_own_pid_once())  # still in the queue
        time.sleep(1.5)
        self.assertIsNotNone(self.guard.scan_own_pid_once())
        self.assertEqual(self.guard.state, "EGRESS_HALTED")

    def _reconnect(self, client_address: tuple[str, int], server_address: tuple[str, int]) -> socket.socket:
        """The same address pair again, both ends in this process, made past the guard (as native code would)."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        for sock, address in ((listener, server_address), (client, client_address)):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(address)
            self.addCleanup(sock.close)
        listener.listen(1)
        client.connect(server_address)
        server, _peer = listener.accept()
        self.addCleanup(server.close)
        listener.close()
        return server

    def test_reused_address_pair_of_the_self_pipe_is_a_violation_also_half_closed(self) -> None:
        with self.as_app(watchdog=False):
            left, right = socket.socketpair()
        a, b = left.getsockname(), right.getsockname()
        self.assertIsNone(self.guard.scan_own_pid_once())
        left.close()  # this end first: only then can the same pair be connected again from the other side
        time.sleep(0.2)
        right.close()
        time.sleep(0.2)
        replacement = self._reconnect(b, a)  # no scan since the close
        replacement.shutdown(socket.SHUT_WR)
        self.assertIsNotNone(self.guard.scan_own_pid_once())

    def test_reused_address_pair_of_an_accepted_connection_is_a_violation(self) -> None:
        listener, port = self._web()
        with self.guard.socket_guard.intercept_sockets():
            client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            client.settimeout(_WAIT_S)
            self.guard.allow_loopback_port(port)  # this test's client is in the process itself
            client.connect((_LOOP, port))
            accepted, client_address = listener.accept()
        self.assertEqual(len(self.guard.socket_guard.own.live), 1)
        self.guard.allowlisted_ports.clear()
        accepted.close()  # the server end first: only then can the same pair be connected again
        time.sleep(0.2)
        client.close()
        time.sleep(0.2)
        listener.close()
        server = self._reconnect(client_address, (_LOOP, port))
        self.assertEqual(server.getsockname(), (_LOOP, port))
        self.assertIsNotNone(self.guard.scan_own_pid_once())

    def test_asyncio_connect_and_sendto_are_refused_before_anything_leaves(self) -> None:
        trap, address = self._trap()
        trap.settimeout(0.5)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sink, \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sink.bind((_LOOP, 0))
            sink.settimeout(0.5)
            sender.bind((_LOOP, 0))
            sender.setblocking(False)

            async def main() -> None:
                with self.assertRaises(EgressBlockedError):
                    await asyncio.open_connection(*address)
                loop = asyncio.get_running_loop()
                with self.assertRaises(EgressBlockedError):
                    await loop.sock_sendto(sender, b"x", sink.getsockname())

            with self.as_app(watchdog=False):
                asyncio.run(main())
            with self.assertRaises(TimeoutError):
                trap.accept()
            with self.assertRaises(TimeoutError):
                sink.recvfrom(16)

    def test_asyncio_connect_to_an_allowed_port_still_works(self) -> None:
        _trap, address = self._trap()

        async def main() -> None:
            _reader, writer = await asyncio.open_connection(*address)
            writer.close()

        self.guard.allow_loopback_port(address[1])
        with self.as_app(watchdog=False):
            asyncio.run(main())

    def test_full_listen_queue_ends_the_pair_within_its_deadline_and_halts(self) -> None:
        real_listen, real_connect = socket.socket.listen, socket.socket.connect
        fillers: list[socket.socket] = []
        self.addCleanup(lambda: [s.close() for s in fillers])

        def listen_and_fill(listener: socket.socket, *_backlog) -> None:
            real_listen(listener, 1)
            for _ in range(8):  # other clients of the temporary port until the queue takes no more
                filler = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                fillers.append(filler)
                filler.settimeout(0.3)
                try:
                    real_connect(filler, listener.getsockname())
                except OSError:
                    return

        self.guard.socket_guard.pair_timeout_s = 0.5
        with self.as_app(watchdog=False):
            began = time.monotonic()
            with mock.patch.object(socket.socket, "listen", listen_and_fill):
                with self.assertRaises(OSError):
                    socket.socketpair()
            self.assertLess(time.monotonic() - began, 15)
            self.assertFalse(self.guard.socket_guard.own.lock.locked())
        self.assertEqual(self.guard.state, "EGRESS_HALTED")

    def test_accept_deadline_of_the_pair_halts(self) -> None:
        self.guard.socket_guard.pair_timeout_s = 0.3
        with self.assertRaises(TimeoutError):
            self.guard.socket_guard._make_socketpair(lambda _sock, _address: None)  # noqa: SLF001 - nobody connects
        self.assertFalse(self.guard.socket_guard.own.lock.locked())
        self.assertEqual(self.guard.state, "EGRESS_HALTED")

    def test_watchdog_that_cannot_get_the_lock_halts(self) -> None:
        own = self.guard.socket_guard.own
        own.lock_timeout_s = 0.2
        with self.assertRaises(WatchdogFailureError):  # stop_watchdog hands the failure on
            with self.as_app():
                with own.lock:
                    _wait(lambda: self.guard.state == "EGRESS_HALTED")

    def test_a_hanging_scan_is_not_healthy(self) -> None:
        release = threading.Event()
        self.guard.max_scan_age_s = 0.5
        with self.as_app():
            self.assertTrue(self.guard.is_healthy())
            with mock.patch("autorag.engine.egress_guard.scan_pid_tree_once", lambda **_kw: release.wait(_WAIT_S) and None):
                _wait(lambda: not self.guard.is_healthy())
                with self.assertRaises(EgressBlockedError):
                    self.guard.ensure_healthy()
                release.set()
            _wait(self.guard.is_healthy)


class _FakeSocket:
    def __init__(self, address=None) -> None:
        self.address, self.closed = address, False

    def fileno(self) -> int:
        return -1 if self.closed else 7

    def getsockname(self):
        return self.address


class TestWatchdogRule(unittest.TestCase):
    """The rule itself, on fixed connection tables (the states cannot be produced on demand with real sockets)."""

    A, B, WEB, BROWSER = (_LOOP, 50001), (_LOOP, 50002), (_LOOP, 8765), (_LOOP, 50100)

    def setUp(self) -> None:
        self.own = OwnConnections()
        self.now = 1000.0
        self.own.clock = lambda: self.now
        self.births: dict = {}
        self.own.births = lambda: self.births

    def _end(self, local, remote, *, web: bool = False) -> _FakeSocket:
        sock = _FakeSocket()
        self.own.live[(local, remote)] = OwnEnd(sock, 1, web)
        return sock

    def _pair(self) -> tuple[_FakeSocket, _FakeSocket]:
        return self._end(self.A, self.B), self._end(self.B, self.A)

    def _listener(self) -> _FakeSocket:
        sock = _FakeSocket(self.WEB)
        self.own.listeners.append(sock)
        return sock

    def _conn(self, local, remote, status=psutil.CONN_ESTABLISHED, born: int = 1):
        def address(value):
            return mock.Mock(ip=value[0], port=value[1])

        self.births[(local, remote)] = born
        return mock.Mock(laddr=address(local), raddr=address(remote), status=status, type=socket.SOCK_STREAM)

    def _scan(self, *conns, pid: int | None = None):
        keys = {((c.laddr.ip, c.laddr.port), (c.raddr.ip, c.raddr.port)) for c in conns}
        for gone in set(self.births) - keys:
            del self.births[gone]
        proc = mock.Mock(pid=os.getpid() if pid is None else pid)
        proc.children.return_value = []
        proc.net_connections.return_value = list(conns)
        return scan_pid_tree_once(root_pid=os.getpid(), allowlisted_ports=set(), audit_db_path=None, last_block_path=None,
                                  process_factory=lambda _pid: proc, own=self.own)

    def test_both_ends_of_an_own_pair(self) -> None:
        self._pair()
        self.assertIsNone(self._scan(self._conn(self.A, self.B), self._conn(self.B, self.A)))

    def test_one_open_end_alone_is_a_violation(self) -> None:
        self._pair()
        self.assertIsNotNone(self._scan(self._conn(self.A, self.B)))

    def test_open_end_whose_other_end_is_gone_may_be_closing(self) -> None:
        self._pair()
        self.assertIsNone(self._scan(self._conn(self.A, self.B, psutil.CONN_CLOSE_WAIT)))

    def test_closed_socket_is_honoured_only_after_its_fin(self) -> None:
        left, right = self._pair()
        left.closed = right.closed = True
        self.assertIsNone(self._scan(self._conn(self.A, self.B, psutil.CONN_FIN_WAIT2)))
        for status in (psutil.CONN_CLOSE_WAIT, psutil.CONN_ESTABLISHED):
            self._pair()[0].closed = True
            self.assertIsNotNone(self._scan(self._conn(self.A, self.B, status), self._conn(self.B, self.A)))

    def test_same_addresses_another_connection_is_a_violation_in_every_state(self) -> None:
        for status in (psutil.CONN_CLOSE_WAIT, psutil.CONN_FIN_WAIT2, psutil.CONN_ESTABLISHED):
            self._pair()
            self.assertIsNotNone(self._scan(self._conn(self.A, self.B, status, born=2),
                                            self._conn(self.B, self.A, born=2)), status)

    def test_entry_goes_with_its_connection(self) -> None:
        self._pair()
        self.assertIsNone(self._scan())
        self.assertEqual(self.own.live, {})

    def test_pair_not_made_by_the_guard_is_a_violation_also_when_closing(self) -> None:
        other = (_LOOP, 3128)
        self.assertIsNotNone(self._scan(self._conn(self.A, other), self._conn(other, self.A)))
        self.assertIsNotNone(self._scan(self._conn(self.A, other, psutil.CONN_CLOSE_WAIT)))

    def test_records_say_nothing_about_another_process(self) -> None:
        self._pair()
        self.assertIsNotNone(self._scan(self._conn(self.A, self.B), self._conn(self.B, self.A), pid=os.getpid() + 1))

    def test_web_accepted_connections(self) -> None:
        sock = self._end(self.WEB, self.BROWSER, web=True)
        self.assertIsNone(self._scan(self._conn(self.WEB, self.BROWSER)))  # also after the listener is gone
        self.assertIsNone(self._scan(self._conn(self.WEB, self.BROWSER, psutil.CONN_CLOSE_WAIT)))
        sock.closed = True
        self.assertIsNone(self._scan(self._conn(self.WEB, self.BROWSER, psutil.CONN_FIN_WAIT2)))
        self.assertIsNotNone(self._scan(self._conn(self.WEB, self.BROWSER, psutil.CONN_CLOSE_WAIT)))

    def test_web_source_port_alone_is_nothing(self) -> None:
        self.assertIsNotNone(self._scan(self._conn(self.WEB, self.BROWSER)))  # no registered listener
        listener = self._listener()
        listener.closed = True
        self.assertIsNotNone(self._scan(self._conn(self.WEB, self.BROWSER)))

    def test_queue_of_the_listener_is_bounded(self) -> None:
        self._listener()
        self.assertIsNone(self._scan(self._conn(self.WEB, self.BROWSER)))
        self.now += self.own.pending_max_s + 1
        self.assertIsNotNone(self._scan(self._conn(self.WEB, self.BROWSER)))

    def test_listener_covers_only_loopback_clients_of_its_own_address(self) -> None:
        self._listener()
        self.assertIsNotNone(self._scan(self._conn(self.WEB, ("203.0.113.9", 443))))
        self.assertIsNotNone(self._scan(self._conn(self.BROWSER, self.WEB)))  # we connect to it, past the guard

    def test_web_listener_gives_no_connect_permission(self) -> None:
        svc = ConfigService()
        with tempfile.TemporaryDirectory() as tmp:
            guard = EgressGuard.from_config(svc.load(), config_service=svc, audit_db_path=Path(tmp) / "a.sqlite",
                                            last_block_path=Path(tmp) / "b.json")
            with guard.open_web_listener(0) as listener, guard.socket_guard.intercept_sockets(), \
                    socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                with self.assertRaises(EgressBlockedError):
                    s.connect(listener.getsockname())


if __name__ == "__main__":
    unittest.main()
