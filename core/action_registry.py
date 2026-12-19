from __future__ import annotations

"""
Central Action Registry with Self-Healing Execution Engine.

Phase 4:  Centralized execution logic
Phase 7:  Error handling — wrap all executors in try/except
Phase 10: Self-healing — retry with fallback chain
Phase 14: Clean architecture — separate executor from parser
"""

import sys
import os
import subprocess
import logging
import traceback
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional

from skills import execute_skill
from executor.system_executor import _native_open, _file_identity, IS_WINDOWS
from executor.browser_apps import windows_browser_path

from core.mcp_hub import MCPHub, NoopMCPHub, get_mcp_hub
from brain.screen_observation import describe_current_screen
from core.action_policy import check_action
from core.privacy import redact
from core.app_names import BROWSER_APPS, app_operand, resolve_app
from core.execution_evidence import normalize_executor_result
from core.target_safety import authorize_open_target

from executor.calculator import calculate
from executor.conversion_executor import CONVERSION_HANDLERS
from core.conversion_catalog import conversion_help
from executor.download_executor import download_file, download_video
from executor.n8n_executor import trigger_workflow
from executor.python_runner import run_python_code
from executor.system_executor import (
    copy_file,
    create_folder,
    delete_file,
    default_directory,
    file_info,
    list_files,
    move_file,
    rename_file,
    search_file,
    open_app,
    media_control,
    power_state,
    capture_screen,
    quick_search,
    run_system_check,
    kill_process,
)

logger = logging.getLogger("jarvis.executor")


# ----------------------------------------------------------─
# Dynamic Handlers
# ----------------------------------------------------------─

def _chat_handler(target: str) -> Dict[str, Any]:
    """Handle conversational/greeting messages with varied responses."""
    _RESPONSES = {
        "hi":            "Hey there! How can I help?",
        "hello":         "Hello! What can I do for you?",
        "hey":           "Hey! I'm listening.",
        "yo":            "Yo! What's up?",
        "hola":          "Hola! How can I assist you?",
        "how are you":   "I'm running at peak performance! What do you need?",
        "how r u":       "Doing great! What can I do for you?",
        "thanks":        "You're welcome! Anything else?",
        "thank you":     "Happy to help!",
        "bye":           "See you later! Just call me when you need me.",
        "goodbye":       "Goodbye! I'll be here when you need me.",
        "see you":       "See you! I'll be ready when you're back.",
        "good morning":  "Good morning! Ready to get things done.",
        "good evening":  "Good evening! How can I help?",
        "good afternoon":"Good afternoon! What's on the agenda?",
        "good night":    "Good night! Sweet dreams.",
        "sup":           "Not much! What do you need?",
        "what's up":     "All systems nominal! How can I help?",
    }
    msg = _RESPONSES.get(target, "Hi! I'm Jarvis, your Dexter Copilot. How can I help you?")
    return {"success": True, "status": "success", "message": msg, "output": "greeting"}


