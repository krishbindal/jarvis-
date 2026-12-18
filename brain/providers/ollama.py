from typing import Dict, Any
import time
import requests
from utils.logger import get_logger
from core.command_control import check_provider_stop
from config import LOCAL_PLANNER_TIMEOUT, MODEL_NAME
from brain.providers.base import (
    AIProvider, check_text_completion,
    _safe_json_extract, _validate_steps, _valid_command_response,
)
from brain.provider_config import NORMAL_TIMEOUT, PLANNING_TEMP

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_URL = f"{OLLAMA_BASE}/api/chat"
logger = get_logger(__name__)

# Cached availability check
_available_cache: dict = {"value": None, "ts": 0.0}
_CACHE_TTL = 30.0  # seconds


def local_request_options():
    """Local prompts must not follow redirects or use environment proxy settings."""
    return {"allow_redirects": False, "proxies": {"http": "", "all": ""}}


def completed_response(resp):
    if resp.status_code != 200:
        raise ValueError("Unexpected Ollama response status.")
    data = resp.json()
    if not isinstance(data, dict) or "error" in data:
        raise ValueError("Invalid Ollama response.")
    check_text_completion(data.get("done_reason"))
    if data.get("done") is not True:
        raise ValueError("Ollama returned an incomplete response.")
    return data


class OllamaProvider(AIProvider):
    @property
    def name(self) -> str:
        return "Ollama"

    def is_available(self) -> bool:
        now = time.monotonic()
        if _available_cache["value"] is not None and (now - _available_cache["ts"]) < _CACHE_TTL:
            return _available_cache["value"]
        try:
            resp = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=1.5, **local_request_options())
            ok = resp.status_code == 200
        except Exception:
            ok = False
        _available_cache["value"] = ok
        _available_cache["ts"] = now
        if not ok:
            logger.debug("[AI] Ollama is not reachable — skipping.")
        return ok

    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        logger.info(f"[AI] Attempting {self.name} ({MODEL_NAME} - High Resource Usage)...")
        check_provider_stop()
        payload = {
            "model": MODEL_NAME,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"{context}\n\nUser: {user_input}"},
            ],
            "stream": False,
        }
        
        try:
            resp = requests.post(OLLAMA_URL, json=payload, timeout=LOCAL_PLANNER_TIMEOUT,
                                 **local_request_options())
            resp.raise_for_status()
            output = completed_response(resp).get("message", {}).get("content", "").strip()
            parsed = _safe_json_extract(output)
            if _valid_command_response(parsed):
                logger.info(f"[AI] {self.name} ({MODEL_NAME}) successful.")
                return _validate_steps(parsed)
            raise ValueError(f"{self.name} output was not a valid structured command or explanation.")
        except Exception as e:
            logger.warning("[AI] %s failed (%s)", self.name, type(e).__name__)
            raise

    def query(self, system_msg: str, prompt: str) -> str:
        return self._query_chat(system_msg, prompt)

    def query_json(self, system_msg: str, prompt: str, schema: dict) -> str:
        return self._query_chat(system_msg, prompt, schema)

    def _query_chat(self, system_msg: str, prompt: str, schema: dict | None = None) -> str:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        check_provider_stop()
        payload = {
            "model": MODEL_NAME,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
        if schema is not None:
            payload.update(format=schema, options={"temperature": PLANNING_TEMP, "num_predict": 384})
        timeout = LOCAL_PLANNER_TIMEOUT if schema is not None else NORMAL_TIMEOUT + 2
        resp = requests.post(OLLAMA_URL, json=payload, timeout=timeout, **local_request_options())
        if schema is not None and resp.status_code == 400 and "format" in resp.text.lower():
            check_provider_stop()
            resp = requests.post(OLLAMA_URL, json={**payload, "format": "json"}, timeout=timeout,
                                 **local_request_options())
        if resp.status_code == 200:
            return completed_response(resp).get("message", {}).get("content", "").strip()
        raise ValueError(f"{self.name} local request failed.")
