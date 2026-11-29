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


@unittest.skipUnless(BASH, "bash not found; set HERMES_BASH")
class SpawnConversionTest(unittest.TestCase):
    def setUp(self):
        self.proxy = plugin._SubprocessProxy(subprocess)

    def test_shapes(self):
        bash = str(BASH)
        self.assertEqual(
            plugin._bash_c_script([bash, "-c", "echo hi"]), ([bash], "echo hi"))
        self.assertEqual(
            plugin._bash_c_script([bash, "-l", "-c", "echo hi"]), ([bash, "-l"], "echo hi"))
        self.assertIsNone(plugin._bash_c_script([bash, "-s"]))
        self.assertIsNone(plugin._bash_c_script([bash, "-c"]))
        self.assertIsNone(plugin._bash_c_script(["python.exe", "-c", "print(1)"]))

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

    def test_command_stdin_stays_dev_null(self):
        script = 'read x; echo "READ=[$x]"; echo AFTER'
        proc = self.proxy.Popen([str(BASH), "-c", script], **popen_kwargs())
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertEqual(output, "READ=[]\nAFTER\n")

    def test_stdin_data_is_preserved(self):
        proc = self.proxy.Popen(
            [str(BASH), "-c", "cat; echo DONE"], **popen_kwargs(stdin=subprocess.PIPE))
        proc.stdin.write("hello-stdin\n")
        proc.stdin.close()
        rc, output = read_and_wait(proc)
        self.assertEqual(rc, 0)
        self.assertIn("hello-stdin", output)
        self.assertIn("DONE", output)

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

    @unittest.skipUnless(sys.platform == "win32", "bash -c cap is Git-for-Windows specific")
    def test_original_argv_still_overflows(self):
        script = "echo " + "A" * 9000
        result = subprocess.run(
            [str(BASH), "-c", script], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)
        if result.returncode == 0 and result.stdout.strip() == "A" * 9000:
            self.skipTest("this bash does not truncate at the measured limit")
        # rc may still be 0 when the cut lands after the last complete command,
        # so assert the truncation itself rather than a non-zero status.
        self.assertLess(len(result.stdout.strip()), 9000)


@unittest.skipUnless(BASH, "bash not found; set HERMES_BASH")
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
