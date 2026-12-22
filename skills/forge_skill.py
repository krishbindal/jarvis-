"""The Forge: skill candidate generator, without automatic code execution."""
from __future__ import annotations

from typing import Any, Dict
from brain.ai_engine import query_ai
from core.command_control import ProviderStopped, cancelled_result
from skills.skill_staging import review_prompt, stage_response
from core.privacy import redact
from utils.logger import get_logger

logger = get_logger(__name__)
from core.skill_policy import skill_entry

SKILL_NAME = "forge"
SKILL_DESCRIPTION = "Draft a skill for manual review, not installation"
SKILL_PATTERNS = [
    r"(?:create|fabricate|forge|make) (?:a )?new skill for (.+)",
    r"i (?:need|want) a skill to (.+)",
    r"build a skill that (.+)",
]

FORGE_PROMPT_TEMPLATE = """Draft a Python skill module for human review.
Requirements: {requirements}
Define SKILL_NAME (lowercase snake_case), SKILL_DESCRIPTION, SKILL_PATTERNS,
and execute(target, extra=None). Output only Python source.
This candidate must not be installed or executed automatically.
"""


@skill_entry(SKILL_NAME)
def execute(target: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
    requirements = target or (extra or {}).get("requirements")
    if type(requirements) is not str or not requirements.strip() or len(requirements) > 4096:
        return {"success": False, "status": "invalid_request", "message": "Supply a short skill request."}
    if redact(requirements) != requirements:
        return {"success": False, "status": "withheld", "message": "Remove credentials from the request."}
    prompt = FORGE_PROMPT_TEMPLATE.format(requirements=requirements)
    system = "Draft Python code for human review; return only a module."
    denied = review_prompt(SKILL_NAME, "configured AI providers including cloud fallbacks", system + "\n" + prompt)
    if denied is not None:
        return denied
    try:
        return stage_response(query_ai(prompt, system_msg=system))
    except ProviderStopped:
        return cancelled_result()
    except Exception as exc:
        logger.error("[FORGE] Skill proposal failed (%s)", type(exc).__name__)
        return {"success": False, "status": "error", "message": "Skill proposal generation failed."}
