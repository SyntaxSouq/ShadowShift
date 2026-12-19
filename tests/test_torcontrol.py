"""Unit tests for `shadowshift rotate` / shadowshift.torcontrol (stdlib only)."""

from __future__ import annotations

import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from shadowshift.torcontrol import (
    TorControlError,
    _ControlConnection,
    request_new_identity,
)


def _run_server(sock: socket.socket, script) -> threading.Thread:
    """Accept one client, hand it to `script(client, reader)`, then exit."""

    def serve() -> None:
        try:
            client, _ = sock.accept()
        except OSError:
            return
        with client:
            reader = client.makefile("rb")
            try:
                script(client, reader)
            except (AssertionError, OSError, ValueError):
                pass
            finally:
                reader.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return thread


def _unix_server(path: Path, script) -> tuple[socket.socket, threading.Thread]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.listen(1)
    return sock, _run_server(sock, script)


def _tcp_server(script) -> tuple[socket.socket, int, threading.Thread]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    return sock, sock.getsockname()[1], _run_server(sock, script)


def _cookie_handler(
    cookie: bytes,
    seen: list[str],
    methods: str = "COOKIE,SAFECOOKIE",
    reported: str = "",
    fail_auth: bool = False,
):
    def script(client: socket.socket, reader) -> None:
        line = reader.readline().decode().rstrip("\r\n")
        seen.append(line)
        if line != "PROTOCOLINFO 1":
            return
        reply = f'250-PROTOCOLINFO 1\r\n250-AUTH METHODS={methods} COOKIEFILE="{reported}"\r\n250 OK\r\n'
        client.sendall(reply.encode())

        line = reader.readline().decode().rstrip("\r\n")
        seen.append(line)
        if fail_auth:
            client.sendall(b"515 Bad authentication cookie\r\n")
            return
        if line != f"AUTHENTICATE {cookie.hex()}":
            client.sendall(b"515 Bad authentication cookie\r\n")
            return
        client.sendall(b"250 OK\r\n")

        line = reader.readline().decode().rstrip("\r\n")
        seen.append(line)
        if line == "SIGNAL NEWNYM":
            client.sendall(b"250 OK\r\n")

    return script


