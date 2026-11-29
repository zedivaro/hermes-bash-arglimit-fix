#!/usr/bin/env python3
"""Regression tests for hermes-bash-arglimit-fix (bash <script-file> spawn).

Run from anywhere:
    python tests/test_bash_script_file.py

Environment overrides:
    HERMES_AGENT_SRC  path to the Hermes source tree
    HERMES_BASH       path to bash.exe to exercise
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SRC = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "hermes-agent"
HERMES_SRC = Path(os.environ.get("HERMES_AGENT_SRC") or DEFAULT_SRC)
if str(HERMES_SRC) not in sys.path:
    sys.path.insert(0, str(HERMES_SRC))

from tools.environments import local as local_env  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "hermes_bash_arglimit_fix", PLUGIN_DIR / "__init__.py")
plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(plugin)
ENABLED = plugin._ENABLED


def find_bash():
    explicit = os.environ.get("HERMES_BASH")
    if explicit and Path(explicit).is_file():
        return Path(explicit)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for pattern in ("hermes/tools/git-*/usr/bin/bash.exe", "hermes/tools/git-*/bin/bash.exe"):
            hits = sorted(Path(local).glob(pattern))
            if hits:
                return hits[-1]
    found = shutil.which("bash")
    return Path(found) if found else None


BASH = find_bash()
LIMIT = 8186  # measured cap on a bash -c argument in Git for Windows (MSYS)
requires_conversion = unittest.skipUnless(
    BASH and ENABLED, "bash conversion unavailable on this platform")


def popen_kwargs(**overrides):
    base = dict(
        text=True, encoding="utf-8", errors="replace",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    base.update(overrides)
    return base


def read_and_wait(proc):
    output = proc.stdout.read()
    proc.stdout.close()
    return proc.wait(), output


def wait_gone(path, timeout=5.0):
    deadline = time.time() + timeout
    while path.exists() and time.time() < deadline:
        time.sleep(0.05)
    return not path.exists()


class _FakeProc:
    """Minimal Popen stand-in for pass-through tests."""

    def __init__(self):
        self.returncode = 0

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0


class _RecordingSubprocess:
    """Records the exact Popen call instead of starting a process."""

    def __init__(self):
        self.calls = []

    def Popen(self, args, *pargs, **kwargs):
        self.calls.append((args, pargs, kwargs))
        return _FakeProc()


class SpawnConversionTest(unittest.TestCase):
    def setUp(self):
        self.proxy = plugin._SubprocessProxy(subprocess)

    def test_shapes(self):
        bash = "bash"
        self.assertEqual(
            plugin._bash_c_script([bash, "-c", "echo hi"]), ([bash], "echo hi"))
        self.assertEqual(
            plugin._bash_c_script([bash, "-l", "-c", "echo hi"]), ([bash, "-l"], "echo hi"))
        self.assertIsNone(plugin._bash_c_script([bash, "-x", "-c", "echo hi"]))
        self.assertIsNone(plugin._bash_c_script([bash, "-s"]))
        self.assertIsNone(plugin._bash_c_script([bash, "-c"]))
        self.assertIsNone(plugin._bash_c_script([bash, "-c", 123]))
        self.assertIsNone(plugin._bash_c_script(["python.exe", "-c", "print(1)"]))

    @requires_conversion
    def test_spawn_uses_script_file(self):
        proc = self.proxy.Popen(
            [str(BASH), "-c", "echo hi"], **popen_kwargs())
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output.strip(), "hi")
        argv = proc._hermes_bash_script_argv
        self.assertNotIn("-c", argv)
        self.assertTrue(argv[-1].endswith(".sh"), argv)
        self.assertTrue(wait_gone(Path(proc._hermes_bash_script_path)))

    @requires_conversion
    def test_command_stdin_stays_dev_null(self):
        script = 'read x; echo "READ=[$x]"; echo AFTER'
        proc = self.proxy.Popen([str(BASH), "-c", script], **popen_kwargs())
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output, "READ=[]\nAFTER\n")

    @requires_conversion
    def test_stdin_data_is_preserved(self):
        proc = self.proxy.Popen(
            [str(BASH), "-c", "cat; echo DONE"], **popen_kwargs(stdin=subprocess.PIPE))
        proc.stdin.write("hello-stdin\n")
        proc.stdin.close()
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertIn("hello-stdin", output)
        self.assertIn("DONE", output)

    @requires_conversion
    def test_payload_over_the_argv_limit(self):
        body = "echo " + "A" * 9000
        proc = self.proxy.Popen([str(BASH), "-c", body], **popen_kwargs())
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output.strip(), "A" * 9000)

    def test_non_bash_popen_is_untouched(self):
        proc = self.proxy.Popen(
            [sys.executable, "-c", "print(123)"], **popen_kwargs())
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output.strip(), "123")
        self.assertFalse(hasattr(proc, "_hermes_bash_script_argv"))

    def test_shell_true_passthrough(self):
        recorder = _RecordingSubprocess()
        proxy = plugin._SubprocessProxy(recorder)
        with mock.patch.object(plugin, "_ENABLED", True):
            proc = proxy.Popen(
                ["bash", "-c", "echo hi"], shell=True, **popen_kwargs())
        self.assertEqual(len(recorder.calls), 1)
        self.assertFalse(hasattr(proc, "_hermes_bash_script_argv"))

    def test_non_bash_executable_passthrough(self):
        recorder = _RecordingSubprocess()
        proxy = plugin._SubprocessProxy(recorder)
        with mock.patch.object(plugin, "_ENABLED", True):
            proc = proxy.Popen(
                ["bash", "-c", "echo hi"],
                executable=sys.executable, **popen_kwargs())
        self.assertEqual(len(recorder.calls), 1)
        self.assertFalse(hasattr(proc, "_hermes_bash_script_argv"))

    @requires_conversion
    def test_long_script_write_failure_fails_closed(self):
        with mock.patch.object(
                plugin, "_write_script_file",
                side_effect=OSError("disk full")):
            with self.assertRaises(RuntimeError):
                self.proxy.Popen(
                    [str(BASH), "-c", "echo " + "A" * 9000], **popen_kwargs())

    @requires_conversion
    def test_short_script_write_failure_falls_back(self):
        with mock.patch.object(
                plugin, "_write_script_file",
                side_effect=OSError("disk full")):
            proc = self.proxy.Popen(
                [str(BASH), "-c", "echo fallback-ok"], **popen_kwargs())
            rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output.strip(), "fallback-ok")
        self.assertFalse(hasattr(proc, "_hermes_bash_script_argv"))

    @requires_conversion
    def test_cleanup_watcher_failure_does_not_duplicate(self):
        script_path = None
        rc = None
        runs = None
        with mock.patch.object(
                plugin, "_cleanup_when_done",
                side_effect=RuntimeError("cannot start cleanup thread")):
            try:
                with tempfile.TemporaryDirectory(
                        prefix=".bash-script-test-", dir=PLUGIN_DIR) as td:
                    marker = Path(td) / "runs.txt"
                    target = plugin._msys_path(str(marker))
                    body = "printf 'x\\n' >> '" + target + "'"
                    proc = self.proxy.Popen(
                        [str(BASH), "-c", body], **popen_kwargs())
                    rc, _ = read_and_wait(proc)
                    script_path = getattr(
                        proc, "_hermes_bash_script_path", None)
                    time.sleep(0.3)
                    runs = (
                        marker.read_text(encoding="utf-8").count("x")
                        if marker.exists() else 0
                    )
            finally:
                if script_path is not None:
                    Path(script_path).unlink(missing_ok=True)
        self.assertEqual(rc, 0)
        self.assertEqual(runs, 1)

    @requires_conversion
    def test_nul_script_is_rejected(self):
        with self.assertRaises(ValueError):
            self.proxy.Popen(
                [str(BASH), "-c", "echo hi\x00bad"], **popen_kwargs())

    def test_write_script_file_closes_fd_when_fdopen_fails(self):
        real_close = os.close
        real_mkstemp = plugin.tempfile.mkstemp
        closed = []
        created = []

        def tracking_close(fd):
            closed.append(fd)
            return real_close(fd)

        def tracking_mkstemp(*args, **kwargs):
            fd, path = real_mkstemp(*args, **kwargs)
            created.append(fd)
            return fd, path

        def bad_fdopen(fd, *args, **kwargs):
            raise OSError("fdopen failed")

        with tempfile.TemporaryDirectory(
                prefix=".bash-script-test-", dir=PLUGIN_DIR) as td:
            with mock.patch.object(plugin.tempfile, "tempdir", td), \
                    mock.patch.object(plugin.tempfile, "mkstemp",
                                      tracking_mkstemp), \
                    mock.patch.object(plugin.os, "fdopen", bad_fdopen), \
                    mock.patch.object(plugin.os, "close", tracking_close):
                with self.assertRaises(OSError):
                    plugin._write_script_file("echo hi")
            self.assertEqual(list(Path(td).glob("hermes-bash-*.sh")), [])
        self.assertEqual(len(created), 1)
        self.assertEqual(closed, created)

    def test_write_script_file_rejects_nul(self):
        with self.assertRaises(ValueError):
            plugin._write_script_file("echo hi\x00bad")

    @unittest.skipUnless(os.name == "nt", "Windows path conversion")
    def test_msys_path_variants(self):
        self.assertEqual(plugin._msys_path(r"C:\Users\x\a.sh"), "/c/Users/x/a.sh")
        self.assertEqual(
            plugin._msys_path(r"\\server\share\dir\a.sh"),
            "//server/share/dir/a.sh")
        self.assertEqual(
            plugin._msys_path(r"\\?\C:\Users\x\a.sh"), "/c/Users/x/a.sh")
        self.assertEqual(
            plugin._msys_path(r"\\?\UNC\server\share\a.sh"),
            "//server/share/a.sh")
        self.assertEqual(
            plugin._msys_path(r"\\?\unc\server\share\a.sh"),
            "//server/share/a.sh")
        with self.assertRaises(ValueError):
            plugin._msys_path(r"\\?\Volume{GUID}\tmp\a.sh")

    def test_apply_unwraps_old_proxy(self):
        old = local_env.subprocess

        class _OldProxy:
            _hermes_bash_s_fix = True

            def __init__(self, real):
                self._real = real

        try:
            local_env.subprocess = _OldProxy(old)
            self.assertTrue(plugin.apply())
            patched = local_env.subprocess
            self.assertIsInstance(patched, plugin._SubprocessProxy)
            self.assertIs(patched._real, old)
        finally:
            local_env.subprocess = old

    def test_apply_is_idempotent(self):
        old = local_env.subprocess
        try:
            local_env.subprocess = old
            self.assertTrue(plugin.apply())
            patched = local_env.subprocess
            self.assertIsInstance(patched, plugin._SubprocessProxy)
            self.assertFalse(plugin.apply())
            self.assertIs(local_env.subprocess, patched)
        finally:
            local_env.subprocess = old

    @requires_conversion
    @unittest.skipUnless(sys.platform == "win32", "bash -c cap is Git-for-Windows specific")
    def test_original_argv_still_overflows(self):
        marker = "TRUNCATION-MARKER"
        script = "echo " + marker + "; echo " + "A" * 9000
        result = subprocess.run(
            [str(BASH), "-c", script], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)
        if (result.returncode == 0
                and result.stdout.strip() == marker + "\n" + "A" * 9000):
            self.skipTest("this bash does not truncate at the measured limit")
        # rc may still be 0 when the cut lands after the last complete command,
        # so assert partial output rather than a non-zero status. The marker
        # proves bash started; a missing marker means the spawn itself failed.
        self.assertIn(marker, result.stdout)
        self.assertGreater(result.stdout.count("A"), 0)
        self.assertLess(result.stdout.count("A"), 9000)


@unittest.skipUnless(BASH, "bash not found; set HERMES_BASH")
@unittest.skipUnless(ENABLED, "plugin conversion disabled on this platform")
class LocalEnvironmentIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_subprocess = local_env.subprocess
        plugin.apply()

    @classmethod
    def tearDownClass(cls):
        local_env.subprocess = cls._old_subprocess

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix=".bash-script-test-", dir=PLUGIN_DIR)
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip(self):
        plugin._RECENT_SPAWNS.clear()
        env = local_env.LocalEnvironment(cwd=str(self.dir), timeout=60)
        try:
            result = env.execute('printf "MODE=%s\\n" "${BASH_EXECUTION_STRING-UNSET}"')
            self.assertEqual(result["returncode"], 0, result["output"])
            self.assertEqual(result["output"].strip(), "MODE=UNSET")

            result = env.execute("echo hi")
            self.assertEqual(result["returncode"], 0, result["output"])
            self.assertEqual(result["output"].strip(), "hi")

            big = "A" * 9000
            result = env.execute("echo " + big)
            self.assertEqual(result["returncode"], 0, result["output"][:200])
            self.assertEqual(result["output"].strip(), big)

            env.execute("export ARGLIMIT_PROBE=ok")
            result = env.execute('printf "%s" "$ARGLIMIT_PROBE"')
            self.assertEqual(result["output"], "ok")

            result = env.execute("false")
            self.assertEqual(result["returncode"], 1)

            result = env.execute("echo hi | cat")
            self.assertEqual(result["output"].strip(), "hi")

            result = env.execute("cat", stdin_data="hello-stdin\n")
            self.assertEqual(result["returncode"], 0, result["output"])
            self.assertIn("hello-stdin", result["output"])

            result = env.execute("pwd")
            self.assertIn(self.dir.name, result["output"])
        finally:
            env.cleanup()

        self.assertTrue(plugin._RECENT_SPAWNS)
        for argv in plugin._RECENT_SPAWNS:
            self.assertNotIn("-c", argv)
            self.assertTrue(argv[-1].endswith(".sh"), argv)


if __name__ == "__main__":
    unittest.main(verbosity=2)
