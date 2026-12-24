"""WO-EGRESS-3: independent scan timer, start deadline, one tree walk per scan, real-server and asyncio cases.
Real sockets on loopback only; the "browser" is a process outside the watched tree. The only other addresses are refused
arguments (a UNC pipe name on loopback)."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

import psutil

from autorag import app_main
from autorag.engine import egress_guard as eg
from autorag.engine.config import ConfigService
from autorag.engine.egress_guard import EgressBlockedError, WatchdogFailureError
from autorag.tests.test_g9_socketpair import _LAUNCHER, _LOOP, _WAIT_S, _GuardCase, _wait

_WINDOWS = unittest.skipUnless(os.name == "nt", "the product's network lock is Windows code")
_SLEEPER = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(120)"]


class _Stuck:
    """Calls that never return until the test lets go; then they do what they would have done."""

    def __init__(self, case: unittest.TestCase) -> None:
        self.release = threading.Event()
        case.addCleanup(self.release.set)

    def on(self, real):
        def stuck(*args, **kwargs):
            self.release.wait(_WAIT_S)
            return real(*args, **kwargs)

        return stuck


class TestIndependentTimer(_GuardCase):
    def test_a_scan_that_blocks_for_ever_halts_closes_the_port_and_ends_the_child(self) -> None:
        native_connect = socket.socket.connect  # before the guard: stands for a client the guard never sees
        listener = self.guard.open_web_listener(0)
        address = listener.getsockname()
        listener.listen()
        self.guard.max_scan_age_s = 1.0
        stuck = _Stuck(self)
        held, hooked = threading.Event(), threading.Event()
        self.guard.register_halt_hook(hooked.set)

        def hold_scan_lock() -> None:
            with self.guard.socket_guard.own.lock:
                held.set()
                stuck.release.wait(_WAIT_S)

        with self.as_app():
            child = subprocess.Popen(_SLEEPER)
            self.addCleanup(child.kill)
            # the scan, its lock, psutil and every settings read are all stuck: the timer needs none of them
            patches = [mock.patch.object(owner, name, stuck.on(getattr(owner, name)))
                       for owner, name in ((eg, "scan_pid_tree_once"), (eg, "_collect_tree_pids"), (psutil.Process, "children"),
                                           (eg, "get_engine_setting"), (ConfigService, "engine_setting"))]
            for patch in patches:
                patch.start()
            try:
                threading.Thread(target=hold_scan_lock, daemon=True).start()
                held.wait(_WAIT_S)
                began = time.monotonic()
                _wait_or_fail(self, lambda: self.guard.state == "EGRESS_HALTED", 8.0)
                self.assertLess(time.monotonic() - began, 5.0)
                _wait_or_fail(self, lambda: child.poll() is not None, 5.0)
                self.assertTrue(hooked.wait(5.0))
                with self.assertRaises(EgressBlockedError):
                    self.guard.ensure_healthy()
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                    client.settimeout(5.0)
                    with self.assertRaises(OSError):
                        native_connect(client, address)
            finally:
                stuck.release.set()
                for patch in reversed(patches):
                    patch.stop()
            time.sleep(1.0)
            # latched: the scan is back, yet the halt stays and nothing is released (answer_engine asks ensure_healthy)
            self.assertEqual(self.guard.state, "EGRESS_HALTED")
            self.assertFalse(self.guard.is_healthy())
            with self.assertRaises(EgressBlockedError):
                self.guard.ensure_healthy()

    def test_a_sleeping_computer_is_not_a_stuck_scan(self) -> None:
        real = time
        jumped = [0.0]
        clock = types.SimpleNamespace(monotonic=lambda: real.monotonic() + jumped[0], perf_counter=real.perf_counter,
                                      time=real.time, sleep=real.sleep)
        with mock.patch.object(eg, "time", clock):
            with self.as_app():
                self.rounds()
                jumped[0] = 3600.0  # every thread stood still for an hour
                time.sleep(1.5)  # the timer looks several times
                _wait(lambda: self.guard.is_healthy() or self.guard.state != "RUNNING")
                self.assert_running()


    def test_a_scan_begun_before_sleep_does_not_count_as_fresh_after_waking(self) -> None:
        real = time
        jumped = [0.0]
        clock = types.SimpleNamespace(monotonic=lambda: real.monotonic() + jumped[0], perf_counter=real.perf_counter,
                                      time=real.time, sleep=real.sleep)
        real_scan = eg.scan_pid_tree_once
        entered = [threading.Event(), threading.Event()]
        go = [threading.Event(), threading.Event()]
        for event in go:
            self.addCleanup(event.set)
        calls = [0]

        def scan(**kwargs):
            number = calls[0]
            calls[0] += 1
            if number < len(go):
                entered[number].set()
                go[number].wait(_WAIT_S)
            return real_scan(**kwargs)

        with mock.patch.object(eg, "time", clock):
            with self.as_app():
                with mock.patch.object(eg, "scan_pid_tree_once", scan):
                    self.assertTrue(entered[0].wait(_WAIT_S))  # a scan is running
                    jumped[0] = 3600.0  # the computer sleeps in the middle of it
                    go[0].set()  # it ends after waking
                    self.assertTrue(entered[1].wait(_WAIT_S))  # the first scan begun after waking has not ended yet
                    with self.assertRaises(EgressBlockedError):
                        self.guard.ensure_healthy()
                    go[1].set()
                    _wait(self.guard.is_healthy)
                self.assert_running()


def _wait_or_fail(case: unittest.TestCase, condition, seconds: float) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            case.fail("condition not reached in time")
        time.sleep(0.02)


class TestStartDeadline(_GuardCase):
    def test_a_first_scan_that_hangs_ends_the_start(self) -> None:
        self.guard.max_scan_age_s = 0.5
        stuck = _Stuck(self)
        result: list[BaseException] = []

        def start() -> None:
            try:
                self.guard.start_watchdog()
            except BaseException as exc:  # noqa: BLE001
                result.append(exc)

        with mock.patch.object(eg, "scan_pid_tree_once", stuck.on(eg.scan_pid_tree_once)):
            worker = threading.Thread(target=start, daemon=True)
            worker.start()
            worker.join(8.0)
            hung = worker.is_alive()
            stuck.release.set()
            worker.join(_WAIT_S)
        self.assertFalse(hung, "the start hung on the first scan")
        self.assertIsInstance(result[0], WatchdogFailureError)
        self.assertEqual(self.guard.state, "EGRESS_HALTED")

    def test_the_app_start_ends_with_the_halt_message_and_exit_code_1(self) -> None:
        stuck = _Stuck(self)
        real = eg.get_engine_setting
        codes: list[int] = []

        def short(section: str, key: str):
            return 0.5 if key == "scan_max_age_sec" else real(section, key)

        def start() -> None:
            codes.append(app_main.run(lambda _parts: None, data_dir=self.work / "data"))

        with mock.patch.object(eg, "get_engine_setting", short), mock.patch.object(eg, "scan_pid_tree_once",
                                                                               stuck.on(eg.scan_pid_tree_once)):
            with self.assertLogs("autorag.app", level=logging.ERROR) as logs:
                worker = threading.Thread(target=start, daemon=True)
                worker.start()
                worker.join(20.0)
                hung = worker.is_alive()
                stuck.release.set()
                worker.join(_WAIT_S)
        self.assertFalse(hung, "the start hung on the first scan")
        self.assertEqual(codes, [1])
        self.assertIn("EGRESS_HALTED", "\n".join(logs.output))

    @_WINDOWS
    def test_a_connection_table_that_keeps_growing_is_given_up(self) -> None:
        import ctypes

        calls = [0]

        def grow(_buffer, size, *_rest) -> int:
            calls[0] += 1
            if calls[0] > 3000:
                raise AssertionError("no deadline on the table read")
            time.sleep(0.001)
            size._obj.value += 1  # noqa: SLF001 - "too small, ask again", for ever
            return 122

        fake = types.SimpleNamespace(GetExtendedTcpTable=grow)
        own = self.guard.socket_guard.own
        own.lock_timeout_s = 0.2
        with mock.patch.object(ctypes, "WinDLL", lambda _name: fake):
            with self.assertRaises(TimeoutError):
                own.births()


class TestCheaperScan(_GuardCase):
    def test_one_scan_walks_the_tree_once_and_builds_no_settings_service(self) -> None:
        walks = [0]
        real = eg._collect_tree_pids  # noqa: SLF001

        def walk(*args, **kwargs):
            walks[0] += 1
            return real(*args, **kwargs)

        def no_service(*_args, **_kwargs):
            raise AssertionError("a settings service was built during a scan")

        with mock.patch.object(eg, "_collect_tree_pids", walk), mock.patch.object(eg, "ConfigService", no_service):
            self.assertIsNone(self.guard._poll_tree_once(os.getpid(), kill_on_violation=False))  # noqa: SLF001
        self.assertEqual(walks[0], 1)

    def test_the_wait_for_the_servers_accept_is_five_seconds(self) -> None:
        self.assertEqual(self.guard.socket_guard.own.pending_max_s, 5.0)


# The "browser": 20 requests on one kept-open connection, then 6 connections at once, then a reload while the answer is
# still being made. It keeps its connections open until the test says "release".
_BROWSER = r"""
import socket, sys, threading, time, pathlib
port, work, tag = int(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3]
def connect():
    return socket.create_connection(("127.0.0.1", port), timeout=30)
