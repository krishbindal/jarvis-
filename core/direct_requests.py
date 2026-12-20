"""Explicit user-only requests that bypass history, model planning and the tool registry."""
import re

from core.command_control import cancelled_result, command_cancelled
from core.conversation import question_body
from memory import dashboard_reminders
from memory.saved_items import manage_memory, parse_memory


def direct_request(text):
    memory = parse_memory(text)
    if memory:
        return "local_memory", memory
    body = question_body(text)
    reminder = dashboard_reminders.parse(body)
    if reminder:
        return "dashboard_reminder", reminder
    body = body.rstrip("!?")
    if body.casefold().rstrip(".") in {"ai status", "model status", "list local models"}:
        return "model_settings", None
    model = re.fullmatch(r"use local model(?:\s+(.+))?", body, re.I)
    if model:
        return "model_settings", model[1] or ""
    current = re.fullmatch(r"(?:(?:what is|what's|how is|how's) (?:the )?)?(?:current )?weather(?: (?:in|for) (.*))?", body.removesuffix("."), re.I)
    if current:
        return "weather", current[1] or ""
    return None


def execute_direct(request, source, reply_number):
    action, operand = request
    if command_cancelled():
        return cancelled_result()
    if source not in {"text", "voice"} or reply_number is not None:
        return {"success": False, "status": "unavailable", "message": "Use a standalone dashboard command."}
    if action == "local_memory":
        return manage_memory(operand)
    if action == "dashboard_reminder":
        return dashboard_reminders.manage(operand)
    if action == "model_settings":
        from brain.providers.ollama import model_status
        return model_status(operand)
    if action == "weather":
        from executor.weather import weather
        return weather(operand)
    return {"success": False, "status": "unsupported", "message": "Unsupported request."}
