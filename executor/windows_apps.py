"""Look up registered Windows applications without launching a protocol handler."""
from __future__ import annotations

import re

from core.action_policy import check_action
from core.command_control import command_cancelled, cancelled_result
from utils.logger import get_logger

logger = get_logger(__name__)

# Unpackaged apps and web shortcuts use the separately vetted .lnk path.
_PACKAGE_APP = re.compile(r"[A-Za-z0-9.-]+_[A-Za-z0-9]{13}![A-Za-z0-9.-]+")


def _matches(folder, name):
    apps = {}
    for item in folder.Items():
        if command_cancelled():
            break
        if str(item.Name).strip().casefold() != name.strip().casefold():
            continue
        app_id = str(item.Path)
        if not _PACKAGE_APP.fullmatch(app_id):
            # Some shell views expose a parsing path instead of an app ID.
            app_id = str(item.ExtendedProperty("System.AppUserModel.ID"))
        if _PACKAGE_APP.fullmatch(app_id):
            apps[app_id] = item
    return apps


def _launch(folder, name):
    matches = _matches(folder, name)
    if command_cancelled():
        return cancelled_result()
    if not matches:
        return None
    if len(matches) != 1:
        return {"success": False, "status": "clarification_required",
                "message": "Several installed apps share that name. Specify the exact shortcut path."}
    identifier = next(iter(matches))
    denied = check_action("open_executable", {"Installed app": name, "Windows app ID": identifier})
    if denied is not None:
        return denied
    if command_cancelled():
        return cancelled_result()
    current = _matches(folder, name)
    if command_cancelled():
        return cancelled_result()
    if current.keys() != matches.keys():
        return {"success": False, "status": "target_changed",
                "message": "The registered app changed during approval. Try again."}
    # Invoke the shell item's default verb, like double-clicking it in AppsFolder.
    current[identifier].InvokeVerb()
    return {"success": True, "status": "app_launch_requested", "app_used": name.casefold(),
            "message": f"Launch requested for {name}. Check the app window."}


def open_registered_app(name):
    """Use the worker thread's COM apartment. Only a lookup miss allows a shortcut."""
    try:
        import pythoncom
        from win32com.client import Dispatch
    except ImportError:
        return None
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    except pythoncom.com_error as exc:
        # RPC_E_CHANGED_MODE means this thread already uses a different apartment.
        if exc.hresult != -2147417850:
            return None
        initialized = False
    else:
        initialized = True
    folder = None
    try:
        try:
            folder = Dispatch("Shell.Application").NameSpace("shell:AppsFolder")
            if folder is None:
                return None
            return _launch(folder, name)
        except Exception as exc:
            logger.warning("Windows app dispatch unavailable (%s)", type(exc).__name__)
            return {"success": False, "status": "error",
                    "message": "The Windows app request could not be confirmed. Check the Start menu."}
    finally:
        del folder
        if initialized:
            pythoncom.CoUninitialize()
