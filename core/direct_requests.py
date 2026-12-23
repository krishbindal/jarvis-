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
    if re.match(r"^(?:show\s+source|(?:check|verify)\s+claim|clear\s+research)\b", body, re.I):
        return "research_followup", body
    # Keep an explicit topic intact, including words such as "and" and "then".
    if re.match(r"^(?:(?:deep[ -])?research|verify doi|check doi)\b", body, re.I):
        return "research_sources", body
    reminder = dashboard_reminders.parse(body)
    if reminder:
        return "dashboard_reminder", reminder
    body = body.rstrip("!?")
    if body.casefold().rstrip(".") in {"ai status", "model status", "list local models"}:
        return "model_settings", None
    if body.casefold().rstrip(".") in {"skill permissions", "list skills", "show skill permissions"}:
        return "skill_settings", ("list", "")
    change = re.fullmatch(r"(enable|disable) skill(?:\s+(.*))?", body.casefold().rstrip("."))
    if change:
        return "skill_settings", (change[1], (change[2] or "").replace(" ", "_"))
    if body.casefold().rstrip(".") == "clear reasoning model":
        return "reasoning_settings", None
    reasoning = re.fullmatch(r"use reasoning model(?:\s+(.+))?", body, re.I)
    if reasoning:
        return "reasoning_settings", reasoning[1] or ""
    model = re.fullmatch(r"use local model(?:\s+(.+))?", body, re.I)
    if model:
        return "model_settings", model[1] or ""
    current = re.fullmatch(r"(?:(?:what is|what's|how is|how's) (?:the )?)?(?:current )?weather(?: (?:in|for) (.*))?", body.removesuffix("."), re.I)
    if current:
        return "weather", current[1] or ""
    return None


def execute_direct(request, source, reply_number, *, research=None):
    action, operand = request
    if command_cancelled():
        return cancelled_result()
    if source not in {"text", "voice"} or reply_number is not None:
        return {"success": False, "status": "unavailable", "message": "Use a standalone dashboard command."}
    if action == "research_followup" and research is not None:
        return research.followup(source, operand)
    if action == "research_sources":
        from skills import execute_skill
        if research is not None:
            research.clear(source)
        result = execute_skill("deep_research", operand)
        if research is not None:
            research.remember(source, result)
        return result
    if action == "local_memory":
        return manage_memory(operand)
    if action == "dashboard_reminder":
        return dashboard_reminders.manage(operand)
    if action == "skill_settings":
        from core.skill_policy import settings
        return settings(*operand)
    if action == "reasoning_settings":
        from brain.providers.ollama import model_status
        return model_status(operand, reasoning=True)
    if action == "model_settings":
        from brain.providers.ollama import model_status
        return model_status(operand)
    if action == "weather":
        from executor.weather import weather
        return weather(operand)
    return {"success": False, "status": "unsupported", "message": "Unsupported request."}