class TestRotateProtocol(unittest.TestCase):
    def test_unix_socket_cookie_from_protocolinfo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cookie = tmp_path / "control.authcookie"
            cookie.write_bytes(b"\x00\x01\xffcookie")
            socket_path = tmp_path / "control"
            seen: list[str] = []
            sock, thread = _unix_server(
                socket_path, _cookie_handler(cookie.read_bytes(), seen, reported=str(cookie))
            )
            with sock:
                endpoint = request_new_identity(host=f"unix:{socket_path}", timeout=5)
                thread.join(timeout=5)
            expected_auth = f"AUTHENTICATE {cookie.read_bytes().hex()}"

        self.assertEqual(endpoint, f"unix:{socket_path}")
        self.assertEqual(seen, ["PROTOCOLINFO 1", expected_auth, "SIGNAL NEWNYM"])

    def test_tcp_explicit_cookie_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cookie = Path(tmp) / "cookie"
            cookie.write_bytes(b"abc")
            seen: list[str] = []
            sock, port, thread = _tcp_server(
                _cookie_handler(b"abc", seen, reported="/nonexistent/reported")
            )
            with sock:
                endpoint = request_new_identity(
                    host="127.0.0.1", port=port, cookie_path=str(cookie), timeout=5
                )
                thread.join(timeout=5)

        self.assertEqual(endpoint, f"127.0.0.1:{port}")
        self.assertEqual(seen[-1], "SIGNAL NEWNYM")

    def test_null_authentication(self) -> None:
        seen: list[str] = []

        def script(client: socket.socket, reader) -> None:
            seen.append(reader.readline().decode().rstrip("\r\n"))
            client.sendall(b"250-PROTOCOLINFO 1\r\n250-AUTH METHODS=NULL\r\n250 OK\r\n")
            seen.append(reader.readline().decode().rstrip("\r\n"))
            client.sendall(b"250 OK\r\n")
            seen.append(reader.readline().decode().rstrip("\r\n"))
            client.sendall(b"250 OK\r\n")

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control"
            sock, thread = _unix_server(socket_path, script)
            with sock:
                endpoint = request_new_identity(host=str(socket_path), timeout=5)
                thread.join(timeout=5)

        self.assertEqual(endpoint, f"unix:{socket_path}")
        self.assertEqual(seen, ["PROTOCOLINFO 1", "AUTHENTICATE", "SIGNAL NEWNYM"])

    def test_rejected_cookie_reports_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cookie = Path(tmp) / "cookie"
            cookie.write_bytes(b"wrong")
            seen: list[str] = []
            sock, port, thread = _tcp_server(_cookie_handler(b"right", seen, fail_auth=True))
            with sock, self.assertRaises(TorControlError) as ctx:
                request_new_identity(port=port, cookie_path=str(cookie), timeout=5)
            thread.join(timeout=5)

        self.assertIn(str(cookie), str(ctx.exception))
        self.assertIn("debian-tor", str(ctx.exception))

    def test_missing_cookie_mentions_group_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing"
            sock, port, thread = _tcp_server(_cookie_handler(b"x", [], reported=str(missing)))
            with (
                sock,
                mock.patch("shadowshift.torcontrol.DEFAULT_COOKIES", (str(missing),)),
                self.assertRaises(TorControlError) as ctx,
            ):
                request_new_identity(port=port, timeout=5)
            thread.join(timeout=5)

        self.assertIn("Cannot read the Tor control cookie", str(ctx.exception))
        self.assertIn("debian-tor", str(ctx.exception))

    def test_password_only_tor_is_reported(self) -> None:
        def script(client: socket.socket, reader) -> None:
            reader.readline()
            client.sendall(b"250-PROTOCOLINFO 1\r\n250-AUTH METHODS=HASHEDPASSWORD\r\n250 OK\r\n")

        sock, port, thread = _tcp_server(script)
        with sock, self.assertRaises(TorControlError) as ctx:
            request_new_identity(port=port, timeout=5)
        thread.join(timeout=5)

        self.assertIn("only accepts password authentication", str(ctx.exception))

    def test_missing_socket_reports_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            with self.assertRaises(TorControlError) as ctx:
                request_new_identity(host=f"unix:{missing}", timeout=1)
        self.assertIn("Tor control socket not found", str(ctx.exception))

    def test_closed_port_without_default_sockets(self) -> None:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        sock, port = probe, probe.getsockname()[1]
        sock.close()
        with (
            mock.patch("shadowshift.torcontrol.DEFAULT_SOCKETS", ()),
            self.assertRaises(TorControlError) as ctx,
        ):
            request_new_identity(port=port, timeout=1)
        self.assertIn(f"Could not connect to Tor at 127.0.0.1:{port}", str(ctx.exception))

    def test_tcp_failure_falls_back_to_default_socket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cookie = tmp_path / "cookie"
            cookie.write_bytes(b"abc")
            socket_path = tmp_path / "control"
            seen: list[str] = []
            sock, thread = _unix_server(socket_path, _cookie_handler(b"abc", seen))

            dead = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            dead.bind(("127.0.0.1", 0))
            dead_port = dead.getsockname()[1]
            dead.close()

            with (
                sock,
                mock.patch("shadowshift.torcontrol.DEFAULT_SOCKETS", (str(socket_path),)),
                mock.patch("shadowshift.torcontrol.DEFAULT_COOKIES", (str(cookie),)),
            ):
                endpoint = request_new_identity(port=dead_port, timeout=5)
                thread.join(timeout=5)

        self.assertEqual(endpoint, f"unix:{socket_path}")
        self.assertEqual(seen[-1], "SIGNAL NEWNYM")


class TestReplyParser(unittest.TestCase):
    def test_data_block_is_read_until_dot_and_unstuffed(self) -> None:
        left, right = socket.socketpair()
        conn = _ControlConnection(right)
        left.sendall(b"250+KEY=VALUE\r\nline1\r\n..dot\r\n.\r\n250 OK\r\n")
        lines = conn.read_reply()
        left.close()
        conn.close()
        self.assertEqual(lines[0], (250, "KEY=VALUE\nline1\n.dot"))
        self.assertEqual(lines[-1], (250, "OK"))

    def test_connection_closed_mid_reply(self) -> None:
        left, right = socket.socketpair()
        conn = _ControlConnection(right)
        left.sendall(b"250-first\r\n")
        left.close()
        with self.assertRaises(TorControlError):
            conn.read_reply()
        conn.close()


if __name__ == "__main__":
    unittest.main()
