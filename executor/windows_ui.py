"""Bounded Windows UI Automation reads and one-shot control invocation."""
from dataclasses import dataclass
from itertools import islice

from core.command_control import cancelled_result, command_cancelled
from executor.keyboard_focus import keyboard_focus, select_destination, wait_for_destination

_MAX_SEARCH_CONTROLS = 256


def _failure(status, message):
    return {"success": False, "status": status, "message": message}


def _walk(control, depth):
    """Visit controls lazily so the caller's budget bounds native traversal too."""
    if command_cancelled():
        return
    yield control
    if depth <= 0 or command_cancelled() or control.IsPassword:
        return
    child = control.GetFirstChildControl()
    while child is not None and not command_cancelled():
        yield from _walk(child, depth - 1)
        if command_cancelled():
            return
        child = child.GetNextSiblingControl()


def get_ui_tree(depth: int = 3) -> dict:
    """Return up to 80 non-sensitive control descriptors from the foreground window."""
    if command_cancelled():
        return cancelled_result()
    try:
        import uiautomation as auto
        from core.action_policy import check_action

        with auto.UIAutomationInitializerInThread(), keyboard_focus() as focus:
            destination, label = select_destination(focus)
            if command_cancelled():
                return cancelled_result()
            if destination is None:
                return _failure("focus_unavailable", "Select an external window and try again.")
            denied = check_action("get_ui_tree", {
                "Window": f"{label} (0x{destination.handle:x})",
                "Read": "Visible control names, types and IDs",
            })
            if denied is not None:
                return denied
            if not wait_for_destination(focus, destination):
                if command_cancelled():
                    return cancelled_result()
                return _failure("focus_changed", "The selected window did not regain focus.")
            root = _window_root(auto, destination)
            if root is None:
                return _failure("target_changed", "The selected window is unavailable.")
            tree = []
            for control in islice(_walk(root, min(depth, 8)), 80):
                if control.IsPassword or control.IsOffscreen:
                    continue
                entry = {"type": control.ControlTypeName, "name": control.Name or ""}
                automation_id = control.AutomationId
                if automation_id:
                    entry["id"] = automation_id
                tree.append(entry)
            if command_cancelled():
                return cancelled_result()
            if focus.current() != destination:
                return _failure("focus_changed", "The selected window lost focus.")
            if not tree:
                return _failure("unavailable", "No readable controls were found.")
            summary = ", ".join(f"{e['type']}:{e['name'][:30]}" for e in tree[:20] if e["name"])
            return {"success": True, "status": "success", "message": f"UI tree: {summary[:200]}", "output": tree}
    except ImportError:
        return _failure("unavailable", "Windows UI Automation is unavailable. Check the Windows dependencies.")
    except Exception:
        return _failure("error", "Could not read the current Windows accessibility tree.")


@dataclass(frozen=True)
class _Identity:
    runtime_id: tuple
    name: str
    automation_id: str
    control_type: str


def _identity(control):
    return _Identity(tuple(control.GetRuntimeId()), control.Name or "",
                     control.AutomationId or "", control.ControlTypeName)


def _window_root(auto, window):
    root = auto.ControlFromHandle(window.handle)
    if root is None or root.ProcessId != window.pid or root.NativeWindowHandle != window.handle:
        return None
    return root


def _find_control(auto, window, name):
    root = _window_root(auto, window)
    if root is None:
        return None, _failure("target_changed", "The selected window is unavailable.")
    match = None
    # Reaching the depth limit would also exceed the node budget. Never
    # silently accept a name while deeper matches could still exist.
    for index, control in enumerate(_walk(root, _MAX_SEARCH_CONTROLS)):
        if index >= _MAX_SEARCH_CONTROLS:
            return None, _failure("search_limit", "Too many controls to verify a unique target in this window.")
        if control is root or control.IsPassword or control.IsOffscreen or not control.IsEnabled:
            continue
        if name != control.Name and name != control.AutomationId:
            continue
        if control.GetPattern(auto.PatternId.InvokePattern) is None:
            continue
        if match is not None:
            return None, _failure("ambiguous_target", "Several controls match. Specify a unique AutomationId.")
        match = control
    if command_cancelled():
        return None, cancelled_result()
    if match is None:
        return None, _failure("unavailable", "No visible, enabled control supporting Invoke matched that name or ID.")
    return match, None


def _invoke_once(auto, focus, destination, label, name):
    from core.action_policy import check_action

    original, error = _find_control(auto, destination, name)
    if error:
        return error
    identity = _identity(original)
    if not identity.runtime_id or focus.current() != destination:
        return _failure("target_changed", "Could not verify the selected window and control.")
    denied = check_action("click_element", {
        "Window": f"{label} (0x{destination.handle:x})",
        "Control": f"{identity.control_type} {identity.name}",
        "AutomationId": identity.automation_id,
    })
    if denied is not None:
        return denied
    if not wait_for_destination(focus, destination):
        if command_cancelled():
            return cancelled_result()
        return _failure("focus_changed", "The selected window did not regain focus.")

    current, error = _find_control(auto, destination, name)
    if error:
        return error
    if _identity(current) != identity or not auto.ControlsAreSame(original, current):
        return _failure("target_changed", "The selected control changed while awaiting approval.")
    pattern = current.GetPattern(auto.PatternId.InvokePattern)
    if pattern is None or current.IsPassword or current.IsOffscreen or not current.IsEnabled:
        return _failure("target_changed", "The selected control is no longer available.")
    if focus.current() != destination:
        return _failure("focus_changed", "The selected window lost focus.")
    if command_cancelled():
        return cancelled_result()
    # The provider can fail after delivering the action. A retry could activate it twice.
    try:
        if pattern.Invoke() is True:
            return {"success": True, "status": "submitted",
                    "message": "Windows accepted the control invocation. Check the application for the result."}
    except Exception:
        return _failure("unverified", "The control outcome is unknown. Check the application before retrying.")
    return _failure("unverified", "Windows did not confirm the control invocation.")


def click_element(name: str) -> dict:
    """Activate a unique visible Windows control after local confirmation."""
    if command_cancelled():
        return cancelled_result()
    if not isinstance(name, str) or not name.strip() or len(name) > 512:
        return _failure("invalid_target", "Supply a control name or AutomationId of up to 512 characters.")
    try:
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread(), keyboard_focus() as focus:
            destination, label = select_destination(focus)
            if command_cancelled():
                return cancelled_result()
            if destination is None:
                return _failure("focus_unavailable", "Select an external window and try again.")
            return _invoke_once(auto, focus, destination, label, name)
    except ImportError:
        return _failure("unavailable", "Windows UI Automation is unavailable. Check the Windows dependencies.")
    except Exception:
        return _failure("error", "Could not verify the Windows control. Check the application before retrying.")
