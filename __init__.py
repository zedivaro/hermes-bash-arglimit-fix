"""Run Hermes' generated bash script as ``bash <file>`` instead of ``bash -c``.

Git for Windows' MSYS runtime truncates a ``-c`` argument at about 8 KiB
(measured: 8186 bytes). Hermes wraps every terminal command in a generated
script of roughly 2-3 KiB plus the user's command, so any command longer than
~5 KiB is cut off mid-line: the environment snapshot is never refreshed
(exports stop persisting), the CWD marker is lost, and every call exits 2.

This plugin removes the argv limit by writing the generated script to a
temporary file and spawning ``bash <file>`` in place of ``bash -c <script>``.
The script never touches argv, and the child's stdin is left exactly as the
caller configured it - ``DEVNULL`` for normal commands, ``PIPE`` when Hermes
passes ``stdin_data`` (sudo passwords, file operations, large result writes).
No brace-group or ``-s`` stdin trick is needed: the script is read from the
file, so commands inside it keep the stdin they had under ``bash -c``.

Only the exact Hermes shape ``[bash, ("-l"), "-c", script]`` is converted.
Other programs, non-bash Popen calls and non-``-c`` invocations pass through
untouched. The patch is idempotent and fails open: if writing or spawning the
temporary script raises, the original ``bash -c`` invocation still runs.

The temporary script is deleted by a watcher thread once the child exits. If
Hermes itself crashes the file can remain in the system temp directory, which
the OS cleans up.
"""
from __future__ import annotations

import collections
import logging
import os
import tempfile
import threading

__version__ = "3.0.0"

logger = logging.getLogger(__name__)

_MARKER = "_hermes_bash_script_fix"
_ENABLED = os.name == "nt" or os.environ.get("HERMES_BASH_SCRIPT_FORCE") == "1"
_BASH_NAMES = frozenset({"bash", "bash.exe"})

# Small ring buffer for diagnostics/tests: argv of converted spawns.
_RECENT_SPAWNS: collections.deque = collections.deque(maxlen=32)


def _bash_c_script(args):
    """Return ``(base_argv, script)`` for Hermes' ``bash -c`` spawn, else None.

    ``base_argv`` is the argv without ``-c`` and the script; adding a script
    path to it produces the replacement invocation.
    """
    if not isinstance(args, (list, tuple)) or len(args) < 3:
        return None
    if args[-2] != "-c" or not isinstance(args[-1], str):
        return None
    exe = os.path.basename(str(args[0])).lower()
    if exe not in _BASH_NAMES:
        return None
    return list(args[:-2]), args[-1]


def _msys_path(path):
    """Convert a Windows path to the ``/c/...`` form Git-Bash opens reliably."""
    if os.name != "nt":
        return path
    drive, rest = os.path.splitdrive(os.path.abspath(path))
    if not drive:
        return path.replace("\\", "/")
    return "/" + drive.rstrip(":").lower() + rest.replace("\\", "/")


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _write_script_file(script):
    fd, path = tempfile.mkstemp(prefix="hermes-bash-", suffix=".sh")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(script.encode("utf-8"))
    except Exception:
        _unlink(path)
        raise
    return path


def _cleanup_when_done(proc, path):
    def _cleaner():
        try:
            proc.wait()
        except Exception:
            pass
        _unlink(path)

    threading.Thread(target=_cleaner, name="hermes-bash-script-cleanup", daemon=True).start()


def _popen_script_file(real, base, script, kwargs):
    path = _write_script_file(script)
    argv = [*base, _msys_path(path)]
    try:
        proc = real.Popen(argv, **kwargs)
    except Exception:
        _unlink(path)
        raise
    proc._hermes_bash_script_argv = argv
    proc._hermes_bash_script_path = path
    _RECENT_SPAWNS.append(tuple(argv))
    _cleanup_when_done(proc, path)
    return proc


class _SubprocessProxy:
    """Forward every attribute to the real module, intercepting ``Popen``."""

    _hermes_bash_script_fix = True

    def __init__(self, real):
        object.__setattr__(self, "_real", real)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_real"), name)

    def Popen(self, args, *pargs, **kwargs):
        real = object.__getattribute__(self, "_real")
        if not _ENABLED or pargs:
            # Positional Popen parameters are not the shape Hermes uses; leave
            # them to the real implementation rather than guessing.
            return real.Popen(args, *pargs, **kwargs)
        try:
            spec = _bash_c_script(args)
        except Exception:
            spec = None
        if spec is None:
            return real.Popen(args, **kwargs)
        base, script = spec
        try:
            return _popen_script_file(real, base, script, kwargs)
        except Exception:
            # Fail open: the original invocation still runs (and may truncate,
            # exactly as without this plugin).
            logger.warning(
                "hermes-bash-arglimit-fix: script-file conversion failed; using bash -c",
                exc_info=True,
            )
            return real.Popen(args, **kwargs)


def apply():
    """Install the script-file spawn proxy once. Returns True if patched now."""
    try:
        from tools.environments import local as local_env
    except Exception:
        logger.warning("hermes-bash-arglimit-fix: cannot import tools.environments.local", exc_info=True)
        return False
    current = getattr(local_env, "subprocess", None)
    if current is None:
        logger.warning("hermes-bash-arglimit-fix: local.subprocess not found; leaving it alone")
        return False
    if (isinstance(current, _SubprocessProxy)
            or getattr(current, _MARKER, False)
            or getattr(current, "_hermes_bash_s_fix", False)):
        return False
    try:
        local_env.subprocess = _SubprocessProxy(current)
    except Exception:
        logger.warning("hermes-bash-arglimit-fix: patch failed", exc_info=True)
        return False
    logger.info("hermes-bash-arglimit-fix: bash script-file spawn installed")
    return True


def register(ctx=None):
    """Plugin entry point: patch at load time, no hooks or files needed."""
    apply()
