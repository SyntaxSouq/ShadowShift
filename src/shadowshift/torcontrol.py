"""Minimal Tor control client used by `shadowshift rotate` (stdlib only).

Speaks just enough of the control protocol to request a new identity:
PROTOCOLINFO for cookie discovery, AUTHENTICATE and SIGNAL NEWNYM. Works over
a TCP control port or a Unix control socket, so a stock Debian/Ubuntu Tor
package (ControlSocket /run/tor/control, no ControlPort) works out of the box.
"""

from __future__ import annotations

import contextlib
import re
import socket
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9051
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
DEFAULT_SOCKETS = ("/run/tor/control", "/var/run/tor/control")
DEFAULT_COOKIES = (
    "/run/tor/control.authcookie",
    "/var/run/tor/control.authcookie",
    "/var/lib/tor/control_auth_cookie",
)

_METHODS_RE = re.compile(r"\bMETHODS=(\S+)")
_COOKIEFILE_RE = re.compile(r'\bCOOKIEFILE="((?:[^"\\]|\\.)*)"')
_GROUP_HINT = (
    "Add your user to the tor group (Debian/Ubuntu: sudo usermod -aG debian-tor $USER), "
    "log out and back in, then retry."
)


class TorControlError(RuntimeError):
    """Raised when Tor's control connection cannot be used."""


def _unquote(text: str) -> str:
    """Decode a Tor QuotedString (``\\"``, ``\\\\``, octal and ``\\n``/``\\r``/``\\t``)."""
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= len(text):
            break
        esc = text[i]
        if esc in "01234567":
            digits = esc
            i += 1
            while i < len(text) and len(digits) < 3 and text[i] in "01234567":
                digits += text[i]
                i += 1
            out.append(chr(int(digits, 8)))
            continue
        out.append({"n": "\n", "r": "\r", "t": "\t"}.get(esc, esc))
        i += 1
    return "".join(out)


class _ControlConnection:
    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._reader = sock.makefile("rb")

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self._reader.close()
        with contextlib.suppress(OSError):
            self._sock.close()

    def _readline(self) -> str:
        raw = self._reader.readline()
        if not raw:
            raise TorControlError("Tor closed the control connection")
        return raw.decode("utf-8", "replace").rstrip("\r\n")

    def read_reply(self) -> list[tuple[int, str]]:
        """Read one complete reply; only 'NNN ' (space) terminates it."""
        lines: list[tuple[int, str]] = []
        for _ in range(10_000):
            line = self._readline()
            if len(line) < 4 or not line[:3].isdigit() or line[3] not in " +-":
                raise TorControlError(f"Unexpected reply from Tor: {line!r}")
            code, sep, text = int(line[:3]), line[3], line[4:]
            if sep == "+":
                data: list[str] = []
                while True:
                    chunk = self._readline()
                    if chunk == ".":
                        break
                    data.append(chunk[1:] if chunk.startswith("..") else chunk)
                lines.append((code, f"{text}\n" + "\n".join(data)))
                continue
            lines.append((code, text))
            if sep == " ":
                return lines
        raise TorControlError("Reply from Tor was too long")

    def command(self, text: str) -> list[tuple[int, str]]:
        self._sock.sendall(f"{text}\r\n".encode())
        return self.read_reply()


def _connect_socket(path: str, timeout: float) -> tuple[_ControlConnection, str]:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
    except FileNotFoundError as exc:
        sock.close()
        raise TorControlError(f"Tor control socket not found: {path}") from exc
    except PermissionError as exc:
        sock.close()
        raise TorControlError(
            f"No permission to use the Tor control socket {path}. {_GROUP_HINT}"
        ) from exc
    except OSError as exc:
        sock.close()
        raise TorControlError(f"Could not connect to the Tor control socket {path}: {exc}") from exc
    return _ControlConnection(sock), f"unix:{path}"


def _connect(host: str, port: int, timeout: float) -> tuple[_ControlConnection, str]:
    if host.startswith("unix:"):
        return _connect_socket(host[5:], timeout)
    if host.startswith("/"):
        return _connect_socket(host, timeout)

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        return _ControlConnection(sock), f"{host}:{port}"
    except OSError as exc:
        tcp_error: OSError = exc

    if host in LOOPBACK_HOSTS:
        for path in DEFAULT_SOCKETS:
            if not Path(path).exists():
                continue
            try:
                return _connect_socket(path, timeout)
            except TorControlError:
                continue

    raise TorControlError(
        f"Could not connect to Tor at {host}:{port}. Check that Tor is running and that its "
        "control port or socket is enabled."
    ) from tcp_error


def _check_ok(lines: list[tuple[int, str]], what: str, cookie_path: str | None = None) -> None:
    code, text = lines[-1]
    if code == 250:
        return
    if code == 515 and cookie_path:
        raise TorControlError(f"Tor rejected the control cookie at {cookie_path}. {_GROUP_HINT}")
    raise TorControlError(f"Tor refused {what}: {text or f'reply {code}'}")


def _authenticate(conn: _ControlConnection, cookie_path: str | None) -> None:
    lines = conn.command("PROTOCOLINFO 1")
    _check_ok(lines, "PROTOCOLINFO")

    methods: set[str] = set()
    reported_cookie = ""
    for code, text in lines:
        if code != 250:
            continue
        match = _METHODS_RE.search(text)
        if match:
            methods.update(match.group(1).split(","))
        match = _COOKIEFILE_RE.search(text)
        if match:
            reported_cookie = _unquote(match.group(1))

    if "COOKIE" in methods:
        if cookie_path:
            candidates = [cookie_path]
        else:
            candidates = [p for p in (reported_cookie, *DEFAULT_COOKIES) if p]
        for candidate in dict.fromkeys(candidates):
            try:
                cookie = Path(candidate).read_bytes()
            except OSError:
                continue
            _check_ok(conn.command(f"AUTHENTICATE {cookie.hex()}"), "authentication", candidate)
            return
        raise TorControlError(
            f"Cannot read the Tor control cookie ({', '.join(dict.fromkeys(candidates))}). {_GROUP_HINT}"
        )

    if "NULL" in methods:
        _check_ok(conn.command("AUTHENTICATE"), "authentication")
        return

    raise TorControlError(
        "Tor only accepts password authentication on this control connection. "
        "Set CookieAuthentication 1 in torrc and restart Tor."
    )


def request_new_identity(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    cookie_path: str | None = None,
    timeout: float = 15.0,
) -> str:
    """Send SIGNAL NEWNYM and return a description of the endpoint used."""
    conn, endpoint = _connect(host, port, timeout)
    try:
        _authenticate(conn, cookie_path)
        _check_ok(conn.command("SIGNAL NEWNYM"), "SIGNAL NEWNYM")
        return endpoint
    finally:
        conn.close()
