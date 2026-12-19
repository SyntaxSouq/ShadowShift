"""Unit tests for the ShadowShift Python wrapper (stdlib only)."""

from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

from shadowshift import __version__, cli


class FakeStdin:
    def __init__(self, tty: bool) -> None:
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class FakeCompleted:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode


def run_main(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestMetadata(unittest.TestCase):
    def test_version_flag_constant(self) -> None:
        self.assertEqual(__version__, "2.0.1")

    def test_version_command(self) -> None:
        code, out, _ = run_main(["version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), f"shadowshift {__version__}")

    def test_default_command_prints_version(self) -> None:
        code, out, _ = run_main([])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), f"shadowshift {__version__}")

    def test_argparse_version_flag(self) -> None:
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(f"shadowshift {__version__}", out.getvalue())


class TestBundledData(unittest.TestCase):
    def test_required_scripts_bundled(self) -> None:
        data = cli.data_dir()
        for name in (*cli.INSTALL_FILES, "playwright_example.js"):
            path = data / name
            self.assertTrue(path.is_file(), f"missing bundled file: {path}")
            self.assertGreater(path.stat().st_size, 0)
        self.assertTrue((data / "assets" / "banner.png").is_file())

    def test_scripts_are_the_repo_originals(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        for name in cli.INSTALL_FILES:
            bundled = cli.data_dir() / name
            original = repo_root / name
            if original.is_file() and bundled.exists():
                self.assertEqual(bundled.read_bytes(), original.read_bytes(), name)


class TestDispatch(unittest.TestCase):
    def _dispatch(self, argv: list[str], returncode: int = 0) -> tuple[int, mock.Mock]:
        with (
            mock.patch.object(cli, "_is_linux", return_value=True),
            mock.patch.object(cli, "_require_root", return_value=None),
            mock.patch.object(cli.subprocess, "run", return_value=FakeCompleted(returncode)) as run,
        ):
            code, _, _ = run_main(argv)
        return code, run

    def test_run_default_interval(self) -> None:
        code, run = self._dispatch(["run"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(
            ["bash", str(cli.data_dir() / "shadowshift.sh")], cwd=None, check=False
        )

    def test_run_with_interval(self) -> None:
        code, run = self._dispatch(["run", "15"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(
            ["bash", str(cli.data_dir() / "shadowshift.sh"), "15"], cwd=None, check=False
        )

    def test_status_subcommand(self) -> None:
        code, run = self._dispatch(["status"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(
            ["bash", str(cli.data_dir() / "shadowshift.sh"), "--status"], cwd=None, check=False
        )

    def test_stop_subcommand(self) -> None:
        code, run = self._dispatch(["stop"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(
            ["bash", str(cli.data_dir() / "shadowshift.sh"), "--stop"], cwd=None, check=False
        )

    def test_rotate_subcommand_forwards_options_without_root(self) -> None:
        with (
            mock.patch.object(cli, "_is_linux", return_value=True),
            mock.patch.object(cli, "_require_root") as require_root,
            mock.patch.object(
                cli, "request_new_identity", return_value="unix:/run/tor/control"
            ) as rotate,
        ):
            code, out, _ = run_main(
                [
                    "rotate",
                    "--host",
                    "unix:/run/tor/control",
                    "--port",
                    "9052",
                    "--cookie",
                    "/tmp/cookie",
                    "--timeout",
                    "5",
                ]
            )
        self.assertEqual(code, 0)
        require_root.assert_not_called()
        rotate.assert_called_once_with(
            host="unix:/run/tor/control", port=9052, cookie_path="/tmp/cookie", timeout=5.0
        )
        self.assertIn("unix:/run/tor/control", out)

    def test_rotate_subcommand_defaults(self) -> None:
        with (
            mock.patch.object(cli, "_is_linux", return_value=True),
            mock.patch.object(cli, "_require_root") as require_root,
            mock.patch.object(cli, "request_new_identity", return_value="127.0.0.1:9051") as rotate,
        ):
            code, out, _ = run_main(["rotate"])
        self.assertEqual(code, 0)
        require_root.assert_not_called()
        rotate.assert_called_once_with(host="127.0.0.1", port=9051, cookie_path=None, timeout=15.0)
        self.assertIn("127.0.0.1:9051", out)

    def test_rotate_failure_exits_nonzero_with_reason(self) -> None:
        with (
            mock.patch.object(cli, "_is_linux", return_value=True),
            mock.patch.object(cli, "_require_root"),
            mock.patch.object(
                cli, "request_new_identity", side_effect=cli.TorControlError("Tor is not running")
            ),
        ):
            code, out, err = run_main(["rotate"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Tor is not running", err)

    def test_legacy_flag_shortcuts(self) -> None:
        for flag, expected in (("--status", "--status"), ("--stop", "--stop")):
            code, run = self._dispatch([flag])
            self.assertEqual(code, 0)
            run.assert_called_once_with(
                ["bash", str(cli.data_dir() / "shadowshift.sh"), expected], cwd=None, check=False
            )

    def test_script_failure_propagates(self) -> None:
        code, _ = self._dispatch(["status"], returncode=3)
        self.assertEqual(code, 3)


class TestGuards(unittest.TestCase):
    def test_non_linux_rejected(self) -> None:
        with mock.patch.object(cli, "_is_linux", return_value=False):
            code, _, err = run_main(["status"])
        self.assertEqual(code, 2)
        self.assertIn("requires Linux", err)

    def test_requires_root_non_interactive(self) -> None:
        with (
            mock.patch.object(cli.os, "geteuid", return_value=1000),
            mock.patch.object(cli.sys, "stdin", FakeStdin(False)),
            mock.patch.object(cli.subprocess, "run") as run,
        ):
            code, _, err = run_main(["status"])
        self.assertEqual(code, 1)
        self.assertIn("sudo shadowshift status", err)
        run.assert_not_called()

    def test_reexecs_via_sudo_when_interactive(self) -> None:
        with (
            mock.patch.object(cli.os, "geteuid", return_value=1000),
            mock.patch.object(cli.sys, "stdin", FakeStdin(True)),
            mock.patch.object(cli.os, "execvp", side_effect=OSError("no sudo")) as execvp,
        ):
            code, _, err = run_main(["run", "10"])
        self.assertEqual(code, 1)
        execvp.assert_called_once_with(
            "sudo", ["sudo", cli.sys.executable, "-m", "shadowshift", "run", "10"]
        )
        self.assertIn("Could not run sudo", err)

    def test_root_skips_elevation(self) -> None:
        with (
            mock.patch.object(cli.os, "geteuid", return_value=0),
            mock.patch.object(cli.subprocess, "run", return_value=FakeCompleted(0)) as run,
        ):
            code, _, _ = run_main(["status"])
        self.assertEqual(code, 0)
        run.assert_called_once()


class TestSetup(unittest.TestCase):
    def test_setup_stages_files_and_cleans_up(self) -> None:
        observed: dict[str, object] = {}

        def fake_run(cmd: list[str], cwd: Path | None = None, check: bool = False) -> FakeCompleted:
            observed["cmd"] = cmd
            observed["cwd"] = cwd
            assert cwd is not None
            observed["files"] = sorted(p.name for p in cwd.iterdir())
            observed["modes"] = {p.name: p.stat().st_mode & 0o777 for p in cwd.iterdir()}
            return FakeCompleted(0)

        with (
            mock.patch.object(cli, "_is_linux", return_value=True),
            mock.patch.object(cli.subprocess, "run", side_effect=fake_run),
        ):
            code, _, _ = run_main(["setup"])

        self.assertEqual(code, 0)
        cwd = observed["cwd"]
        assert isinstance(cwd, Path)
        self.assertEqual(Path(observed["cmd"][1]).name, "setup.sh")
        self.assertEqual(observed["files"], sorted(cli.INSTALL_FILES))
        for name in cli.INSTALL_FILES:
            self.assertEqual(observed["modes"][name], 0o755, name)
        self.assertFalse(cwd.exists(), "staging directory should be removed after setup")


if __name__ == "__main__":
    unittest.main()
