"""Run Hermes' generated bash script as ``bash <file>`` instead of ``bash -c``.

Git for Windows' MSYS runtime truncates a ``-c`` argument at about 8 KiB
(measured: 8186 characters). Hermes wraps every terminal command in a generated
script of roughly 1.2 KiB plus the user's command, so a command longer than
roughly 7 KiB is cut off mid-line: the environment snapshot is never refreshed
(exports stop persisting), the CWD marker is lost, and every call exits 2.

This plugin removes the argv limit by writing the generated script to a
temporary file and spawning ``bash <file>`` in place of ``bash -c <script>``.
The script never touches argv, and the child's stdin is left exactly as the
caller configured it - ``DEVNULL`` for normal commands, ``PIPE`` when Hermes
passes ``stdin_data`` (sudo passwords, file operations, large result writes).
No brace-group or ``-s`` stdin trick is needed: the script is read from the
file, so commands inside it keep the stdin they had under ``bash -c``.

Only the exact Hermes shape ``[bash, ("-l"), "-c", script]`` is converted.
Other programs, non-bash Popen calls, ``shell=True``, and non-bash
``executable=`` invocations pass through untouched. The patch is idempotent,
unwraps a previous plugin proxy, and fails closed: if a script cannot be
written or spawned as a file and is too long for a safe ``bash -c`` fallback,
it is refused instead of being run partially. A short script may fall back to
the original invocation. Once Popen returns, bookkeeping and cleanup failures
are logged but never trigger a second spawn.

The temporary script is deleted by a watcher thread once the child exits. If
the watcher cannot start or Hermes itself crashes, the file can remain in the
system temp directory until deleted manually or by OS maintenance; Windows
does not purge ``%TEMP%`` automatically on crash.
"""
from __future__ import annotations

import collections
import logging
import ntpath
import os
import tempfile
import threading

__version__ = "3.1.0"

logger = logging.getLogger(__name__)

_MARKER = "_hermes_bash_script_fix"
_OLD_MARKERS = ("_hermes_bash_s_fix",)
_ENABLED = os.name == "nt" or os.environ.get("HERMES_BASH_SCRIPT_FORCE") == "1"
_BASH_NAMES = frozenset({"bash", "bash.exe"})
# Git for Windows truncates a bash -c argument at 8186 characters (measured).
# Keep a margin so a fallback never lands on the boundary.
_MAX_SAFE_C_ARG = 8000
_EXTENDED_UNC = "\\\\?\\UNC\\"
_EXTENDED = "\\\\?\\"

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
    base = list(args[:-2])
    if len(base) > 2 or (len(base) == 2 and base[1] != "-l"):
        return None
    return base, args[-1]


def _msys_path(path):
    """Convert a Windows path to the ``/c/...`` form Git-Bash opens reliably.

    Extended-length prefixes and UNC shares are normalised because MSYS bash
    does not understand ``\\\\?\\`` and expects ``//server/share`` for UNC.
    """
    path = os.fspath(path)
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if os.name != "nt":
        return path
    if path.startswith("-"):
        path = "./" + path
    original = path
    extended = False
    lowered = path.lower()
    if lowered.startswith(_EXTENDED_UNC.lower()):
        path = "\\\\" + path[len(_EXTENDED_UNC):]
        extended = True
    elif lowered.startswith(_EXTENDED.lower()):
        path = path[len(_EXTENDED):]
        extended = True
    if extended and not ntpath.splitdrive(path)[0]:
        # \\?\Volume{...} and other object-namespace paths have no drive to
        # translate. Never abspath them relative to the cwd; fail closed so
        # the caller can fall back or report the unsupported path.
        raise ValueError(f"unsupported extended-length path: {original}")
    drive, rest = ntpath.splitdrive(ntpath.abspath(path))
    rest = rest.replace("\\", "/")
    if not drive:
        return path.replace("\\", "/")
    if drive.startswith("\\\\"):
        return "//" + drive.lstrip("\\").replace("\\", "/") + rest
    return "/" + drive.rstrip(":").lower() + rest


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _write_script_file(script):
    if "\x00" in script:
        raise ValueError("bash script contains NUL")
    fd, path = tempfile.mkstemp(prefix="hermes-bash-", suffix=".sh")
    try:
        handle = os.fdopen(fd, "wb")
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        _unlink(path)
        raise
    try:
        with handle:
            handle.write(script.encode("utf-8"))
    except BaseException:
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
    try:
        argv = [*base, _msys_path(path)]
    except BaseException:
        _unlink(path)
        raise
    try:
        proc = real.Popen(argv, **kwargs)
    except BaseException:
        _unlink(path)
        raise
    # The command is running now. Never let bookkeeping or cleanup-watcher
    # failures reach the caller's fallback path: that would spawn it twice.
    try:
        proc._hermes_bash_script_argv = argv
        proc._hermes_bash_script_path = path
        _RECENT_SPAWNS.append(tuple(argv))
    except Exception:
        logger.warning("hermes-bash-arglimit-fix: spawn bookkeeping failed", exc_info=True)
    try:
        _cleanup_when_done(proc, path)
    except Exception:
        logger.warning(
            "hermes-bash-arglimit-fix: cleanup watcher failed; temp script remains: %s",
            path,
            exc_info=True,
        )
        try:
            if proc.poll() is not None:
                _unlink(path)
        except Exception:
            pass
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
        if kwargs.get("shell"):
            return real.Popen(args, **kwargs)
        executable = kwargs.get("executable")
        if executable:
            try:
                executable_name = os.path.basename(os.fspath(executable)).lower()
            except TypeError:
                executable_name = ""
            if executable_name not in _BASH_NAMES:
                return real.Popen(args, **kwargs)
        base, script = spec
        if "\x00" in script:
            raise ValueError("hermes-bash-arglimit-fix: refusing a script containing NUL")
        try:
            return _popen_script_file(real, base, script, kwargs)
        except Exception as exc:
            logger.warning(
                "hermes-bash-arglimit-fix: script-file conversion failed; "
                "falling back only if the script fits under %d characters",
                _MAX_SAFE_C_ARG,
                exc_info=True,
            )
            if len(script) <= _MAX_SAFE_C_ARG:
                return real.Popen(args, **kwargs)
            raise RuntimeError(
                "hermes-bash-arglimit-fix: refusing to run a "
                f"{len(script)}-character script through bash -c after conversion failed"
            ) from exc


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
    if isinstance(current, _SubprocessProxy):
        return False
    is_old_proxy = (
        getattr(current, _MARKER, False)
        or any(getattr(current, marker, False) for marker in _OLD_MARKERS)
    )
    if is_old_proxy:
        real = getattr(current, "_real", None)
        if real is None:
            logger.warning("hermes-bash-arglimit-fix: old proxy has no _real; leaving it alone")
            return False
        current = real
    try:
        local_env.subprocess = _SubprocessProxy(current)
    except Exception:
        logger.warning("hermes-bash-arglimit-fix: patch failed", exc_info=True)
        return False
    logger.info("hermes-bash-arglimit-fix: script-file spawn installed (v%s)", __version__)
    return True


def register(ctx=None):
    """Plugin entry point: patch at load time, no hooks or files needed."""
    apply()