def send(s, path):
    s.sendall(("GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n" % path).encode())
def read(s):
    data = b""
    while True:
        head, sep, body = data.partition(b"\r\n\r\n")
        if sep:
            need = int([l.split(b":")[1] for l in head.lower().split(b"\r\n") if l.startswith(b"content-length")][0])
            if len(body) >= need:
                return body
        part = s.recv(4096)
        if not part:
            raise OSError("closed early")
        data += part
def get(s, path):
    send(s, path)
    return read(s)
def main():
    held, good = [], []
    one = connect(); held.append(one)
    for _ in range(20):
        good.append(get(one, "/") == b"pong")
    socks = [connect() for _ in range(6)]; held.extend(socks)
    def tab(s):
        for _ in range(3):
            good.append(get(s, "/slow") == b"pong")
    tabs = [threading.Thread(target=tab, args=(s,)) for s in socks]
    [t.start() for t in tabs]; [t.join() for t in tabs]
    gone = connect(); send(gone, "/slow"); time.sleep(0.3); gone.close()
    again = connect(); held.append(again)
    good.append(get(again, "/slow") == b"pong")
    (work / (tag + ".tmp")).write_text("%d %d" % (sum(good), len(good)))
    (work / (tag + ".tmp")).replace(work / tag)
    end = time.monotonic() + 60
    while not (work / (tag + ".release")).exists() and time.monotonic() < end:
        time.sleep(0.02)
