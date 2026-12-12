from contextlib import closing
from typing import Dict, Any
from groq import Groq
from utils.logger import get_logger
from core.command_control import ProviderStopped, check_provider_stop
from config import GROQ_API_KEY
from brain.providers.base import (
    AIProvider, ProviderWithheldAnswer, check_text_completion,
    _safe_json_extract, _validate_steps, _valid_command_response,
)
from brain.provider_config import PRIMARY_MODEL, FALLBACK_MODEL, FAST_MODEL, COMMAND_TEMP, QUERY_TEMP, NORMAL_TIMEOUT

logger = get_logger(__name__)

def completed_text(completion):
    choice = completion.choices[0]
    if getattr(choice.message, "refusal", None):
        raise ProviderWithheldAnswer()
    check_text_completion(getattr(choice, "finish_reason", None))
    return (choice.message.content or "").strip()


class GroqProvider(AIProvider):
    def __init__(self):
        self.models = [PRIMARY_MODEL, FALLBACK_MODEL]

    @property
    def name(self) -> str:
        return "Groq"

    def is_available(self) -> bool:
        return bool(GROQ_API_KEY)

    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not available (Missing API Key).")

        for current_model in self.models:
            check_provider_stop()
            try:
                logger.info(f"[AI] Attempting {self.name} ({current_model})...")
                with closing(Groq(api_key=GROQ_API_KEY, timeout=NORMAL_TIMEOUT, max_retries=0)) as client:
                    completion = client.chat.completions.create(
                        model=current_model,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": f"{context}\n\nUser: {user_input}"},
                        ],
                        temperature=COMMAND_TEMP,
                    )
                output = completed_text(completion)
                parsed = _safe_json_extract(output)
                if _valid_command_response(parsed):
                    logger.info(f"[AI] {self.name} ({current_model}) successful.")
                    return _validate_steps(parsed)
            except (ProviderStopped, ProviderWithheldAnswer):
                raise
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "rate_limit" in err_str:
                    logger.warning(f"[AI] {self.name} {current_model} hit rate limit (429).")
                    continue
                if "401" in err_str or "authentication" in err_str:
                    logger.error(f"[AI] {self.name} {current_model} auth failure (Invalid Key).")
                    break
                logger.warning("[AI] %s %s failed (%s)", self.name, current_model, type(e).__name__)
                break
                
        raise ValueError(f"{self.name} failed generating a valid command loop via all models.")

    def query(self, system_msg: str, prompt: str) -> str:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not available.")
            
        with closing(Groq(api_key=GROQ_API_KEY, timeout=NORMAL_TIMEOUT, max_retries=0)) as client:
            completion = client.chat.completions.create(
                model=PRIMARY_MODEL,
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": prompt},
                ],
                temperature=QUERY_TEMP,
            )
        return completed_text(completion)
