"""Compare effective tool calls, preserving case-sensitive paths, URLs and typing."""
from core.app_names import app_operand, resolve_app


def tool_identity(tool, argument):
    if tool in {"read_screen", "get_active_app", "click"}:
        # The current click driver uses the cursor position, not a text locator.
        return tool, ""
    if tool == "open_app" and not any(mark in argument for mark in ("/", "\\", ":", ".")):
        return tool, resolve_app(app_operand(argument))
    if tool == "press_key":
        return tool, argument.casefold().replace(" ", "")
    if tool == "scroll":
        amount = int(argument or -800)
        if not 0 < abs(amount) <= 1200:
            raise ValueError("Scroll distance outside supported range.")
        return tool, str(amount)
    return tool, argument
