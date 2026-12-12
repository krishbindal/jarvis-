from contextlib import closing
from typing import Dict, Any
from google import genai
from utils.logger import get_logger
from config import GEMINI_API_KEY
from brain.providers.base import (
    AIProvider, ProviderWithheldAnswer, check_text_completion,
    _safe_json_extract, _validate_steps, _valid_command_response,
)
from brain.provider_config import GEMINI_MODEL, COMMAND_TEMP, NORMAL_TIMEOUT

logger = get_logger(__name__)

def generate_content(api_key: str, **kwargs):
    options = genai.types.HttpOptions(timeout=int(NORMAL_TIMEOUT * 1000), retry_options={"attempts": 1})
    with closing(genai.Client(api_key=api_key, http_options=options)) as client:
        return client.models.generate_content(**kwargs)


def _completed_text(response):
    feedback = response.prompt_feedback
    if feedback and feedback.block_reason and feedback.block_reason != "BLOCKED_REASON_UNSPECIFIED":
        raise ProviderWithheldAnswer()
    if response.candidates:
        check_text_completion(response.candidates[0].finish_reason)
    return (response.text or "").strip()


class GeminiProvider(AIProvider):
    @property
    def name(self) -> str:
        return "Gemini"

    def is_available(self) -> bool:
        return bool(GEMINI_API_KEY)

    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not available (Missing API Key).")
            
        full_prompt = f"{system_prompt}\n{context}\n\nUser: {user_input}\nAssistant:"
        
        logger.info(f"[AI] Attempting {self.name} (Cloud)...")
        response = generate_content(
            GEMINI_API_KEY,
            model=GEMINI_MODEL,
            contents=full_prompt,
            config=genai.types.GenerateContentConfig(
                temperature=COMMAND_TEMP,
            ),
        )
        parsed = _safe_json_extract(_completed_text(response))
        if _valid_command_response(parsed):
            logger.info(f"[AI] {self.name} successful.")
            return _validate_steps(parsed)
        raise ValueError(f"{self.name} returned invalid step structure.")

    def query(self, system_msg: str, prompt: str) -> str:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not available.")
            
        full_prompt = f"{system_msg}\n\nTask: {prompt}\n\nResponse:"
        response = generate_content(
            GEMINI_API_KEY,
            model=GEMINI_MODEL,
            contents=full_prompt,
        )
        return _completed_text(response)
