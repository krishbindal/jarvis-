"""Opt-in Python runner. Isolated cwd and filtered env, NOT an OS sandbox."""
from __future__ import annotations

import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict

from core.action_policy import ApprovalPreview, check_action
from core.command_control import command_cancelled

_TIMEOUT = 30
_OUTPUT_LIMIT = 64 * 1024

# Only OS plumbing is inherited, not provider keys, tokens or passwords.
_SAFE_ENV_KEYS = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "HOME", "USERPROFILE",
)


def _child_environment() -> Dict[str, str]:
    environment = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONNOUSERSITE"] = "1"
    return environment


def _run_script(script: Path) -> dict:
    """Bound combined output in memory while keeping Stop responsive."""
    with subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", str(script)],
        cwd=script.parent, env=_child_environment(), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    ) as process:
        captured = []
        finished = threading.Event()

        def collect():
            try:
                with process.stdout as pipe:
                    captured.append(pipe.read(_OUTPUT_LIMIT + 1))
            except OSError:
                pass
            finally:
                finished.set()

        failure = None
        try:
            threading.Thread(target=collect, name="script-output", daemon=True).start()
            deadline = time.monotonic() + _TIMEOUT
            while process.poll() is None:
                if command_cancelled():
                    failure = ("cancelled", "Stop requested")
                    break
                if finished.is_set() and (not captured or len(captured[0]) > _OUTPUT_LIMIT):
                    break
                if time.monotonic() >= deadline:
                    failure = ("timeout", "Script timed out")
                    break
                try:
                    process.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

        if failure:
            status, reason = failure
            return {"success": False, "status": status,
                    "message": f"{reason}. The interpreter stopped. Earlier effects or child processes may remain."}
        if not finished.wait(0.5) or not captured:
            return {"success": False, "status": "error", "message": "Could not confirm complete script output."}
        if len(captured[0]) > _OUTPUT_LIMIT:
            return {"success": False, "status": "output_limit",
                    "message": "Script output exceeded 64 KiB. Side effects are unverified."}
        output = captured[0].decode("utf-8", "replace").strip()
        success = process.returncode == 0
        return {
            "success": success, "status": "success" if success else "error",
            "message": ("Python exited successfully. External effects were not verified."
                        if success else f"Script exited with code {process.returncode}"),
            "output": output or "(no output)",
        }


def run_python_code(code: str) -> Dict[str, Any]:
    """Run user-approved opt-in code in a temporary directory.

    WARNING: this is not a security sandbox. The subprocess can access all
    files, network interfaces and permissions available to the parent user.
    Never enable for untrusted or model-generated code without independent approval.
    """
    from config import ALLOW_CODE_EXECUTION

    if not ALLOW_CODE_EXECUTION:
        return {
            "success": False,
            "status": "disabled",
            "message": "Python execution is disabled. Set JARVIS_ALLOW_CODE_EXECUTION=1 only if you trust the code.",
        }
    if type(code) is not str or not code.strip() or len(code) > 20000:
        return {"success": False, "status": "error", "message": "Python source must be 1–20,000 characters."}

    # Keep the reviewed text and interpreter input equivalent. Reject hidden
    # controls, bidi overrides and source encoding cookies before displaying it.
    code = code.replace("\r\n", "\n")
    if (any(not c.isprintable() and c not in "\n\t" for c in code)
            or any(re.match(r"^[ \t]*#.*?coding[:=]", line) for line in code.split("\n", 2)[:2])):
        return {"success": False, "status": "invalid_source",
                "message": "Use plain UTF-8 Python without encoding declarations or hidden controls."}

    preview = ApprovalPreview(f"Run {len(code)} characters of Python with your account permissions", code)
    denied = check_action("execute_python", preview)
    if denied is not None:
        return denied
    try:
        with tempfile.TemporaryDirectory(prefix="jarvis_exec_") as folder:
            script = Path(folder) / "script.py"
            script.write_bytes(code.encode("utf-8"))
            if command_cancelled():
                return {"success": False, "status": "cancelled", "message": "Stopped before Python started."}
            return _run_script(script)
    except (OSError, subprocess.SubprocessError):
        return {"success": False, "status": "error", "message": "Python run or cleanup failed. Check local state."}
