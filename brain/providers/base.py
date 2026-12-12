from abc import ABC, abstractmethod
from typing import Dict, Any

from brain.structured_output import MAX_STEPS, clean_message, parse_plan_object

class ProviderWithheldAnswer(Exception):
    """The provider withheld an answer. Stop the provider fallback chain."""


def check_text_completion(reason: str | None) -> None:
    """Honor provider completion metadata before treating text as a full reply."""
    if reason is None or reason.lower() == "stop":
        return
    if reason.lower() in {"length", "max_tokens", "tool_calls", "function_call",
                          "malformed_function_call", "unexpected_tool_call", "malformed_response"}:
        raise ValueError("The provider did not complete a text response.")
    # A filter or an unfamiliar explicit terminal condition must not cause
    # the same prompt to be submitted to another provider automatically.
    raise ProviderWithheldAnswer()


class AIProvider(ABC):
    """Abstract Base Class for AI Engine Providers."""
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Name of the provider (e.g., 'Groq', 'Gemini', 'Ollama')."""
        pass

    @abstractmethod
    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        """
        Generate a command response containing 'steps' and a 'message'.
        Returns a dictionary validated for steps format.
        """
        pass

    @abstractmethod
    def query(self, system_msg: str, prompt: str) -> str:
        """
        General text-in, text-out query engine.
        """
        pass

def _safe_json_extract(text: str) -> Dict[str, Any]:
    """Malformed output is never rewritten as a valid no-action response."""
    try:
        return parse_plan_object(text)
    except (ValueError, RecursionError):
        return {}


def _valid_command_response(data: Dict[str, Any]) -> bool:
    """Distinguish a valid empty plan from malformed AI JSON.

    Zero steps are legal only with an explicit explanation. A missing or
    non-list steps field, invalid individual step or oversized plan fails.
    Execution still passes through the independent action plan guard.
    """
    if not isinstance(data, dict) or set(data) - {"steps", "message", "emotion", "type"}:
        return False
    if not isinstance(data.get("message", ""), str):
        return False
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or len(raw_steps) > MAX_STEPS:
        return False
    if not raw_steps:
        msg = data.get("message")
        return isinstance(msg, str) and bool(msg.strip())
    return all(
        isinstance(step, dict)
        and not set(step) - {"action", "target", "extra", "reason"}
        and isinstance(step.get("action"), str)
        and bool(step["action"].strip())
        and isinstance(step.get("target", ""), str)
        and isinstance(step.get("extra", {}), dict)
        for step in raw_steps
    )


def _validate_steps(data: Dict[str, Any]) -> Dict[str, Any]:
    # The independent plan guard must see every proposed step and exact operand.
    message = data.get("message", "").strip()
    if message.endswith("?"):
        question = message if len(message) <= 240 else "Could you clarify the request?"
        return {"steps": [], "type": "ai", "status": "clarification_required", "message": question}
    return {"steps": data["steps"], "type": "ai", "message": clean_message(message, default="")}