try:
    main()
except Exception as exc:
    (work / tag).write_text(repr(exc))
"""


async def _asgi(scope, receive, send) -> None:
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            await send({"type": message["type"] + ".complete"})
            if message["type"] == "lifespan.shutdown":
                return
    if scope["path"] == "/slow":
        await asyncio.sleep(1.0)
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"4")]})
    await send({"type": "http.response.body", "body": b"pong"})


@_WINDOWS
@unittest.skipUnless(importlib.util.find_spec("uvicorn"), "uvicorn is not installed on this machine")
class TestRealUvicornLifecycle(_GuardCase):
    def _serve_one_visit(self, listener: socket.socket, tag: str) -> None:
        """One server life on `listener`: the whole browser visit, then a clean shutdown while connections are open."""
        import uvicorn

        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(_asgi, host=_LOOP, port=port, access_log=False))
        failures: list[BaseException] = []

        def drive() -> None:
            try:
                _wait(lambda: server.started)
                subprocess.run([sys.executable, "-I", "-B", "-c", _LAUNCHER, _BROWSER, str(port), str(self.work), tag],
                               check=True, timeout=_WAIT_S)
                _wait((self.work / tag).exists)
                time.sleep(2.5)
                self.rounds()  # everything still open
                server.should_exit = True
            except BaseException as exc:  # noqa: BLE001
                failures.append(exc)
                server.should_exit = True

        driver = threading.Thread(target=drive, daemon=True)
        driver.start()
        server.run(sockets=[listener])  # as ui.server.serve
        driver.join(_WAIT_S)
        self.rounds()  # our side closed, the browser still holds on
        (self.work / (tag + ".release")).write_text("x")
        self.rounds()
        self.assertEqual(failures, [])
        self.assertEqual((self.work / tag).read_text(), "39 39")

    def test_keep_alive_tabs_reload_shutdown_and_immediate_restart(self) -> None:
        with self.as_app():
            first = self.guard.open_web_listener(0)
            port = first.getsockname()[1]
            self._serve_one_visit(first, "visit1")
            self.assert_running()
            first.close()
            self._serve_one_visit(self.guard.open_web_listener(port), "visit2")  # same port, at once
            self.assert_running()


class _Proto(asyncio.Protocol):
    def error_received(self, exc) -> None:
        return None


@_WINDOWS
class TestAsyncioWindowsPaths(_GuardCase):
    def _udp_trap(self) -> tuple[socket.socket, tuple[str, int]]:
        trap = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(trap.close)
        trap.bind((_LOOP, 0))
        trap.settimeout(1.0)
        return trap, trap.getsockname()

    def _nothing_arrived(self, trap: socket.socket) -> None:
        with self.assertRaises(TimeoutError):
            trap.recvfrom(100)

    def test_ready_socket_cannot_reach_a_forbidden_port_and_can_use_an_allowed_one(self) -> None:
        trap = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        allowed = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        for server in (trap, allowed):
            self.addCleanup(server.close)
            server.bind((_LOOP, 0))
            server.listen()
        self.guard.allow_loopback_port(allowed.getsockname()[1])

        async def main() -> None:
            loop = asyncio.get_running_loop()
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setblocking(False)
                with self.assertRaises(EgressBlockedError):
                    await loop.sock_connect(s, trap.getsockname())
                with self.assertRaises(EgressBlockedError):
                    s.connect(trap.getsockname())
            ready = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            ready.connect(allowed.getsockname())
            transport, _ = await loop.create_connection(asyncio.Protocol, sock=ready)
            transport.write(b"ok")
            peer, _ = allowed.accept()
            with peer:
                peer.settimeout(5.0)
                self.assertEqual(await loop.run_in_executor(None, peer.recv, 2), b"ok")
            transport.close()

        with self.as_app(watchdog=False):
            asyncio.run(main())
        trap.settimeout(0.5)
        with self.assertRaises(TimeoutError):
            trap.accept()

    def test_datagram_endpoints_send_nothing_to_a_forbidden_port(self) -> None:
        trap, address = self._udp_trap()

        async def main() -> None:
            loop = asyncio.get_running_loop()
            with self.assertRaises(EgressBlockedError):  # connected
                await loop.create_datagram_endpoint(_Proto, remote_addr=address)
            transport, _ = await loop.create_datagram_endpoint(_Proto, local_addr=(_LOOP, 0))  # unconnected
            transport.sendto(b"leak", address)
            ready = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            ready.bind((_LOOP, 0))
            other, _ = await loop.create_datagram_endpoint(_Proto, sock=ready)  # supplied socket
            other.sendto(b"leak", address)
            await asyncio.sleep(0.5)
            transport.close()
            other.close()

        with self.as_app(watchdog=False):
            asyncio.run(main())
        self._nothing_arrived(trap)
        self.assertIn("not_in_allowlist", (self.work / "block.json").read_text(encoding="utf-8"))

    def test_subprocess_pipes_work_under_the_guard(self) -> None:
        echo = "import sys; sys.stdout.write(sys.stdin.readline()); sys.stderr.write('e')"

        async def main() -> tuple[bytes, bytes]:
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-B", "-c", echo, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            await asyncio.to_thread(self.rounds)  # alive under the watchdog
            return await asyncio.wait_for(child.communicate(b"hello\n"), _WAIT_S)

        with self.as_app():
            out, err = asyncio.run(main())
            self.assert_running()
        self.assertEqual((out.strip(), err), (b"hello", b"e"))

    def test_a_piped_child_that_reaches_a_forbidden_port_halts_the_app(self) -> None:
        """A child is another process: the guard cannot refuse for it. The watchdog finds it and ends it."""
        trap = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(trap.close)
        trap.bind((_LOOP, 0))
        trap.listen()
        reach = ("import socket, sys, time; s = socket.create_connection(('127.0.0.1', int(sys.argv[1])));"
                 " time.sleep(120)")

        async def main() -> int:
            child = await asyncio.create_subprocess_exec(sys.executable, "-I", "-B", "-c", reach, str(trap.getsockname()[1]),
                                                         stdout=asyncio.subprocess.PIPE)
            return await asyncio.wait_for(child.wait(), _WAIT_S)

        with self.as_app():
            asyncio.run(main())
            _wait(lambda: self.guard.state == "EGRESS_HALTED")

    def test_a_pipe_on_another_computer_is_refused(self) -> None:
        name = "\\\\127.0.0.1\\pipe\\autorag-egress3"  # a UNC name: the network form of a pipe, here to this computer

        async def main() -> None:
            await asyncio.get_running_loop().create_pipe_connection(asyncio.Protocol, name)

        with self.as_app(watchdog=False):
            with self.assertRaises(EgressBlockedError):
                asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
