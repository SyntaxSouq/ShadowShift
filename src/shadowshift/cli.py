"""Command-line interface for ShadowShift.

`run`, `status`, `stop` and `setup` wrap the bundled shell scripts; `rotate` is
implemented natively in :mod:`shadowshift.torcontrol`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__
from .torcontrol import DEFAULT_HOST, DEFAULT_PORT, TorControlError, request_new_identity

PROG = "shadowshift"

# Scripts that `setup.sh` expects next to it in its working directory.
INSTALL_FILES = (
    "setup.sh",
    "shadowshift-rotator.sh",
    "shadowshift.service",
    "shadowshift.sh",
)


def data_dir() -> Path:
    """Directory holding the ShadowShift shell scripts.

    Wheels bundle them under ``shadowshift/data``; when running from a source
    checkout they live at the repository root instead.
    """
    bundled = Path(__file__).resolve().parent / "data"
    if bundled.is_dir():
        return bundled
    repo_root = Path(__file__).resolve().parents[2]
    if (repo_root / "shadowshift.sh").is_file():
        return repo_root
    return bundled


def _is_linux() -> bool:
    return sys.platform.startswith("linux")


def _require_root(argv: list[str]) -> int | None:
    """Ensure root privileges, re-executing through sudo when interactive.

    Returns None when already root (caller may continue), otherwise an exit code.
    """
    if os.geteuid() == 0:
        return None

    if not sys.stdin.isatty():
        print(
            f"[!] {PROG} needs root privileges. Re-run with: sudo {PROG} {' '.join(argv)}".rstrip(),
            file=sys.stderr,
        )
        return 1

    print(f"[*] Requesting sudo for: {' '.join([PROG, *argv])}", file=sys.stderr)
    try:
        os.execvp("sudo", ["sudo", sys.executable, "-m", "shadowshift", *argv])
    except OSError as exc:
        print(f"[x] Could not run sudo: {exc}", file=sys.stderr)
        return 1
    return 1  # pragma: no cover - execvp does not return on success


def _run_script(script: Path, args: list[str], cwd: Path | None = None) -> int:
    if not script.is_file():
        print(f"[x] Bundled script not found: {script}", file=sys.stderr)
        return 1
    try:
        completed = subprocess.run(["bash", str(script), *args], cwd=cwd, check=False)
    except KeyboardInterrupt:
        return 130
    return completed.returncode


def cmd_run(interval: str | None) -> int:
    args = [interval] if interval else []
    code = _require_root(["run", *args])
    if code is not None:
        return code
    return _run_script(data_dir() / "shadowshift.sh", args)


def cmd_status() -> int:
    code = _require_root(["status"])
    if code is not None:
        return code
    return _run_script(data_dir() / "shadowshift.sh", ["--status"])


def cmd_stop() -> int:
    code = _require_root(["stop"])
    if code is not None:
        return code
    return _run_script(data_dir() / "shadowshift.sh", ["--stop"])


def cmd_rotate(host: str, port: int, cookie: str | None, timeout: float) -> int:
    """Ask Tor for a new identity (SIGNAL NEWNYM) without touching the proxy.

    Runs as the calling user rather than root: it only needs access to Tor's
    control port/socket and read access to the auth cookie.
    """
    try:
        endpoint = request_new_identity(host=host, port=port, cookie_path=cookie, timeout=timeout)
    except (TorControlError, OSError) as exc:
        print(f"[x] {exc}", file=sys.stderr)
        return 1
    print(f"[+] New Tor identity requested via {endpoint}")
    return 0


def cmd_setup() -> int:
    """Stage the bundled installer files in a scratch dir and run setup.sh."""
    source = data_dir()
    stage = Path(tempfile.mkdtemp(prefix="shadowshift-setup-"))
    try:
        for name in INSTALL_FILES:
            src = source / name
            if not src.is_file():
                print(f"[x] Bundled file missing: {src}", file=sys.stderr)
                return 1
            dst = stage / name
            shutil.copy2(src, dst)
            dst.chmod(0o755)
        return _run_script(stage / "setup.sh", [], cwd=stage)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=(
            "ShadowShift — scheduled Tor circuit rotation for Linux. "
            "Requires Tor, curl, jq, xxd and nc; setup installs them for you."
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"{PROG} {__version__}",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_run = sub.add_parser(
        "run", help="Request a new Tor circuit every N seconds in the foreground"
    )
    p_run.add_argument("interval", nargs="?", help="Seconds between IP changes (default: 10)")

    sub.add_parser("status", help="Show the current public IP through the Tor proxy")
    sub.add_parser("stop", help="Disable the system-wide proxy settings")
    p_rotate = sub.add_parser(
        "rotate", help="Ask Tor for a new identity (NEWNYM); no sudo, no proxy changes"
    )
    p_rotate.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help="Tor control host, or unix:/path (or /path) for a control socket",
    )
    p_rotate.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Tor control port (default: {DEFAULT_PORT})",
    )
    p_rotate.add_argument(
        "--cookie", metavar="PATH", help="Tor control cookie file (autodetected when omitted)"
    )
    p_rotate.add_argument(
        "--timeout", type=float, default=15.0, help="Socket timeout in seconds (default: 15)"
    )
    sub.add_parser(
        "setup", help="Install dependencies, configure Tor and deploy the systemd service"
    )
    sub.add_parser("version", help="Print the ShadowShift version")
    return parser


# Legacy script flags mapped onto subcommands.
SHORTCUTS = {"--status": "status", "--stop": "stop"}


def _normalize(argv: list[str]) -> list[str]:
    """Rewrite legacy flags (--status/--stop) to subcommands."""
    if argv and argv[0] in SHORTCUTS:
        return [SHORTCUTS[argv[0]], *argv[1:]]
    return list(argv)


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(_normalize(raw))

    if args.command in (None, "version"):
        print(f"{PROG} {__version__}")
        return 0

    if not _is_linux():
        print(f"[x] {PROG} requires Linux (detected {sys.platform}).", file=sys.stderr)
        return 2

    if args.command == "rotate":
        return cmd_rotate(args.host, args.port, args.cookie, args.timeout)
    if args.command == "run":
        return cmd_run(args.interval)
    if args.command == "status":
        return cmd_status()
    if args.command == "stop":
        return cmd_stop()
    if args.command == "setup":
        return cmd_setup()

    parser.print_help()
    return 1
