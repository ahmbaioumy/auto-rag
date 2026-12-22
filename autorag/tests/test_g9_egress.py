"""G9 S-A: egress guard refuses IPv4, IPv6 and UDP attempts (plan S-B row 'No network' - unit part)."""

from __future__ import annotations

import socket
import unittest
from unittest import mock

from autorag.engine.egress_guard import EgressBlockedError, SocketGuard
from autorag.engine.model_adapter import build_offline_env
from autorag.testsupport.g3_netguard import NetworkBlockedError, sockets_blocked


def _udp_sink() -> tuple[socket.socket, int]:
    sink = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sink.bind(("127.0.0.1", 0))
    sink.settimeout(0.5)
    return sink, int(sink.getsockname()[1])


class TestG9Egress(unittest.TestCase):
    def test_udp_sendto_to_non_allowlisted_target_is_blocked(self) -> None:
        sink, port = _udp_sink()
        try:
            guard = SocketGuard(allowlist={("127.0.0.1", port + 1)})
            with guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                    with self.assertRaises(EgressBlockedError):
                        cli.sendto(b"x", ("127.0.0.1", port))
            with self.assertRaises(socket.timeout):
                sink.recvfrom(16)
        finally:
            sink.close()

    def test_udp_sendto_allowlisted_loopback_passes_and_patch_is_removed(self) -> None:
        sink, port = _udp_sink()
        try:
            orig = socket.socket.sendto
            guard = SocketGuard(allowlist={("127.0.0.1", port)})
            with guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                    cli.sendto(b"ok", ("127.0.0.1", port))
            self.assertEqual(sink.recvfrom(16)[0], b"ok")
            self.assertIs(socket.socket.sendto, orig)
        finally:
            sink.close()

    def test_udp_ipv6_and_public_ipv4_blocked(self) -> None:
        guard = SocketGuard(allowlist={("127.0.0.1", 1)})
        with guard.intercept_sockets():
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as cli6:
                with self.assertRaises(EgressBlockedError):
                    cli6.sendto(b"x", ("2001:db8::1", 53, 0, 0))
                with self.assertRaises(EgressBlockedError):
                    cli6.sendto(b"x", ("::1", 53, 0, 0))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli4:
                with self.assertRaises(EgressBlockedError):
                    cli4.sendto(b"x", ("203.0.113.9", 53))
                with self.assertRaises(EgressBlockedError):
                    cli4.connect(("203.0.113.9", 53))

    def test_tcp_ipv4_and_ipv6_connect_blocked_without_network_traffic(self) -> None:
        guard = SocketGuard(allowlist={("127.0.0.1", 1)})
        with guard.intercept_sockets():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as c4:
                with self.assertRaises(EgressBlockedError):
                    c4.connect(("203.0.113.9", 443))
                with self.assertRaises(EgressBlockedError):
                    c4.connect_ex(("203.0.113.9", 443))
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as c6:
                with self.assertRaises(EgressBlockedError):
                    c6.connect(("2001:db8::1", 443, 0, 0))
            with self.assertRaises(EgressBlockedError):
                socket.create_connection(("203.0.113.9", 443), timeout=0.2)

    def test_sendmsg_to_non_allowlisted_target_blocked(self) -> None:
        if not hasattr(socket.socket, "sendmsg"):
            self.skipTest("sendmsg not available on this platform")
        sink, port = _udp_sink()
        try:
            guard = SocketGuard(allowlist={("127.0.0.1", port + 1)})
            with guard.intercept_sockets():
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                    with self.assertRaises(EgressBlockedError):
                        cli.sendmsg([b"x"], [], 0, ("127.0.0.1", port))
        finally:
            sink.close()

    def test_dns_resolver_calls_blocked_before_reaching_the_resolver(self) -> None:
        reached: list[str] = []

        def recorder(name: str, result: object):
            def _fake(*_a: object, **_k: object) -> object:
                reached.append(name)
                return result

            return _fake

        fakes = {
            "getaddrinfo": recorder("getaddrinfo", [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 9))]),
            "gethostbyname": recorder("gethostbyname", "127.0.0.1"),
            "gethostbyname_ex": recorder("gethostbyname_ex", ("h", [], ["127.0.0.1"])),
            "gethostbyaddr": recorder("gethostbyaddr", ("h", [], ["127.0.0.1"])),
            "getnameinfo": recorder("getnameinfo", ("h", "9")),
        }
        with mock.patch.multiple(socket, **fakes):
            guard = SocketGuard(allowlist={("127.0.0.1", 9)})
            with guard.intercept_sockets():
                blocked = (
                    lambda: socket.getaddrinfo("canary.example.invalid", 80),
                    lambda: socket.getaddrinfo("::1", 80),
                    lambda: socket.gethostbyname("canary.example.invalid"),
                    lambda: socket.gethostbyname_ex("canary.example.invalid"),
                    lambda: socket.gethostbyaddr("203.0.113.9"),
                    lambda: socket.getnameinfo(("203.0.113.9", 80), 0),
                )
                for call in blocked:
                    with self.assertRaises(EgressBlockedError):
                        call()
                self.assertEqual(reached, [])
                socket.getaddrinfo("127.0.0.1", 9)  # an allowlisted IP literal is not a name lookup
                self.assertEqual(reached, ["getaddrinfo"])
            self.assertIs(socket.getaddrinfo, fakes["getaddrinfo"])  # patches removed on exit

    def test_g3_proof_child_guard_blocks_udp_and_connect_ex(self) -> None:
        sink, port = _udp_sink()
        try:
            with sockets_blocked():
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                    with self.assertRaises(NetworkBlockedError):
                        cli.sendto(b"x", ("127.0.0.1", port))
                    if hasattr(cli, "sendmsg"):
                        with self.assertRaises(NetworkBlockedError):
                            cli.sendmsg([b"x"], [], 0, ("127.0.0.1", port))
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp:
                    with self.assertRaises(NetworkBlockedError):
                        tcp.connect_ex(("127.0.0.1", port))
            with self.assertRaises(socket.timeout):
                sink.recvfrom(16)
        finally:
            sink.close()

    def test_children_get_offline_env(self) -> None:
        env = build_offline_env({"HTTPS_PROXY": "http://proxy.invalid:1", "PATH": "p"})
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["NO_PROXY"], "*")


if __name__ == "__main__":
    unittest.main()