def _system_check_handler(target: str) -> Dict[str, Any]:
    """Execute the Sentinel Protocol (Master Diagnostic)."""
    try:
        repo_root = Path(__file__).resolve().parents[1]
        res = subprocess.check_output(
            [sys.executable, "-m", "diagnostics.jarvis_master_check"],
            cwd=str(repo_root),
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        return {
            "success": True,
            "status": "diagnostic_report_generated",
            "message": (
                "Jarvis generated a non-invasive setup report. This does NOT "
                "verify microphone, speakers, AI providers, or production readiness."
            ),
            "output": res,
        }
    except Exception as e:
        return {"success": False, "status": "error", "message": f"Diagnostic failure: {e}"}


def _code_executable():
    """Select a native VS Code install without Windows command-wrapper lookup."""
    if os.name != "nt":
        return "code"
    for variable, folder in (("LOCALAPPDATA", "Programs"), ("ProgramFiles", ""), ("ProgramFiles(x86)", "")):
        root = Path(os.environ.get(variable, ""))
        if not root.is_absolute():
            continue
        exe = root / folder / "Microsoft VS Code" / "Code.exe"
        if exe.is_file() and not exe.is_symlink():
            return str(exe)
    raise FileNotFoundError("No supported VS Code installation found.")


def _open_dynamic_handler(target: str, extra: Optional[Dict] = None) -> Dict[str, Any]:
    """Honor the requested handler. A rejected launch must not switch applications."""
    from core.command_control import cancelled_result, command_cancelled
    extra = extra or {}
    app = extra.get("app", "")
    resolved_type = extra.get("resolved_type", "url")
    denied = authorize_open_target(target, resolved_type)
    if denied is not None:
        return denied

    if command_cancelled():
        return cancelled_result()
    if resolved_type == "file" and not Path(target).exists():
        return {"success": False, "status": "not_found", "message": "The requested local file is missing."}

    if not isinstance(app, str):
        return {"success": False, "status": "invalid_request", "message": "Supply an application name."}
    app = resolve_app(app)
    try:
        if not app:
            _native_open(target)
        elif app in BROWSER_APPS:
            if IS_WINDOWS:
                executable = windows_browser_path(app)
                if not executable:
                    raise FileNotFoundError("Requested browser unavailable")
                if command_cancelled():
                    return cancelled_result()
                identity = _file_identity(executable)
                denied = check_action("open_executable", {"Browser": str(executable), "Destination": target})
                if denied is not None:
                    return denied
                if executable.resolve(strict=True) != executable or _file_identity(executable) != identity:
                    return {"success": False, "status": "target_changed",
                            "message": "The browser changed during approval. Check the installation and retry."}
                if command_cancelled():
                    return cancelled_result()
                subprocess.Popen([str(executable), target])
            else:
                browser = webbrowser.get(app)
                if command_cancelled():
                    return cancelled_result()
                if not browser.open(target):
                    raise RuntimeError("Browser rejected the request")
        elif app == "code" and resolved_type == "file":
            editor = _code_executable()
            if command_cancelled():
                return cancelled_result()
            subprocess.Popen([editor, target])
        else:
            return {"success": False, "status": "unsupported_application",
                    "message": "That application is unsupported for this target. Specify another application."}
    except Exception as exc:
        logger.warning("[EXEC] Launch failed (%s)", type(exc).__name__)
        return {"success": False, "status": "open_failed",
                "message": ("Launch failed in the requested app. Check the installation or choose another app."
                            if app else "Launch failed. Check your default application settings.")}

    web = resolved_type == "url"
    return {"success": True, "status": "browser_open_requested" if web else "submitted",
            "app_used": app or None, "output": target,
            "message": ("Browser request sent. Check the tab to confirm the page loaded." if web else
                        "File open requested. Check the destination window.")}


def _open_url_handler(target: str) -> Dict[str, Any]:
    """Legacy compat: open URL with system default."""
    return _open_dynamic_handler(target, extra={"resolved_type": "url"})


def _open_folder_handler(target: str) -> Dict[str, Any]:
    """Open a folder with the OS default file manager (no shell)."""
    if not isinstance(target, str) or not target.strip():
        return {"success": False, "status": "invalid_folder", "message": "Specify an existing folder."}
    denied = authorize_open_target(target, "file")
    if denied is not None:
        return denied
    try:
        path = Path(target).expanduser().resolve(strict=True)
        if not path.is_dir():
            return {"success": False, "status": "invalid_folder", "message": "The target is not a folder."}
        from core.command_control import cancelled_result, command_cancelled
        if command_cancelled():
            return cancelled_result()
        _native_open(str(path))
        return {"success": True, "status": "success",
                "message": f"Opening folder: {path}", "output": str(path)}
    except Exception as exc:
        logger.warning("[EXEC] Folder open failed: %s", exc)
        return {"success": False, "status": "error", "message": str(exc)}


# ----------------------------------------------------------─
# Safe Executor Wrapper (Phase 7 — Error Handling)
# ----------------------------------------------------------─

def _safe_exec(func, *args, **kwargs) -> Dict[str, Any]:
    """Wrap any executor function in try/except with structured error info."""
    try:
        value = func(*args, **kwargs)
        return normalize_executor_result(value, getattr(func, "__name__", "action"))
    except Exception as exc:
        logger.error("[EXEC] Action raised an exception: %s", exc, exc_info=True)
        return {
            "success": False,
            "status": "error",
            "message": "The action failed. Check the local diagnostic logs.",
        }


# ----------------------------------------------------------─
# Action Registry
# ----------------------------------------------------------─

ACTION_REGISTRY = {
    # File operations
    "list_files": list_files,
    "create_folder": create_folder,
    "delete_file": delete_file,
    "move_file": move_file,
    "copy_file": copy_file,
    "rename_file": rename_file,
    "search_file": search_file,
    "file_info": file_info,
    # Downloads
    "download_file": download_file,
    "download_video": download_video,
    # Conversions
    **CONVERSION_HANDLERS,
    "conversion_help": conversion_help,
    "calculate": calculate,
    "unsupported_conversion": lambda _: {"success": False, "status": "unsupported",
                                          "message": "Unsupported output format. Ask for file conversions."},
    # Automation
    "trigger_n8n": trigger_workflow,
    # Apps & URLs
    "open_app": open_app,
    "open_url": _open_url_handler,
    "open_folder": _open_folder_handler,
    "open_dynamic": None,  # Routed specially
    "kill_process": kill_process,
    # System
    "media_control": media_control,
    "power_state": power_state,
    "capture_screen": capture_screen,
    "describe_screen": describe_current_screen,
    "quick_search": quick_search,
    # Conversation
    "chat": _chat_handler,
    "system_check": _system_check_handler,
    "set_personality": lambda target: __import__("memory.personality", fromlist=["set_personality_handler"]).set_personality_handler(target),
    "self_reflect": lambda target: __import__("memory.personality", fromlist=["run_self_reflection"]).run_self_reflection(),
    # Phase 35: Advanced Tools
    "execute_python": run_python_code,
    "get_ui_tree": lambda target: __import__("executor.agent_tools", fromlist=["get_ui_tree"]).get_ui_tree(),
    "click_element": lambda target: __import__("executor.agent_tools", fromlist=["click_element"]).click_element(target),
}


# ----------------------------------------------------------─
# Executor (Phase 4 + Phase 7 + Phase 10)
# ----------------------------------------------------------─

# These exact built-ins check approval at the point of use, even for
# direct callers. Replacing one in the registry must not skip approval.
_GUARDED_HANDLERS = {
    "create_folder": create_folder, "delete_file": delete_file, "copy_file": copy_file,
    "move_file": move_file, "rename_file": rename_file, "kill_process": kill_process,
    "power_state": power_state, "execute_python": run_python_code,
    "download_file": download_file, "download_video": download_video,
    **CONVERSION_HANDLERS,
}


def _approved_file_action(action: str, paths: dict) -> Dict[str, Any]:
    """Dispatch the same ordered path arguments the confirmation describes."""
    paths = {label: os.fspath(path) if isinstance(path, os.PathLike) else path for label, path in paths.items()}
    args = tuple(paths.values())
    if not all(isinstance(path, str) and path.strip() for path in args):
        return {"success": False, "status": "invalid_request", "message": "A file path or name is missing."}
    handler = ACTION_REGISTRY[action]
    if handler is not _GUARDED_HANDLERS[action]:
        denied = check_action(action, paths)
        if denied is not None:
            return denied
    return _safe_exec(handler, *args)


def execute_action(
    action: str,
    target: str = "",
    extra: Optional[Dict[str, Any]] = None,
    previous_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Execute a routed action with plugin system support and fallback logic."""
    if extra is None:
        extra = {}
    elif not isinstance(extra, dict):
        return {"success": False, "status": "invalid_payload", "message": "Action parameters must be an object."}

    # Normalize only app names. Never rewrite Python, paths, URLs or messages:
    # '=' and punctuation can be legitimate user input.
    if action in ("open_app", "kill_process") and isinstance(target, str):
        target = app_operand(target)

    # Do not log complete Python scripts (they may contain credentials).
    from config import LOG_COMMAND_TEXT
    if action in {"execute_python", "skill:communication"} or not LOG_COMMAND_TEXT:
        display_target = f"<{len(str(target))} characters; private>"
    else:
        display_target = redact(str(target))[:160]
    logger.info("[EXEC] action=%s target=%r", action, display_target)

    if action in ("move_file", "copy_file"):
        return _approved_file_action(action, {"Source": extra.get("source"), "Destination": target})
    if action == "rename_file":
        return _approved_file_action(action, {"File": target, "New name": extra.get("new_name")})
    if action == "create_folder":
        return _approved_file_action(action, {"Folder name": target, "Parent": extra.get("path") or str(default_directory())})
    if action == "delete_file":
        return _approved_file_action(action, {"File": target})

    # Approval is controlled by the local Qt dialog, never by model-provided extra.
    # These executors ask at the point of use, including direct calls.
    if action in _GUARDED_HANDLERS and ACTION_REGISTRY.get(action) is _GUARDED_HANDLERS[action]:
        if action == "convert_to_txt" and "pages" in extra:
            return _safe_exec(_GUARDED_HANDLERS[action], target, pages=extra["pages"] or "")
        return _safe_exec(_GUARDED_HANDLERS[action], target)
    if action == "trigger_n8n" and ACTION_REGISTRY.get(action) is trigger_workflow:
        return _safe_exec(trigger_workflow, target, extra)
    if action.startswith("mcp:"):
        handler = get_mcp_hub().call_tool
        if getattr(handler, "__func__", None) not in (MCPHub.call_tool, NoopMCPHub.call_tool):
            denied = check_action(action, target)
            if denied is not None:
                return denied
        return _safe_exec(handler, action, extra)
    if action not in {"capture_screen", "click_element", "get_ui_tree"} and not action.startswith("skill:"):
        denied = check_action(action, target)
        if denied is not None:
            return denied

    # -- 1.5 Skill Handlers (Phase 16) ----------------------─
    if action.startswith("skill:"):
        skill_name = action.replace("skill:", "")
        logger.info(f"[EXEC] Routing to skill: {skill_name}")
        return _safe_exec(execute_skill, skill_name, target, extra)

    # -- 2. Special Handlers ----------------------------------
    if action == "open_dynamic":
        return _safe_exec(_open_dynamic_handler, target, extra)
    if action == "open_url" and "app" in extra and ACTION_REGISTRY.get(action) is _open_url_handler:
        return _safe_exec(_open_dynamic_handler, target, {"resolved_type": "url", "app": extra["app"]})

    # -- 3. Registry Checks ----------------------------------─
    func = ACTION_REGISTRY.get(action)
    if not func:
        logger.error(f"[EXEC] Unsupported action: {action}")
        return {"success": False, "status": "error", "message": f"Unsupported action: {action}"}

    # -- Route with proper argument shapes --------------------─
    if action == "search_file":
        return _safe_exec(func, target, extra.get("root_path", ""))
    if action == "trigger_n8n":
        return _safe_exec(func, target, extra)
    return _safe_exec(func, target)
