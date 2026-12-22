"""Genesis: generate review-only skill proposals, never hot-load AI-written code."""
from __future__ import annotations

from typing import Any, Dict
import config
from core.command_control import ProviderStopped, call_provider, cancelled_result
from skills.skill_staging import review_prompt, stage_response
from core.privacy import redact
from utils.logger import get_logger

logger = get_logger(__name__)
from core.skill_policy import skill_entry

SKILL_NAME = "genesis"
SKILL_DESCRIPTION = "Draft a skill proposal for human review (not automatically installed)"
SKILL_PATTERNS = [
    r"(?:learn|teach\s+yourself)\s+how\s+to\s+(.*)",
    r"(?:write|create)\s+a\s+(?:skill|plugin|module)\s+(?:to|for)\s+(.*)",
    r"add\s+a\s+feature\s+(?:to|for)\s+(.*)",
]

GENESIS_PROMPT = """Draft a Python skill candidate for a human code review.
Task: {request}
Output ONLY a Python module, with constants SKILL_NAME, SKILL_DESCRIPTION,
SKILL_PATTERNS and a callable execute(target, extra=None).
Use a lowercase snake_case SKILL_NAME. This code will not run automatically.
"""


@skill_entry(SKILL_NAME)
def execute(target: str, extra: Dict[str, Any] = None) -> Dict[str, Any]:
    if type(target) is not str or not target.strip() or len(target) > 4096:
        return {"success": False, "status": "invalid_request", "message": "Supply a short skill request."}
    if config.ENABLE_SKILL_GENERATION and not config.GROQ_API_KEY:
        return {"success": False, "status": "config_required", "message": "Groq is not configured."}
    if redact(target) != target:
        return {"success": False, "status": "withheld", "message": "Remove credentials from the request."}
    prompt = GENESIS_PROMPT.format(request=target)
    denied = review_prompt(SKILL_NAME, "Groq", prompt)
    if denied is not None:
        return denied
    try:
        from groq import Groq
        with Groq(api_key=config.GROQ_API_KEY, timeout=20.0, max_retries=0) as client:
            completion = call_provider(
                client.chat.completions.create,
                model="llama-3.3-70b-versatile",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
            )
        return stage_response(completion.choices[0].message.content)
    except ProviderStopped:
        return cancelled_result()
    except Exception as exc:
        logger.error("[GENESIS] Skill proposal failed (%s)", type(exc).__name__)
        return {"success": False, "status": "error", "message": "Skill proposal generation failed."}
